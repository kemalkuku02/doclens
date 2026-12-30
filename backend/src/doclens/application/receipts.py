"""Staged, traceable warehouse events. Corrections never replace physical facts."""

from datetime import UTC, datetime
from unicodedata import normalize
from uuid import UUID, uuid4

from doclens.adapters.receipts_xlsx import preview_receipt
from doclens.application import imports, ledger
from doclens.application.commands import Command, Data, pack, register_source, transact
from doclens.application.errors import Problem, conflict, missing
from doclens.application.fields import reason_required
from doclens.domain.types import Mode
from doclens.storage.blobs import BlobRef, BlobStore
from doclens.storage.db import Database, Row, UnitOfWork
from doclens.storage.repositories import flag_return


def _check_number(u: UnitOfWork, order_id: UUID, number: str) -> None:
    existing = u.scalar(
        "SELECT id FROM receipts WHERE workspace_id=:ws AND order_id=:o AND receipt_number=:n",
        o=order_id,
        n=number,
    )
    if existing:
        raise Problem(
            409,
            "DUPLICATE_RECEIPT",
            "Приёмка с таким номером уже зарегистрирована",
            receipt_id=str(existing),
            cell="C2",
        )


def _bind(data: Data, order: Data) -> list[Data]:
    ledger.require_stock(order)
    if (
        order["supplier_id"] != data["supplier_id"]
        or order["number"] != data["order_number"]
    ):
        raise Problem(
            422, "WRONG_ORDER", "Указан другой заказ или поставщик", cell="B2"
        )
    lines = {line["sku"]: line for line in order["lines"]}
    result = []
    for item in data["lines"]:
        cell = "E" + str(item["source_row"])
        sku = item["sku"]
        if sku not in lines:
            raise Problem(
                422, "UNKNOWN_SKU", "Артикула нет в заказе. Проверьте ячейку", cell=cell
            )
        if sku in order.get("repeated_skus", ()):
            raise Problem(
                422, "AMBIGUOUS_RECEIPT", "Артикул в заказе не уникален", cell=cell
            )
        line = lines[sku]
        if line["unit"] != item["unit"]:
            raise Problem(
                422,
                "UNIT_MISMATCH",
                "Единицы не совпали с заказом",
                cell=f"G{item['source_row']}",
            )
        result.append({**item, "order_line_id": line["line_id"], "name": line["name"]})
    return result


def _start_of_day(u: UnitOfWork, day: str, zone: str) -> datetime:
    # Use the same IANA rules on the server regardless of the host running the CLI.
    if not u.scalar(
        "SELECT EXISTS(SELECT 1 FROM pg_timezone_names WHERE name=:zone)", zone=zone
    ):
        raise Problem(503, "TIMEZONE_INVALID", "Проверьте часовой пояс организации")
    stamp: datetime | None = u.scalar(
        """SELECT ts FROM (SELECT timezone(:zone,CAST(:day AS timestamp)) AS ts) q
           WHERE ts >= TIMESTAMPTZ '0001-01-01 00:00:00+00'""",
        day=day,
        zone=zone,
    )
    if stamp is None:
        raise Problem(
            422, "INVALID_CELL", "Дата приёмки вне допустимого диапазона UTC", cell="D2"
        )
    return stamp.astimezone(UTC)


