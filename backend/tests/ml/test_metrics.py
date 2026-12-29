"""The reference ledger and rendered cell geometry are independent of OCR output."""

from copy import deepcopy

import pytest

from doclens.ml.dataset import Group, split_groups
from doclens.ml.evaluation import evaluate, percentile


def group(i=0, **changes):
    values = {
        "document_id": f"doc-{i}",
        "supplier_group": f"s-{i}",
        "layout": f"l-{i}",
        "original_id": f"o-{i}",
        "medium": "text",
        "simulated": True,
        "source_hash": f"h-{i}",
    }
    return Group(**(values | changes))


def example():
    truth = {"pages": 1, "fields": []}
    pred = {"pages": [{"page_no": 1}], "fields": [], "queues": {}}
    for i, price in enumerate(["630.00", "200.00", "310.00"]):
        y = 0.3 + i * 0.05
        path = f"invoice.lines.{i}.price"
        boxes = [{"page_no": 1, "bbox": [0.6, y, 0.8, y + 0.025]}]
        truth["fields"].append(
            {"path": path, "value": price, "readable": True, "boxes": boxes}
        )
        pred["fields"].append(
            {
                "path": path,
                "normalized_value": price,
                "status": "parsed",
                "evidence": deepcopy(boxes),
            }
        )
    return truth, pred


def score(t, p):
    return evaluate({"doc-0": p}, {"doc-0": t}, [group()]).overall


def test_missing_row_counts():
    truth, pred = example()
    pred["fields"].pop(1)
    pred["fields"][1]["path"] = "invoice.lines.1.price"
    s = score(truth, pred)
    assert (s.rows, s.rows_correct, s.rows_missing, s.rows_extra) == (3, 2, 1, 0)
    assert s.fields["price"].readable == 3 and s.fields["price"].correct == 2
    assert s.fields["price"].rate == pytest.approx(2 / 3)
    assert s.fields["price"].missing == 1
    assert s.queue[20].missed == 1
    assert s.queue[20].precision is None


def test_extra_row_and_repeat_remain_visible():
    t, p = example()
    p["fields"].append(dict(p["fields"][2], path="invoice.lines.3.price"))
    s = score(t, p)
    assert (s.rows_extra, s.rows_repeated, s.rows_missing) == (1, 1, 0)
    assert s.fields["price"].extra == 1
    assert s.fields["price"].rate == 1
    assert s.queue[20].critical == s.queue[20].missed == 1
    p["queues"]["20"] = {"mandatory": ["invoice.lines.3.price"], "additional": []}
    shown = score(t, p).queue[20]
    assert shown.critical == shown.flagged == 1 and shown.missed == 0


def test_geometry_never_pairs_by_price():
    t, p = example()
    first, second = p["fields"][:2]
    first["normalized_value"], second["normalized_value"] = (
        second["normalized_value"],
        first["normalized_value"],
    )
    s = score(t, p)
    assert s.rows_correct == 1 and s.rows_missing == 0 and s.geometry.hits == 3
    assert s.queue[20].critical == 2
    assert s.geometry.mean_iou == pytest.approx(1)
    p["fields"][0]["evidence"][0]["page_no"] = 2
    assert score(t, p).geometry.hits == 2


def test_unreadable_is_separate_and_zero_denominator_is_null():
    t, p = example()
    for f in t["fields"]:
        f["readable"] = False
    p["fields"][1]["status"] = "uncertain"
    s = score(t, p)
    assert s.fields["price"].rate is None and s.fields["price"].unreadable == 3
    assert s.fields["price"].unsafe == 2
    assert s.rows_correct == 0 and s.rows_readable == 0
    assert s.geometry.mean_iou is None
    assert percentile([], 0.95) is None
    assert percentile(list(range(1, 31)), 0.95) == 29


def test_missing_source_and_output_never_disappear():
    t, p = example()
    p["fields"][0]["evidence"] = []
    assert score(t, p).geometry.parsed_without_source == 1
    s = evaluate({}, {"doc-0": t}, [group()]).overall
    assert (s.documents, s.missing_pages, s.fields["price"].missing) == (1, 1, 3)
    with pytest.raises(ValueError):
        evaluate({"unknown": p}, {"doc-0": t}, [group()])


