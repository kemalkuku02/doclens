from collections import Counter
from dataclasses import dataclass

from doclens.domain.findings import Code, Finding
from doclens.domain.money import normalize_sku, normalize_unit
from doclens.domain.types import Document, Line, Mode, Snapshot
from doclens.domain.validate import Validation


@dataclass(frozen=True, slots=True)
class Pair:
    invoice: Line
    order: Line


@dataclass(frozen=True, slots=True)
class Pairs:
    items: tuple[Pair, ...]
    findings: tuple[Finding, ...]
    complete: bool


def _identity(doc: Document, order: Document, bad: frozenset[str]) -> list[Finding]:
    findings = []
    identity = {
        "invoice.supplier_inn",
        "invoice.supplier_name",
        "order.supplier_id",
        "order.supplier_inn",
        "order.supplier_name",
    }
    if not identity & bad:
        if not doc.supplier_id:
            findings.append(
                Finding(
                    Code.FIELD_MISSING,
                    "invoice.supplier_id",
                    message="Подтвердите карточку поставщика",
                )
            )
        elif (
            doc.supplier_id != order.supplier_id
            or doc.supplier_inn != order.supplier_inn
        ):
            findings.append(
                Finding(
                    Code.SUPPLIER_MISMATCH,
                    "invoice.supplier_inn",
                    expected=order.supplier_inn,
                    observed=doc.supplier_inn,
                    related=("invoice.supplier_name",),
                )
            )
    if not {"invoice.currency", "order.currency"} & bad:
        if doc.currency != order.currency:
            findings.append(
                Finding(
                    Code.CURRENCY_MISMATCH,
                    "invoice.currency",
                    expected=order.currency,
                    observed=doc.currency,
                )
            )
        elif doc.currency != "RUB":
            findings.append(
                Finding(
                    Code.UNSUPPORTED_TERMS,
                    "invoice.currency",
                    expected="RUB",
                    observed=doc.currency,
                )
            )
    if (
        not {"invoice.vat_included", "order.vat_included"} & bad
        and doc.vat_included != order.vat_included
    ):
        findings.append(Finding(Code.VAT_MISMATCH, "invoice.vat_included"))
    return findings


def _keys(doc: Document, scope: str, bad: frozenset[str]) -> dict[str, str]:
    return {
        r.line_id: normalize_sku(r.sku)
        for i, r in enumerate(doc.lines)
        if r.sku and f"{scope}.lines.{i}.sku" not in bad
    }


def match_lines(snapshot: Snapshot, validation: Validation) -> Pairs:
    order = snapshot.order
    if snapshot.mode == Mode.THREE_WAY and (
        order is None or order.payment_basis != "on_receipt"
    ):
        return Pairs(
            (),
            (
                Finding(
                    Code.UNSUPPORTED_TERMS,
                    "order.payment_basis",
                    message="Сверка с приёмками требует оплаты по факту приёмки",
                ),
            ),
            False,
        )
    return match_positions(snapshot, validation)


def match_positions(snapshot: Snapshot, validation: Validation) -> Pairs:
    """Compare identifiers and positions independently of the payment basis."""
    doc, order = snapshot.invoice, snapshot.order
    bad = validation.unusable
    if order is None:
        issues = []
        if doc.currency and doc.currency != "RUB" and "invoice.currency" not in bad:
            issues.append(Finding(Code.UNSUPPORTED_TERMS, "invoice.currency"))
        for i, row in enumerate(doc.lines):
            path = f"invoice.lines.{i}.unit"
            if row.unit and path not in bad and normalize_unit(row.unit) != "шт":
                issues.append(Finding(Code.UNSUPPORTED_TERMS, path, row.line_id))
        return Pairs((), tuple(issues), False)
    issues = _identity(doc, order, bad)
    if issues or any(
        f.blocking
        and f.line_id is None
        and f.order_line_id is None
        and f.path.split(".")[-1]
        in {"supplier_inn", "supplier_id", "supplier_name", "currency", "vat_included"}
        for f in validation.findings
    ):
        return Pairs((), tuple(issues), False)
    inv = _keys(doc, "invoice", bad)
    ord_keys = _keys(order, "order", bad)
    inv_counts = Counter(inv.values())
    ord_counts = Counter(ord_keys.values())
    by_sku = {v: k for k, v in ord_keys.items() if ord_counts[v] == 1}
    by_id = {row.line_id: (index, row) for index, row in enumerate(order.lines)}
    manual = dict(snapshot.manual_links)
    destinations = Counter(manual.values())
    assigned: set[str] = set()
    pairs = []
    for i, line in enumerate(doc.lines):
        base = f"invoice.lines.{i}."
        key = inv.get(line.line_id)
        if key is None:
            continue
        ref = manual.get(line.line_id)
        if ref is not None:
            if ref not in ord_keys or destinations[ref] != 1:
                issues.append(
                    Finding(
                        Code.SKU_AMBIGUOUS, base + "sku", line.line_id, observed=key
                    )
                )
                continue
        else:
            ref = by_sku.get(key)
            if (
                inv_counts[key] > 1
                or ord_counts[key] > 1
                or (ref and destinations[ref])
            ):
                issues.append(
                    Finding(
                        Code.SKU_AMBIGUOUS, base + "sku", line.line_id, observed=key
                    )
                )
                continue
            if not ref:
                issues.append(
                    Finding(
                        Code.SKU_NOT_FOUND, base + "sku", line.line_id, observed=key
                    )
                )
                continue
        j, ordered = by_id[ref]
        assigned.add(ref)
        target = f"order.lines.{j}."
        if base + "unit" in bad or target + "unit" in bad:
            continue
        actual_unit = normalize_unit(line.unit or "")
        order_unit = normalize_unit(ordered.unit or "")
        if actual_unit != order_unit or actual_unit != "шт":
            code = (
                Code.UNIT_MISMATCH
                if actual_unit != order_unit
                else Code.UNSUPPORTED_TERMS
            )
            issues.append(
                Finding(code, base + "unit", line.line_id, ref, ordered.unit, line.unit)
            )
            continue
        if base + "vat_rate" in bad or target + "vat_rate" in bad:
            continue
        if line.vat_rate != ordered.vat_rate:
            issues.append(
                Finding(
                    Code.VAT_MISMATCH,
                    base + "vat_rate",
                    line.line_id,
                    ref,
                    ordered.vat_rate,
                    line.vat_rate,
                )
            )
            continue
        pairs.append(Pair(line, ordered))
    linked = doc.complete and bool(doc.lines) and len(assigned) == len(doc.lines)
    if linked and snapshot.mode == Mode.TWO_WAY and order.complete:
        for j, ordered in enumerate(order.lines):
            if ordered.line_id not in assigned and ordered.line_id in ord_keys:
                code = (
                    Code.SKU_AMBIGUOUS
                    if ord_counts[ord_keys[ordered.line_id]] > 1
                    and not any(
                        ord_keys.get(id_) == ord_keys[ordered.line_id]
                        for id_ in manual.values()
                    )
                    else Code.ORDER_LINE_MISSING
                )
                issues.append(
                    Finding(
                        code,
                        f"order.lines.{j}.sku",
                        None,
                        ordered.line_id,
                        expected=ordered.sku,
                    )
                )
    return Pairs(
        tuple(sorted(pairs, key=lambda p: p.invoice.line_id)), tuple(issues), linked
    )
