"""All writers acquire the order row before changing document or stock revisions."""

from dataclasses import asdict
from datetime import UTC, datetime
from uuid import UUID

from doclens.application.commands import Data
from doclens.application.errors import Problem, missing
from doclens.domain.allocations import balances
from doclens.domain.inventory import lots_at
from doclens.domain.types import Document, Mode
from doclens.storage.db import Row, UnitOfWork
from doclens.storage.repositories import movements


def locked_order(u: UnitOfWork, order_id: UUID, *, write: bool = True) -> Row:
    row = u.find(
        """SELECT id, revision, current_version_id, ledger_revision FROM orders
           WHERE workspace_id=:ws AND id=:order_id """
        + ("FOR UPDATE" if write else "FOR SHARE"),
        order_id=order_id,
    )
    if not row:
        raise missing()
    return row


def lock_lines(u: UnitOfWork, order_id: UUID, version: UUID) -> None:
    u.rows(
        """SELECT stable_line_id FROM order_lines WHERE workspace_id=:ws
             AND order_version_id=:v ORDER BY stable_line_id FOR UPDATE""",
        v=version,
    )
    u.rows(
        """SELECT id FROM receipt_lines WHERE workspace_id=:ws AND order_id=:o
             ORDER BY id FOR UPDATE""",
        o=order_id,
    )


def order_data(u: UnitOfWork, version: UUID) -> Data:
    return dict(
        u.one(
            "SELECT data FROM order_versions WHERE workspace_id=:ws AND id=:v",
            v=version,
        )["data"]
    )


def require_terms(mode: Mode | str, payment_basis: str) -> None:
    if mode == Mode.THREE_WAY and payment_basis != "on_receipt":
        raise Problem(
            422,
            "UNSUPPORTED_TERMS",
            "Для складской сверки нужна оплата по факту приёмки",
        )


def require_stock(data: Data) -> None:
    if data["mode"] != Mode.THREE_WAY:
        raise Problem(
            409,
            "MODE_CHANGE_REQUIRED",
            "Сначала проверьте начальные остатки и включите складскую сверку",
        )
    require_terms(data["mode"], data["payment_basis"])


def check_revision(expected: int | None, current: int) -> None:
    if expected is None:
        raise Problem(428, "REVISION_REQUIRED", "Укажите версию остатков")
    if expected != current:
        raise Problem(
            409,
            "STALE_ALLOCATION",
            "Остатки изменились. Обновите данные и повторите сверку",
            ledger_revision=current,
        )


def utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise Problem(422, "INVALID_TIME", "Укажите часовой пояс")
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise Problem(
            422, "INVALID_TIME", "Время вне допустимого диапазона UTC"
        ) from exc


def now(u: UnitOfWork) -> datetime:
    at: datetime = u.one("SELECT clock_timestamp() AS t")["t"]
    return at.astimezone(UTC)


def advance(u: UnitOfWork, order_id: UUID, kind: str, event_id: UUID) -> Row:
    # Each entry pins the exact version used, including edits that change no quantities.
    return u.one(
        """WITH changed AS (
        UPDATE orders SET ledger_revision=ledger_revision+1 WHERE workspace_id=:ws AND id=:o
        RETURNING current_version_id,ledger_revision
      )
      INSERT INTO stock_events(workspace_id,order_id,revision,order_version_id,kind,event_id)
        SELECT :ws,:o,ledger_revision,current_version_id,:kind,:event FROM changed
        RETURNING revision,posted_at""",
        o=order_id,
        kind=kind,
        event=event_id,
    )


def obligations(u: UnitOfWork, order_id: UUID) -> list[Data]:
    return [
        dict(row)
        for row in u.rows(
            """
       SELECT DISTINCT d.id::text AS decision_id,d.invoice_id::text,d.check_id::text,i.number
       FROM active_acceptances a
       JOIN decisions d ON d.workspace_id=a.workspace_id AND d.id=a.decision_id
       JOIN invoices i ON i.workspace_id=d.workspace_id AND i.id=d.invoice_id
       JOIN checks c ON c.workspace_id=d.workspace_id AND c.id=d.check_id
       JOIN order_versions v ON v.workspace_id=c.workspace_id AND v.id=c.order_version_id
       WHERE a.workspace_id=:ws AND v.order_id=:o ORDER BY decision_id""",
            o=order_id,
        )
    ]


