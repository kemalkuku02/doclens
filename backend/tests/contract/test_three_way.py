"""Warehouse examples carry documents and facts only. Expectations never enter the engine."""

from copy import deepcopy
from dataclasses import replace
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from doclens.domain.reconcile import reconcile
from doclens.domain.types import Policy, Snapshot
from tests.support.assertions import assert_check
from tests.support.case_loader import load_cases, to_snapshot_input

CASES = {case.id: case for case in load_cases() if case.mode == "three_way"}


def data(identifier):
    return to_snapshot_input(CASES[identifier])["input"]


def check(inputs):
    snapshot = Snapshot.from_input("three_way", inputs)
    return reconcile(snapshot, Policy(version="1.1"))


@pytest.mark.parametrize(
    "case",
    [case for case in CASES.values() if not case.actions],
    ids=lambda case: case.id,
)
def test_three_way(case):
    values = data(case.id)
    original = deepcopy(values)
    result = check(values)
    assert_check(result.to_dict(), case.expect)
    assert result == check(values) and values == original
    assert len({f.key for f in result.findings}) == len(result.findings)
    if result.accept_allowed:
        assert (
            sum(part.qty for part in result.allocation_plan)
            == values["invoice"]["lines"][0]["qty"]
        )
    else:
        assert not result.allocation_plan


def test_previous_allocations_reduce_both_independent_caps_once():
    result = check(data("R08"))
    (row,) = result.stock
    assert (row.ordered_qty, row.allocated_qty, row.order_available) == (10, 6, 4)
    assert (row.received_qty, row.returned_qty, row.receipt_available) == (10, 0, 4)
    assert result.pairs[0].covered == 4
    (part,) = result.allocation_plan
    assert (
        part.invoice_line_id,
        part.order_line_id,
        part.receipt_line_id,
        part.qty,
    ) == ("i1", "o1", "r1l1", 4)


def test_fifo_utc_then_line_id_and_no_reservation():
    raw = data("R13")
    r2, _ = raw["receipts"]

    def assign():
        return [(p.receipt_line_id, p.qty) for p in check(raw).allocation_plan]

    assert assign() == [("r1l1", 5), ("r2l1", 3)]
    r2["received_at"] = "2026-03-10T11:00:00+03:00"
    assert assign() == [("r2l1", 5), ("r1l1", 3)]
    r2["received_at"] = "2026-03-10T12:00:00+03:00"
    assert assign() == [("r1l1", 5), ("r2l1", 3)]
    raw["receipts"].reverse()
    assert assign() == [("r1l1", 5), ("r2l1", 3)]
    assert not raw["allocations"]


def test_unknown_quantity_is_distinct_from_known_zero():
    missing = check(data("R05"))
    assert missing.stock[0].receipt_available is None
    assert not missing.pairs and missing.amounts is None
    raw = data("R10")
    raw["returns"][0]["qty"] = 10
    zero = check(raw)
    assert zero.stock[0].receipt_available == 0
    assert zero.pairs[0].covered == 0 and zero.amounts.total_delta == Decimal(
        "52000.00"
    )
    assert {f.code for f in zero.findings} == {"RECEIPT_QTY_SHORT"}
    assert not zero.accept_allowed


def test_do_not_hide_negative_lot_behind_spare_stock():
    raw = data("R11")
    raw["receipts"].append(data("R13")["receipts"][0])
    result = check(raw)
    assert result.stock[0].receipt_available == 3
    assert result.stock[0].lots[0].available == -2
    assert {f.code for f in result.findings} == {"RETURN_CONFLICT"}
    assert not result.accept_allowed and not result.allocation_plan
    assert result.amounts is None


def test_prior_acceptance_exceeds_amended_order():
    raw = data("R08")
    raw["order"]["lines"][0].update(qty=5, line_total="26000.00")
    raw["order"].update(vat_total="4333.33", total="26000.00")
    result = check(raw)
    assert result.stock[0].order_available == -1
    assert result.check_status == "blocked" and not result.amounts
    assert "ALLOCATION_CONFLICT" in {f.code for f in result.findings}
    assert not result.allocation_plan