def stage_receipt(
    db: Database,
    command: Command,
    blob: BlobRef,
    filename: str,
    order_id: UUID | None = None,
) -> Data:
    if blob.workspace_id != command.actor.workspace_id:
        raise missing()
    parsed = preview_receipt(blob).data

    def execute(u: UnitOfWork) -> Data:
        target = u.scalar(
            """SELECT o.id FROM orders o JOIN suppliers s ON s.workspace_id=o.workspace_id
             AND s.id=o.supplier_id WHERE o.workspace_id=:ws AND s.external_id=:supplier AND o.number=:number""",
            supplier=parsed["supplier_id"],
            number=parsed["order_number"],
        )
        if not target or (order_id and target != order_id):
            raise Problem(
                422,
                "WRONG_ORDER",
                "Проверьте код поставщика и номер выбранного заказа",
                cell="B2",
            )
        row = ledger.locked_order(u, target, write=False)
        order = ledger.order_data(u, row["current_version_id"])
        lines = _bind(parsed, order)
        _check_number(u, target, parsed["receipt_number"])
        if parsed["time_precision"] == "instant":
            zone = parsed["source_timezone"]
            received = datetime.fromisoformat(parsed["received_at"])
        else:
            zone = db.settings.organization_timezone
            received = _start_of_day(u, parsed["receipt_date"], zone)
        if received > ledger.now(u):
            raise Problem(422, "FUTURE_RECEIPT", "Приёмка ещё не состоялась", cell="D2")
        data = {
            **parsed,
            "lines": lines,
            "kind": "receipts",
            "order_id": str(target),
            "supplier_name": order["supplier_name"],
            "order_version_id": order["version_id"],
            "revision": row["revision"],
            "ledger_revision": row["ledger_revision"],
            "received_at": received.isoformat(),
            "source_timezone": zone,
            "as_of": ledger.now(u).isoformat(),
            "proposed_version": 1,
        }
        preview = u.one(
            """INSERT INTO import_previews(workspace_id,actor,kind,blob_id,filename,sha256,data,base_revision,expires_at)
            VALUES(:ws,:actor,'receipts',:blob,:filename,:sha,CAST(:data AS jsonb),:revision,clock_timestamp()+interval '30 minutes')
            RETURNING id,expires_at""",
            actor=command.actor.user_id,
            blob=blob.id,
            filename=filename,
            sha=blob.sha256,
            data=pack(data),
            revision=row["revision"],
        )
        return {
            **data,
            "preview_id": str(preview["id"]),
            "expires_at": preview["expires_at"].isoformat(),
            "errors": [],
        }

    return transact(
        db, command, "preview/receipts", [blob.sha256, order_id], execute, status=201
    )


def commit_receipt(db: Database, command: Command, preview_id: UUID) -> Data:
    with db.open_uow(command.actor.workspace_id) as u:
        preview = imports.find_preview(u, command.actor, preview_id)
    if preview["kind"] != "receipts":
        raise missing()
    blob = BlobStore(db).get(command.actor.workspace_id, preview["blob_id"])
    if preview["committed_id"] is None:
        blob.verify()

    def execute(u: UnitOfWork) -> Data:
        p = imports.find_preview(u, command.actor, preview_id, locked=True)
        if p["kind"] != "receipts":
            raise missing()
        if p["expired"] or p["committed_id"]:
            raise Problem(409, "PREVIEW_EXPIRED", "Повторите предпросмотр приёмки")
        if p["sha256"] != blob.sha256 or p["blob_id"] != blob.id:
            raise Problem(409, "SOURCE_CHANGED", "Исходный файл изменился")
        data = p["data"]
        target = UUID(data["order_id"])
        row = ledger.locked_order(u, target)
        command.check(row["revision"])
        version = row["current_version_id"]
        if p["base_revision"] != row["revision"] or data["order_version_id"] != str(
            version
        ):
            raise conflict(row["revision"])
        _check_number(u, target, data["receipt_number"])
        ledger.check_revision(data["ledger_revision"], row["ledger_revision"])
        if (
            data["time_precision"] == "day"
            and data["source_timezone"] != db.settings.organization_timezone
        ):
            raise Problem(
                409,
                "TIMEZONE_CHANGED",
                "Часовой пояс изменился. Повторите предпросмотр",
            )
        ledger.lock_lines(u, target, version)
        lines = _bind(data, ledger.order_data(u, version))
        source = register_source(u, "receipts", blob.id, p["filename"])
        receipt_id = uuid4()
        event = ledger.advance(u, target, "receipt", receipt_id)
        u.execute(
            """INSERT INTO receipts(id, workspace_id,order_id,order_version_id,ledger_revision,
             receipt_number,receipt_date,received_at,source_timezone,time_precision,source_version_id,actor)
             VALUES(:id,:ws,:o,:version,:revision,:number,:day,:ts,:zone,:precision,:src,:actor)""",
            id=receipt_id,
            o=target,
            version=version,
            revision=event["revision"],
            number=data["receipt_number"],
            day=data["receipt_date"],
            ts=datetime.fromisoformat(data["received_at"]),
            zone=data["source_timezone"],
            precision=data["time_precision"],
            src=source,
            actor=command.actor.user_id,
        )
        for line in lines:
            lot = uuid4()
            u.execute(
                """INSERT INTO receipt_lines(id,workspace_id,order_id,order_version_id,receipt_id,order_line_id,source_row,qty)
               VALUES(:id,:ws,:o,:v,:receipt,:order_line,:row,:qty)""",
                id=lot,
                o=target,
                v=version,
                receipt=receipt_id,
                order_line=line["order_line_id"],
                row=line["source_row"],
                qty=line["qty"],
            )
            line["receipt_line_id"] = str(lot)
        u.execute(
            "UPDATE import_previews SET committed_id=:receipt WHERE workspace_id=:ws AND id=:id",
            receipt=receipt_id,
            id=preview_id,
        )
        command.audit(
            u,
            "receipt.import",
            target,
            before=row["ledger_revision"],
            after=event["revision"],
            source_version_id=source,
            receipt_id=receipt_id,
            line_count=len(lines),
        )
        return {
            **data,
            "receipt_id": str(receipt_id),
            "lines": lines,
            "source_version_id": str(source),
            "posted_at": event["posted_at"].isoformat(),
            "ledger_revision": event["revision"],
        }

    return transact(
        db, command, "import.commit", [preview_id, "receipts"], execute, status=201
    )


