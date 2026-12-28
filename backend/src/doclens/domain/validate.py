"""Check independent arithmetic facts even if another field is unusable."""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, localcontext
from typing import Any

from doclens.domain.findings import Code, Finding
from doclens.domain.money import (
    checked,
    format_money,
    included_vat,
    json_money,
    line_amount,
    parse_rate,
    quantity,
)
from doclens.domain.types import Document, Policy, Snapshot, VatMethod


@dataclass(frozen=True, slots=True)
class Skipped:
    path: str
    reason: str


@dataclass(frozen=True, slots=True)
class Validation:
    findings: tuple[Finding, ...]
    performed: tuple[str, ...]
    skipped: tuple[Skipped, ...]
    unusable: frozenset[str]


def _value(field: str, raw: Any) -> str | int | Decimal | bool:
    if field == "vat_included":
        if not isinstance(raw, bool):
            raise ValueError("Уточните режим НДС")
        return raw
    if field == "qty":
        return quantity(raw)
    if field in {"total", "line_total", "price", "vat_total"}:
        return json_money(raw, allow_zero=field == "vat_total")
    if field == "vat_rate":
        return parse_rate(raw)
    if not isinstance(raw, str):
        raise TypeError("Ожидается текст")
    if field == "date" and date.fromisoformat(raw).isoformat() != raw:
        raise ValueError("Проверьте дату")
    if field == "supplier_inn" and not re.fullmatch(r"[0-9]{10}(?:[0-9]{2})?", raw):
        raise ValueError("Проверьте цифры ИНН")
    return raw


