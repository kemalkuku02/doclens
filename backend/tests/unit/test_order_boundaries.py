"""Run the same child XLSX adapter in process to check cell-level validation."""

import pytest
from openpyxl import Workbook

from doclens.adapters.orders_xlsx import read_order
from doclens.application.errors import Problem
from tests.support.assets import ORDER_HEADER, ORDER_ROW, book


@pytest.mark.parametrize(
    "change,cell",
    [
        ({"A1": "Supplier"}, "A1"),
        ({"O2": "unknown"}, "O2"),
        ({"B2": " "}, "B2"),
        ({"B2": "я" * 513}, "B2"),
        ({"C2": "001234567"}, "C2"),
        ({"D2": 1}, "D2"),
        ({"E2": "20260308"}, "E2"),
        ({"E2": "2026-02-29"}, "E2"),
        ({"F2": "USD"}, "F2"),
        ({"G2": "included"}, "G2"),
        ({"G2": "no"}, "H2"),
        ({"H2": "1000.00"}, "H2"),
        ({"I2": True}, "I2"),
        ({"J2": "=1+2"}, "J2"),
        ({"K2": 0.1}, "K2"),
        ({"K2": 0}, "K2"),
        ({"L2": "кг"}, "L2"),
        ({"M2": "5200.000"}, "M2"),
        ({"N2": "52000.01"}, "N2"),
        ({"N2": "52000.0"}, "N2"),
    ],
)
def test_reject_ambiguous_values_at_source_cell(tmp_path, change, cell):
    path = tmp_path / "input.xlsx"
    path.write_bytes(book(change))
    with pytest.raises(Problem) as ex:
        read_order(path)
    assert (ex.value.status, ex.value.code, ex.value.details) == (
        422,
        "INVALID_CELL",
        {"cell": cell},
    )


def test_repeated_skus_require_explicit_retention_and_stable_source_rows(tmp_path):
    path = tmp_path / "order.xlsx"
    path.write_bytes(book({"D3": "43"}, ORDER_ROW))
    with pytest.raises(Problem) as ex:
        read_order(path, keep_repeated=True)
    assert ex.value.details == {"cell": "D3"}
    # SKU preserves case per section 03. Only trim around the identifier.
    path.write_bytes(book({"I3": " d-10 "}, ORDER_ROW))
    distinct = read_order(path)
    assert [r["sku"] for r in distinct["lines"]] == ["D-10", "d-10"]
    assert distinct["repeated_skus"] == []
    path.write_bytes(book({"I3": " D-10 "}, ORDER_ROW))
    with pytest.raises(Problem) as ex:
        read_order(path)
    assert (ex.value.code, ex.value.details) == ("REPEATED_SKU", {"cell": "I3"})
    data = read_order(path, keep_repeated=True)
    assert data["total"] == "104000.00" and data["vat_total"] == "17333.33"
    assert data["repeated_skus"] == ["D-10"]
    assert [r["source_row"] for r in data["lines"]] == [2, 3]


def test_two_vat_modes_and_leading_zeroes(tmp_path):
    path = tmp_path / "order.xlsx"
    for vat, rate, expected in [("yes", "0.00", "0.00"), ("no", None, None)]:
        path.write_bytes(
            book(
                {
                    "C2": "000000000001",
                    "D2": "0042",
                    "I2": "00001",
                    "G2": vat,
                    "H2": rate,
                }
            )
        )
        order = read_order(path)
        assert order["supplier_inn"] == "000000000001" and order["number"] == "0042"
        assert order["lines"][0]["sku"] == "00001"
        assert order["vat_included"] == (vat == "yes")
        assert order["vat_total"] == expected


def test_template_shape_and_line_limits(tmp_path):
    path = tmp_path / "order.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Order"
    ws.append(ORDER_HEADER)
    wb.save(path)
    with pytest.raises(Problem) as ex:
        read_order(path)
    assert ex.value.details == {"cell": "A2"}
    for i in range(1000):
        ws.append([*ORDER_ROW[:8], f"{i:04}", *ORDER_ROW[9:]])
    wb.save(path)
    result = read_order(path)
    assert result["total"] == "52000000.00"
    assert result["row_count"] == 1000
    ws.append(ORDER_ROW)
    wb.save(path)
    with pytest.raises(Problem) as ex:
        read_order(path)
    assert (ex.value.code, ex.value.status) == ("LIMIT_EXCEEDED", 413)
    wb.create_sheet("Other")
    wb.save(path)
    with pytest.raises(Problem) as ex:
        read_order(path)
    assert ex.value.details == {"cell": "A1"}
    path.write_bytes(b"invalid file contents")
    with pytest.raises(Problem) as ex:
        read_order(path)
    assert (ex.value.code, ex.value.status) == ("INVALID_FILE", 415)
