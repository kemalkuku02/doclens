"""Projection updates accompany append-only review events in the same transaction."""

from uuid import uuid4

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