class _Validator:
    def __init__(
        self, doc: Document, scope: str, uncertain: frozenset[str], policy: Policy
    ):
        self.doc = doc
        self.scope = scope
        self.policy = policy
        self.uncertain = uncertain
        self.findings: list[Finding] = []
        self.bad: set[str] = set()
        self.performed: list[str] = []
        self.skipped: list[Skipped] = []

    def flag(
        self,
        code: Code,
        path: str,
        *,
        line_id: str | None = None,
        expected: str | None = None,
        observed: str | None = None,
        message: str | None = None,
        related: tuple[str, ...] = (),
    ) -> None:
        self.bad.add(path)
        self.findings.append(
            Finding(
                code,
                path,
                line_id if self.scope == "invoice" else None,
                line_id if self.scope == "order" else None,
                expected,
                observed,
                message,
                related,
            )
        )

    def read(self, path: str, raw: Any, line_id: str | None = None) -> Any:
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            self.flag(Code.FIELD_MISSING, path, line_id=line_id)
        elif path in self.uncertain:
            self.flag(Code.OCR_UNCERTAIN, path, line_id=line_id, observed=str(raw))
        else:
            try:
                return _value(path.split(".")[-1], raw)
            except (TypeError, ValueError):
                self.flag(
                    Code.UNSUPPORTED_TERMS, path, line_id=line_id, observed=str(raw)
                )
        return None

    def validate(self) -> Validation:
        with localcontext() as ctx:
            ctx.prec = 50
            self.arithmetic()
        return Validation(
            tuple(sorted(self.findings, key=lambda f: f.sort_key)),
            tuple(self.performed),
            tuple(self.skipped),
            frozenset(self.bad),
        )

    def arithmetic(self) -> None:
        doc = self.doc
        head = self.scope + "."
        for key in ("supplier_name", "supplier_inn", "number", "date", "currency"):
            self.read(head + key, getattr(doc, key))
        if self.scope == "order":
            self.read(head + "supplier_id", doc.supplier_id)
        mode = self.read(head + "vat_included", doc.vat_included)
        gross = self.read(head + "total", doc.total)
        self.performed.append(head + "required")
        if doc.discount is not None:
            self.flag(
                Code.UNSUPPORTED_TERMS,
                head + "discount",
                message="Отдельная скидка требует ручной проверки",
            )
        fragments = sorted(
            p for p in self.uncertain if p.startswith(head + "fragments.")
        )
        for path in fragments:
            self.flag(
                Code.OCR_UNCERTAIN,
                path,
                message="Не удалось однозначно определить строку таблицы",
            )
        complete = doc.complete and bool(doc.lines) and not fragments
        if not complete and not fragments:
            self.flag(
                Code.FIELD_MISSING,
                head + "lines",
                message="Таблица распознана не полностью",
            )
        if len(doc.lines) > 1000:
            self.flag(
                Code.UNSUPPORTED_TERMS,
                head + "lines",
                message="В документе больше 1 000 строк",
            )
            return
        printed: list[Decimal] = []
        rates: list[Decimal] = []
        for i, row in enumerate(doc.lines):
            base = f"{head}lines.{i}."
            for key in ("sku", "name", "unit"):
                self.read(base + key, getattr(row, key), row.line_id)
            qty = self.read(base + "qty", row.qty, row.line_id)
            price = self.read(base + "price", row.price, row.line_id)
            amount = self.read(base + "line_total", row.line_total, row.line_id)
            if amount is not None:
                printed.append(amount)
            if mode is True:
                rate = self.read(base + "vat_rate", row.vat_rate, row.line_id)
                if rate is not None:
                    rates.append(rate)
            elif mode is False and row.vat_rate is not None:
                self.flag(Code.VAT_MISMATCH, base + "vat_rate", line_id=row.line_id)
            target = base + "line_total"
            if qty is None or price is None or amount is None:
                self.skipped.append(
                    Skipped(target, "Непригодны количество, цена или сумма строки")
                )
                continue
            self.performed.append(target)
            try:
                product = line_amount(price, qty)
            except ValueError:
                self.flag(
                    Code.UNSUPPORTED_TERMS,
                    target,
                    line_id=row.line_id,
                    message="Произведение превышает допустимую сумму",
                )
                continue
            if product != amount:
                self.flag(
                    Code.LINE_TOTAL_MISMATCH,
                    target,
                    line_id=row.line_id,
                    expected=format_money(product),
                    observed=format_money(amount),
                    related=(base + "qty", base + "price"),
                )
        complete = complete and len(printed) == len(doc.lines)
        if gross is not None and complete and doc.discount is None:
            self.performed.append(head + "total")
            computed = sum(printed, Decimal(0))
            try:
                checked(computed)
            except ValueError:
                self.flag(
                    Code.UNSUPPORTED_TERMS,
                    head + "total",
                    message="Сумма строк превышает предел",
                )
            else:
                if computed != gross:
                    self.flag(
                        Code.DOCUMENT_TOTAL_MISMATCH,
                        head + "total",
                        expected=format_money(computed),
                        observed=format_money(gross),
                    )
        else:
            self.skipped.append(
                Skipped(head + "total", "Неполные данные или отдельная скидка")
            )
        if mode is True:
            self.vat(gross, printed, rates, complete)
        elif mode is False and doc.vat_total is not None:
            self.flag(Code.VAT_MISMATCH, head + "vat_total")
        elif mode is None:
            self.skipped.append(Skipped(head + "vat_total", "Неизвестен режим НДС"))

    def vat(
        self,
        gross: Decimal | None,
        printed: list[Decimal],
        rates: list[Decimal],
        complete: bool,
    ) -> None:
        path = self.scope + ".vat_total"
        vat = self.read(path, self.doc.vat_total)
        method = self.policy.vat_method
        if method not in (VatMethod.DOCUMENT, VatMethod.LINE) or len(set(rates)) > 1:
            self.flag(
                Code.UNSUPPORTED_TERMS,
                self.scope + ".vat_method",
                message="Уточните единую ставку и метод расчёта НДС",
            )
            return
        if (
            vat is None
            or not rates
            or len(rates) != len(self.doc.lines)
            or not self.doc.complete
        ):
            self.skipped.append(Skipped(path, "Не хватает сведений для проверки НДС"))
            return
        if method == VatMethod.DOCUMENT and gross is not None:
            tax = included_vat(gross, rates[0])
        elif method == VatMethod.LINE and complete:
            tax = sum((included_vat(v, rates[0]) for v in printed), Decimal(0))
        else:
            self.skipped.append(Skipped(path, "Нет надёжной базы расчёта НДС"))
            return
        self.performed.append(path)
        if tax != vat:
            self.flag(
                Code.VAT_MISMATCH,
                path,
                expected=format(tax, ".2f"),
                observed=format_money(vat),
            )


def validate_order(order: Document, policy: Policy) -> Validation:
    return _Validator(order, "order", frozenset(), policy).validate()


def validate_document(snapshot: Snapshot, policy: Policy) -> Validation:
    checker = _Validator(snapshot.invoice, "invoice", snapshot.uncertain, policy)
    if snapshot.order is None:
        checker.flag(Code.ORDER_NOT_SELECTED, "order")
    return checker.validate()
