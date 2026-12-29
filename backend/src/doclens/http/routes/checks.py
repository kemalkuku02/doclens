from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict

from doclens.application import queries
from doclens.application.checks import link_order, recheck
from doclens.application.commands import Data
from doclens.http import models
from doclens.http.access import DB, Current, Mutation

router = APIRouter(prefix="/api/v1", tags=["checks"])


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_version_id: UUID | None
    supplier_id: UUID | None = None
    as_of: models.Timestamp | None = None
    mode: Literal["two_way", "three_way"] | None = None


class Recheck(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Literal["two_way", "three_way"] | None = None
    as_of: models.Timestamp | None = None


def tagged(response: Response, view: Data) -> Data:
    response.headers["ETag"] = f'"{view["revision"]}"'
    return view


@router.get(
    "/suppliers", response_model=models.Suppliers, response_model_exclude_unset=True
)
def suppliers(db: DB, actor: Current) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return queries.suppliers(u)


@router.get("/invoices", response_model=models.Feed, response_model_exclude_unset=True)
def invoices(
    db: DB,
    actor: Current,
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    supplier_id: UUID | None = None,
    status: str | None = None,
    since: date | None = None,
    until: date | None = None,
    question: str | None = None,
    q: Annotated[str, Query(max_length=128)] = "",
) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return queries.list_invoices(
            u,
            cursor=cursor,
            limit=limit,
            supplier_id=supplier_id,
            status=status,
            since=since,
            until=until,
            question=question,
            q=q,
        )


@router.get(
    "/invoices/{invoice_id}",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def invoice(db: DB, actor: Current, invoice_id: UUID, response: Response) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return tagged(response, queries.get_invoice(u, invoice_id))


@router.post(
    "/invoices/{invoice_id}/link-order",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def link(
    db: DB, command: Mutation, invoice_id: UUID, body: Selection, response: Response
) -> Data:
    return tagged(
        response,
        link_order(
            db,
            command,
            invoice_id,
            body.order_version_id,
            body.supplier_id,
            body.mode,
            body.as_of,
        ),
    )


@router.post(
    "/invoices/{invoice_id}/recheck",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def check_again(
    db: DB, command: Mutation, invoice_id: UUID, body: Recheck, response: Response
) -> Data:
    return tagged(response, recheck(db, command, invoice_id, body.mode, body.as_of))


@router.get(
    "/checks/{check_id}",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def saved(db: DB, actor: Current, check_id: UUID) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return queries.get_check(u, check_id)


@router.get(
    "/invoices/{invoice_id}/history",
    response_model=models.History,
    response_model_exclude_unset=True,
)
def history(db: DB, actor: Current, invoice_id: UUID) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return queries.history(u, invoice_id)


@router.get(
    "/invoices/{invoice_id}/versions/{version}/pages/{page}",
    response_class=FileResponse,
)
def read_page(
    db: DB, actor: Current, invoice_id: UUID, version: UUID, page: int
) -> FileResponse:
    ref = queries.get_file(db, actor.workspace_id, invoice_id, version, page)
    return FileResponse(ref.path, media_type="image/png")


@router.get(
    "/invoices/{invoice_id}/versions/{version}/original", response_class=FileResponse
)
def download(db: DB, actor: Current, invoice_id: UUID, version: UUID) -> FileResponse:
    ref = queries.get_file(db, actor.workspace_id, invoice_id, version)
    ext = {"application/pdf": "pdf", "image/png": "png", "image/jpeg": "jpg"}[
        ref.media_type
    ]
    return FileResponse(
        ref.path, media_type=ref.media_type, filename=f"invoice-{version}.{ext}"
    )
