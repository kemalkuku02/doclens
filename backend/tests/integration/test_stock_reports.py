"""Warehouse exports must retain the checked facts, including after a later movement."""

from io import BytesIO

import pytest
from openpyxl import load_workbook

from tests.integration.test_allocation_race import accepted, reverse, submit
from tests.integration.test_pipeline import linked
from tests.integration.test_receipts import balance, receive, returning, three_way
from tests.integration.test_stock_checks import again
from tests.support.assets import book


def report(client, view, version=None):
    url = "/checks/" + view["check"]["id"] + "/export?format="
    query = "" if version is None else "&decision_version=" + str(version)
    doc = client.get(url + "json" + query)
    excel = client.get(url + "xlsx" + query)
    assert doc.status_code == excel.status_code == 200
    wb = load_workbook(BytesIO(excel.content))
    assert not any(
        c.data_type == "f" or c.hyperlink for sheet in wb for row in sheet for c in row
    )
    summary = dict(wb["Сводка"].iter_rows(min_row=3, values_only=True))
    return doc.json(), wb, summary


@pytest.mark.parametrize(
    ("filename", "price", "amount"),
    [("invoice-a.pdf", "0.00", "10400.00"), ("invoice-c.pdf", "4000.00", "15400.00")],
)
def test_warehouse_export_d_e(client, filename, price, amount):
    order = three_way(client)
    batch = receive(client, "+1+1", 8)
    path, view = linked(client, filename, order)
    doc, wb, summary = report(client, view)
    assert doc["stock"] == view["check"]["stock"] and not doc["allocation_plan"]
    assert doc["inventory"]["receipts"][0]["lines"][0]["source_row"] == 2
    assert (
        doc["inventory"]["receipts"][0]["source_hash"]
        == doc["source_hashes"]["receipts"][0]
    )
    assert doc["schema_version"] == "1.1"
    assert doc["lines"][0]["covered"] == 8
    assert doc["lines"][0]["amounts"]["price_delta"] == price
    assert doc["lines"][0]["amounts"]["total_delta"] == amount
    assert doc["stock"][0]["receipt_available"] == 8
    assert summary["Остатки при сверке"] == 2 and summary["Сумма к проверке"] == int(
        amount.split(".")[0]
    )
    assert [c.value for c in wb["Остатки"][3]][:8] == [
        "D-10",
        order["lines"][0]["name"],
        "шт",
        10,
        8,
        0,
        0,
        10,
    ]
    assert wb["Остатки"]["I3"].value == 8
    assert wb["Партии"]["B3"].value == "+1+1"
    assert wb["Партии"]["B3"].data_type == "s"
    assert wb["Партии"]["D3"].value == 2
    assert wb["Движения"].max_row == 2
    old = again(client, path, view, as_of=batch["posted_at"])
    past, _, saved = report(client, old)
    assert past["historical"] is True and "Исторический" in saved["Статус на дату"]
    receive(client, "GR-2", 2, edits={"D2": "2026-03-12"})
    newer = again(client, path, view)
    plan, book, _ = report(client, newer)
    assert [a["qty"] for a in plan["allocation_plan"]] == [8, 2]
    assert [book["Движения"]["A" + str(i)].value for i in [3, 4]] == ["План", "План"]
    previous, _, after = report(client, view)
    assert after["Остатки при сверке"] == 2 and after["Остатки при выгрузке"] == 3
    assert (
        previous["stock"] == doc["stock"] and previous["inventory"] == doc["inventory"]
    )
    assert previous["freshness"] == "superseded"


def test_plan_return_warning_reversal_and_pinned_report(client):
    order = three_way(client)
    first = receive(client, qty=10)
    path, view = linked(client, "invoice-a.pdf", order)
    saved = accepted(submit(client, path, view))
    movement = saved["decisions"][-1]["allocations"][0]
    active = balance(client, order)
    lot = active["lines"][0]["lots"][0]
    allocation = lot["allocations"][0]
    assert allocation["check_id"] == view["check"]["id"]
    assert allocation["allocation_id"] == movement["allocation_id"]
    assert allocation["qty"] == 10 and not allocation["reversal"]
    result = client.post(
        "/returns",
        version=active["ledger_revision"],
        json=returning(first["lines"][0], 2, reason="@Проверить поставку"),
    )
    assert result.status_code == 201
    warned = client.get(path).json()
    doc, wb, summary = report(client, warned)
    assert doc["stock_warnings"] == warned["stock_warnings"]
    assert doc["stock"][0]["receipt_available"] == 10
    assert summary["Остатки при сверке"] == 2 and summary["Остатки при выгрузке"] == 4
    assert "−2" in summary["Конфликт возврата"]
    assert doc["history"][-1]["command"] == "allocation_review"
    assert doc["history"][-1]["return_id"] == result.json()["return_id"]
    assert wb["Движения"]["A4"].value == "Согласовано"
    assert reverse(client, path, warned).status_code == 200
    after = balance(client, order)
    assert (
        after["lines"][0]["lots"][0]["allocations"][0]["reversal"]["reversed_id"]
        == movement["allocation_id"]
    )
    assert balance(client, order, active["as_of"])["lines"] == active["lines"]
    current, book, summary = report(client, view)
    assert not current["stock_warnings"] and current["decision_status"] == "pending"
    assert book["Движения"]["A5"].value == "Сторно"
    assert len(current["decisions"]) == 2 and summary["Остатки при выгрузке"] == 5
    past, _, _ = report(client, view, 1)
    assert len(past["decisions"]) == 1 and past["decision_status"] == "accepted"
    assert not any(h["command"] == "reverse_decision" for h in past["history"])
    original, _, _ = report(client, view, 0)
    assert not original["decisions"] and not any(
        h["command"] in {"decide_check", "allocation_review", "reverse_decision"}
        for h in original["history"]
    )


