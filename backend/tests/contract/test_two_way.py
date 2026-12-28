from dataclasses import replace
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from doclens.domain.matching import Pair
from doclens.domain.reconcile import calculate_deltas, reconcile
from doclens.domain.types import Mode, Policy, Snapshot
from tests.support.assertions import assert_check
from tests.support.case_loader import load_cases, to_snapshot_input

READ_ONLY = [
    c for c in load_cases() if c.mode == "two_way" and not c.actions and c.id != "T21"
]


def example(name):
    return Snapshot.from_input(
        **to_snapshot_input(next(c for c in READ_ONLY if c.id == name))
    )


@pytest.mark.parametrize("case", READ_ONLY, ids=lambda c: c.id)
def test_two_way_read_only(case):
    snapshot = Snapshot.from_input(**to_snapshot_input(case))
    result = reconcile(snapshot, Policy())
    assert result == reconcile(snapshot, Policy())
    actual = result.to_dict()
    assert_check(actual, case.expect)
    assert len({f["id"] for f in actual["findings"]}) == len(actual["findings"])


def test_offsetting_prices():
    s = example("T27")
    r = reconcile(s, Policy())
    assert r.amounts.total_delta == 0
    assert r.positive == 1000 and r.negative == -1000
    assert len({f.key for f in r.findings}) == 2
    new = replace(s, invoice=replace(s.invoice, lines=s.invoice.lines[::-1]))
    after = reconcile(new, Policy())
    assert after.pairs == r.pairs and after.amounts == r.amounts
    assert after.check_status == "differences"


def test_invalid_mode():
    assert (
        reconcile(
            replace(example("T01"), mode=Mode.THREE_WAY, order=None), Policy()
        ).check_status
        == "blocked"
    )


@pytest.mark.parametrize(
    "field,value,code",
    [
        ("supplier_inn", "0000000001", "SUPPLIER_MISMATCH"),
        ("supplier_id", None, "FIELD_MISSING"),
        ("currency", "USD", "CURRENCY_MISMATCH"),
        ("currency", None, "FIELD_MISSING"),
        ("supplier_inn", None, "FIELD_MISSING"),
    ],
)
def test_identity(field, value, code):
    s = example("T02")
    result = reconcile(
        replace(s, invoice=replace(s.invoice, **{field: value})), Policy()
    )
    assert {f.code for f in result.findings} == {code}
    assert not result.pairs


def test_bad_row_does_not_hide_other_difference():
    s = example("T27")
    s = replace(s, uncertain=frozenset({"invoice.lines.0.price"}))
    result = reconcile(s, Policy())
    assert result.amounts is None
    assert {(f.code, f.line_id) for f in result.findings} == {
        ("OCR_UNCERTAIN", "i1"),
        ("PRICE_MISMATCH", "i2"),
    }


def test_missing_or_unexpected_row():
    s = example("T23")
    r = reconcile(s, Policy())
    assert r.findings[0].order_line_id == "o2"
    assert r.amounts.total_delta == 0
    result = reconcile(replace(s, invoice=replace(s.invoice, complete=False)), Policy())
    assert "ORDER_LINE_MISSING" not in {f.code for f in result.findings}


def test_duplicate_or_different_alphabet():
    assert not reconcile(example("T28"), Policy()).accept_allowed
    s = example("T24")
    one, two = s.invoice.lines
    invoice = replace(s.invoice, lines=(replace(one, sku=two.sku), two))
    r = reconcile(replace(s, invoice=invoice), Policy())
    assert len(r.findings) == 2 and all(f.code == "SKU_AMBIGUOUS" for f in r.findings)


@given(
    st.integers(1, 10**9),
    st.integers(1, 10**8),
    st.integers(1, 10**8),
    st.integers(0, 10**9),
)
def test_decomposition(qty, price, base, limit):
    s = example("T01")
    line = replace(
        s.invoice.lines[0], qty=qty, price=f"{price // 100}.{price % 100:02d}"
    )
    order = replace(s.order.lines[0], price=f"{base // 100}.{base % 100:02d}")
    coverage = min(qty, limit)
    d = calculate_deltas(Pair(line, order), coverage)
    assert d.total_delta == (qty * price - coverage * base) / Decimal(100)
    assert d.total_delta == d.price_delta + d.quantity_delta


def test_same_unsupported_units_or_currency():
    s = example("T01")
    line = replace(s.invoice.lines[0], unit="кор")
    doc = replace(s.invoice, lines=(line,))
    for source in (
        replace(s, invoice=doc, order=None),
        replace(
            s,
            invoice=doc,
            order=replace(s.order, lines=(replace(s.order.lines[0], unit="кор"),)),
        ),
        replace(
            s,
            invoice=replace(s.invoice, currency="USD"),
            order=replace(s.order, currency="USD"),
        ),
    ):
        r = reconcile(source, Policy())
        assert r.check_status == "blocked" and r.amounts is None
        assert "UNSUPPORTED_TERMS" in {f.code for f in r.findings}


def test_missing_order_quantity_and_lower_price():
    s = example("T09")
    r = reconcile(s, Policy())
    assert r.amounts.quantity_delta == 0 and r.accept_allowed
    assert r.findings[0].observed == "8"
    assert reconcile(example("T08"), Policy()).negative == Decimal("-2000.00")


def test_no_tax_vs_explicit_zero_rate():
    s = example("T01")
    order = replace(
        s.order,
        vat_included=False,
        vat_total=None,
        lines=(replace(s.order.lines[0], vat_rate=None),),
    )
    inv = replace(
        s.invoice,
        vat_total="0.00",
        lines=(replace(s.invoice.lines[0], vat_rate="0.00"),),
    )
    r = reconcile(replace(s, invoice=inv, order=order), Policy())
    assert {f.code for f in r.findings} == {"VAT_MISMATCH"}
    assert r.amounts is None
    inv = replace(
        inv,
        vat_included=False,
        vat_total=None,
        lines=(replace(inv.lines[0], vat_rate=None),),
    )
    assert (
        reconcile(replace(s, invoice=inv, order=order), Policy()).check_status
        == "matched"
    )


def test_one_order_line_cannot_be_chosen_twice_or_steal_another_automatic_pair():
    original = example("T24")
    first, second = original.invoice.lines
    order_second = next(line for line in original.order.lines if line.sku == second.sku)
    assert reconcile(
        replace(original, manual_links=((second.line_id, order_second.line_id),)),
        Policy(),
    ).accept_allowed
    for explicit in [
        [(first.line_id, order_second.line_id), (second.line_id, order_second.line_id)],
        [(first.line_id, order_second.line_id)],
        [(first.line_id, "missing")],
    ]:
        snapshot = replace(original, manual_links=tuple(explicit))
        result = reconcile(snapshot, Policy())
        assert not result.accept_allowed
        assert result.amounts is None and "SKU_AMBIGUOUS" in {
            f.code for f in result.findings
        }
        assert len({p.order_line_id for p in result.pairs}) == len(result.pairs)
