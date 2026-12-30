"""Versioned response schemas shared with the generated browser client."""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, BeforeValidator, ConfigDict

from doclens.domain.types import CheckStatus, DecisionStatus, Mode, Verification


def explicit_time(value: object) -> str:
    if not isinstance(value, str) or "T" not in value:
        raise ValueError("Укажите время с часовым поясом")
    return value


Timestamp = Annotated[AwareDatetime, BeforeValidator(explicit_time)]


class DTO(BaseModel):
    model_config = ConfigDict(extra="allow")


type Scalar = str | bool | int | None
type State = Literal["queued", "processing", "ready", "cancelled", "failed"]


class Profile(DTO):
    profile: Literal["demo", "local", "test"]
    has_session: bool | None = None


class Session(DTO):
    csrf: str


class Me(Session, Profile):
    id: UUID
    login: str
    role: str


class Line(DTO):
    line_id: UUID | None = None
    sku: str | None
    name: str | None
    qty: int | None
    price: str | None
    unit: str | None
    line_total: str | None
    vat_rate: str | None = None
    source_row: int | None = None


class Header(DTO):
    number: str | None
    date: str | None
    supplier_id: str | None
    supplier_name: str | None
    supplier_inn: str | None
    currency: str | None
    vat_included: bool | None
    vat_total: str | None = None
    total: str | None


class Invoice(Header):
    complete: bool
    lines: list[Line]


class OrderHeader(Header):
    order_id: UUID
    version_id: UUID
    version_no: int
    revision: int
    ledger_revision: int
    row_count: int
    mode: Mode
    payment_basis: Literal["on_receipt", "prepaid", "unknown"]


class Order(OrderHeader):
    lines: list[Line]


class ImportPreview(Header):
    repeated_skus: list[str] | None = None
    preview_id: UUID
    proposed_version: int
    revision: int
    previous: Order | None
    lines: list[Line]
    row_count: int
    expires_at: str


class Orders(DTO):
    items: list[OrderHeader]
    next: int | None


class Supplier(DTO):
    id: UUID
    external_id: str
    name: str
    inn: str


class Suppliers(DTO):
    items: list[Supplier]


class Page(DTO):
    page_no: int
    width: int
    height: int
    engine: str
    transforms: dict[str, Any]


class Evidence(DTO):
    version_id: UUID
    page_no: int
    bbox: tuple[float, float, float, float]
    polygon: list[tuple[float, float]]
    engine: str


class Review(DTO):
    actor_id: UUID
    actor: str
    reason: str | None
    at: str
    origin: Literal["manual", "source"]
    previous_value: Scalar


class Field(DTO):
    id: UUID
    line_id: UUID | None
    path: str
    field_type: str
    raw_text: str | None
    normalized_value: Scalar
    effective_value: Scalar
    confidence: float | None
    reasons: list[str]
    alternatives: list[str]
    engine: str
    status: Literal["parsed", "missing", "uncertain"]
    verification: Verification
    evidence: list[Evidence]
    review: Review | None = None


class Amounts(DTO):
    price_delta: str
    quantity_delta: str
    total_delta: str


class Finding(DTO):
    id: UUID
    code: str
    path: str
    field_id: UUID | None
    line_id: UUID | None
    order_line_id: UUID | None
    expected: str | None
    actual: str | None
    evidence_refs: list[Evidence]
    explanation: str
    total_delta: str | None
    blocking: bool
    related: list[str]


class ComparedLine(DTO):
    line_id: UUID
    order_line_id: UUID
    covered: int
    amounts: Amounts
    unit_delta: str


class Skipped(DTO):
    path: str
    reason: str


class Assignment(DTO):
    invoice_line_id: UUID
    order_line_id: UUID
    receipt_line_id: UUID
    qty: int


class CheckedLot(DTO):
    receipt_id: UUID
    receipt_line_id: UUID
    order_line_id: UUID
    received_at: str
    received_qty: int
    returned_qty: int
    allocated_qty: int
    available: int
    allocation_ids: list[UUID]
    decision_ids: list[UUID]


class CheckedBalance(DTO):
    order_line_id: UUID
    ordered_qty: int
    received_qty: int
    returned_qty: int
    allocated_qty: int
    order_available: int
    receipt_available: int | None
    lots: list[CheckedLot]


class CheckSources(DTO):
    ledger_revision: int | None = None
    receipts: list[UUID] | None = None
    document: UUID
    order: UUID | None
    invoice_revision: int


