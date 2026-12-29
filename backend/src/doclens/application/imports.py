"""Staging is separate from atomic confirmation of the business document."""

from uuid import UUID, uuid4, uuid5

from doclens.adapters.orders_xlsx import preview_order
from doclens.application import ledger
from doclens.application.commands import (
    Command,
    Data,
    lock,
    pack,
    register_source,
    transact,
)
from doclens.application.errors import Problem, conflict, missing
from doclens.application.sessions import Actor
from doclens.domain.types import Mode
from doclens.storage.blobs import BlobRef, BlobStore
from doclens.storage.db import Database, Row, UnitOfWork


def _lookup(u: UnitOfWork, data: Data) -> Row | None:
    return u.find(
        """SELECT o.id,o.revision,o.ledger_revision,v.data,v.mode,v.payment_basis FROM orders o
          JOIN suppliers s ON s.workspace_id=o.workspace_id AND s.id=o.supplier_id
          JOIN order_versions v ON v.workspace_id=o.workspace_id AND v.id=o.current_version_id
          WHERE o.workspace_id=:ws AND s.external_id=:supplier AND o.number=:number""",
        supplier=data["supplier_id"],
        number=data["number"],
    )


def stage_import(
    db: Database,
    command: Command,
    kind: str,
    blob: BlobRef,
    filename: str,
    *,
    keep_repeated: bool = False,
) -> Data:
    if blob.workspace_id != command.actor.workspace_id or kind != "orders":
        raise missing()
    data = preview_order(blob, keep_repeated=keep_repeated).data
    if db.settings.profile == "local" and not data["supplier_inn"].strip("0"):
        raise Problem(
            422, "DEMO_ONLY", "Учебный поставщик доступен только в демо", cell="C2"
        )

    def stage(u: UnitOfWork) -> Data:
        current = _lookup(u, data)
        base = current["revision"] if current else 0
        row = u.one(
            """INSERT INTO import_previews(workspace_id,actor,kind,blob_id,filename,sha256,data,base_revision,expires_at)
            VALUES(:ws,:actor,:kind,:blob,:filename,:sha,CAST(:data AS jsonb),:revision,now()+interval '30 minutes')
            RETURNING id,expires_at""",
            actor=command.actor.user_id,
            kind=kind,
            blob=blob.id,
            filename=filename,
            sha=blob.sha256,
            data=pack(data),
            revision=base,
        )
        return {
            **data,
            "preview_id": str(row["id"]),
            "expires_at": row["expires_at"].isoformat(),
            "kind": kind,
            "order_id": str(current["id"]) if current else None,
            "revision": base,
            "proposed_version": base + 1,
            "previous": current["data"] if current else None,
            "errors": [],
        }

    return transact(
        db,
        command,
        "preview/" + kind,
        [blob.sha256, keep_repeated] if keep_repeated else blob.sha256,
        stage,
        status=201,
    )


def find_preview(
    u: UnitOfWork, actor: Actor, preview_id: UUID, *, locked: bool = False
) -> Row:
    sql = """SELECT *, expires_at<=clock_timestamp() AS expired FROM import_previews
          WHERE workspace_id=:ws AND id=:id AND actor=:actor"""
    row = u.find(
        sql + (" FOR UPDATE" if locked else ""), id=preview_id, actor=actor.user_id
    )
    if not row:
        raise missing()
    return row


def _ensure_supplier(u: UnitOfWork, data: Data) -> UUID:
    lock(u, "supplier", data["supplier_id"])
    row = u.one(
        """INSERT INTO suppliers(workspace_id,external_id,name,inn,verified_at)
           VALUES(:ws,:external,:name,:inn,now()) ON CONFLICT(workspace_id,external_id)
           DO UPDATE SET external_id=excluded.external_id RETURNING id,inn,name""",
        external=data["supplier_id"],
        name=data["supplier_name"],
        inn=data["supplier_inn"],
    )
    if row["inn"] != data["supplier_inn"] or row["name"] != data["supplier_name"]:
        raise Problem(
            409, "SUPPLIER_CONFLICT", "Код уже связан с другими реквизитами поставщика"
        )
    return UUID(str(row["id"]))


