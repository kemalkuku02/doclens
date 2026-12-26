from dataclasses import FrozenInstanceError
from decimal import Decimal as D
from decimal import localcontext

import pytest
from hypothesis import given
from hypothesis import strategies as st

from doclens.domain.money import (
    format_money,
    included_vat,
    json_money,
    line_amount,
    normalize_sku,
    normalize_unit,
    parse_money,
    parse_rate,
    parse_vat_mode,
    quantity,
)
from doclens.domain.types import Policy, VatMode


def test_kopeck():
    price = parse_money("5 200,01")
    assert price == D("5200.01")
    assert parse_money("5\xa0200,01") == parse_money("5\u202f200.01") == price
    assert format_money(line_amount(price, 10)) == "52000.10"
    assert format_money(D("-0.00")) == "0.00"
    assert format_money(D(-100)) == "-100.00"
    assert included_vat(D("0.03"), D("20.00")) == D("0.01")


@pytest.mark.parametrize(
    "value",
    [
        1.5,
        1,
        None,
        False,
        "",
        "0",
        "-1",
        "1,234",
        "1.2340",
        "1 23,00",
        "1.000,00",
        "NaN",
        "Inf",
        "1e4",
        "1\n200",
        "１.００",
        "1000000000000000000.00",
    ],
)
def test_bad_input(value):
    with pytest.raises((TypeError, ValueError)):
        parse_money(value)


@pytest.mark.parametrize("value", ["01.00", "1", "1,00", " 1.00", "1.0", "1.000", 1.00])
def test_json_is_canonical(value):
    with pytest.raises((ValueError, TypeError)):
        json_money(value)


def test_ranges():
    with localcontext() as context:
        context.prec = 6
        biggest = json_money("999999999999999999.99")
        assert format_money(biggest) == "999999999999999999.99"
        assert included_vat(biggest, D(20)) == D("166666666666666666.67")
        with pytest.raises(ValueError):
            line_amount(biggest, 2)
    for wrong in [True, 0, -1, 1.2, 1000000001, "1", "01"]:
        with pytest.raises((TypeError, ValueError)):
            quantity(wrong)
    for wrong in [D("NaN"), D("1.234"), D("Infinity")]:
        with pytest.raises(ValueError):
            format_money(wrong)
    assert quantity(1000000000) == 1000000000


def test_codes():
    assert (
        len({normalize_sku(x) for x in ["001", "1", "Д", "D", "d", "D-1", "D1", "D 1"]})
        == 8
    )
    assert normalize_sku(" е\u0308 ") == "ё"
    assert normalize_unit(" Шт. ") == normalize_unit("штука") == "шт"
    assert normalize_unit("упак.") != "шт"
    assert parse_vat_mode(None) == VatMode.UNKNOWN
    assert parse_vat_mode(False) == VatMode.EXEMPT
    assert parse_vat_mode(True) == VatMode.INCLUDED
    assert parse_rate("0.00") == D("0.00")
    with pytest.raises(ValueError):
        parse_rate("1000.00")
    with pytest.raises(FrozenInstanceError):
        Policy().version = "mutated"


@given(st.integers(1, 10**20 - 1))
def test_round_trip(cents):
    raw = f"{cents // 100}.{cents % 100:02d}"
    assert format_money(json_money(raw)) == raw
    assert format_money(parse_money(raw.replace(".", ","))) == raw


@given(st.integers(1, 10**9), st.integers(1, 10**11 - 1))
def test_exact_product(q, cents):
    assert line_amount(D(cents) / 100, q) * 100 == q * cents