def receipt_source(db: Database, ws: UUID, receipt_id: UUID) -> BlobRef:
    with db.open_uow(ws) as u:
        blob_id = u.scalar(
            """SELECT d.blob_id FROM receipts r JOIN document_versions d
        ON d.workspace_id=r.workspace_id AND d.id=r.source_version_id AND d.kind='receipts'
        WHERE r.workspace_id=:ws AND r.id=:receipt""",
            receipt=receipt_id,
        )
    if not blob_id:
        raise missing()
    blob = BlobStore(db).get(ws, blob_id)
    blob.verify()
    return blob


def _lot(u: UnitOfWork, lot_id: UUID) -> Row:
    item = u.find(
        """SELECT l.order_id,l.qty,r.received_at FROM receipt_lines l JOIN receipts r
        ON r.id=l.receipt_id AND r.workspace_id=l.workspace_id
        WHERE l.workspace_id=:ws AND l.id=:lot""",
        lot=lot_id,
    )
    if not item:
        raise missing()
    return item


def register_return(db: Database, command: Command, data: Data) -> Data:
    def execute(u: UnitOfWork) -> Data:
        lot = data["receipt_line_id"]
        item = _lot(u, lot)
        target = item["order_id"]
        row = ledger.locked_order(u, target)
        ledger.check_revision(command.revision, row["ledger_revision"])
        ledger.require_stock(ledger.order_data(u, row["current_version_id"]))
        ledger.lock_lines(u, target, row["current_version_id"])
        at = ledger.utc(data["returned_at"])
        if at < item["received_at"] or at > ledger.now(u):
            raise Problem(
                422,
                "INVALID_RETURN_DATE",
                "Укажите время от приёмки до настоящего момента",
            )
        reason = reason_required(data["reason"])
        number = normalize("NFC", data["return_number"].strip())
        if not number or any(ord(char) < 32 for char in number):
            raise Problem(422, "INVALID_NUMBER", "Проверьте номер возврата")
        if u.scalar(
            "SELECT true FROM returns WHERE workspace_id=:ws AND order_id=:o AND return_number=:n",
            o=target,
            n=number,
        ):
            raise Problem(
                409, "DUPLICATE_RETURN", "Возврат с таким номером уже зарегистрирован"
            )
        returned = u.scalar(
            "SELECT coalesce(sum(qty),0) FROM returns WHERE workspace_id=:ws AND receipt_line_id=:lot",
            lot=lot,
        )
        if returned + data["qty"] > item["qty"]:
            raise Problem(
                422,
                "RETURN_EXCEEDS_RECEIPT",
                "Количество превышает поступление с учётом прошлых возвратов",
                available=item["qty"] - returned,
            )
        identifier = uuid4()
        event = ledger.advance(u, target, "return", identifier)
        u.execute(
            """INSERT INTO returns(id,workspace_id,order_id,ledger_revision,receipt_line_id,return_number,
              returned_at,qty,reason,actor) VALUES(:id,:ws,:o,:revision,:lot,:number,:at,:qty,:reason,:actor)""",
            id=identifier,
            o=target,
            revision=event["revision"],
            lot=lot,
            number=number,
            at=at,
            qty=data["qty"],
            reason=reason,
            actor=command.actor.user_id,
        )
        affected = flag_return(u, identifier, lot, item["qty"] - returned - data["qty"])
        if affected:
            for decision in u.rows(
                """SELECT id,invoice_id FROM decisions WHERE workspace_id=:ws
                AND id=ANY(CAST(:ids AS uuid[])) ORDER BY id""",
                ids=affected,
            ):
                command.audit(
                    u,
                    "allocation_review",
                    decision["invoice_id"],
                    decision_id=decision["id"],
                    return_id=identifier,
                    return_number=number,
                    receipt_line_id=lot,
                    qty=data["qty"],
                    reason=reason,
                    ledger_revision=event["revision"],
                )
        command.audit(
            u,
            "receipt.return",
            target,
            affected_decision_ids=affected,
            before=row["ledger_revision"],
            after=event["revision"],
            return_id=identifier,
            receipt_line_id=lot,
            qty=data["qty"],
            reason=reason,
        )
        return {
            **({"affected_decision_ids": affected} if affected else {}),
            "return_id": str(identifier),
            "order_id": str(target),
            "receipt_line_id": str(lot),
            "return_number": number,
            "qty": data["qty"],
            "reason": reason,
            "returned_at": at.isoformat(),
            "posted_at": event["posted_at"].isoformat(),
            "ledger_revision": event["revision"],
        }

    return transact(db, command, "receipt.return", data, execute, status=201)