def test_queue_budget_is_reported_for_all_three_cuts():
    t, p = example()
    p["fields"][2]["normalized_value"] = "10.00"
    p["queues"] = {
        str(n): {
            "mandatory": ["invoice.lines.0.price"],
            "additional": ["invoice.lines.2.price"] if n >= 20 else [],
        }
        for n in (10, 20, 30)
    }
    q = score(t, p).queue
    assert q[10].missed == 1 and q[20].missed == q[30].missed == 0
    assert (q[20].flagged, q[20].presented, q[20].precision) == (1, 2, 0.5)


def test_disjoint_reproducible_split_and_simulated_vendor():
    data = [group(i) for i in range(10)]
    split = split_groups(data, seed=26)
    assert split == split_groups(list(reversed(data)), seed=26)
    assert [
        list(split.values()).count(n) for n in ("development", "validation", "holdout")
    ] == [6, 2, 2]
    assert all(x.simulated for x in data)
    connected = [
        *data,
        group(10, supplier_group="s-0", layout="l-1"),
        group(11, original_id="o-1", source_hash="h-2"),
        group(12, similarity_id="v"),
        group(13, similarity_id="v", layout="l-2"),
    ]
    split = split_groups(connected, seed=26)
    assert len({split[f"doc-{i}"] for i in [0, 1, 2, 10, 11, 12, 13]}) == 1
    with pytest.raises(ValueError):
        split_groups([group(), group()])
    assert split_groups([group()]) == {"doc-0": "development"}


def test_never_blend_real_and_synthetic():
    with pytest.raises(ValueError):
        evaluate({}, {"doc-0": {}, "doc-1": {}}, [group(), group(1, simulated=False)])


def test_composite_geometry_cannot_hide_a_bad_first_link():
    t, p = example()
    one = p["fields"][0]
    one["evidence"] = [
        {"page_no": 1, "bbox": [0.60, 0.30, 0.68, 0.325]},
        {"page_no": 1, "bbox": [0.68, 0.30, 0.8, 0.325]},
        {"page_no": 1, "bbox": [0.68, 0.30, 0.8, 0.325]},
    ]
    geo = score(t, p).geometry
    assert (geo.hits, geo.composite_hits) == (2, 3)
    assert geo.composite_iou == pytest.approx(3)
    one["evidence"][0]["page_no"] = 2
    assert score(t, p).geometry.composite_hits == 2


def test_observed_errors_only_in_offline_review():
    from doclens.ml.evaluation import with_review

    item = {
        "pages": [{"page_no": 1, "height": 1200}],
        "fields": [],
        "uncertain": [],
        "invoice": {"complete": False, "lines": []},
    }
    before = deepcopy(item)
    order = {
        "supplier_id": "supplier",
        "supplier_name": "Поставщик",
        "supplier_inn": "0088888888",
        "lines": [],
    }
    result = with_review(item, order)
    assert not result["accept_allowed"]
    assert item == before and not result["invoice"].get("supplier_id")
    assert result["queues"]["20"]["mandatory"]
    assert result["queues"]["10"]["mandatory"] == result["queues"]["30"]["mandatory"]
    assert result["hidden_findings"] == 0


def test_accepted_document_with_occluded_or_missed_change_is_not_safe():
    t, p = example()
    t["fields"][0]["readable"] = False
    p["accept_allowed"] = True
    t["changes"] = ["invoice.lines.1.price"]
    s = score(t, p)
    assert s.changes_silent == 1 and s.unreadable_unprotected == 1
    p["accept_allowed"] = False
    assert score(t, p).changes_blocked == 1
    p["price_findings"] = t["changes"]
    assert score(t, p).changes_found == 1


def test_false_is_not_zero_and_cross_group_is_checked():
    t, p = example()
    t["fields"][0]["value"] = False
    p["fields"][0]["normalized_value"] = 0
    assert score(t, p).fields["price"].correct == 2
    p["source_hash"] = "incorrect"
    with pytest.raises(ValueError):
        score(t, p)