def _commit_order(
    u: UnitOfWork, command: Command, preview: Row, mode: Mode, payment_basis: str
) -> Data:
    data = preview["data"]
    ledger.require_terms(mode, payment_basis)
    if mode == Mode.THREE_WAY and data.get("repeated_skus"):
        raise Problem(
            422,
            "AMBIGUOUS_RECEIPT",
            "Уточните артикулы до привязки складских документов",
        )
    supplier = _ensure_supplier(u, data)
    lock(u, "order", supplier, data["number"])
    u.execute(
        """INSERT INTO orders(workspace_id,supplier_id,number) VALUES(:ws,:supplier,:number)
                 ON CONFLICT DO NOTHING""",
        supplier=supplier,
        number=data["number"],
    )
    row = u.one(
        """SELECT id,revision,current_version_id,ledger_revision FROM orders
             WHERE workspace_id=:ws AND supplier_id=:supplier AND number=:number FOR UPDATE""",
        supplier=supplier,
        number=data["number"],
    )
    revision = row["revision"]
    if preview["base_revision"] != revision:
        raise conflict(revision)
    if revision:
        command.check(revision)
        old = u.one(
            """SELECT mode,source_version_id FROM order_versions WHERE workspace_id=:ws AND id=:id""",
            id=row["current_version_id"],
        )
        if old["mode"] != mode:
            raise Problem(
                409,
                "MODE_CHANGE_REQUIRED",
                "Перед сменой режима требуется пересмотр действующих обязательств",
            )
    source = register_source(u, "orders", preview["blob_id"], preview["filename"])
    if revision and old["source_version_id"] == source:
        raise Problem(409, "ALREADY_IMPORTED", "Эта версия заказа уже зарегистрирована")
    return save_version(u, command, row, source, data, mode, payment_basis)


def save_version(
    u: UnitOfWork,
    command: Command,
    row: Row,
    source: UUID,
    data: Data,
    mode: Mode,
    payment_basis: str,
    *,
    review_reason: str | None = None,
) -> Data:
    order_id = row["id"]
    revision = row["revision"]
    version = uuid4()
    # Repeated keys are deliberately version-local. An Excel row number is never an identity.
    repeated = set(data.get("repeated_skus", ()))
    lines = [
        {
            **line,
            "line_id": str(
                uuid4() if line["sku"] in repeated else uuid5(order_id, line["sku"])
            ),
        }
        for line in data["lines"]
    ]
    if revision:
        ledger.lock_lines(u, order_id, row["current_version_id"])
        ledger.validate_line_change(u, order_id, lines)
    result = {
        **data,
        "order_id": str(order_id),
        "version_id": str(version),
        "version_no": revision + 1,
        "mode": mode.value,
        "payment_basis": payment_basis,
        "lines": lines,
        "revision": revision + 1,
        "source_version_id": str(source),
        "ledger_revision": row["ledger_revision"] + 1,
    }
    u.execute(
        """INSERT INTO order_versions(workspace_id,id,order_id,version_no,order_date,total,mode,
              payment_basis,source_version_id,data) VALUES(:ws,:id,:o,:version,:day,:total,:mode,:payment,:src,CAST(:data AS jsonb))""",
        id=version,
        o=order_id,
        version=revision + 1,
        day=data["date"],
        total=data["total"],
        mode=mode.value,
        payment=payment_basis,
        src=source,
        data=pack(result),
    )
    for line in lines:
        u.execute(
            """INSERT INTO order_lines(workspace_id,order_version_id,stable_line_id,source_row,sku,name,qty,
                   unit,price,line_total,vat_rate) VALUES(:ws,:version,:line_id,:source_row,:sku,:name,:qty,
                   :unit,:price,:line_total,:vat_rate)""",
            version=version,
            **line,
        )
    u.execute(
        """UPDATE orders SET revision=revision+1,current_version_id=:version
                 WHERE workspace_id=:ws AND id=:o""",
        version=version,
        o=order_id,
    )
    ledger.advance(u, order_id, "order", version)
    if review_reason:
        u.execute(
            """INSERT INTO mode_reviews(workspace_id,order_id,previous_version_id,order_version_id,actor,reason)
           VALUES(:ws,:o,:old,:new,:actor,:reason)""",
            o=order_id,
            old=row["current_version_id"],
            new=version,
            actor=command.actor.user_id,
            reason=review_reason,
        )
    command.audit(
        u,
        "order.mode" if review_reason else "order.import",
        order_id,
        before=row["current_version_id"],
        after=version,
        version=revision + 1,
        repeated_skus=sorted(repeated),
        reason=review_reason,
        mode=mode.value,
        payment_basis=payment_basis,
    )
    return result