def validate_line_change(u: UnitOfWork, order_id: UUID, lines: list[Data]) -> None:
    referenced = {
        str(r["order_line_id"])
        for r in u.rows(
            "SELECT DISTINCT order_line_id FROM receipt_lines WHERE workspace_id=:ws AND order_id=:o",
            o=order_id,
        )
    }
    if referenced.difference(line["line_id"] for line in lines):
        raise Problem(
            409,
            "RECEIPTED_LINE",
            "Нельзя удалить или перенумеровать позицию с приёмками",
        )


def facts(u: UnitOfWork, order_id: UUID, revision: int, at: datetime) -> Data:
    """Only recorded and effective events, ordered independently of the import sequence."""
    items = [
        dict(r)
        for r in u.rows(
            """
      SELECT l.id::text AS receipt_line_id,l.order_line_id::text,l.qty AS received_qty,l.source_row,
        r.id::text AS receipt_id,r.receipt_number,r.receipt_date::text,r.received_at,r.time_precision,
        r.source_timezone,r.source_version_id::text,r.order_version_id::text,r.ledger_revision,
        s.posted_at,b.sha256 AS source_hash
      FROM receipt_lines l JOIN receipts r ON r.workspace_id=l.workspace_id AND r.id=l.receipt_id
      JOIN stock_events s ON s.workspace_id=r.workspace_id AND s.order_id=r.order_id AND s.revision=r.ledger_revision
      JOIN document_versions d ON d.workspace_id=r.workspace_id AND d.id=r.source_version_id
      JOIN blobs b ON b.workspace_id=d.workspace_id AND b.id=d.blob_id
      WHERE l.workspace_id=:ws AND l.order_id=:o AND r.ledger_revision<=:revision
        AND s.posted_at<=:at AND r.received_at<=:at ORDER BY r.received_at,l.id""",
            o=order_id,
            revision=revision,
            at=at,
        )
    ]
    returns: list[Data] = []
    for entry in u.rows(
        """SELECT r.id::text AS return_id,r.receipt_line_id::text,r.return_number,
              r.qty,r.returned_at,r.reason,r.ledger_revision,r.order_id::text,s.posted_at FROM returns r
           JOIN stock_events s ON s.workspace_id=r.workspace_id AND s.order_id=r.order_id AND s.revision=r.ledger_revision
           WHERE r.workspace_id=:ws AND r.order_id=:o AND r.ledger_revision<=:revision AND s.posted_at<=:at
             AND r.returned_at<=:at ORDER BY r.ledger_revision""",
        o=order_id,
        revision=revision,
        at=at,
    ):
        returns.append(
            {
                **entry,
                "returned_at": entry["returned_at"].isoformat(),
                "posted_at": entry["posted_at"].isoformat(),
            }
        )
    headers: dict[str, Data] = {}
    for item in items:
        part = {
            "receipt_line_id": item.pop("receipt_line_id"),
            "order_line_id": item.pop("order_line_id"),
            "qty": item.pop("received_qty"),
            "source_row": item.pop("source_row"),
        }
        item.update(
            received_at=item["received_at"].isoformat(),
            posted_at=item["posted_at"].isoformat(),
        )
        header = headers.setdefault(item["receipt_id"], {**item, "lines": []})
        header["lines"].append(part)
    return {
        "ledger_revision": revision,
        "receipts": list(headers.values()),
        "returns": returns,
        **movements(u, order_id, revision, at),
    }


