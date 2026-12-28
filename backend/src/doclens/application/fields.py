"""Human transcription is independent of commercial approval."""

from datetime import date
from typing import Any
from uuid import UUID

from doclens.application.checks import calculate, select_supplier
from doclens.application.commands import Command, Data, change_invoice
from doclens.application.errors import Problem, missing
from doclens.domain.money import (
    format_money,
    json_money,
    normalize_sku,
    normalize_unit,
    parse_rate,
    quantity,
)
from doclens.extraction.evidence import EvidenceRef
from doclens.extraction.field_parser import normalize_field
from doclens.storage.checks import write_lines
from doclens.storage.db import Database, UnitOfWork
from doclens.storage.repositories import record_review


def reason_required(text: str | None) -> str:
    if not text or not text.strip():
        raise Problem(422, "REASON_REQUIRED", "Укажите основание")
    if len(text) > 1000 or any(ord(c) < 32 and c not in "\r\n\t" for c in text):
        raise Problem(
            422, "INVALID_REASON", "Проверьте текст основания, максимум 1 000 знаков"
        )
    return text.strip()


def validate_value(name: str, raw: Any) -> Any:
    try:
        if name == "qty":
            return quantity(raw)
        if name == "vat_included":
            if type(raw) is not bool:
                raise ValueError
            return raw
        if (
            not isinstance(raw, str)
            or not raw.strip()
            or len(raw) > 1024
            or any(ord(c) < 32 for c in raw)
        ):
            raise ValueError
        if name in {"total", "line_total", "price", "vat_total", "discount"}:
            return format_money(json_money(raw, allow_zero=name == "vat_total"))
        if name == "vat_rate":
            return format_money(parse_rate(raw))
        if name == "date" and date.fromisoformat(raw).isoformat() != raw:
            raise ValueError
        if name == "sku":
            return normalize_sku(raw)
        if name == "unit":
            return normalize_unit(raw)
        return normalize_field(name, raw)
    except (ValueError, TypeError):
        raise Problem(
            422, "INVALID_FIELD", "Проверьте формат значения", field_type=name
        ) from None


def set_evidence(view: Data, field: Data, source: Data) -> None:
    try:
        page = source["page_no"]
        if page not in {p["page_no"] for p in view["pages"]}:
            raise ValueError
        ref = EvidenceRef(
            view["document_version_id"], page, tuple(source["bbox"]), engine="manual"
        )
    except (ValueError, TypeError):
        raise Problem(
            422, "INVALID_EVIDENCE", "Выделите фрагмент на странице счёта"
        ) from None
    field.setdefault("extracted_evidence", field["evidence"])
    field["evidence"] = [
        {
            "version_id": ref.version_id,
            "page_no": ref.page_no,
            "bbox": list(ref.bbox),
            "engine": ref.engine,
            "polygon": [],
        }
    ]


def set_effective(view: Data, field: Data, value: Any) -> None:
    invoice = view["invoice"]
    target = invoice
    if field["line_id"]:
        target = next(
            line for line in invoice["lines"] if line["line_id"] == field["line_id"]
        )
    target[field["field_type"]] = value
    field["effective_value"] = value


def review_field(
    db: Database,
    command: Command,
    invoice_id: UUID,
    field_id: UUID,
    operation: str,
    payload: Data,
) -> Data:
    def apply(u: UnitOfWork, view: Data) -> Data:
        if operation not in view["allowed_actions"]:
            raise Problem(
                409,
                "REVIEW_UNAVAILABLE",
                "Проверьте актуальность сверки и прежнее решение",
            )
        field = next((f for f in view["fields"] if f["id"] == str(field_id)), None)
        if not field:
            raise missing()
        if field["field_type"] == "fragment":
            raise Problem(
                422,
                "UNRESOLVED_FRAGMENT",
                "Проверьте структуру таблицы и предоставьте исправленный документ",
            )
        previous = field["effective_value"]
        old = view["check"]["id"]
        reason = None
        if operation == "confirm_field":
            if previous is None or previous == "":
                raise Problem(
                    422,
                    "EMPTY_FIELD",
                    "Введите значение по документу перед подтверждением",
                )
            if field["verification"] != "unreviewed":
                raise Problem(409, "ALREADY_VERIFIED", "Поле уже проверено")
            validate_value(field["field_type"], previous)
            field["verification"] = "confirmed"
        else:
            reason = reason_required(payload.get("reason"))
            value = validate_value(field["field_type"], payload["value"])
            if value == previous:
                raise Problem(
                    422, "UNCHANGED_FIELD", "Значение не изменилось. Подтвердите чтение"
                )
            if payload.get("evidence") is not None:
                set_evidence(view, field, payload["evidence"])
            field["verification"] = "corrected"
            set_effective(view, field, value)
            if field["field_type"] in {"supplier_name", "supplier_inn"}:
                select_supplier(u, view)
                view["manual_links"] = {}
            if field["field_type"] in {"currency", "vat_included"}:
                view["manual_links"] = {}
            if field["field_type"] in {"sku", "unit", "name", "vat_rate"}:
                view["manual_links"].pop(field["line_id"], None)
            if field["line_id"]:
                write_lines(u, view)
        field["review"] = record_review(
            u, command, view, field, operation, previous, reason
        )
        view["revision"] += 1
        result = calculate(u, view)
        command.audit(
            u,
            operation,
            invoice_id,
            before=old,
            after=result["check"]["id"],
            reason=reason,
            event_id=field["review"]["event_id"],
            field_id=field_id,
            path=field["path"],
            previous_value=previous,
            value=field["effective_value"],
        )
        return result

    return change_invoice(
        db, command, invoice_id, operation, {"field_id": field_id, **payload}, apply
    )


def confirm_field(
    db: Database, command: Command, invoice_id: UUID, field_id: UUID
) -> Data:
    return review_field(db, command, invoice_id, field_id, "confirm_field", {})


def correct_field(
    db: Database, command: Command, invoice_id: UUID, field_id: UUID, payload: Data
) -> Data:
    return review_field(db, command, invoice_id, field_id, "correct_field", payload)
