"""Storage-level primitives shared by the queue and interactive commands."""

from uuid import UUID, uuid4

from doclens.application.errors import missing
from doclens.storage.db import Row, UnitOfWork

PIPELINE = "document-3"


def enqueue(u: UnitOfWork, source: UUID, pages: int, revision: int = 1) -> UUID:
    run = uuid4()
    job = uuid4()
    u.execute(
        """INSERT INTO jobs(id,workspace_id,document_version_id,operation,pipeline_version,run_id,page_count,input_revision)
            VALUES(:id,:ws,:src,'extract',:pipeline,:run,:pages,:rev)""",
        id=job,
        src=source,
        pipeline=PIPELINE,
        run=run,
        pages=pages,
        rev=revision,
    )
    return job


def get_job(u: UnitOfWork, job_id: UUID) -> Row:
    row = u.find(
        """SELECT j.id,j.status,j.attempt,j.page_no,j.page_count,j.error_code,j.cancel_requested,
                j.created_at,j.next_at,j.input_revision AS revision,i.id AS invoice_id,
                CASE WHEN j.id<>i.job_id OR i.current_check_id IS NOT NULL OR j.input_revision<>i.revision THEN ARRAY[]::text[]
                     WHEN j.status IN ('failed','cancelled') THEN ARRAY['retry']
                     WHEN j.status IN ('queued','processing') AND NOT j.cancel_requested THEN ARRAY['cancel']
                     ELSE ARRAY[]::text[] END AS allowed_actions
            FROM jobs j JOIN invoices i ON i.workspace_id=j.workspace_id AND i.document_version_id=j.document_version_id
            WHERE j.workspace_id=:ws AND j.id=:id""",
        id=job_id,
    )
    if row is None:
        raise missing()
    return row
