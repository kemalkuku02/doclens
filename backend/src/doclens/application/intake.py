"""Upload streams and inspect outside transactions. Commit references atomically."""

import hashlib
from dataclasses import dataclass
from typing import BinaryIO
from uuid import uuid4

from doclens.application.commands import Command, Data, lock, register_source, transact
from doclens.application.errors import Problem
from doclens.storage.blobs import BlobRef, BlobStore
from doclens.storage.db import Database, UnitOfWork
from doclens.storage.transactions import enqueue


@dataclass(frozen=True)
class Upload:
    item_id: str
    filename: str
    stream: BinaryIO


@dataclass(frozen=True)
class Intake:
    item_id: str
    filename: str
    sha256: str
    blob: BlobRef | None
    error: Data | None


def _stage(store: BlobStore, file: Upload) -> Intake:
    try:
        blob = store.put_stream(file.stream, filename=file.filename)
    except Problem as exc:
        if exc.status >= 500:
            raise
        file.stream.seek(0)
        digest = hashlib.sha256()
        while chunk := file.stream.read(65536):
            digest.update(chunk)
        sha = digest.hexdigest()
        return Intake(
            file.item_id,
            file.filename,
            sha,
            None,
            {"code": exc.code, "message": exc.message},
        )
    return Intake(file.item_id, file.filename, blob.sha256, blob, None)


def _register(u: UnitOfWork, command: Command, item: Intake) -> Data:
    base: Data = {"item_id": item.item_id, "filename": item.filename}
    if item.blob is None:
        return {
            **base,
            "status": "failed",
            "error": item.error,
            "request_id": str(command.request_id),
        }
    source = register_source(u, "invoices", item.blob.id, item.filename)
    current = u.find(
        """SELECT i.id,i.job_id,i.revision,j.status FROM invoices i JOIN jobs j
        ON j.workspace_id=i.workspace_id AND i.job_id=j.id WHERE i.workspace_id=:ws AND i.document_version_id=:source""",
        source=source,
    )
    if current:
        return {
            **base,
            "invoice_id": str(current["id"]),
            "job_id": str(current["job_id"]),
            "revision": current["revision"],
            "status": current["status"],
            "existing": True,
        }
    job = enqueue(u, source, item.blob.pages)
    invoice = uuid4()
    u.execute(
        """INSERT INTO invoices(workspace_id,id,document_version_id,job_id)
              VALUES (:ws,:id,:src,:job)""",
        id=invoice,
        src=source,
        job=job,
    )
    command.audit(u, "invoice.received", invoice, after=source, job_id=job)
    return {
        **base,
        "invoice_id": str(invoice),
        "job_id": str(job),
        "revision": 1,
        "status": "queued",
        "existing": False,
    }


def submit_invoices(db: Database, command: Command, files: list[Upload]) -> Data:
    if not files or len(files) > 10:
        raise Problem(413, "BATCH_SIZE", "Выберите от одного до десяти файлов")
    identifiers = {f.item_id for f in files}
    if len(identifiers) != len(files) or any(
        not x or len(x) > 128 for x in identifiers
    ):
        raise Problem(422, "ITEM_ID", "Нужны уникальные идентификаторы файлов")
    store = BlobStore(db)
    items = [_stage(store, f) for f in files]

    def save(u: UnitOfWork) -> Data:
        # Acquire in the same order even for two reversed concurrent batches.
        for blob_id in sorted({item.blob.id for item in items if item.blob}):
            lock(u, "source", "invoices", blob_id)
        return {
            "batch_id": str(uuid4()),
            "items": [_register(u, command, item) for item in items],
        }

    return transact(
        db,
        command,
        "invoices.submit",
        [(i.item_id, i.filename, i.sha256) for i in items],
        save,
        status=202,
    )
