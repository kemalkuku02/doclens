import pytest

from doclens.application.errors import Problem
from doclens.application.fields import reason_required, validate_value


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("price", "2.1"),
        ("qty", "2"),
        ("qty", True),
        ("date", "2026-02-29"),
        ("vat_included", 1),
        ("vat_total", "0"),
        ("vat_rate", "1000.00"),
        ("supplier_inn", "777"),
        ("name", "\x00"),
        ("sku", " "),
    ],
)
def test_bad_entry(field, bad):
    with pytest.raises(Problem, match="Проверьте"):
        validate_value(field, bad)


@pytest.mark.parametrize(
    ("field", "good"),
    [
        ("supplier_inn", "0011223344"),
        ("sku", "00129-B"),
        ("date", "2026-10-10"),
        ("price", "123.99"),
        ("qty", 1),
        ("vat_included", False),
        ("vat_total", "0.00"),
        ("vat_rate", "0.00"),
    ],
)
def test_exact_values(field, good):
    assert validate_value(field, good) == good


def test_explanation():
    assert reason_required("  Проверено  ") == "Проверено"
    for text in ["", "\u00a0", "\x00", "*" * 1001, None]:
        with pytest.raises(Problem):
            reason_required(text)
