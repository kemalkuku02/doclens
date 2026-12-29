from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Response
from pydantic import BaseModel, ConfigDict, Field

from doclens.application.commands import Data
from doclens.application.decisions import decide_check, draft, reverse_decision
from doclens.http import models
from doclens.http.access import DB, Mutation
from doclens.http.routes.checks import tagged

router = APIRouter(prefix="/api/v1", tags=["decisions"])


class LedgerCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_ledger_revision: int | None = Field(default=None, ge=1, strict=True)

    def payload(self) -> Data:
        # Keep the fingerprint of original two-way requests intact.
        exclude = (
            {"expected_ledger_revision"}
            if "expected_ledger_revision" not in self.model_fields_set
            else set()
        )
        return self.model_dump(exclude=exclude)


class DecisionRequest(LedgerCommand):
    check_id: UUID
    decision: Literal["accepted", "disputed"]
    reason: str | None = None
    reason_by_finding: dict[str, str] = Field(default_factory=dict)


class ReverseRequest(LedgerCommand):
    decision_id: UUID
    reason: str | None = None


class Draft(BaseModel):
    text: str


@router.post(
    "/invoices/{invoice_id}/decisions",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def decide(
    db: DB,
    command: Mutation,
    invoice_id: UUID,
    body: DecisionRequest,
    response: Response,
) -> Data:
    return tagged(response, decide_check(db, command, invoice_id, body.payload()))


@router.post(
    "/invoices/{invoice_id}/reverse",
    response_model=models.InvoiceView,
    response_model_exclude_unset=True,
)
def reverse(
    db: DB,
    command: Mutation,
    invoice_id: UUID,
    body: ReverseRequest,
    response: Response,
) -> Data:
    return tagged(response, reverse_decision(db, command, invoice_id, body.payload()))


@router.post("/checks/{check_id}/draft", response_model=Draft)
def make_draft(db: DB, command: Mutation, check_id: UUID) -> Draft:
    with db.open_uow(command.actor.workspace_id) as u:
        return Draft(text=draft(u, check_id))
