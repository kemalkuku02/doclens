from copy import deepcopy

import pytest

from doclens.ml.risk_queue import rank_fields


def field(code, page=1, row=1, score=None, **attributes):
    return {
        "id": code,
        "field_type": code,
        "path": f"invoice.lines.{row}.{code}",
        "line_id": str(row),
        "confidence": score,
        "evidence": [{"page_no": page}],
        "verification": "unreviewed",
        "status": "parsed",
        "reasons": [],
        **attributes,
    }


def test_mandatory_survives_zero_budget_and_confirmation():
    fields = [
        field("price", verification="confirmed"),
        field("qty", score=0.94),
        field("sku", status="uncertain", reasons=["SOURCE_CONFLICT"]),
        field("unit", status="missing", evidence=[]),
    ]
    findings = [
        {
            "id": "f",
            "code": "PRICE_MISMATCH",
            "path": fields[0]["path"],
            "field_id": "price",
            "explanation": "Цена выше",
            "total_delta": "5000.00",
            "blocking": False,
        }
    ]
    original = deepcopy(fields)
    result = rank_fields(fields, findings, 0)
    assert not result.additional
    assert {q.field_id for q in result.mandatory} == {"sku", "price", "unit"}
    assert (
        next(q for q in result.mandatory if q.finding_id == "f").total_delta
        == "5000.00"
    )
    assert fields == original


def test_stable_order_budget_and_missing_score():
    fields = [
        field("sku", 2, 3, 0.94),
        field("name", 1, 2, 0.98),
        field("price", 1, 1, 0.98),
        field("qty", 2, 1, 0.94),
        field("vat_rate"),
        field("total", score=0.91),
        field("unit", score=0.95, verification="confirmed"),
    ]
    result = rank_fields(fields, [], 20)
    assert result == rank_fields(list(reversed(fields)), [], 20)
    assert result.eligible == 6 and [q.field_id for q in result.additional] == [
        "total",
        "qty",
    ]
    full = rank_fields(fields, [], 100)
    assert [q.field_id for q in full.additional] == [
        "total",
        "qty",
        "sku",
        "price",
        "name",
        "vat_rate",
    ]
    assert full.additional[-1].confidence is None
    assert not rank_fields([], [], 20).additional
    assert rank_fields(fields, [], 20, model=object()) == result
    for budget in (-1, 101, 0.2, True):
        with pytest.raises(ValueError):
            rank_fields(fields, [], budget)


def test_one_missing_order_line_and_many_issues_per_field():
    f = field("price", status="uncertain")
    issues = [
        {
            "id": key,
            "field_id": ref,
            "path": f["path"] if ref else "order.lines.1.qty",
            "code": key,
            "explanation": key,
            "blocking": key == "conflict",
        }
        for key, ref in [
            ("mismatch", "price"),
            ("conflict", "price"),
            ("missing", None),
        ]
    ]
    queue = rank_fields([f], issues, 0)
    assert queue.mandatory[0].finding_id == "conflict"
    assert {item.finding_id for item in queue.mandatory} == {
        "conflict",
        "missing",
        "mismatch",
    }
    assert not queue.additional and queue.eligible == 0
