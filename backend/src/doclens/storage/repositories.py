"""Projection updates accompany append-only review events in the same transaction."""

from datetime import datetime
from uuid import UUID, uuid4

from doclens.application.commands import Command, Data, pack
from doclens.storage.db import UnitOfWork


def record_review(
    u: UnitOfWork,
    command: Command,
    view: Data,
    field: Data,
    operation: str,
    previous: object,
    reason: str | None,
) -> Data:
    new_value = pack(field["effective_value"])
    event = uuid4()
    origin = "manual" if field["raw_text"] is None else "source"
    time = u.scalar(
        """INSERT INTO field_events(id,workspace_id,invoice_id,field_id,base_check_id,actor_id,
        request_id,operation,previous_value,new_value,reason,origin,evidence)
        VALUES(:event,:ws,:invoice,:field,:check,:actor,:request,:op,CAST(:prev AS jsonb),CAST(:value AS jsonb),
            :reason,:origin,CAST(:refs AS jsonb)) RETURNING created_at""",
        event=event,
        invoice=view["invoice_id"],
        field=field["id"],
        check=view["check"]["id"],
        actor=command.actor.user_id,
        request=command.request_id,
        op=operation,
        prev=pack(previous),
        value=new_value,
        reason=reason,
        origin=origin,
        refs=pack(field["evidence"]),
    )
    updated = u.scalar(
        """UPDATE field_values SET verification=:verification,effective_value=CAST(:value AS jsonb)
         WHERE workspace_id=:ws AND run_id=:run AND id=:field RETURNING true""",
        field=field["id"],
        run=view["run_id"],
        verification=field["verification"],
        value=new_value,
    )
    if not updated:
        raise ValueError("Field no longer belongs to the current extraction")
    return {
        "event_id": str(event),
        "actor_id": str(command.actor.user_id),
        "actor": command.actor.login,
        "at": time.isoformat(),
        "previous_value": previous,
        "reason": reason,
        "origin": origin,
    }


def movements(u: UnitOfWork, order_id: UUID, revision: int, at: datetime) -> Data:
    """Return original movements and the corresponding compensations, not a mutable net."""
    allocations = u.rows(
        """
       SELECT a.id::text AS allocation_id,a.decision_id::text,d.invoice_id::text,a.check_id::text,
              a.invoice_line_id::text,a.order_line_id::text,a.receipt_line_id::text,a.qty,a.ledger_revision,s.posted_at
       FROM allocations a
       JOIN decisions d ON d.workspace_id=a.workspace_id AND d.id=a.decision_id
       JOIN stock_events s ON s.workspace_id=a.workspace_id AND s.order_id=a.order_id AND s.revision=a.ledger_revision
       WHERE a.workspace_id=:ws AND a.order_id=:o AND a.ledger_revision<=:rev AND s.posted_at<=:at
       ORDER BY a.ledger_revision,a.invoice_line_id,a.receipt_line_id""",
        o=order_id,
        rev=revision,
        at=at,
    )
    reversals = u.rows(
        """
       SELECT r.id::text AS reversal_id,r.reversed_id::text,r.decision_id::text,r.previous_decision_id::text,
              r.ledger_revision,s.posted_at
       FROM reversals r JOIN stock_events s ON s.workspace_id=r.workspace_id AND s.order_id=r.order_id AND s.revision=r.ledger_revision
       WHERE r.workspace_id=:ws AND r.order_id=:o AND r.ledger_revision<=:rev AND s.posted_at<=:at
       ORDER BY r.ledger_revision,r.reversed_id""",
        o=order_id,
        rev=revision,
        at=at,
    )
    return {
        name: [{**r, "posted_at": r["posted_at"].isoformat()} for r in rows]
        for name, rows in (("allocations", allocations), ("reversals", reversals))
    }


def decision_movements(u: UnitOfWork, events: list[Data]) -> None:
    """Enrich precisely the events returned by the snapshot read, even during concurrent reversal."""
    if not events:
        return
    by_id = {str(e["id"]): e for e in events}
    data = u.rows(
        """
      SELECT a.decision_id::text,s.posted_at,a.ledger_revision,a.id::text AS allocation_id,
        a.invoice_line_id::text,a.order_line_id::text,a.receipt_line_id::text,a.qty,r.receipt_number,r.id::text AS receipt_id
      FROM allocations a
      JOIN stock_events s ON s.workspace_id=a.workspace_id AND s.order_id=a.order_id AND s.revision=a.ledger_revision
      JOIN receipt_lines l ON l.workspace_id=a.workspace_id AND l.id=a.receipt_line_id
      JOIN receipts r ON r.workspace_id=l.workspace_id AND r.id=l.receipt_id
      WHERE a.workspace_id=:ws AND a.decision_id=ANY(CAST(:ids AS uuid[]))
      ORDER BY a.invoice_line_id,r.received_at,a.receipt_line_id""",
        ids=list(by_id),
    )
    reversals = u.rows(
        """
      SELECT r.decision_id::text,s.posted_at,r.ledger_revision,r.id::text AS reversal_id,r.reversed_id::text,
        a.invoice_line_id::text,a.order_line_id::text,a.receipt_line_id::text,a.qty,rc.receipt_number,rc.id::text AS receipt_id
      FROM reversals r
      JOIN allocations a ON a.workspace_id=r.workspace_id AND a.id=r.reversed_id
      JOIN stock_events s ON s.workspace_id=r.workspace_id AND s.order_id=r.order_id AND s.revision=r.ledger_revision
      JOIN receipt_lines l ON l.workspace_id=a.workspace_id AND l.id=a.receipt_line_id
      JOIN receipts rc ON rc.workspace_id=l.workspace_id AND rc.id=l.receipt_id
      WHERE r.workspace_id=:ws AND r.decision_id=ANY(CAST(:ids AS uuid[]))
      ORDER BY a.invoice_line_id,rc.received_at,a.receipt_line_id""",
        ids=list(by_id),
    )
    for name, rows in (("allocations", data), ("reversals", reversals)):
        for movement in rows:
            event = by_id[movement["decision_id"]]
            event["ledger_revision"] = movement["ledger_revision"]
            event["posted_at"] = movement["posted_at"].isoformat()
            event.setdefault(name, []).append(
                {
                    k: v
                    for k, v in movement.items()
                    if k not in {"posted_at", "decision_id", "ledger_revision"}
                }
            )


def flag_return(u: UnitOfWork, return_id: UUID, lot: UUID, remaining: int) -> list[str]:
    """When a lot is overdrawn every still-active contributor needs review."""
    rows = u.rows(
        """
       WITH active AS (
         SELECT a.id,a.decision_id,sum(a.qty) OVER () AS used
         FROM allocations a LEFT JOIN reversals rev ON rev.workspace_id=a.workspace_id AND rev.reversed_id=a.id
         WHERE a.workspace_id=:ws AND a.receipt_line_id=:lot AND rev.id IS NULL
       ), marked AS (
         INSERT INTO allocation_reviews(workspace_id,return_id,allocation_id)
         SELECT :ws,:id,id FROM active WHERE used>:remaining RETURNING allocation_id
       )
       SELECT DISTINCT a.decision_id::text FROM active a JOIN marked m ON m.allocation_id=a.id ORDER BY 1
       """,
        lot=lot,
        id=return_id,
        remaining=remaining,
    )
    return [row["decision_id"] for row in rows]
