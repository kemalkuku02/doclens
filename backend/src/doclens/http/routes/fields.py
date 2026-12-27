from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from doclens.application.commands import Data
from doclens.application.fields import confirm_field, correct_field
from doclens.http import models
from doclens.http.access import DB, Mutation
from doclens.http.routes.checks import tagged

router = APIRouter(
    prefix="/api/v1/invoices/{invoice_id}/fields/{field_id}", tags=["fields"]
)


class Region(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    page_no: int = Field(ge=1, le=20)
    bbox: list[float] = Field(min_length=4, max_length=4)


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    value: str | int | bool
    reason: str | None = None
    evidence: Region | None = None


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")


@router.post(
    "/confirm", response_model=models.InvoiceView, response_model_exclude_unset=True
)
def confirm(
    db: DB,
    command: Mutation,
    invoice_id: UUID,
    field_id: UUID,
    response: Response,
    body: Confirmation | None = None,
) -> Data:
    return tagged(response, confirm_field(db, command, invoice_id, field_id))


@router.post(
    "/correct", response_model=models.InvoiceView, response_model_exclude_unset=True
)
def correct(
    db: DB,
    command: Mutation,
    invoice_id: UUID,
    field_id: UUID,
    response: Response,
    body: Correction,
) -> Data:
    return tagged(
        response, correct_field(db, command, invoice_id, field_id, body.model_dump())
    )
