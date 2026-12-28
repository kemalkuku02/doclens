"""Parse outside the lease transaction. Commit the entire extraction only with a valid token."""

from doclens.application.checks import calculate, select_supplier
from doclens.application.commands import Data, pack
from doclens.application.errors import Problem
from doclens.extraction.isolated import parse_file
from doclens.jobs.leases import JobQueue, Lease
from doclens.jobs.teaching import replay_price
from doclens.storage.blobs import BlobStore
from doclens.storage.checks import insert_run
from doclens.storage.db import UnitOfWork


def save_extraction(u: UnitOfWork, lease: Lease, data: Data) -> None:
    fields = [
        {**f, "effective_value": f["normalized_value"], "verification": "unreviewed"}
        for f in data["fields"]
    ]
    view: Data = {
        "invoice_id": str(lease.invoice_id),
        "document_version_id": str(lease.document_version_id),
        "revision": lease.input_revision,
        "job_id": str(lease.id),
        "run_id": str(lease.run_id),
        "processing_status": "ready",
        "extractor_version": data["extractor_version"],
        "source_hash": data["source_hash"],
        "filename": data["filename"],
        "diagnostics": data["diagnostics"],
        "pages": data["pages"],
        "invoice": data["invoice"],
        "fields": fields,
        "order": None,
        "manual_links": {},
    }
    insert_run(u, view, lease.id, lease.pipeline_version)
    select_supplier(u, view)
    calculate(u, view)
    u.execute(
        """INSERT INTO audit_events(workspace_id,command,object_id,after_ref,request_id,details)
        VALUES(:ws,'extracted',:invoice,:after,:request,CAST(:details AS jsonb))""",
        invoice=lease.invoice_id,
        after=view["check"]["id"],
        request=lease.run_id,
        details=pack(
            {"job_id": lease.id, "attempt": lease.attempt, "run_id": lease.run_id}
        ),
    )


def process_invoice(queue: JobQueue, lease: Lease) -> None:
    store = BlobStore(queue.db)
    with queue.db.open_uow(lease.workspace_id) as u:
        row = u.one(
            """SELECT d.blob_id,d.original_filename,j.page_count FROM document_versions d
             JOIN jobs j ON j.workspace_id=d.workspace_id AND j.document_version_id=d.id
             WHERE d.workspace_id=:ws AND d.id=:doc AND j.id=:job""",
            doc=lease.document_version_id,
            job=lease.id,
        )
    source = store.get(lease.workspace_id, row["blob_id"])
    source.verify()
    data = parse_file(
        source.path,
        "extract",
        timeout=min(900, 90 * row["page_count"]),
        options={"version_id": str(lease.document_version_id), "enable_ocr": True},
        save_preview=store.put_preview,
        progress=lambda number: queue.renew(lease, page_no=number),
    )
    if source.sha256 != data["source_hash"] or len(data["pages"]) != row["page_count"]:
        raise Problem(409, "SOURCE_CHANGED", "Проверьте исходный документ")
    replay_price(data, queue.db.settings.profile, queue.db.settings.teaching_replay)
    data["filename"] = row["original_filename"]
    queue.finish_job(lease, data, save_extraction)