def test_receipt_posted_after_historical_cutoff_and_compensation():
    raw = data("R08")
    raw["receipts"][0]["posted_at"] = "2026-03-12T10:00:00Z"
    raw["allocations"][0]["posted_at"] = "2026-03-13T10:00:00Z"
    raw["returns"] = [
        {
            "return_id": "v",
            "receipt_line_id": "r1l1",
            "qty": 2,
            "returned_at": "2026-03-12T11:00:00Z",
            "posted_at": "2026-03-14T10:00:00Z",
        }
    ]
    raw["reversals"] = [
        {"reversal_id": "x", "reversed_id": "a1", "posted_at": "2026-03-15T10:00:00Z"}
    ]
    for date, free_order, free_stock in [
        (11, 10, None),
        (12, 10, 10),
        (13, 4, 4),
        (14, 4, 2),
        (15, 10, 8),
    ]:
        raw["as_of"] = f"2026-03-{date}T13:00:00+03:00"
        (b,) = check(raw).stock
        assert (b.order_available, b.receipt_available) == (free_order, free_stock)


def test_no_plan_for_unsupported_terms_or_blocked_reading():
    raw = data("R01")
    for basis in ["unknown", "prepaid", None]:
        raw["order"]["payment_basis"] = basis
        result = check(raw)
        assert not result.stock and not result.allocation_plan and not result.amounts
        assert {f.code for f in result.findings} == {"UNSUPPORTED_TERMS"}
    raw = data("R01")
    raw["evidence"]["uncertain"] = ["invoice.lines.0.qty"]
    result = check(raw)
    assert result.check_status == "blocked" and not result.allocation_plan
    assert "RECEIPT_QTY_SHORT" not in {f.code for f in result.findings}
    duplicate = Snapshot.from_input("three_way", data("R01"))
    assert not reconcile(
        replace(duplicate, duplicate_ids=("other",)), Policy()
    ).allocation_plan


def test_partial_invoice_does_not_require_every_order_line():
    raw = data("R07")
    raw["order"]["lines"].append(
        {**raw["order"]["lines"][0], "sku": "B", "line_id": "o2"}
    )
    raw["order"].update(total="104000.00", vat_total="17333.33")
    result = check(raw)
    assert result.check_status == "matched" and result.accept_allowed
    assert len(result.allocation_plan) == 1
    raw["invoice"]["lines"].append(
        {**raw["invoice"]["lines"][0], "sku": "B", "line_id": "i2"}
    )
    raw["invoice"].update(total="62400.00", vat_total="10400.00")
    blocked = check(raw)
    assert {f.code for f in blocked.findings} == {"RECEIPT_MISSING"}
    assert not blocked.allocation_plan and not blocked.amounts
    assert [p.line_id for p in blocked.pairs] == ["i1"]
    raw["receipts"][0]["lines"].append(
        {"order_line_id": "o2", "qty": 2, "receipt_line_id": "l2"}
    )
    short = check(raw)
    assert not short.accept_allowed and not short.allocation_plan
    assert short.amounts.quantity_delta == Decimal("20800.00")


def test_opposite_components_do_not_cancel_questions():
    raw = data("R02")
    raw["invoice"]["lines"][0].update(price="4160.00", line_total="41600.00")
    raw["invoice"].update(total="41600.00", vat_total="6933.33")
    result = check(raw)
    assert result.amounts.total_delta == 0
    assert (result.positive, result.negative) == (8320, -8320)
    assert {f.code for f in result.findings} == {"PRICE_MISMATCH", "RECEIPT_QTY_SHORT"}
    assert not result.accept_allowed


@pytest.mark.parametrize(
    "change",
    [
        "duplicate_receipt",
        "duplicate_allocation",
        "wrong_order",
        "bad_qty",
        "naive",
        "orphan_return",
        "double_reversal",
    ],
)
def test_corrupt_facts_cannot_be_counted(change):
    raw = data("R08")
    if change == "duplicate_receipt":
        raw["receipts"].append(deepcopy(raw["receipts"][0]))
    elif change == "duplicate_allocation":
        raw["allocations"] *= 2
    elif change == "wrong_order":
        raw["allocations"][0]["order_line_id"] = "different"
    elif change == "bad_qty":
        raw["allocations"][0]["qty"] = True
    elif change == "naive":
        raw["receipts"][0]["received_at"] = "2026-01-01T10:00"
    elif change == "orphan_return":
        raw["returns"] = [{"return_id": "v", "receipt_line_id": "unknown", "qty": 1}]
    else:
        raw["reversals"] = [
            {"reversal_id": "x", "reversed_id": "a1"},
            {"reversal_id": "y", "reversed_id": "a1"},
        ]
    with pytest.raises(ValueError):
        check(raw)