class Check(DTO):
    input_versions: CheckSources | None = None
    historical: bool | None = None
    stock_changed: bool | None = None
    stock: list[CheckedBalance] | None = None
    allocation_plan: list[Assignment] | None = None
    id: UUID
    check_status: CheckStatus
    decision_status: DecisionStatus
    mode: Mode
    as_of: str
    freshness: Literal["current", "superseded", "stale"]
    amounts: Amounts | None
    positive: str | None
    negative: str | None
    is_partial: bool
    accept_allowed: bool
    input_digest: str
    policy_version: str
    findings: list[Finding]
    pairs: list[ComparedLine]
    performed: list[str]
    skipped: list[Skipped]


class DuplicateCandidate(DTO):
    invoice_id: UUID
    revision: int
    edition: int
    document_version_id: UUID
    filename: str
    supplier_name: str | None
    supplier_inn: str | None
    number: str | None
    date: str | None
    currency: str | None
    total: str | None
    decision_status: DecisionStatus
    reasons: list[Literal["inn", "supplier", "order"]]


class AppliedAssignment(Assignment):
    allocation_id: UUID
    receipt_number: str
    receipt_id: UUID


class Compensation(Assignment):
    reversal_id: UUID
    reversed_id: UUID
    receipt_number: str
    receipt_id: UUID


class StockWarning(DTO):
    code: Literal["RETURN_CONFLICT", "ALLOCATION_CONFLICT"]
    order_line_id: UUID
    receipt_line_id: UUID | None
    available: int


class Decision(DTO):
    ledger_revision: int | None = None
    posted_at: str | None = None
    allocations: list[AppliedAssignment] | None = None
    reversals: list[Compensation] | None = None
    id: UUID
    check_id: UUID
    version: int
    revision: int
    decision: Literal["accepted", "disputed", "reversed"]
    actor: UUID
    login: str
    reason: str | None
    reason_by_finding: dict[str, str]
    previous_decision_id: UUID | None
    created_at: datetime


class ReviewItem(DTO):
    field_id: UUID | None
    finding_id: UUID | None
    path: str
    page_no: int | None
    reason: str
    confidence: float | None
    total_delta: str | None


class ReviewQueue(DTO):
    mandatory: list[ReviewItem]
    additional: list[ReviewItem]
    eligible: int
    budget: int
    policy: str


class Returned(DTO):
    affected_decision_ids: list[UUID] | None = None
    return_id: UUID
    order_id: UUID
    receipt_line_id: UUID
    return_number: str
    returned_at: str
    qty: int
    reason: str
    posted_at: str
    ledger_revision: int


class InventoryLine(DTO):
    receipt_line_id: UUID
    order_line_id: UUID
    qty: int
    source_row: int


class InventoryReceipt(DTO):
    receipt_id: UUID
    receipt_number: str
    receipt_date: str
    received_at: str
    time_precision: Literal["day", "instant"]
    source_timezone: str
    posted_at: str
    source_version_id: UUID
    source_hash: str
    ledger_revision: int
    lines: list[InventoryLine]


class InventoryAllocation(Assignment):
    allocation_id: UUID
    invoice_id: UUID
    check_id: UUID
    decision_id: UUID
    ledger_revision: int
    posted_at: str


class InventoryReversal(DTO):
    reversal_id: UUID
    reversed_id: UUID
    decision_id: UUID
    previous_decision_id: UUID
    ledger_revision: int
    posted_at: str


class Inventory(DTO):
    ledger_revision: int
    receipts: list[InventoryReceipt]
    returns: list[Returned]
    allocations: list[InventoryAllocation]
    reversals: list[InventoryReversal]


class InvoiceView(DTO):
    inventory: Inventory | None = None
    current_ledger_revision: int | None = None
    stock_warnings: list[StockWarning] | None = None
    review_queue: ReviewQueue | None = None
    decisions: list[Decision] | None = None
    decision_version: int | None = None
    duplicates: list[DuplicateCandidate] | None = None
    manual_links: dict[str, UUID] | None = None
    edition: int | None = None
    closed_as: Literal["duplicate", "replaced"] | None = None
    canonical_id: UUID | None = None
    previous_invoice_id: UUID | None = None
    invoice_id: UUID
    revision: int
    filename: str
    supplier_id: UUID | None = None
    processing_status: State
    job_id: UUID
    document_version_id: UUID
    invoice: Invoice | None
    order: Order | None
    fields: list[Field]
    diagnostics: list[str]
    pages: list[Page]
    check: Check | None
    error_code: str | None = None
    allowed_actions: list[str]


