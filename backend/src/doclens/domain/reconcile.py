"""Deterministic reconciliation. The caller owns persistence and revision IDs."""

from dataclasses import asdict, dataclass
from decimal import Decimal, localcontext
from typing import Any

from doclens.domain.allocations import (
    AllocationPlan,
    Assignment,
    Balance,
    plan_allocations,
)
from doclens.domain.findings import QUANTITY_BLOCKS, Code, Finding
from doclens.domain.matching import Pair, match_lines, match_positions
from doclens.domain.money import checked, format_money, json_money, quantity
from doclens.domain.types import CheckStatus, DecisionStatus, Mode, Policy, Snapshot
from doclens.domain.validate import (
    Skipped,
    Validation,
    validate_document,
    validate_order,
)

ZERO = Decimal("0.00")


@dataclass(frozen=True, slots=True)
class Deltas:
    price_delta: Decimal
    quantity_delta: Decimal
    total_delta: Decimal

    def to_dict(self) -> dict[str, str]:
        return {key: format_money(value) for key, value in asdict(self).items()}


def calculate_deltas(pair: Pair, coverage: int) -> Deltas:
    if (
        pair.invoice.qty is None
        or pair.invoice.price is None
        or pair.order.price is None
    ):
        raise ValueError("Недостаточно данных")
    qty = quantity(pair.invoice.qty)
    if type(coverage) is not int or not 0 <= coverage <= qty:
        raise ValueError("Неверное покрытие")
    with localcontext() as ctx:
        ctx.prec = 50
        price = json_money(pair.invoice.price)
        base = json_money(pair.order.price)
        price_part = checked(coverage * (price - base))
        extra = checked((qty - coverage) * price)
        return Deltas(price_part, extra, checked(price_part + extra))


@dataclass(frozen=True, slots=True)
class CheckedPair:
    line_id: str
    order_line_id: str
    covered: int
    deltas: Deltas
    unit_delta: Decimal

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_id": self.line_id,
            "order_line_id": self.order_line_id,
            "covered": self.covered,
            "amounts": self.deltas.to_dict(),
            "unit_delta": format_money(self.unit_delta),
        }


@dataclass(frozen=True, slots=True)
class CheckResult:
    mode: Mode
    policy: Policy
    check_status: CheckStatus
    findings: tuple[Finding, ...]
    pairs: tuple[CheckedPair, ...]
    amounts: Deltas | None
    positive: Decimal | None
    negative: Decimal | None
    performed: tuple[str, ...]
    skipped: tuple[Skipped, ...]
    uncertain: frozenset[str]
    decision_status: DecisionStatus = DecisionStatus.PENDING
    stock: tuple[Balance, ...] = ()
    allocation_plan: tuple[Assignment, ...] = ()

    @property
    def accept_allowed(self) -> bool:
        return (
            self.check_status in {CheckStatus.DIFFERENCES, CheckStatus.MATCHED}
            and not any(f.code in QUANTITY_BLOCKS for f in self.findings)
            and self.decision_status == DecisionStatus.PENDING
            and (self.mode == Mode.TWO_WAY or bool(self.allocation_plan))
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            **(
                {
                    "stock": [asdict(row) for row in self.stock],
                    "allocation_plan": [asdict(part) for part in self.allocation_plan],
                }
                if self.mode == Mode.THREE_WAY
                else {}
            ),
            "mode": self.mode.value,
            "policy": asdict(self.policy),
            "check_status": self.check_status.value,
            "decision_status": self.decision_status.value,
            "accept_allowed": self.accept_allowed,
            "amounts": self.amounts.to_dict() if self.amounts else None,
            "positive": format_money(self.positive)
            if self.positive is not None
            else None,
            "negative": format_money(self.negative)
            if self.negative is not None
            else None,
            "findings": [
                {
                    **asdict(f),
                    "id": f.key,
                    "code": f.code.value,
                    "blocking": f.blocking,
                    "explanation": f.explanation,
                }
                for f in self.findings
            ],
            "pairs": [pair.to_dict() for pair in self.pairs],
            "performed": list(self.performed),
            "skipped": [asdict(s) for s in self.skipped],
            "verification": dict.fromkeys(sorted(self.uncertain), "unreviewed"),
        }


def _status(findings: list[Finding]) -> CheckStatus:
    if any(f.blocking for f in findings):
        return CheckStatus.BLOCKED
    if any(f.code == Code.ORDER_NOT_SELECTED for f in findings):
        return CheckStatus.NOT_RUN
    return CheckStatus.DIFFERENCES if findings else CheckStatus.MATCHED


def _validate(snapshot: Snapshot, policy: Policy) -> Validation:
    inv = validate_document(snapshot, policy)
    if snapshot.order is None:
        return inv
    order = validate_order(snapshot.order, policy)
    return Validation(
        inv.findings + order.findings,
        inv.performed + order.performed,
        inv.skipped + order.skipped,
        inv.unusable | order.unusable,
    )


def _price_finding(pair: Pair, path: str, diff: Decimal) -> Finding:
    direction = "выше" if diff > 0 else "ниже"
    amount = format_money(abs(diff)).removesuffix(".00").replace(".", ",")
    return Finding(
        Code.PRICE_MISMATCH,
        path,
        pair.invoice.line_id,
        pair.order.line_id,
        pair.order.price,
        pair.invoice.price,
        f"Цена {direction} на {amount} ₽ за шт.",
    )


def reconcile(snapshot: Snapshot, policy: Policy) -> CheckResult:
    with localcontext() as ctx:
        ctx.prec = 50
        return _run(snapshot, policy)


