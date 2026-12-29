"""Normalize candidates independently from the purchase order and retain raw evidence."""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

from doclens.domain.money import (
    format_money,
    normalize_sku,
    normalize_unit,
    parse_money,
    parse_rate,
    quantity,
)
from doclens.extraction.evidence import EvidenceRef, evidence_for
from doclens.extraction.table_parser import Cell, TableResult, as_text, bands
from doclens.extraction.text_layer import Word

Value = str | int | bool | None
Candidate = tuple[str, Cell]
MONEY = r"[0-9]+(?:[ \u00a0\u202f][0-9]{3})*(?:[.,][0-9]{1,2})?"


@dataclass(frozen=True)
class RawField:
    id: str
    path: str
    field_type: str
    line_id: str | None
    raw_text: str | None
    normalized_value: Value
    engine: str
    confidence: float | None
    status: str
    reasons: tuple[str, ...]
    evidence: tuple[EvidenceRef, ...]
    alternatives: tuple[str, ...] = ()


@dataclass(frozen=True)
class Fields:
    values: tuple[RawField, ...]
    invoice: dict[str, object]


def normalize_field(name: str, raw: str) -> Value:
    raw = raw.strip()
    if not raw or len(raw) > 1024:
        raise ValueError("Пустое или слишком длинное поле")
    if name in {"price", "line_total", "total", "vat_total", "discount"}:
        return format_money(parse_money(raw, allow_zero=name == "vat_total"))
    if name == "qty":
        if not re.fullmatch(r"[0-9]{1,10}", raw):
            raise ValueError("Проверьте количество")
        return quantity(int(raw))
    if name == "vat_rate":
        return format_money(
            parse_rate(
                format_money(
                    parse_money(raw.removesuffix("%").strip(), allow_zero=True)
                )
            )
        )
    if name == "vat_included":
        if re.search(r"без\s+ндс", raw, re.IGNORECASE) or raw == "no":
            return False
        if (
            re.search(r"включ[её]н|включая|в том числе|в т\.ч\.", raw, re.IGNORECASE)
            or raw == "yes"
        ):
            return True
        raise ValueError("Уточните режим НДС")
    if name == "date":
        pattern = "%d.%m.%Y" if "." in raw else "%Y-%m-%d"
        return datetime.strptime(raw, pattern).date().isoformat()
    if name == "supplier_inn" and not re.fullmatch(r"[0-9]{10}(?:[0-9]{2})?", raw):
        raise ValueError("Проверьте ИНН")
    if name == "currency":
        return "RUB" if raw.casefold() in {"руб", "руб.", "рубли", "₽", "rub"} else raw
    if name == "unit":
        return normalize_unit(raw)
    if name == "sku":
        return normalize_sku(raw)
    return raw


def _source_words(word: Word, start: int, end: int) -> Cell:
    """Narrow a partial line match only at exact OCR token boundaries."""
    text = word.text.strip()
    if (
        not word.parts
        or word.secondary
        or word.conflicts
        or (start <= 0 and end >= len(text))
    ):
        return (word,)
    ranges = list(re.finditer(r"\S+", text))
    if len(ranges) != len(word.parts):
        return (word,)
    selected: list[Word] = []
    for span, part in zip(ranges, word.parts, strict=True):
        if span.group() != part.text:
            return (word,)
        if span.start() < end and start < span.end():
            if start > span.start() or end < span.end():
                return (word,)
            selected.append(part)
    return tuple(selected) or (word,)


def _span(group: Cell, start: int, end: int) -> Cell:
    selected: list[Word] = []
    offset = 0
    for word in group:
        right = offset + len(word.text.strip())
        if start < right and end > offset:
            selected.extend(_source_words(word, start - offset, end - offset))
        offset = right + 1
    return tuple(selected)


def header_candidates(words: Sequence[Word]) -> dict[str, list[Candidate]]:
    candidates: dict[str, list[Candidate]] = {}
    in_buyer = False
    for group in bands(words):
        text = as_text(group)
        # Match lookalike letters only in OCR captions. Keep values and
        # character offsets untouched, including the original word evidence.
        raster = all(w.engine == "ocr" for w in group)
        date_label = r"[оo][тt]" if raster else "от"
        inn_label = r"И[НH][НH]" if raster else "ИНН"

        def take(field: str, pattern: str, g: Cell = group, t: str = text) -> bool:
            match = re.search(pattern, t, flags=re.IGNORECASE)
            if not match:
                return False
            raw = match.group(1).strip()
            candidates.setdefault(field, []).append((raw, _span(g, *match.span(1))))
            return True

        bill = r"^сч[её]т(?:\s+на\s+оплату)?\s*(?:№|N[оo]?\.?|#)\s*([^\s,]+)"
        if take("number", bill):
            take(
                "date",
                r"\b"
                + date_label
                + r"\s+(\d{1,2}\.\d{1,2}\.\d{4}|\d{4}-\d{2}-\d{2})\b",
            )
        if re.match(r"^(?:покупатель|заказчик)\b", text, re.IGNORECASE):
            in_buyer = True
        if take(
            "supplier_name",
            rf"^(?:поставщик|продавец|исполнитель)\s*:?\s+(.+?)(?=,?\s+{inn_label}\b|$)",
        ):
            in_buyer = False
        if not in_buyer or re.match(rf"^{inn_label}\s+поставщика", text, re.IGNORECASE):
            take(
                "supplier_inn",
                r"\b" + inn_label + r"(?:\s+поставщика)?\s*:?\s*([0-9]{10,12})\b",
            )
        if re.match(r"^Валюта\b", text, re.IGNORECASE):
            in_buyer = False
        take("currency", r"\bвалюта\s*:?\s*([A-Z]{3}|рубли|руб\.?|₽)")
        take(
            "vat_included",
            r"(без\s+НДС|НДС\s*[\d.,]*\s*%?\s+включ[её]н\w*|включая НДС|в том числе\s+НДС|в т\.ч\.\s*НДС)",
        )
        take("vat_rate", r"\bНДС\s*([0-9]{1,3}(?:[.,][0-9]{1,2})?\s*%)")
        take(
            "vat_total", rf"\bНДС\s*(?:[0-9.,]+\s*%)?\s*:?\s+({MONEY})\s*(?:руб\.?|₽)?$"
        )
        take(
            "total",
            rf"^(?:итого(?:\s+к оплате)?|всего к оплате|к оплате|сумма к оплате)\s*:?\s*({MONEY})\s*(?:руб\.?|₽)?$",
        )
        take("discount", r"^скидка\b\s*:?\s*(.+)$")
    return candidates