def commit_order(
    db: Database, command: Command, preview_id: UUID, mode: Mode, payment_basis: str
) -> Data:
    with db.open_uow(command.actor.workspace_id) as u:
        preview = find_preview(u, command.actor, preview_id)
    blob = BlobStore(db).get(command.actor.workspace_id, preview["blob_id"])
    if preview["committed_id"] is None:
        blob.verify()

    def commit(u: UnitOfWork) -> Data:
        row = find_preview(u, command.actor, preview_id, locked=True)
        if row["kind"] != "orders":
            raise missing()
        if row["expired"] or row["committed_id"] is not None:
            raise Problem(
                409, "PREVIEW_EXPIRED", "Повторите предпросмотр перед импортом"
            )
        if row["sha256"] != blob.sha256 or row["blob_id"] != blob.id:
            raise Problem(409, "SOURCE_CHANGED", "Исходный файл изменился")
        result = _commit_order(u, command, row, mode, payment_basis)
        u.execute(
            "UPDATE import_previews SET committed_id=:version WHERE workspace_id=:ws AND id=:id",
            version=result["version_id"],
            id=preview_id,
        )
        return result

    return transact(
        db,
        command,
        "import.commit",
        [preview_id, mode.value, payment_basis],
        commit,
        status=201,
    )


def get_order(u: UnitOfWork, order_id: UUID, version: int | None = None) -> Data:
    row = u.find(
        """SELECT v.data,o.revision AS current_revision,o.ledger_revision FROM orders o
               JOIN order_versions v ON v.workspace_id=o.workspace_id AND v.order_id=o.id
               WHERE o.workspace_id=:ws AND o.id=:id AND v.version_no=coalesce(:version,o.revision)""",
        id=order_id,
        version=version,
    )
    if not row:
        raise missing()
    return {
        **row["data"],
        "current_revision": row["current_revision"],
        "ledger_revision": row["ledger_revision"],
    }


def list_orders(u: UnitOfWork, q: str, limit: int, offset: int) -> Data:
    rows = u.rows(
        """SELECT v.data - 'lines' AS header, o.ledger_revision FROM orders o
                JOIN order_versions v ON v.workspace_id=o.workspace_id AND v.id=o.current_version_id
                WHERE o.workspace_id=:ws AND strpos(lower(o.number || ' ' || (v.data->>'supplier_name') || ' ' ||
                (v.data->>'supplier_id')),lower(:q))>0 ORDER BY o.created_at DESC,o.id DESC LIMIT :limit OFFSET :offset""",
        q=q.strip(),
        limit=limit + 1,
        offset=offset,
    )
    return {
        "items": [
            {**r["header"], "ledger_revision": r["ledger_revision"]}
            for r in rows[:limit]
        ],
        "next": offset + limit if len(rows) > limit else None,
    }
