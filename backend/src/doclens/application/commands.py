"""Serialize receipts of identical commands and commit the response with their effects."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from doclens.application.errors import Problem, conflict, unauthorized
from doclens.application.sessions import Actor
from doclens.storage.db import Database, UnitOfWork

Data = dict[str, Any]


def pack(value: Any) -> str:
    return json.dumps(
        value,
        default=str,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def digest(value: Any) -> str:
    return hashlib.sha256(pack(value).encode()).hexdigest()


def lock(u: UnitOfWork, scope: str, *fields: object) -> None:
    u.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(:key,0))",
        key=pack((u.workspace_id, scope, fields)),
    )


@dataclass(frozen=True)
class Command:
    actor: Actor
    key: str
    request_id: UUID
    revision: int | None = None

    def check(self, actual: int) -> None:
        if self.revision is None:
            raise Problem(
                428, "REVISION_REQUIRED", "Обновите данные и укажите текущую версию"
            )
        if self.revision != actual:
            raise conflict(actual)

    def audit(
        self,
        u: UnitOfWork,
        event: str,
        object_id: UUID,
        *,
        before: object = None,
        after: object = None,
        reason: str | None = None,
        **details: Any,
    ) -> None:
        u.execute(
            """INSERT INTO audit_events(workspace_id,actor,command,object_id,before_ref,after_ref,
                   reason,request_id,details) VALUES (:ws,:actor,:event,:obj,:old,:new,:reason,:request,CAST(:details AS jsonb))""",
            actor=self.actor.user_id,
            event=event,
            obj=object_id,
            old=str(before) if before is not None else None,
            new=str(after) if after is not None else None,
            reason=reason,
            request=self.request_id,
            details=pack(details),
        )


def transact(
    db: Database,
    command: Command,
    operation: str,
    payload: Any,
    handler: Callable[[UnitOfWork], Data],
    *,
    status: int = 200,
) -> Data:
    actor = command.actor
    fingerprint = digest([payload, command.revision])
    with db.open_uow(actor.workspace_id) as u:
        u.require_writable()
        lock(u, "command", actor.user_id, operation, command.key)
        if not u.scalar(
            """SELECT true FROM sessions s JOIN memberships m
                ON s.workspace_id=m.workspace_id AND s.user_id=m.user_id
                JOIN users a ON a.workspace_id=m.workspace_id AND a.id=m.user_id
                WHERE s.workspace_id=:ws AND s.user_id=:user AND s.id=:session AND s.revoked_at IS NULL
                AND s.expires_at>clock_timestamp() AND m.active AND a.active AND m.role='operator' FOR SHARE OF s,m,a""",
            user=actor.user_id,
            session=actor.session_id,
        ):
            raise unauthorized()
        scope = {"actor": actor.user_id, "op": operation, "key": command.key}
        previous = u.find(
            """SELECT request_hash,response FROM idempotency
                 WHERE workspace_id=:ws AND actor=:actor AND operation=:op AND dedup_key=:key""",
            **scope,
        )
        if previous is not None:
            if previous["request_hash"] != fingerprint:
                raise Problem(
                    409,
                    "IDEMPOTENCY_CONFLICT",
                    "Ключ уже использован для другой команды",
                )
            return dict(previous["response"])
        result = handler(u)
        u.execute(
            """INSERT INTO idempotency(workspace_id,actor,operation,dedup_key,request_hash,response_code,response)
                VALUES(:ws,:actor,:op,:key,:hash,:status,CAST(:response AS jsonb))""",
            **scope,
            hash=fingerprint,
            status=status,
            response=pack(result),
        )
        return result


def register_source(u: UnitOfWork, kind: str, blob_id: UUID, filename: str) -> UUID:
    lock(u, "source", kind, blob_id)
    current = u.scalar(
        "SELECT id FROM document_versions WHERE workspace_id=:ws AND kind=:kind AND blob_id=:blob",
        blob=blob_id,
        kind=kind,
    )
    if current:
        return UUID(str(current))
    doc = uuid4()
    version = uuid4()
    u.execute(
        "INSERT INTO documents(id,workspace_id,kind) VALUES(:id,:ws,:kind)",
        id=doc,
        kind=kind,
    )
    u.execute(
        """INSERT INTO document_versions(id,workspace_id,document_id,blob_id,kind,version_no,original_filename)
                  VALUES(:id,:ws,:doc,:blob,:kind,1,:filename)""",
        id=version,
        doc=doc,
        blob=blob_id,
        kind=kind,
        filename=filename,
    )
    u.execute(
        "UPDATE documents SET current_version_id=:version WHERE workspace_id=:ws AND id=:doc",
        doc=doc,
        version=version,
    )
    return version


def change_invoice(
    db: Database,
    command: Command,
    invoice_id: UUID,
    operation: str,
    payload: Data,
    apply: Callable[[UnitOfWork, Data], Data],
) -> Data:
    from doclens.application.queries import get_invoice

    def execute(u: UnitOfWork) -> Data:
        view = get_invoice(u, invoice_id, command=command)
        if view["check"]["decision_status"] == "accepted":
            raise Problem(
                409,
                "ACTIVE_DECISION",
                "Сначала отмените согласование и укажите основание",
            )
        return apply(u, view)

    return transact(db, command, operation, [invoice_id, payload], execute)
