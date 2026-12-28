from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from doclens.application import job_commands
from doclens.application.commands import Data
from doclens.application.duplicates import resolve_duplicate
from doclens.application.errors import Problem
from doclens.application.intake import Upload, submit_invoices
from doclens.application.links import link_line
from doclens.http import models
from doclens.http.access import DB, Current, Mutation
from doclens.http.routes.checks import tagged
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
def job(db: DB, actor: Current, job_id: UUID, response: Response) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return tagged(response, dict(get_job(u, job_id)))


class JobAction(BaseModel):
    model_config = ConfigDict(extra="forbid")


@router.post("/jobs/{job_id}/retry", response_model=models.Job)
def retry(
    db: DB,
    command: Mutation,
    job_id: UUID,
    response: Response,
    body: JobAction | None = None,
) -> Data:
    return tagged(response, job_commands.retry(db, command, job_id))


@router.post("/jobs/{job_id}/cancel", response_model=models.Job)
def cancel(
    db: DB,
    command: Mutation,
    job_id: UUID,
    response: Response,
    body: JobAction | None = None,
) -> Data:
    return tagged(response, job_commands.cancel(db, command, job_id))


class Resolution(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: StrictBool = False
    reason: str | None = None


class DuplicateResolution(Resolution):
    action: Literal["link", "replace"]
    other_invoice_id: UUID
    other_revision: int = Field(strict=True, ge=1)


class LineLink(Resolution):
    order_version_id: UUID
    order_line_id: UUID | None


@router.post(
    "/invoices/{invoice_id}/resolve-duplicate",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def resolve(
    db: DB,
    command: Mutation,
    invoice_id: UUID,
    body: DuplicateResolution,
    response: Response,
) -> Data:
    return tagged(
        response, resolve_duplicate(db, command, invoice_id, body.model_dump())
    )


@router.post(
    "/invoices/{invoice_id}/lines/{line_id}/link",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def choose_line(
    db: DB,
    command: Mutation,
    invoice_id: UUID,
    line_id: UUID,
    body: LineLink,
    response: Response,
) -> Data:
    return tagged(
        response, link_line(db, command, invoice_id, line_id, body.model_dump())
    )
