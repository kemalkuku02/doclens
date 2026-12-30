from uuid import UUID

from fastapi import APIRouter, Response
from fastapi.responses import FileResponse
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
)

from doclens.adapters.receipts_xlsx import HEADER as RECEIPT_HEADER
from doclens.adapters.templates import template
from doclens.application import ledger, receipts
from doclens.application.commands import Data
from doclens.extraction.ingest import XLSX
from doclens.http import models
from doclens.http.access import DB, Current, Mutation

router = APIRouter(prefix="/api/v1", tags=["receipts"])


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
    as_of: models.Timestamp | None = None,
) -> Data:
    with db.open_uow(actor.workspace_id) as u:
        report = ledger.balance(u, order_id, as_of)
    response.headers["ETag"] = f'"{report["ledger_revision"]}"'
    return report


class ReturnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt_line_id: UUID
    return_number: str = Field(min_length=1, max_length=128)
    returned_at: models.Timestamp
    qty: int = Field(strict=True, ge=1, le=1_000_000_000)
    reason: str = Field(max_length=1000)


@router.post("/returns", status_code=201, response_model=models.Returned)
def post_return(
    payload: ReturnRequest, db: DB, command: Mutation, response: Response
) -> Data:
    report = receipts.register_return(db, command, payload.model_dump())
    response.headers["ETag"] = f'"{report["ledger_revision"]}"'
    return report