class FeedItem(DTO):
    stock_attention: (
        Literal["order_changed", "stock_changed", "return_conflict"] | None
    ) = None
    closed_as: Literal["duplicate", "replaced"] | None = None
    canonical_id: UUID | None = None
    edition: int | None = None
    invoice_id: UUID
    filename: str
    job_id: UUID
    created_at: datetime
    revision: int
    supplier_id: UUID | None
    supplier_name: str | None
    number: str | None
    invoice_date: date | None
    check_id: UUID | None
    check_status: CheckStatus | None
    mode: Mode | None
    processing_status: State
    decision_status: DecisionStatus | None
    total: str | None
    currency: str | None
    total_delta: str | None
    page_count: int
    page_no: int
    error_code: str | None
    finding_count: int | None


class Feed(DTO):
    items: list[FeedItem]
    next_cursor: UUID | None


class Job(DTO):
    invoice_id: UUID
    revision: int
    allowed_actions: list[Literal["cancel", "retry"]]
    id: UUID
    status: State
    attempt: int
    error_code: str | None
    cancel_requested: bool
    page_count: int
    page_no: int
    next_at: datetime
    created_at: datetime


class ErrorInfo(DTO):
    code: str
    message: str
    details: dict[str, Any] | None = None


class UploadItem(DTO):
    request_id: UUID | None = None
    filename: str
    item_id: str
    status: State
    invoice_id: UUID | None = None
    job_id: UUID | None = None
    error: ErrorInfo | None = None
    existing: bool | None = None
    revision: int | None = None


class Batch(DTO):
    batch_id: UUID
    items: list[UploadItem]


class AuditEvent(DTO):
    id: UUID
    login: str | None
    command: str
    after_ref: str | None
    before_ref: str | None
    reason: str | None
    details: dict[str, Any]
    created_at: datetime


class History(DTO):
    items: list[AuditEvent]


class ReceiptItem(DTO):
    order_line_id: UUID
    sku: str
    name: str
    unit: str
    qty: int
    source_row: int


class PostedItem(ReceiptItem):
    receipt_line_id: UUID


class ReceiptHeader(DTO):
    receipt_number: str
    receipt_date: str
    received_at: str
    time_precision: Literal["day", "instant"]
    source_timezone: str
    order_id: UUID
    order_version_id: UUID
    order_number: str
    supplier_id: str
    supplier_name: str
    revision: int
    ledger_revision: int
    row_count: int
    as_of: str


class ReceiptPreview(ReceiptHeader):
    preview_id: UUID
    expires_at: str
    proposed_version: int
    kind: Literal["receipts"]
    lines: list[ReceiptItem]


class Receipt(ReceiptHeader):
    receipt_id: UUID
    source_version_id: UUID
    posted_at: str
    lines: list[PostedItem]


class LotAllocation(InventoryAllocation):
    invoice_number: str | None
    reversal: InventoryReversal | None


class Lot(DTO):
    allocations: list[LotAllocation]
    allocation_ids: list[UUID]
    decision_ids: list[UUID]
    receipt_line_id: UUID
    order_line_id: UUID
    order_version_id: UUID
    receipt_id: UUID
    receipt_number: str
    receipt_date: str
    received_at: str
    time_precision: Literal["day", "instant"]
    source_timezone: str
    source_version_id: UUID
    source_row: int
    source_hash: str
    ledger_revision: int
    posted_at: str
    received_qty: int
    returned_qty: int
    allocated_qty: int
    available: int
    returns: list[Returned]


class StockLine(DTO):
    order_line_id: UUID
    name: str
    sku: str
    unit: str
    ordered_qty: int
    allocated_qty: int
    order_available: int
    received_qty: int
    returned_qty: int
    receipt_available: int | None
    lots: list[Lot]


class Obligation(DTO):
    decision_id: UUID
    invoice_id: UUID
    check_id: UUID
    number: str | None


class Balance(DTO):
    order_id: UUID
    order_version_id: UUID
    order_number: str
    supplier_name: str
    supplier_id: str
    revision: int
    ledger_revision: int
    as_of: str
    historical: bool
    mode: Mode
    payment_basis: Literal["on_receipt", "prepaid", "unknown"]
    active_obligations: list[Obligation]
    lines: list[StockLine]
