from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict

from doclens.adapters.templates import template
from doclens.application import imports
from doclens.application.commands import Data
from doclens.domain.types import Mode
from doclens.extraction.ingest import XLSX
from doclens.http import models
from doclens.http.access import DB, Current, Mutation
from doclens.storage.blobs import BlobStore

router = APIRouter(prefix="/api/v1", tags=["orders"])


class CommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode
    payment_basis: Literal["on_receipt", "prepaid", "unknown"] = "unknown"


@router.post(
    "/imports/{kind}/preview",
    status_code=201,
    response_model=models.ImportPreview,
    response_model_exclude_unset=True,
)
def preview(
    kind: Literal["orders"],
    file: UploadFile,
    db: DB,
    command: Mutation,
    keep_repeated: bool = False,
) -> Data:
    name = file.filename or ""
    blob = BlobStore(db).put_stream(file.file, filename=name, kind=kind)
    return imports.stage_import(
        db, command, kind, blob, name, keep_repeated=keep_repeated
    )


@router.post(
    "/imports/{preview_id}/commit",
    status_code=201,
    response_model=models.Order,
    response_model_exclude_unset=True,
)
def commit(
    preview_id: UUID,
    payload: CommitRequest,
    db: DB,
    command: Mutation,
    response: Response,
) -> Data:
    order = imports.commit_order(
        db, command, preview_id, payload.mode, payload.payment_basis
    )
    response.headers["ETag"] = f'"{order["revision"]}"'
    return order


@router.get("/orders", response_model=models.Orders, response_model_exclude_unset=True)
def orders(
    db: DB,
    actor: Current,
    q: str = Query("", max_length=200),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        return imports.list_orders(u, q, limit, offset)


@router.get(
    "/orders/{order_id}", response_model=models.Order, response_model_exclude_unset=True
)
def order(
    order_id: UUID,
    db: DB,
    actor: Current,
    response: Response,
    version: int | None = Query(None, ge=1),
) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        result = imports.get_order(u, order_id, version)
    response.headers["ETag"] = f'"{result["revision"]}"'
    return result


@router.get(
    "/imports/orders/template",
    response_class=Response,
    responses={
        200: {"content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def order_template(actor: Current) -> Response:
    return Response(
        template(),
        media_type=XLSX,
        headers={"Content-Disposition": 'attachment; filename="DocLens-order.xlsx"'},
    )
