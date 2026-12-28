"""Operate on a single current job. Keep all earlier attempts addressable."""

from uuid import UUID

from doclens.application.commands import Command, Data, transact
from doclens.application.errors import Problem, missing
from doclens.storage.db import Database, UnitOfWork
from doclens.storage.transactions import enqueue, get_job


def _change(db: Database, command: Command, job_id: UUID, action: str) -> Data:
    def execute(u: UnitOfWork) -> Data:
        # The worker takes these locks in the same order before committing its result.
        job = u.find(
            "SELECT * FROM jobs WHERE workspace_id=:ws AND id=:id FOR UPDATE", id=job_id
        )
        if not job:
            raise missing()
        invoice = u.find(
            """SELECT id,job_id,current_check_id,revision FROM invoices
             WHERE workspace_id=:ws AND document_version_id=:src FOR UPDATE""",
            src=job["document_version_id"],
        )
        if not invoice:
            raise missing()
        command.check(invoice["revision"])
        if (
            job_id != invoice["job_id"]
            or invoice["current_check_id"] is not None
            or action not in get_job(u, job_id)["allowed_actions"]
        ):
            raise Problem(
                409, "JOB_CHANGED", "Обновите список. Состояние задачи уже изменилось"
            )
        target = job_id
        if action == "retry":
            revision = invoice["revision"] + 1
            target = enqueue(u, job["document_version_id"], job["page_count"], revision)
            u.execute(
                """UPDATE invoices SET job_id=:job,revision=:revision WHERE workspace_id=:ws AND id=:id""",
                job=target,
                revision=revision,
                id=invoice["id"],
            )
        else:
            u.execute(
                """UPDATE jobs SET cancel_requested=true,error_code=NULL,
                status=CASE WHEN status='queued' THEN 'cancelled' ELSE status END
                WHERE workspace_id=:ws AND id=:id""",
                id=job_id,
            )
        command.audit(
            u,
            "job." + action,
            invoice["id"],
            before=job_id,
            after=target,
            previous_status=job["status"],
        )
        return dict(get_job(u, target))

    return transact(db, command, "job." + action, job_id, execute)


def cancel(db: Database, command: Command, job_id: UUID) -> Data:
    return _change(db, command, job_id, "cancel")


def retry(db: Database, command: Command, job_id: UUID) -> Data:
    return _change(db, command, job_id, "retry")
