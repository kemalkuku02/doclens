from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, UploadFile

from doclens.application.commands import Data
from doclens.application.errors import Problem
from doclens.application.intake import Upload, submit_invoices
from doclens.http import models
from doclens.http.access import DB, Current, Mutation
from doclens.storage.transactions import get_job

router = APIRouter(prefix="/api/v1", tags=["invoices"])


@router.post(
    "/invoices",
    status_code=202,
    response_model=models.Batch,
    response_model_exclude_unset=True,
)
def submit(
    db: DB,
    command: Mutation,
    files: Annotated[list[UploadFile] | None, File()] = None,
    array: Annotated[list[UploadFile] | None, File(alias="files[]")] = None,
    item_ids: Annotated[list[str] | None, Form()] = None,
) -> Data:
    uploads = (files or []) + (array or [])
    if item_ids is not None and len(item_ids) != len(uploads):
        raise Problem(422, "ITEM_ID", "Укажите идентификатор каждого файла")
    return submit_invoices(
        db,
        command,
        [
            Upload(item_ids[i] if item_ids else str(i), file.filename or "", file.file)
            for i, file in enumerate(uploads)
        ],
    )


@router.get(
    "/jobs/{job_id}", response_model=models.Job, response_model_exclude_unset=True
)
def job(db: DB, actor: Current, job_id: UUID) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return dict(get_job(u, job_id))