def _field(
    version: str, path: str, options: list[Candidate], line_id: str | None = None
) -> RawField:
    name = path.rsplit(".", 1)[-1]
    identifier = str(uuid5(NAMESPACE_URL, version + "/" + path))
    if not options:
        return RawField(
            identifier,
            path,
            name,
            line_id,
            None,
            None,
            "none",
            None,
            "missing",
            ("FIELD_MISSING",),
            (),
        )
    raw, fragments = options[0]
    scores = [w.confidence for w in fragments if w.confidence is not None]
    score = min(scores) if scores else None
    reasons = []
    value: Value = None
    try:
        value = normalize_field(name, raw)
    except (ValueError, TypeError):
        reasons.append("INVALID_FORMAT")
    alternatives = []
    for candidate, _ in options[1:]:
        try:
            if value == normalize_field(name, candidate):
                continue
        except ValueError:
            pass
        if candidate not in alternatives:
            alternatives.append(candidate)
    if alternatives:
        reasons.append("MULTIPLE_CANDIDATES")
    if (
        name in {"name", "sku", "supplier_name", "number"}
        and (score is not None or name == "sku")
        and re.search(r"[a-z][а-яё]|[а-яё][a-z]", raw, re.IGNORECASE)
    ):
        reasons.append("MIXED_SCRIPT")
    if score is not None and score < 0.90:
        reasons.append("LOW_CONFIDENCE")
    if "\ufffd" in raw or "(cid:" in raw:
        reasons.append("BROKEN_TEXT")
    if any(w.conflicts for w in fragments):
        reasons.append("SOURCE_CONFLICT")
        for w in fragments:
            for alternative in w.conflicts:
                if alternative not in alternatives:
                    alternatives.append(alternative)
    secondary = tuple(dict.fromkeys(other for w in fragments for other in w.secondary))
    evidence = evidence_for(fragments, version) + evidence_for(secondary, version)
    if not evidence:
        reasons.append("NO_EVIDENCE")
    return RawField(
        identifier,
        path,
        name,
        line_id,
        raw,
        value,
        fragments[0].engine if fragments else "none",
        score,
        "uncertain" if reasons else "parsed",
        tuple(reasons),
        evidence,
        tuple(alternatives),
    )


def extract_fields(words: Sequence[Word], rows: TableResult, version: str) -> Fields:
    headers = header_candidates(words)
    invoice: dict[str, object] = {"complete": rows.complete}
    fields = []
    for name in (
        "number",
        "date",
        "supplier_name",
        "supplier_inn",
        "currency",
        "vat_included",
        "total",
        "vat_total",
        "discount",
    ):
        if (
            name == "vat_total"
            and invoice.get("vat_included") is False
            and name not in headers
        ) or (name == "discount" and name not in headers):
            continue
        item = _field(version, "invoice." + name, headers.get(name, []))
        fields.append(item)
        invoice[name] = item.normalized_value
        if name == "discount" and item.normalized_value is None:
            # Keep unsupported terms visible to the policy even for a non-money discount.
            invoice[name] = item.raw_text
    lines = []
    for i, row in enumerate(rows.rows):
        line_id = str(uuid5(NAMESPACE_URL, f"{version}/row/{i}"))
        line: dict[str, object] = {"line_id": line_id}
        for name, cell in row.cells.items():
            tokens = [(as_text(cell), cell)] if cell else []
            field = _field(version, f"invoice.lines.{i}.{name}", tokens, line_id)
            line[name] = field.normalized_value
            fields.append(field)
        if invoice.get("vat_included") is not False or "vat_rate" in headers:
            rate = _field(
                version,
                f"invoice.lines.{i}.vat_rate",
                headers.get("vat_rate", []),
                line_id,
            )
            line["vat_rate"] = rate.normalized_value
            fields.append(rate)
        lines.append(line)
    for index, words_in_fragment in enumerate(rows.fragments):
        path = f"invoice.fragments.{index}"
        reason = (
            rows.fragment_reasons[index]
            if index < len(rows.fragment_reasons)
            else "Проверьте границы строки"
        )
        fields.append(
            RawField(
                str(uuid5(NAMESPACE_URL, version + "/" + path)),
                path,
                "fragment",
                None,
                as_text(words_in_fragment),
                None,
                words_in_fragment[0].engine,
                None,
                "uncertain",
                ("TABLE_FRAGMENT", reason),
                evidence_for(words_in_fragment, version),
            )
        )
    invoice["lines"] = lines
    return Fields(tuple(fields), invoice)
