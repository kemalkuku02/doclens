"""Inputs at the edges of the pilot contract must not produce an approval."""

from dataclasses import replace
from decimal import Decimal

import pytest

from doclens.domain.matching import Pair
from doclens.domain.money import checked, included_vat, line_amount, normalize_sku
from doclens.domain.reconcile import calculate_deltas, reconcile
from doclens.domain.types import Document, Policy, Snapshot
from tests.support.case_loader import load_cases, to_snapshot_input


@pytest.fixture
def sample():
    case = next(c for c in load_cases() if c.id == "T01")
    return Snapshot.from_input(**to_snapshot_input(case))


@pytest.mark.parametrize("name", ["sku", "unit", "vat_rate"])
def test_uncertain_line_keys_prevent_monetary_comparison(sample, name):
    path = f"invoice.lines.0.{name}"
    result = reconcile(replace(sample, uncertain=frozenset({path})), Policy())
    assert result.amounts is None and not result.pairs and not result.accept_allowed
    assert result.check_status == "blocked"
    assert ("OCR_UNCERTAIN", path) in {(f.code, f.path) for f in result.findings}


def test_incompatible_vat_fields_and_foreign_currency_remain_visible(sample):
    inconsistent = replace(sample.invoice, vat_included=False)
    result = reconcile(replace(sample, invoice=inconsistent), Policy())
    assert {"invoice.lines.0.vat_rate", "invoice.vat_total"} <= {
        f.path for f in result.findings if f.code == "VAT_MISMATCH"
    }
    assert result.amounts is None
    other = reconcile(
        replace(sample, order=None, invoice=replace(sample.invoice, currency="EUR")),
        Policy(),
    )
    assert {"ORDER_NOT_SELECTED", "UNSUPPORTED_TERMS"} <= {
        f.code for f in other.findings
    }
    assert not other.accept_allowed and other.amounts is None


def test_overlong_table_and_row_identity(sample):
    rows = tuple(
        replace(sample.invoice.lines[0], line_id=str(index)) for index in range(1001)
    )
    result = reconcile(
        replace(sample, invoice=replace(sample.invoice, lines=rows)), Policy()
    )
    assert ("UNSUPPORTED_TERMS", "invoice.lines") in {
        (f.code, f.path) for f in result.findings
    }
    assert not result.accept_allowed and result.amounts is None
    for ids in (["a", "a"], [""]):
        with pytest.raises(ValueError):
            Document.from_input({"lines": [{"line_id": v} for v in ids]})


@pytest.mark.parametrize("count", [True, -1, 11, 1.0, Decimal(2)])
def test_prohibit_overallocation_and_lossy_counts(sample, count):
    pair = Pair(sample.invoice.lines[0], sample.order.lines[0])
    with pytest.raises(ValueError):
        calculate_deltas(pair, count)
    for attr in ("qty", "price"):
        with pytest.raises(ValueError):
            calculate_deltas(
                replace(pair, invoice=replace(pair.invoice, **{attr: None})), 1
            )


def test_reject_invalid_lexical_and_amount_types():
    with pytest.raises(TypeError):
        checked(0.1)
    for bad in (Decimal(0), Decimal("-0.01")):
        with pytest.raises(ValueError):
            line_amount(bad, 10)
    for gross, rate in (("-0.01", "20"), ("100", "-0.01"), ("100", "1000")):
        with pytest.raises(ValueError):
            included_vat(Decimal(gross), Decimal(rate))
    for raw in (" ", 42, None):
        with pytest.raises(ValueError):
            normalize_sku(raw)
