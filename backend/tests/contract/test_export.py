import json
from io import BytesIO
from pathlib import Path
from uuid import uuid4
from zipfile import ZipFile

import pytest
from openpyxl import load_workbook

from doclens.application.exports import export_check
from doclens.domain.reconcile import reconcile
from doclens.domain.types import Policy, Snapshot
from doclens.main import app
from tests.support.case_loader import load_cases, to_snapshot_input


def example():
    data = to_snapshot_input(next(c for c in load_cases() if c.id == "T05"))["input"]
    data["evidence"]["uncertain"] = []
    check = reconcile(Snapshot.from_input("two_way", data), Policy()).to_dict()
    check.update(
        id=str(uuid4()),
        as_of="2026-03-10T12:52:13+00:00",
        freshness="current",
        policy_version="1.0",
        source_hashes={"invoice": "af", "order": "d3"},
        input_versions={"order": "v"},
        input_digest="sample",
        is_partial=False,
    )
    check["findings"][0].update(
        field_id="p",
        evidence_refs=[{"page_no": 1}],
        actual="5700.00",
        total_delta="5000.00",
    )
    invoice = data["invoice"]
    invoice["lines"][0]["name"] = "=1+1"
    return {
        "invoice_id": "example",
        "invoice": invoice,
        "order": data["order"],
        "check": check,
        "revision": 7,
        "filename": "private.pdf",
        "fields": [
            {
                "id": "p",
                "path": "invoice.lines.0.price",
                "line_id": "i1",
                "raw_text": "5 700,00",
                "normalized_value": "5700.00",
                "effective_value": "5700.00",
                "verification": "confirmed",
                "evidence": [
                    {"page_no": 1, "version_id": "v", "bbox": [0.1, 0.1, 0.2, 0.2]}
                ],
                "private": "secret",
            }
        ],
    }


def test_reopen_export():
    view = example()
    data = export_check(view, "ws", [], "json")
    result = json.loads(data.content)
    assert (
        result["schema_version"] == "1.0" and result["check_id"] == view["check"]["id"]
    )
    assert result["open_questions"][0]["code"] == "PRICE_MISMATCH"
    assert result["amounts"]["total_delta"] == "5000.00" and not result["is_partial"]
    assert result["fields"][0]["raw_text"] == "5 700,00"
    assert (
        "secret" not in data.content.decode()
        and "private.pdf" not in data.content.decode()
    )
    binary = export_check(view, "ws", [], "xlsx").content
    book = load_workbook(BytesIO(binary), data_only=False)
    assert book.sheetnames == ["Сводка", "Строки", "Вопросы", "История"]
    cells = [c for sheet in book for row in sheet for c in row if c.value is not None]
    assert all(c.data_type != "f" and c.hyperlink is None for c in cells)
    assert any(c.value == "0000000000" and c.data_type == "s" for c in cells)
    assert any(c.value == "=1+1" and c.data_type == "s" for c in cells)
    assert any(c.value == 5000 and ".00" in c.number_format for c in cells)
    assert "PRICE_MISMATCH" in {c.value for row in book["Вопросы"] for c in row}
    with ZipFile(BytesIO(binary)) as archive:
        assert not any(
            "externalLinks" in name or "vbaProject" in name
            for name in archive.namelist()
        )


@pytest.mark.parametrize(
    "text", ["=1+1", "+cmd()", "-1+1", "@SUM(A1)", "\t=2+2", "\r@func", "\x01=1+1"]
)
def test_untrusted_string_never_evaluated(text):
    view = example()
    view["invoice"]["lines"][0]["name"] = text
    view["invoice"]["total"] = "123456789012345678.90"
    book = load_workbook(BytesIO(export_check(view, "ws", [], "xlsx").content))
    assert all(c.data_type != "f" for sheet in book for row in sheet for c in row)
    assert any(
        c.value == "123456789012345678.90" and c.data_type == "s"
        for row in book["Сводка"]
        for c in row
    )


def test_published_contract():
    expected = json.loads(
        (Path(__file__).resolve().parents[3] / "docs/api/openapi.json").read_text(
            encoding="utf-8"
        )
    )
    assert app.openapi() == expected
    paths = expected["paths"]
    assert "InvoiceView" in expected["components"]["schemas"]
    assert (
        "application/json"
        in paths["/api/v1/checks/{check_id}/export"]["get"]["responses"]["200"][
            "content"
        ]
    )
    assert {
        p["name"]
        for p in paths["/api/v1/invoices/{invoice_id}/link-order"]["post"]["parameters"]
    } >= {"If-Match", "Idempotency-Key", "X-CSRF-Token"}


def test_history_includes_reviewed_value_change():
    view = example()
    data = export_check(
        view,
        "ws",
        [
            {
                "id": "a",
                "login": "operator",
                "created_at": "2026-03-10T12:52:13+00:00",
                "command": "correct_field",
                "reason": "Сверено",
                "after_ref": "check-id",
                "path": "invoice.lines.0.price",
                "previous_value": "5700.00",
                "value": "5200.00",
            }
        ],
        "xlsx",
    )
    book = load_workbook(BytesIO(data.content))
    event = list(book["История"].values)[-1]
    assert (
        "5700.00" in event and "5200.00" in event and "invoice.lines.0.price" in event
    )
