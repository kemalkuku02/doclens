from io import BytesIO

import pytest
from openpyxl import load_workbook

from doclens.adapters.receipts_xlsx import read_receipt
from doclens.application.errors import Problem
from tests.support.assets import receipt_book as sheet


def test_receipt_identity_and_traceability(tmp_path):
    p = tmp_path / "receipt"
    p.write_bytes(sheet("0009", edits={"B2": "042", "E2": " ё-07 ", "G2": "шт."}))
    data = read_receipt(p)
    assert data["order_number"] == "042" and data["receipt_number"] == "0009"
    assert data["lines"] == [{"source_row": 2, "qty": 8, "unit": "шт", "sku": "ё-07"}]
    assert data["row_count"] == 1


@pytest.mark.parametrize(
    "edits,cell",
    [
        ({"A1": "supplier"}, "A1"),
        ({"A2": 4}, "A2"),
        ({"B2": 42}, "B2"),
        ({"C2": " "}, "C2"),
        ({"D2": "2026-02-29"}, "D2"),
        ({"F2": 0}, "F2"),
        ({"F2": -1}, "F2"),
        ({"F2": True}, "F2"),
        ({"F2": 0.5}, "F2"),
        ({"F2": 1_000_000_001}, "F2"),
        ({"G2": "кор"}, "G2"),
        ({"F2": "=2*4"}, "F2"),
        ({"H2": "anything"}, "H2"),
        ({"E2": ""}, "E2"),
        ({"E2": 123}, "E2"),
    ],
)
def test_reject_wrong_format_at_cell(tmp_path, edits, cell):
    p = tmp_path / "receipt"
    p.write_bytes(sheet(edits=edits))
    with pytest.raises(Problem) as ex:
        read_receipt(p)
    assert ex.value.details == {"cell": cell}


def test_mixed_headers_and_repeat_rows_need_operator(tmp_path):
    p = tmp_path / "receipt"
    data = sheet(extra=[["S1", "42", "GR-8", "2026-03-11", "D-99", 10, "шт"]])
    for cell in ["A3", "B3", "C3", "D3", "E3"]:
        wb = load_workbook(BytesIO(data))
        wb.active[cell] = " D-10 " if cell == "E3" else "different"
        wb.save(p)
        with pytest.raises(Problem) as ex:
            read_receipt(p)
        assert ex.value.details["cell"] == cell
    p.write_bytes(data)
    assert read_receipt(p)["lines"][1]["sku"] == "D-99"