def change_mode(db: Database, command: Command, order_id: UUID, data: Data) -> Data:
    def execute(u: UnitOfWork) -> Data:
        row = ledger.locked_order(u, order_id)
        command.check(row["revision"])
        ledger.check_revision(data["expected_ledger_revision"], row["ledger_revision"])
        previous = ledger.order_data(u, row["current_version_id"])
        target = Mode(data["mode"])
        basis = data["payment_basis"]
        ledger.require_terms(target, basis)
        if previous["mode"] == target:
            raise Problem(409, "MODE_UNCHANGED", "Этот режим уже выбран")
        if data.get("opening_balance_checked") is not True:
            raise Problem(
                422,
                "OPENING_REVIEW_REQUIRED",
                "Сверьте прежние обязательства и начальные остатки",
            )
        if ledger.obligations(u, order_id):
            raise Problem(
                409,
                "ACTIVE_OBLIGATIONS",
                "Пересмотрите согласованные счета. Открытые обязательства нельзя обнулить сменой режима.",
            )
        if target == Mode.THREE_WAY and previous.get("repeated_skus"):
            raise Problem(
                422,
                "AMBIGUOUS_RECEIPT",
                "Уточните повторяющиеся артикулы в новой версии заказа",
            )
        if u.scalar(
            "SELECT EXISTS(SELECT 1 FROM receipts WHERE workspace_id=:ws AND order_id=:o)",
            o=order_id,
        ):
            raise Problem(
                409,
                "WAREHOUSE_HISTORY",
                "Нельзя отключить склад для заказа с проведёнными приёмками",
            )
        return imports.save_version(
            u,
            command,
            row,
            UUID(previous["source_version_id"]),
            previous,
            target,
            basis,
            review_reason=reason_required(data["reason"]),
        )

    return transact(db, command, "order.mode", [order_id, data], execute, status=201)
