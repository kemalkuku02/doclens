"""Normalize immutable stock facts at the requested instant, before allocating a new invoice."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from doclens.domain.money import quantity
from doclens.domain.types import Lot

Record = Mapping[str, Any]


def _instant(value: str) -> datetime:
    at = datetime.fromisoformat(value)
    if at.tzinfo is None:
        raise ValueError("Для события нужен часовой пояс")
    return at.astimezone(UTC)


def _key(row: Record, field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Отсутствует идентификатор " + field)
    return value


def _unique(row: Record, field: str, seen: set[str]) -> str:
    value = _key(row, field)
    if value in seen:
        raise ValueError("Повтор события " + field)
    seen.add(value)
    return value


def lots_at(raw: Record) -> tuple[Lot, ...]:
    """Events without a posting time are facts already scoped to a snapshot by the adapter."""
    cutoff = _instant(raw["as_of"]) if raw.get("as_of") else None
    revision = raw.get("ledger_revision")

    def included(row: Record) -> bool:
        if revision is not None and row.get("ledger_revision", 0) > revision:
            return False
        for key in ("posted_at", "returned_at"):
            if row.get(key) is not None:
                stamp = _instant(row[key])
                if cutoff is not None and stamp > cutoff:
                    return False
        return True

    seen: set[str] = set()
    line_ids: set[str] = set()
    lines: dict[str, tuple[str, str, datetime, int]] = {}
    for receipt in raw.get("receipts", ()):
        if not included(receipt):
            continue
        received = _instant(receipt["received_at"])
        if cutoff is not None and received > cutoff:
            continue
        rid = _unique(receipt, "receipt_id", seen)
        for part in receipt["lines"]:
            key = _unique(part, "receipt_line_id", line_ids)
            lines[key] = (
                rid,
                _key(part, "order_line_id"),
                received,
                quantity(part["qty"]),
            )

    returned: Counter[str] = Counter()
    seen.clear()
    for entry in raw.get("returns", ()):
        if not included(entry):
            continue
        _unique(entry, "return_id", seen)
        key = _key(entry, "receipt_line_id")
        if key not in lines:
            raise ValueError("Нет партии для возврата")
        returned[key] += quantity(entry["qty"])

    revoked: set[str] = set()
    seen.clear()
    for reversal in raw.get("reversals", ()):
        if included(reversal):
            _unique(reversal, "reversal_id", seen)
            _unique(reversal, "reversed_id", revoked)

    allocated: Counter[str] = Counter()
    assignments: dict[str, list[str]] = defaultdict(list)
    decisions: dict[str, set[str]] = defaultdict(set)
    seen.clear()
    for entry in raw.get("allocations", ()):
        if not included(entry):
            continue
        allocation = _unique(entry, "allocation_id", seen)
        _key(entry, "invoice_line_id")
        key = _key(entry, "receipt_line_id")
        if key not in lines or lines[key][1] != _key(entry, "order_line_id"):
            raise ValueError("Распределение относится к другой позиции")
        qty = quantity(entry["qty"])
        if allocation in revoked:
            continue
        allocated[key] += qty
        assignments[key].append(allocation)
        if entry.get("decision_id") is not None:
            decisions[key].add(_key(entry, "decision_id"))
    if revoked - seen:
        raise ValueError("Не найдено исходное распределение")
    return tuple(
        Lot(
            rid,
            key,
            order_id,
            received.isoformat(),
            qty,
            returned[key],
            allocated[key],
            qty - returned[key] - allocated[key],
            tuple(sorted(assignments[key])),
            tuple(sorted(decisions[key])),
        )
        for key, (rid, order_id, received, qty) in sorted(
            lines.items(), key=lambda item: (item[1][2], item[0])
        )
    )
