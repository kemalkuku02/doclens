from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
)

from doclens.adapters.receipts_xlsx import HEADER as RECEIPT_HEADER
from doclens.adapters.templates import template
from doclens.application import imports, ledger, receipts
from doclens.application.commands import Data
from doclens.application.errors import Problem
from doclens.domain.types import Mode
from doclens.extraction.ingest import XLSX
from doclens.http import models
from doclens.http.access import DB, Current, Mutation
from doclens.storage.blobs import BlobStore

router = APIRouter(prefix="/api/v1", tags=["orders"])


class ReceiptCommit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["receipts"] = "receipts"


class CommitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode
    payment_basis: Literal["on_receipt", "prepaid", "unknown"] = "unknown"


@router.post(
    "/imports/{kind}/preview",
    status_code=201,
    response_model=models.ImportPreview | models.ReceiptPreview,
    response_model_exclude_unset=True,
)
def preview(
    kind: Literal["orders", "receipts"],
    file: UploadFile,
    db: DB,
    command: Mutation,
    keep_repeated: bool = False,
    order_id: UUID | None = None,
) -> Data:
    if (kind == "receipts" and keep_repeated) or (kind == "orders" and order_id):
        raise Problem(422, "INVALID_IMPORT", "Проверьте параметры импорта")
    name = file.filename or ""
    blob = BlobStore(db).put_stream(file.file, filename=name, kind=kind)
    if kind == "receipts":
        return receipts.stage_receipt(db, command, blob, name, order_id)
    return imports.stage_import(
        db, command, kind, blob, name, keep_repeated=keep_repeated
    )


@router.post(
    "/imports/{preview_id}/commit",
    status_code=201,
    response_model=models.Order | models.Receipt,
    response_model_exclude_unset=True,
)
def commit(
    preview_id: UUID,
    payload: CommitRequest | ReceiptCommit,
    db: DB,
    command: Mutation,
    response: Response,
) -> Data:
    if isinstance(payload, ReceiptCommit):
        receipt = receipts.commit_receipt(db, command, preview_id)
        response.headers["ETag"] = f'"{receipt["ledger_revision"]}"'
        return receipt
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


@router.get(
    "/imports/receipts/template",
    response_class=Response,
    responses={
        200: {"content": {XLSX: {"schema": {"type": "string", "format": "binary"}}}}
    },
)
def receipt_template(actor: Current) -> Response:
    return Response(
        template("Receipt", RECEIPT_HEADER),
        media_type=XLSX,
        headers={"Content-Disposition": 'attachment; filename="DocLens-receipt.xlsx"'},
    )


@router.get("/receipts/{receipt_id}/original", response_class=FileResponse)
def original_receipt(receipt_id: UUID, db: DB, actor: Current) -> FileResponse:
    ref = receipts.receipt_source(db, actor.workspace_id, receipt_id)
    return FileResponse(
        ref.path, media_type=XLSX, filename=f"receipt-{receipt_id}.xlsx"
    )


@router.get("/orders/{order_id}/balance", response_model=models.Balance)
def read_balance(
    order_id: UUID,
    db: DB,
    actor: Current,
    response: Response,
    as_of: AwareDatetime | None = None,
) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        report = ledger.balance(u, order_id, as_of)
    response.headers["ETag"] = f'"{report["ledger_revision"]}"'
    return report


class ReturnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt_line_id: UUID
    return_number: str = Field(min_length=1, max_length=128)
    returned_at: AwareDatetime
    qty: int = Field(strict=True, ge=1, le=1_000_000_000)
    reason: str = Field(max_length=1000)

    @field_validator("returned_at", mode="before")
    @classmethod
    def explicit_time(cls, value: object) -> str:
        if not isinstance(value, str) or "T" not in value:
            raise ValueError("Укажите время с часовым поясом")
        return value


@router.post("/returns", status_code=201, response_model=models.Returned)
def post_return(
    payload: ReturnRequest, db: DB, command: Mutation, response: Response
) -> Data:
    report = receipts.register_return(db, command, payload.model_dump())
    response.headers["ETag"] = f'"{report["ledger_revision"]}"'
    return report


class ModeReview(CommitRequest):
    payment_basis: Literal["on_receipt", "prepaid", "unknown"]
    expected_ledger_revision: int = Field(strict=True, ge=1)
    opening_balance_checked: StrictBool
    reason: str = Field(max_length=1000)


@router.post(
    "/orders/{order_id}/mode",
    status_code=201,
    response_model=models.Order,
    response_model_exclude_unset=True,
)
def change_order_mode(
    order_id: UUID, payload: ModeReview, db: DB, command: Mutation, response: Response
) -> Data:
    order = receipts.change_mode(db, command, order_id, payload.model_dump())
    response.headers["ETag"] = f'"{order["revision"]}"'
    return order
