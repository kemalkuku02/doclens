"""Read-only FIFO plan. No reservation takes place in the domain."""

from collections import defaultdict
from dataclasses import dataclass

from doclens.domain.findings import Code, Finding
from doclens.domain.matching import Pair
from doclens.domain.money import quantity
from doclens.domain.types import Document, Lot, Mode, Snapshot


@dataclass(frozen=True, slots=True)
class Balance:
    order_line_id: str
    ordered_qty: int
    allocated_qty: int
    order_available: int
    received_qty: int
    returned_qty: int
    receipt_available: int | None
    lots: tuple[Lot, ...]


@dataclass(frozen=True, slots=True)
class Assignment:
    invoice_line_id: str
    order_line_id: str
    receipt_line_id: str
    qty: int


@dataclass(frozen=True, slots=True)
class AllocationPlan:
    balances: tuple[Balance, ...] = ()
    assignments: tuple[Assignment, ...] = ()
    findings: tuple[Finding, ...] = ()


def balances(order: Document, lots: tuple[Lot, ...]) -> tuple[Balance, ...]:
    by_line: dict[str, list[Lot]] = defaultdict(list)
    for lot in lots:
        by_line[lot.order_line_id].append(lot)
    result = []
    for row in order.lines:
        parts = tuple(by_line.pop(row.line_id, ()))
        if row.qty is None or type(row.qty) is not int or row.qty <= 0:
            # Invalid document quantities are reported by validation before comparison.
            continue
        active = sum(p.allocated_qty for p in parts)
        received = sum(p.received_qty for p in parts)
        returned = sum(p.returned_qty for p in parts)
        result.append(
            Balance(
                row.line_id,
                row.qty,
                active,
                row.qty - active,
                received,
                returned,
                sum(p.available for p in parts) if parts else None,
                parts,
            )
        )
    if by_line:
        raise ValueError("Партия без позиции в этой версии заказа")
    return tuple(result)


def plan_allocations(snapshot: Snapshot, pairs: tuple[Pair, ...]) -> AllocationPlan:
    order = snapshot.order
    if snapshot.mode != Mode.THREE_WAY:
        return AllocationPlan()
    if not order or order.payment_basis != "on_receipt":
        return AllocationPlan(
            findings=(Finding(Code.UNSUPPORTED_TERMS, "order.payment_basis"),)
        )
    rows = balances(order, snapshot.lots)
    links = {p.order.line_id: p.invoice for p in pairs}
    inv_ids = {p.invoice.line_id for p in pairs}
    if len(links) != len(pairs) or len(inv_ids) != len(pairs):
        raise ValueError("Строки нельзя использовать повторно")
    invoice_lines = {row.line_id: row for row in snapshot.invoice.lines}
    ordered = {row.line_id: row for row in order.lines}
    if any(
        invoice_lines.get(p.invoice.line_id) != p.invoice
        or ordered.get(p.order.line_id) != p.order
        for p in pairs
    ):
        raise ValueError("Пара не соответствует строкам снимка")
    positions = {row.line_id: i for i, row in enumerate(snapshot.invoice.lines)}
    findings = []
    assignments = []
    for i, b in enumerate(rows):
        line = links.get(b.order_line_id)
        line_id = line.line_id if line else None
        path = (
            f"invoice.lines.{positions[line_id]}.qty"
            if line_id
            else f"order.lines.{i}.qty"
        )
        negative = [lot for lot in b.lots if lot.available < 0]
        if negative or b.order_available < 0:
            if b.order_available < 0 or any(
                lot.allocated_qty > lot.received_qty for lot in negative
            ):
                findings.append(
                    Finding(
                        Code.ALLOCATION_CONFLICT,
                        path,
                        line_id,
                        b.order_line_id,
                        str(b.ordered_qty),
                        str(b.allocated_qty),
                        related=tuple(
                            l.receipt_line_id for l in b.lots if l.allocated_qty
                        ),
                    )
                )
            if any(lot.returned_qty for lot in negative):
                findings.append(
                    Finding(
                        Code.RETURN_CONFLICT,
                        path,
                        line_id,
                        b.order_line_id,
                        related=tuple(
                            l.receipt_line_id for l in negative if l.returned_qty
                        ),
                    )
                )
            continue
        if not line or line.qty is None:
            continue
        q = quantity(line.qty)
        if q > b.order_available:
            findings.append(
                Finding(
                    Code.ORDER_QTY_EXCEEDED,
                    path,
                    line_id,
                    b.order_line_id,
                    str(b.order_available),
                    str(q),
                    f"В заказе свободно {b.order_available} шт., в счёте {q} шт.",
                )
            )
        if b.receipt_available is None:
            findings.append(
                Finding(
                    Code.RECEIPT_MISSING,
                    path,
                    line_id,
                    b.order_line_id,
                    observed=str(q),
                )
            )
            continue
        if q > b.receipt_available:
            findings.append(
                Finding(
                    Code.RECEIPT_QTY_SHORT,
                    path,
                    line_id,
                    b.order_line_id,
                    str(b.receipt_available),
                    str(q),
                    f"На складе свободно {b.receipt_available} шт., в счёте {q} шт.",
                    tuple(l.receipt_line_id for l in b.lots),
                )
            )
            continue
        if q > b.order_available:
            continue
        for lot in b.lots:
            take = min(q, lot.available)
            if take:
                assignments.append(
                    Assignment(line.line_id, b.order_line_id, lot.receipt_line_id, take)
                )
                q -= take
            if not q:
                break
        if q:
            raise ValueError("Нарушена целостность остатка партии")
    complete = (
        bool(assignments)
        and not findings
        and inv_ids == set(positions)
        and {p.invoice_line_id for p in assignments} == inv_ids
    )
    return AllocationPlan(rows, tuple(assignments) if complete else (), tuple(findings))
