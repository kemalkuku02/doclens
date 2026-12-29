"""Value types, independent of IO, time, persistence and extraction engines."""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Self


class Mode(StrEnum):
    TWO_WAY = "two_way"
    THREE_WAY = "three_way"


class VatMode(StrEnum):
    INCLUDED = "included"
    EXEMPT = "exempt"
    UNKNOWN = "unknown"


class VatMethod(StrEnum):
    DOCUMENT = "document"
    LINE = "line"
    UNKNOWN = "unknown"


class CheckStatus(StrEnum):
    NOT_RUN = "not_run"
    BLOCKED = "blocked"
    DIFFERENCES = "differences"
    MATCHED = "matched"


class DecisionStatus(StrEnum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    DISPUTED = "disputed"


class Verification(StrEnum):
    UNREVIEWED = "unreviewed"
    CONFIRMED = "confirmed"
    CORRECTED = "corrected"


@dataclass(frozen=True, slots=True)
class Policy:
    version: str = "1.0"
    normalization_version: str = "nfc-1"
    vat_method: VatMethod = VatMethod.DOCUMENT


@dataclass(frozen=True, slots=True)
class Line:
    line_id: str
    sku: str | None = None
    name: str | None = None
    qty: int | None = None
    unit: str | None = None
    price: str | None = None
    line_total: str | None = None
    vat_rate: str | None = None


@dataclass(frozen=True, slots=True)
class Document:
    supplier_id: str | None
    supplier_name: str | None
    supplier_inn: str | None
    number: str | None
    date: str | None
    currency: str | None
    vat_included: bool | None
    vat_total: str | None
    total: str | None
    lines: tuple[Line, ...]
    discount: str | None = None
    complete: bool = True
    payment_basis: str = "unknown"

    @classmethod
    def from_input(cls, data: Mapping[str, Any]) -> Self:
        rows = tuple(
            Line(
                line_id=row["line_id"],
                sku=row.get("sku"),
                name=row.get("name"),
                qty=row.get("qty"),
                unit=row.get("unit"),
                price=row.get("price"),
                line_total=row.get("line_total"),
                vat_rate=row.get("vat_rate"),
            )
            for row in data.get("lines", ())
        )
        if len({r.line_id for r in rows}) != len(rows) or any(
            not r.line_id for r in rows
        ):
            raise ValueError("Повтор или отсутствие идентификатора строки")
        return cls(
            supplier_id=data.get("supplier_id"),
            supplier_name=data.get("supplier_name"),
            supplier_inn=data.get("supplier_inn"),
            number=data.get("number"),
            date=data.get("date"),
            currency=data.get("currency"),
            vat_included=data.get("vat_included"),
            vat_total=data.get("vat_total"),
            total=data.get("total"),
            lines=rows,
            discount=data.get("discount"),
            complete=data.get("complete", True) is True,
            payment_basis=data.get("payment_basis", "unknown"),
        )


@dataclass(frozen=True, slots=True)
class Lot:
    receipt_id: str
    receipt_line_id: str
    order_line_id: str
    received_at: str
    received_qty: int
    returned_qty: int
    allocated_qty: int
    available: int
    allocation_ids: tuple[str, ...]
    decision_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Snapshot:
    mode: Mode
    invoice: Document
    order: Document | None
    uncertain: frozenset[str] = frozenset()
    duplicate_ids: tuple[str, ...] = ()
    manual_links: tuple[tuple[str, str], ...] = ()
    as_of: str | None = None
    invoice_version: str | None = None
    order_version: str | None = None
    ledger_revision: int | None = None
    lots: tuple[Lot, ...] = ()

    @classmethod
    def from_input(cls, mode: str, input: Mapping[str, Any]) -> Self:
        from doclens.domain.inventory import lots_at

        evidence = input.get("evidence", {})
        invoice = Document.from_input(input["invoice"])
        order = (
            Document.from_input(input["order"])
            if input.get("order") is not None
            else None
        )
        return cls(
            mode=Mode(mode),
            invoice=invoice,
            order=order,
            uncertain=frozenset(evidence.get("uncertain", ())),
            duplicate_ids=tuple(sorted(evidence.get("duplicate_ids", ()))),
            manual_links=tuple(sorted(input.get("manual_links", {}).items())),
            as_of=input.get("as_of"),
            invoice_version=input.get("invoice_version"),
            order_version=input.get("order_version"),
            ledger_revision=input.get("ledger_revision"),
            lots=lots_at(input) if mode == Mode.THREE_WAY else (),
        )
