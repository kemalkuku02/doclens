from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from doclens.application.commands import Data
from doclens.storage.db import Database, UnitOfWork


def utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Lease:
    id: UUID
    workspace_id: UUID
    invoice_id: UUID
    document_version_id: UUID
    input_revision: int
    run_id: UUID
    pipeline_version: str
    token: UUID
    attempt: int
    owner: str


SaveResult = Callable[[UnitOfWork, Lease, Data], None]


class JobQueue:
    def __init__(self, db: Database, clock: Callable[[], datetime] = utc_now):
        self.db = db
        self.clock = clock
        self.last_attempt: tuple[str, str | None] | None = None

    def claim_job(self, owner: str) -> Lease | None:
        now = self.clock()
        ws = self.db.workspace_id
        with self.db.open_uow(ws) as u:
            if not u.writable():
                return None
            row = u.find(
                """SELECT j.*,i.id AS invoice_id FROM jobs j JOIN invoices i
                ON i.workspace_id=j.workspace_id AND i.job_id=j.id WHERE j.workspace_id=:ws AND
                ((j.status='queued' AND j.next_at<=:now) OR (j.status='processing' AND j.leased_until<=:now))
                ORDER BY j.priority DESC,j.next_at,j.id FOR UPDATE OF j SKIP LOCKED LIMIT 1""",
                now=now,
            )
            if not row:
                return None
            if row["attempt"] >= 3 or row["cancel_requested"]:
                state = "cancelled" if row["cancel_requested"] else "failed"
                code = None if state == "cancelled" else "LEASE_EXHAUSTED"
                u.execute(
                    """UPDATE jobs SET status=:state,lease_token=NULL,leased_until=NULL,error_code=:code
                             WHERE workspace_id=:ws AND id=:id""",
                    id=row["id"],
                    state=state,
                    code=code,
                )
                return None
            token = uuid4()
            u.execute(
                """UPDATE jobs SET status='processing',attempt=attempt+1,lease_token=:token,
                       leased_until=:deadline,owner=:owner,error_code=NULL,page_no=0
                       WHERE workspace_id=:ws AND id=:id""",
                id=row["id"],
                token=token,
                owner=owner,
                deadline=now + timedelta(seconds=120),
            )
            return Lease(
                row["id"],
                ws,
                row["invoice_id"],
                row["document_version_id"],
                row["input_revision"],
                row["run_id"],
                row["pipeline_version"],
                token,
                row["attempt"] + 1,
                owner,
            )

    def renew(self, lease: Lease, page_no: int = 0) -> bool:
        now = self.clock()
        with self.db.open_uow(lease.workspace_id) as u:
            return bool(
                u.scalar(
                    """UPDATE jobs SET leased_until=:until,page_no=greatest(page_no,least(:page,page_count))
                   WHERE workspace_id=:ws AND id=:job AND status='processing' AND lease_token=:token AND
                   leased_until>:now AND NOT cancel_requested RETURNING true""",
                    until=now + timedelta(seconds=120),
                    page=page_no,
                    job=lease.id,
                    token=lease.token,
                    now=now,
                )
            )

    def finish_job(
        self, lease: Lease, result: Data, save: SaveResult | None = None
    ) -> bool:
        with self.db.open_uow(lease.workspace_id) as u:
            job = u.one(
                """SELECT * FROM jobs WHERE workspace_id=:ws AND id=:job FOR UPDATE""",
                job=lease.id,
            )
            invoice = u.one(
                """SELECT job_id,document_version_id,revision FROM invoices
                             WHERE workspace_id=:ws AND id=:id FOR UPDATE""",
                id=lease.invoice_id,
            )
            now = self.clock()
            owns = (
                job["status"] == "processing"
                and job["lease_token"] == lease.token
                and job["leased_until"] > now
                and job["attempt"] == lease.attempt
                and job["run_id"] == lease.run_id
            )
            current = (
                invoice["job_id"] == lease.id
                and invoice["revision"] == lease.input_revision
                and invoice["document_version_id"] == lease.document_version_id
            )
            error = result.get("error_code")
            delay = 0
            if not owns or not current:
                outcome = "stale"
                error = "STALE_RESULT"
            elif job["cancel_requested"]:
                outcome = "cancelled"
                error = None
            elif error:
                if (
                    result.get("retryable")
                    and lease.attempt < 3
                    and error
                    not in {"MODEL_UNAVAILABLE", "INVALID_FILE", "LIMIT_EXCEEDED"}
                ):
                    delay = (10, 60)[lease.attempt - 1]
                    outcome = "queued"
                else:
                    outcome = "failed"
            elif save is None:
                error = "NO_HANDLER"
                outcome = "failed"
            else:
                save(u, lease, result)
                outcome = "ready"
            u.execute(
                """INSERT INTO job_attempts(workspace_id,job_id,attempt,owner,outcome,error_code)
                       VALUES(:ws,:job,:attempt,:owner,:outcome,:error)""",
                job=lease.id,
                attempt=lease.attempt,
                owner=lease.owner,
                outcome=outcome,
                error=error,
            )
            self.last_attempt = (outcome, error)
            if not owns:
                return False
            u.execute(
                """UPDATE jobs SET status=:state,lease_token=NULL,leased_until=NULL,error_code=:error,
                       next_at=:next,page_no=CASE WHEN :done THEN page_count ELSE page_no END
                       WHERE workspace_id=:ws AND id=:job""",
                state="failed" if outcome == "stale" else outcome,
                job=lease.id,
                error=error,
                done=outcome == "ready",
                next=now + timedelta(seconds=delay),
            )
            return bool(current)