def cutoff(
    u: UnitOfWork, order_id: UUID, as_of: datetime | None = None
) -> tuple[Row, datetime]:
    locked_order(u, order_id, write=False)
    current = now(u)
    at = utc(as_of) if as_of else current
    if at > current:
        raise Problem(422, "FUTURE_CUTOFF", "Выберите настоящее время или прошлый срез")
    event = u.find(
        """SELECT revision,order_version_id FROM stock_events
        WHERE workspace_id=:ws AND order_id=:o AND posted_at<=:at ORDER BY revision DESC LIMIT 1""",
        o=order_id,
        at=at,
    )
    if not event:
        raise Problem(
            404,
            "ORDER_NOT_REGISTERED",
            "На этот момент заказ ещё не был зарегистрирован",
        )
    return event, at


def lot_history(u: UnitOfWork, inventory: Data) -> dict[str, list[Data]]:
    """Keep the original invoice label and only compensations known at this cutoff."""
    allocations = inventory["allocations"]
    if not allocations:
        return {}
    numbers = {
        r["id"]: r["number"]
        for r in u.rows(
            """SELECT id::text AS id, snapshot->'invoice'->>'number' AS number
            FROM checks WHERE workspace_id=:ws AND id=ANY(CAST(:checks AS uuid[]))""",
            checks=sorted({a["check_id"] for a in allocations}),
        )
    }
    cancellations = {r["reversed_id"]: r for r in inventory["reversals"]}
    result: dict[str, list[Data]] = {}
    for entry in allocations:
        result.setdefault(entry["receipt_line_id"], []).append(
            {
                **entry,
                "invoice_number": numbers[entry["check_id"]],
                "reversal": cancellations.get(entry["allocation_id"]),
            }
        )
    return result


def balance(u: UnitOfWork, order_id: UUID, as_of: datetime | None = None) -> Data:
    event, at = cutoff(u, order_id, as_of)
    order = order_data(u, event["order_version_id"])
    inventory = facts(u, order_id, event["revision"], at)
    history = lot_history(u, inventory)
    changes: dict[str, list[Data]] = {}
    for entry in inventory["returns"]:
        changes.setdefault(entry["receipt_line_id"], []).append(entry)
    meta = {}
    for receipt in inventory["receipts"]:
        header = {k: v for k, v in receipt.items() if k != "lines"}
        for row in receipt["lines"]:
            key = row["receipt_line_id"]
            meta[key] = {
                **header,
                "source_row": row["source_row"],
                "returns": changes.get(key, []),
                "allocations": history.get(key, []),
            }
    by_id = {f["line_id"]: f for f in order["lines"]}
    lines = []
    for b in balances(Document.from_input(order), lots_at(inventory)):
        line = by_id[b.order_line_id]
        lines.append(
            {
                **asdict(b),
                "name": line["name"],
                "sku": line["sku"],
                "unit": line["unit"],
                "lots": [
                    {**asdict(lot), **meta[lot.receipt_line_id]} for lot in b.lots
                ],
            }
        )
    return {
        "order_id": str(order_id),
        "order_version_id": order["version_id"],
        "order_number": order["number"],
        "supplier_name": order["supplier_name"],
        "supplier_id": order["supplier_id"],
        "mode": order["mode"],
        "payment_basis": order["payment_basis"],
        "revision": order["revision"],
        "ledger_revision": event["revision"],
        "as_of": at.isoformat(),
        "historical": as_of is not None,
        "lines": lines,
        "active_obligations": obligations(u, order_id) if as_of is None else [],
    }


def warnings(
    u: UnitOfWork, order_id: UUID, version: UUID, revision: int, decision: str
) -> list[Data]:
    """Annotate, never replace, the accepted snapshot after external stock movements."""
    order = Document.from_input(order_data(u, version))
    stock = balances(order, lots_at(facts(u, order_id, revision, now(u))))
    result = []
    for b in stock:
        affected = [p for p in b.lots if decision in p.decision_ids]
        if affected and b.order_available < 0:
            result.append(
                {
                    "code": "ALLOCATION_CONFLICT",
                    "order_line_id": b.order_line_id,
                    "receipt_line_id": None,
                    "available": b.order_available,
                }
            )
        for lot in affected:
            if lot.available < 0:
                result.append(
                    {
                        "code": "RETURN_CONFLICT",
                        "order_line_id": b.order_line_id,
                        "receipt_line_id": lot.receipt_line_id,
                        "available": lot.available,
                    }
                )
    return result