def test_no_receipt_is_not_stock_zero(client):
    order = three_way(client)
    _, view = linked(client, "invoice-a.pdf", order)
    doc, wb, summary = report(client, view)
    assert doc["stock"][0]["receipt_available"] is None
    assert wb["Остатки"]["I3"].value == "Нет данных"
    assert not doc["inventory"]["receipts"] and summary["Сумма к проверке"] is None
    assert doc["amounts"] is None and doc["is_partial"]


def test_two_way_report_has_no_warehouse(client):
    _, view = linked(client, "invoice-a.pdf")
    doc, wb, _ = report(client, view)
    assert doc["schema_version"] == "1.0"
    assert (
        not {
            "stock",
            "allocation_plan",
            "inventory",
            "stock_warnings",
            "current_ledger_revision",
        }
        & doc.keys()
    )
    assert wb.sheetnames == ["Сводка", "Строки", "Вопросы", "История"]


def test_warehouse_draft_separates_price_and_unverified_quantity(client):
    order = three_way(client)
    receive(client)
    path, view = linked(client, "invoice-c.pdf", order)
    result = client.post("/checks/" + view["check"]["id"] + "/draft", json={})
    assert result.status_code == 200
    text = " ".join(result.json()["text"].split())
    assert "Разница в цене за 8 шт" in text and "4 000 ₽" in text
    assert "Без подтверждения 2 шт" in text and "11 400 ₽" in text
    assert text.count("15 400 ₽") == 1
    assert client.get(path).json() == view


def test_return_sheet_and_known_zero(client):
    order = three_way(client)
    batch = receive(client, qty=8)
    result = client.post(
        "/returns",
        version=batch["ledger_revision"],
        json=returning(batch["lines"][0], 8, reason="=1+1"),
    )
    assert result.status_code == 201
    _, v = linked(client, "invoice-a.pdf", order)
    doc, book, _ = report(client, v)
    assert doc["stock"][0]["receipt_available"] == 0
    assert book["Остатки"]["I3"].value == 0
    assert book["Возвраты"]["I3"].value == "=1+1"
    assert book["Возвраты"]["I3"].data_type == "s"
    assert book["Возвраты"]["D3"].value == 2
    assert book["Возвраты"]["E3"].value == 8


def test_feed_distinguishes_new_slices_and_affected_approvals(client, tmp_path):
    from tests.integration.test_allocation_race import part

    order = three_way(client)
    batch = receive(client, qty=10)
    path1, v1 = part(client, order, tmp_path, 621, 6)
    path2, v2 = part(client, order, tmp_path, 622, 4)

    def feed(suffix=""):
        return {
            r["invoice_id"]: r.get("stock_attention")
            for r in client.get("/invoices" + suffix).json()["items"]
        }

    a, b = v1["invoice_id"], v2["invoice_id"]
    assert feed() == {a: None, b: None}
    accepted(submit(client, path1, v1))
    assert feed() == {a: None, b: "stock_changed"}
    assert feed("?status=stock_review") == {b: "stock_changed"}
    saved = accepted(
        submit(client, path2, again(client, path2, client.get(path2).json()))
    )
    assert feed("?status=stock_review") == {}
    result = client.post(
        "/returns",
        version=saved["current_ledger_revision"],
        json=returning(batch["lines"][0], 3),
    )
    assert result.status_code == 201
    assert feed("?status=stock_review") == {a: "return_conflict", b: "return_conflict"}
    assert reverse(client, path2, client.get(path2).json()).status_code == 200
    assert feed() == {a: None, b: "stock_changed"}
    again(client, path2, client.get(path2).json())
    assert feed("?status=stock_review") == {}
    three_way(client, book({"K2": 5, "N2": "26000.00"}))
    assert feed("?status=stock_review") == {a: "order_changed", b: "order_changed"}


def test_receipt_times_preserved_in_snapshot_and_export(client):
    order = three_way(client)
    later = receive(client, "LATE", 5, edits={"D2": "2026-03-10T09:00:00Z"})
    early = receive(client, "EARLY", 5, edits={"D2": "2026-03-10T01:05:00+05:30"})
    assert early["time_precision"] == "instant"
    assert early["receipt_date"] == "2026-03-10"
    assert early["received_at"] == "2026-03-09T19:35:00+00:00"
    assert early["source_timezone"] == "+05:30"
    lots = balance(client, order)["lines"][0]["lots"]
    assert [lot["receipt_id"] for lot in lots] == [
        early["receipt_id"],
        later["receipt_id"],
    ]
    _, view = linked(client, "invoice-a.pdf", order)
    doc, wb, _ = report(client, view)
    for result in (view, doc):
        header = result["inventory"]["receipts"][0]
        for key in ("time_precision", "receipt_date", "received_at", "source_timezone"):
            assert header[key] == early[key]
    assert [cell.value for cell in wb["Партии"][3]][-3:] == [
        early["received_at"],
        "Точное время",
        "+05:30",
    ]
