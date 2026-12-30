"""Warehouse event times remain unambiguous through both sides of midnight."""

import pytest

from doclens.adapters.receipts_xlsx import read_receipt
from doclens.application.errors import Problem
from tests.support.assets import receipt_book


@pytest.mark.parametrize(
    ("text", "received", "offset"),
    [
        ("2026-03-10T09:00:00Z", "2026-03-10T09:00:00+00:00", "+00:00"),
        (
            "2026-03-10T01:02:03.123456+05:30",
            "2026-03-09T19:32:03.123456+00:00",
            "+05:30",
        ),
        ("2026-03-10T23:15:40-03:00", "2026-03-11T02:15:40+00:00", "-03:00"),
    ],
)
def test_preserves_local_date_and_exact_utc_instant(tmp_path, text, received, offset):
    path = tmp_path / "receipt.xlsx"
    path.write_bytes(receipt_book(edits={"D2": text}))
    parsed = read_receipt(path)
    assert parsed["receipt_date"] == "2026-03-10"
    assert parsed["received_at"] == received
    assert parsed["time_precision"] == "instant"
    assert parsed["source_timezone"] == offset


@pytest.mark.parametrize(
    "text",
    [
        "2026-03-10T10:00:00",
        "2026-03-10T10:00:00-00:00",
        "2026-03-10T10:00:00+03:60",
        "2026-03-10T10:00:00+14:30",
        "2026-03-10T10:00:00.1234567Z",
        "2026-02-29T10:00:00Z",
        "2026-03-10T25:00:00Z",
        "0001-01-01T00:00:00+01:00",
        "9999-12-31T23:59:59-01:00",
        "2026-03-10 10:00",
        "2026-03-10T00:00+0000",
    ],
)
def test_ambiguous_or_invalid_receipt_time_is_rejected(tmp_path, text):
    path = tmp_path / "receipt.xlsx"
    path.write_bytes(receipt_book(edits={"D2": text}))
    with pytest.raises(Problem) as failure:
        read_receipt(path)
    assert failure.value.code == "INVALID_CELL"
    assert failure.value.details == {"cell": "D2"}