def replay_unsupported_v10(snapshot: Snapshot, policy: Policy) -> CheckResult:
    """Only for verifying blocked checks saved before inventory existed."""
    if (
        policy.version != "1.0"
        or snapshot.mode != Mode.THREE_WAY
        or snapshot.ledger_revision is not None
        or snapshot.lots
    ):
        raise ValueError("Expected a pre-inventory warehouse snapshot")
    with localcontext() as ctx:
        ctx.prec = 50
        return _run(snapshot, policy, blocked_v10=True)


def _run(
    snapshot: Snapshot, policy: Policy, *, blocked_v10: bool = False
) -> CheckResult:
    validation = _validate(snapshot, policy)
    findings = list(validation.findings)
    performed = list(validation.performed)
    skipped = list(validation.skipped)
    if blocked_v10:
        # The 1.0 API accepted this mode but rejected every comparison,
        # regardless of payment terms. It could not reserve stock.
        matches = match_positions(snapshot, validation)
        findings.append(Finding(Code.UNSUPPORTED_TERMS, "order.mode"))
    else:
        matches = match_lines(snapshot, validation)
    findings.extend(matches.findings)
    if snapshot.duplicate_ids:
        findings.append(
            Finding(
                Code.POSSIBLE_DUPLICATE,
                "invoice.number",
                related=snapshot.duplicate_ids,
            )
        )
    if snapshot.order:
        performed.append("matching")
    else:
        skipped.append(Skipped("matching", "Нет выбранного заказа"))
    blocked_lines = {f.line_id for f in findings if f.blocking and f.line_id}
    blocked_orders = {
        f.order_line_id for f in findings if f.blocking and f.order_line_id
    }
    stop = any(
        f.blocking
        and f.line_id is None
        and f.order_line_id is None
        and f.code in {Code.UNSUPPORTED_TERMS, Code.VAT_MISMATCH}
        for f in findings
    )
    stop = stop or bool({"invoice.vat_total", "order.vat_total"} & validation.unusable)
    plan = AllocationPlan()
    if snapshot.mode == Mode.THREE_WAY and not blocked_v10:
        if stop or not snapshot.order:
            skipped.append(Skipped("receipts", "Проверьте условия и данные заказа"))
        else:
            eligible = tuple(
                p
                for p in matches.items
                if p.invoice.line_id not in blocked_lines
                and p.order.line_id not in blocked_orders
            )
            plan = plan_allocations(snapshot, eligible)
            findings.extend(plan.findings)
            performed.append("receipts")
    stock_blocks = {f.line_id for f in plan.findings if f.blocking}
    stock = {row.order_line_id: row for row in plan.balances}
    positions = {row.line_id: i for i, row in enumerate(snapshot.invoice.lines)}
    checked_pairs = []
    for pair in matches.items:
        inv, order = pair.invoice, pair.order
        base = f"invoice.lines.{positions[inv.line_id]}."
        if stop or inv.line_id in blocked_lines or order.line_id in blocked_orders:
            skipped.append(Skipped(base + "comparison", "Проверьте исходные данные"))
            continue
        if (
            inv.qty is None
            or order.qty is None
            or inv.price is None
            or order.price is None
        ):
            raise ValueError("Validation omitted a required field")
        if snapshot.mode == Mode.TWO_WAY and inv.qty != order.qty:
            findings.append(
                Finding(
                    Code.ORDER_QTY_MISMATCH,
                    base + "qty",
                    inv.line_id,
                    order.line_id,
                    str(order.qty),
                    str(inv.qty),
                )
            )
        unit_delta = json_money(inv.price) - json_money(order.price)
        if unit_delta:
            findings.append(_price_finding(pair, base + "price", unit_delta))
        if snapshot.mode == Mode.THREE_WAY:
            if inv.line_id in stock_blocks:
                skipped.append(
                    Skipped(base + "coverage", "Нет подтверждённого остатка")
                )
                continue
            b = stock[order.line_id]
            if b.receipt_available is None:
                raise ValueError("Неизвестен остаток приёмки")
            coverage = min(inv.qty, b.order_available, b.receipt_available)
        else:
            coverage = min(inv.qty, order.qty)
        deltas = calculate_deltas(pair, coverage)
        checked_pairs.append(
            CheckedPair(inv.line_id, order.line_id, coverage, deltas, unit_delta)
        )
        performed.append(base + "comparison")
    status = _status(findings)
    amounts = None
    positive = negative = None
    if status in {CheckStatus.MATCHED, CheckStatus.DIFFERENCES}:
        if not checked_pairs or len(checked_pairs) != len(snapshot.invoice.lines):
            raise ValueError("Не все строки проверены")
        price = sum((p.deltas.price_delta for p in checked_pairs), ZERO)
        extra = sum((p.deltas.quantity_delta for p in checked_pairs), ZERO)
        amounts = Deltas(checked(price), checked(extra), checked(price + extra))
        positive = sum(
            (
                max(ZERO, p.deltas.price_delta) + p.deltas.quantity_delta
                for p in checked_pairs
            ),
            ZERO,
        )
        negative = sum((min(ZERO, p.deltas.price_delta) for p in checked_pairs), ZERO)
    return CheckResult(
        snapshot.mode,
        policy,
        status,
        tuple(sorted(findings, key=lambda f: f.sort_key)),
        tuple(checked_pairs),
        amounts,
        positive,
        negative,
        tuple(performed),
        tuple(skipped),
        snapshot.uncertain,
        stock=plan.balances,
        allocation_plan=plan.assignments if amounts is not None else (),
    )
