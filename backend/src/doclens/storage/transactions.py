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
        """SELECT id,status,attempt,page_no,page_count,error_code,cancel_requested,
                      created_at,next_at FROM jobs WHERE workspace_id=:ws AND id=:id""",
        id=job_id,
    )
    if row is None:
        raise missing()
    return row