@given(st.integers(1, 100), st.integers(1, 100), st.integers(0, 10), st.integers(0, 10))
def test_fifo_conservation(first, second, returned, issued):
    raw = data("R13")
    raw["receipts"][1]["lines"][0]["qty"] = first
    raw["receipts"][0]["lines"][0]["qty"] = second
    ret = min(first, returned)
    prior = min(issued, first - ret)
    if ret:
        raw["returns"] = [{"return_id": "v", "receipt_line_id": "r1l1", "qty": ret}]
    if prior:
        raw["allocations"] = [{**data("R08")["allocations"][0], "qty": prior}]
    result = check(raw)
    (b,) = result.stock
    q = min(8, 10 - prior, first + second - ret - prior)
    assert (b.order_available, b.receipt_available) == (
        10 - prior,
        first + second - ret - prior,
    )
    assert result.pairs[0].covered == q
    assert result.amounts.total_delta == (8 - q) * 5200
    assert result.accept_allowed == (q == 8)
    free = {l.receipt_line_id: l.available for l in b.lots}
    plan = result.allocation_plan
    assert sum(a.qty for a in plan) == (8 if q == 8 else 0)
    for part in plan:
        assert 0 < part.qty <= free[part.receipt_line_id]
    if plan and first > ret + prior:
        assert plan[0].receipt_line_id == "r1l1" and plan[0].qty == min(
            first - ret - prior, 8
        )


def test_missing_receipt_does_not_hide_a_proven_unit_price_change():
    raw = data("R03")
    raw["receipts"] = []
    result = check(raw)
    assert {"PRICE_MISMATCH", "RECEIPT_MISSING"} == {f.code for f in result.findings}
    assert result.amounts is None and not result.allocation_plan


def test_plan_rejects_reused_and_replaced_rows():
    from doclens.domain.allocations import plan_allocations
    from doclens.domain.matching import Pair
    from doclens.domain.types import Mode

    base = Snapshot.from_input("three_way", data("R01"))
    pair = Pair(base.invoice.lines[0], base.order.lines[0])
    assert not plan_allocations(replace(base, mode=Mode.TWO_WAY), (pair,)).assignments
    assert not plan_allocations(replace(base, order=None), (pair,)).assignments
    with pytest.raises(ValueError):
        plan_allocations(base, (pair, pair))
    with pytest.raises(ValueError):
        plan_allocations(base, (replace(pair, invoice=replace(pair.invoice, qty=1)),))


def test_stock_provenance_and_cutoff_consider_revision_and_effective_time():
    raw = data("R08")
    raw["ledger_revision"] = 2
    raw["allocations"][0].update(ledger_revision=3, decision_id="d")
    assert check(raw).stock[0].receipt_available == 10
    raw["ledger_revision"] = 3
    lot = check(raw).stock[0].lots[0]
    assert lot.decision_ids == ("d",) and lot.allocation_ids == ("a1",)
    raw["as_of"] = "2026-03-10T08:59:59.999999Z"
    raw["allocations"][0].update(posted_at="2026-03-11T10:00:00Z")
    assert check(raw).stock[0].receipt_available is None
    raw["as_of"] = "2026-03-10T09:00:00Z"
    assert check(raw).stock[0].receipt_available == 10


def test_stock_orphans_and_incomplete_values():
    for changes in [{"order_line_id": "other"}, {"receipt_line_id": ""}]:
        raw = data("R01")
        raw["receipts"][0]["lines"][0].update(changes)
        with pytest.raises(ValueError):
            check(raw)
    raw = data("R01")
    raw["reversals"] = [{"reversal_id": "r", "reversed_id": "absent"}]
    with pytest.raises(ValueError):
        check(raw)
    raw = data("R01")
    raw["order"]["lines"][0]["qty"] = None
    result = check(raw)
    assert not result.amounts and not result.allocation_plan
    raw = data("R01")
    raw["evidence"]["uncertain"] = ["invoice.fragments.0"]
    result = check(raw)
    assert result.check_status == "blocked" and not result.allocation_plan
