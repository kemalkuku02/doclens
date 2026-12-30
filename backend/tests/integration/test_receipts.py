from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy.exc import DBAPIError

from doclens.application.commands import Command
from tests.integration.test_decisions import accept
from tests.integration.test_orders import commit, preview
from tests.integration.test_pipeline import linked
from tests.support.api import Client
from tests.support.assets import ORDER_ROW, RECEIPT_HEADER, SAMPLES, book
from tests.support.assets import receipt_book as sheet
from tests.support.case_loader import load_cases


def three_way(client, content=None):
    staged = preview(client, content).json()
    response = commit(
        client, staged, mode="three_way", version=staged["revision"] or None
    )
    assert response.status_code == 201, response.text
    return response.json()


def stage(client, data=None, order=None, **kwargs):
    path = "/imports/receipts/preview"
    if order:
        path += "?order_id=" + order["order_id"]
    return client.post(
        path, files={"file": ("warehouse.xlsx", data or sheet())}, **kwargs
    )


def post_receipt(client, p, **kwargs):
    return client.post(
        "/imports/" + p["preview_id"] + "/commit",
        version=p["revision"],
        json={"kind": "receipts"},
        **kwargs,
    )


def receive(client, number="GR-8", qty=8, **kwargs):
    p = stage(client, sheet(number, qty, **kwargs))
    assert p.status_code == 201, p.text
    response = post_receipt(client, p.json())
    assert response.status_code == 201, response.text
    return response.json()


def balance(client, order, at=None):
    path = "/orders/" + order["order_id"] + "/balance"
    r = client.get(path, params={"as_of": at} if at else {})
    assert r.status_code == 200, r.text
    v = r.json()
    assert r.headers["ETag"] == '"' + str(v["ledger_revision"]) + '"'
    return v


def returning(lot, qty=3, number="V-01", **kwargs):
    return {
        "receipt_line_id": lot["receipt_line_id"],
        "qty": qty,
        "return_number": number,
        "returned_at": "2026-03-12T10:00:00+03:00",
        "reason": "Возврат поставщику",
        **kwargs,
    }


def test_import_gr8(client):
    order = three_way(client)
    before = balance(client, order)
    assert before["ledger_revision"] == order["ledger_revision"] == 1
    assert before["lines"][0]["receipt_available"] is None
    data = (SAMPLES / "receipt-8.xlsx").read_bytes()
    staged = stage(client, data, order, key="preview-1")
    assert staged.status_code == 201, staged.text
    p = staged.json()
    assert stage(client, data, order, key="preview-1").json() == p
    assert p["kind"] == "receipts" and p["receipt_number"] == "GR-8"
    assert p["order_version_id"] == order["version_id"] and p["row_count"] == 1
    assert p["time_precision"] == "day" and p["receipt_date"] == "2026-03-11"
    assert datetime.fromisoformat(p["received_at"]) == datetime(
        2026, 3, 10, 21, tzinfo=UTC
    )
    assert p["source_timezone"] == "Europe/Moscow"
    assert p["lines"][0]["order_line_id"] == order["lines"][0]["line_id"]
    assert balance(client, order)["lines"][0]["received_qty"] == 0
    assert (
        client.post(
            "/imports/" + p["preview_id"] + "/commit", json={"kind": "receipts"}
        ).status_code
        == 428
    )
    result = post_receipt(client, p, key="save-gr8")
    assert result.status_code == 201, result.text
    record = result.json()
    assert post_receipt(client, p, key="save-gr8").json() == record
    assert record["ledger_revision"] == 2
    assert record["lines"][0]["qty"] == 8 and record["lines"][0]["source_row"] == 2
    assert client.get("/receipts/" + record["receipt_id"] + "/original").content == data
    duplicate = stage(client, data)
    assert (
        duplicate.status_code == 409
        and duplicate.json()["error"]["code"] == "DUPLICATE_RECEIPT"
    )
    assert stage(client, sheet(qty=7)).status_code == 409
    current = balance(client, order)
    assert current["ledger_revision"] == 2
    (line,) = current["lines"]
    assert line["order_available"] == 10 and line["receipt_available"] == 8
    assert (
        len(line["lots"]) == 1
        and line["lots"][0]["receipt_line_id"] == record["lines"][0]["receipt_line_id"]
    )
    assert balance(client, order, p["as_of"])["lines"][0]["receipt_available"] is None
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM receipts") == 1
        assert u.scalar("SELECT sum(qty) FROM receipt_lines") == 8
        assert (
            u.scalar("SELECT count(*) FROM audit_events WHERE command='receipt.import'")
            == 1
        )


def test_prepaid_r12_and_unknown_cannot_open_three_way(client):
    p = preview(client).json()
    route = "/imports/" + p["preview_id"] + "/commit"
    case = next(c for c in load_cases() if c.id == "R12")
    for basis in [case.input["order"]["payment_basis"], "unknown", None]:
        payload = {"mode": "three_way"}
        if basis:
            payload["payment_basis"] = basis
        res = client.post(route, json=payload)
        assert res.status_code == 422
        assert res.json()["error"]["code"] == "UNSUPPORTED_TERMS"
    order = commit(client, p).json()
    assert order["mode"] == "two_way"
    assert stage(client).status_code == 409


def error(response, status, code):
    assert response.status_code == status, response.text
    data = response.json()["error"]
    assert data["code"] == code, response.text
    return data.get("details", {})


def test_wrong_sku_rejects_all_lines_and_template(client):
    template = client.get("/imports/receipts/template")
    wb = load_workbook(BytesIO(template.content))
    ws = wb["Receipt"]
    assert [c.value for c in ws[1]] == RECEIPT_HEADER and ws.max_row == 1
    order = three_way(client)
    data = sheet(extra=[["S1", "42", "GR-8", "2026-03-11", "OTHER", 1, "шт"]])
    assert error(stage(client, data), 422, "UNKNOWN_SKU")["cell"] == "E3"
    for edits, code in [
        ({"A2": "S2"}, "WRONG_ORDER"),
        ({"B2": "042"}, "WRONG_ORDER"),
        ({"E2": "d-10"}, "UNKNOWN_SKU"),
        ({"D2": "2099-01-01"}, "FUTURE_RECEIPT"),
        ({"D2": "2099-01-01T01:00:00Z"}, "FUTURE_RECEIPT"),
        ({"D2": "2026-03-11T01:00:00"}, "INVALID_CELL"),
    ]:
        error(stage(client, sheet(edits=edits)), 422, code)
    error(stage(client, order={"order_id": str(uuid4())}), 422, "WRONG_ORDER")
    assert balance(client, order)["ledger_revision"] == 1
    with client.db.open_uow(client.db.workspace_id) as u:
        assert not u.scalar(
            "SELECT count(*) FROM import_previews WHERE kind='receipts'"
        )
        assert not u.scalar("SELECT count(*) FROM receipt_lines")
    assert receive(client)["ledger_revision"] == 2


def test_separate_preview_kinds_and_expiry(client):
    order = three_way(client)
    receipt = stage(client).json()
    error(commit(client, receipt, version=1), 404, "NOT_FOUND")
    other = preview(client).json()
    error(post_receipt(client, other), 404, "NOT_FOUND")
    with client.db.open_uow(client.db.workspace_id) as u:
        u.execute(
            "UPDATE import_previews SET expires_at=now()-interval '1 minute' WHERE kind='receipts'"
        )
    error(post_receipt(client, receipt), 409, "PREVIEW_EXPIRED")
    assert balance(client, order)["ledger_revision"] == 1


def test_receipt_source_tamper(client):
    order = three_way(client)
    p = stage(client).json()
    with client.db.open_uow(client.db.workspace_id) as u:
        key = u.scalar("""SELECT b.storage_key FROM blobs b JOIN import_previews p ON p.blob_id=b.id
                         WHERE p.kind='receipts' AND p.workspace_id=:ws""")
    (client.db.settings.data_dir / "blobs" / str(key)).write_bytes(
        b"synthetic test change"
    )
    error(post_receipt(client, p), 409, "SOURCE_CHANGED")
    assert balance(client, order)["ledger_revision"] == 1


def test_return_only_its_lot_and_reconstruct_cutoffs(client):
    order = three_way(client)
    r = receive(client)
    second = receive(client, "A", 2, edits={"D2": "2026-03-10"})
    before = balance(client, order)
    first, lot = before["lines"][0]["lots"]
    assert (
        first["receipt_id"] == second["receipt_id"]
        and lot["receipt_id"] == r["receipt_id"]
    )
    assert before["ledger_revision"] == 3
    data = returning(lot)
    error(client.post("/returns", json=data), 428, "REVISION_REQUIRED")
    error(client.post("/returns", version=2, json=data), 409, "STALE_ALLOCATION")
    saved = client.post("/returns", version=3, json=data, key="ret")
    assert saved.status_code == 201, saved.text
    assert saved.headers["ETag"] == '"4"'
    assert (
        client.post("/returns", version=3, json=data, key="ret").json() == saved.json()
    )
    error(
        client.post("/returns", version=3, json=returning(lot, 2), key="ret"),
        409,
        "IDEMPOTENCY_CONFLICT",
    )
    error(client.post("/returns", version=4, json=data), 409, "DUPLICATE_RETURN")
    error(
        client.post("/returns", version=4, json=returning(lot, 6, "V-02")),
        422,
        "RETURN_EXCEEDS_RECEIPT",
    )
    now = balance(client, order)
    line = now["lines"][0]
    assert (line["received_qty"], line["returned_qty"], line["receipt_available"]) == (
        10,
        3,
        7,
    )
    assert line["lots"][0] == first and line["lots"][1]["returns"] == [saved.json()]
    assert balance(client, order, before["as_of"]) == {**before, "historical": True}
    cutoff = datetime.fromisoformat(saved.json()["posted_at"])
    assert balance(client, order, cutoff.isoformat())["lines"] == now["lines"]
    assert (
        balance(client, order, (cutoff - timedelta(microseconds=1)).isoformat())[
            "lines"
        ]
        == before["lines"]
    )
    assert (
        client.post("/returns", version=4, json=returning(lot, 5, "V-02")).status_code
        == 201
    )
    assert (
        client.post("/returns", version=5, json=returning(first, 2, "V-03")).status_code
        == 201
    )
    assert balance(client, order)["lines"][0]["receipt_available"] == 0
    with client.db.open_uow(client.db.workspace_id) as u:
        assert (
            u.scalar("SELECT count(*) FROM audit_events WHERE command='receipt.return'")
            == 3
        )
    for table in ("receipts", "receipt_lines", "returns", "stock_events"):
        with pytest.raises(DBAPIError), client.db.open_uow(client.db.workspace_id) as u:
            u.execute(f"DELETE FROM {table} WHERE workspace_id=:ws")


def test_invalid_return_and_cutoff(client):
    order = three_way(client)
    lot = receive(client)["lines"][0]
    for changes in [
        {"qty": 0},
        {"qty": True},
        {"qty": 1.5},
        {"qty": "1"},
        {"qty": 9},
        {"returned_at": 12345},
        {"returned_at": "2026-03-12T10:00"},
        {"returned_at": "2026-03-10T20:59:59Z"},
        {"returned_at": "2099-10-10T10:00Z"},
        {"reason": "   "},
        {"number": " "},
        {"available": 999},
    ]:
        res = client.post("/returns", version=2, json=returning(lot, **changes))
        assert res.status_code == 422, (changes, res.text)
    error(
        client.post(
            "/returns", version=2, json=returning(lot, receipt_line_id=str(uuid4()))
        ),
        404,
        "NOT_FOUND",
    )
    for value, expected in [
        ("2026-03-10", 422),
        ("2026-03-10T20:00:00", 422),
        ("2100-01-01T10:00:00Z", 422),
        ("2020-01-01T00:00:00Z", 404),
    ]:
        assert (
            client.get(
                "/orders/" + order["order_id"] + "/balance", params={"as_of": value}
            ).status_code
            == expected
        )
    assert balance(client, order)["ledger_revision"] == 2


def race(client, fn):
    participants = [client, Client(client.db)]
    barrier = Barrier(2, timeout=10)

    def run(i):
        barrier.wait()
        return fn(participants[i], i)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(run, [0, 1]))
    return sorted(results, key=lambda r: r.status_code)


def test_concurrent_receipt_and_return(client):
    order = three_way(client)
    items = [stage(client).json(), stage(client).json()]
    saved, rejected = race(client, lambda c, i: post_receipt(c, items[i]))
    assert saved.status_code == 201
    error(rejected, 409, "DUPLICATE_RECEIPT")
    lot = saved.json()["lines"][0]
    saved, rejected = race(
        client,
        lambda c, i: c.post(
            "/returns", version=2, json=returning(lot, 6, "V-" + str(i))
        ),
    )
    assert saved.status_code == 201
    error(rejected, 409, "STALE_ALLOCATION")
    after = balance(client, order)
    assert after["ledger_revision"] == 3 and after["lines"][0]["receipt_available"] == 2


def test_abort_before_audit_does_not_move_stock(client, monkeypatch):
    order = three_way(client)
    p = stage(client).json()

    def abort(*args, **kwargs):
        raise RuntimeError("no audit")

    with monkeypatch.context() as m:
        m.setattr(Command, "audit", abort)
        with pytest.raises(RuntimeError, match="no audit"):
            post_receipt(client, p, key="retry")
    assert balance(client, order)["ledger_revision"] == 1
    lot = post_receipt(client, p, key="retry").json()["lines"][0]
    with monkeypatch.context() as m:
        m.setattr(Command, "audit", abort)
        with pytest.raises(RuntimeError, match="no audit"):
            client.post("/returns", version=2, json=returning(lot), key="retry2")
    before = balance(client, order)
    assert (
        before["ledger_revision"] == 2 and before["lines"][0]["receipt_available"] == 8
    )
    assert (
        client.post(
            "/returns", version=2, json=returning(lot), key="retry2"
        ).status_code
        == 201
    )


def test_order_edits_and_stale_previews_keep_stable_lots(client):
    order = three_way(client)
    p = stage(client).json()
    receive(client, "B")
    error(post_receipt(client, p), 409, "STALE_ALLOCATION")
    p = stage(client).json()
    before = balance(client, order)
    invalid = preview(client, book({"I2": "RENAMED"})).json()
    error(commit(client, invalid, "three_way", version=1), 409, "RECEIPTED_LINE")
    updated = three_way(client, book({"K2": 7, "N2": "36400.00"}))
    assert updated["revision"] == 2 and updated["ledger_revision"] == 3
    error(post_receipt(client, p), 409, "VERSION_CONFLICT")
    assert (
        client.post(
            "/imports/" + p["preview_id"] + "/commit",
            version=2,
            json={"kind": "receipts"},
        ).status_code
        == 409
    )
    line = balance(client, order)["lines"][0]
    assert (line["order_available"], line["receipt_available"]) == (7, 8)
    assert line["order_line_id"] == before["lines"][0]["order_line_id"]
    assert line["lots"] == before["lines"][0]["lots"]
    assert balance(client, order, before["as_of"]) == {**before, "historical": True}


def switch(client, order, key=None, **changes):
    return client.post(
        "/orders/" + order["order_id"] + "/mode",
        version=order["revision"],
        key=key,
        json={
            "mode": "three_way",
            "payment_basis": "on_receipt",
            "opening_balance_checked": True,
            "expected_ledger_revision": order["ledger_revision"],
            "reason": "Остаток без обязательств проверен",
            **changes,
        },
    )


def test_change_mode_requires_opening_review(client):
    order = commit(client, preview(client).json()).json()
    p = preview(client, book({"K2": 7, "N2": "36400.00"})).json()
    error(commit(client, p, "three_way", version=1), 409, "MODE_CHANGE_REQUIRED")
    error(
        switch(client, order, opening_balance_checked=False),
        422,
        "OPENING_REVIEW_REQUIRED",
    )
    error(switch(client, order, payment_basis="prepaid"), 422, "UNSUPPORTED_TERMS")
    error(switch(client, order, expected_ledger_revision=2), 409, "STALE_ALLOCATION")
    assert switch(client, order, reason=" ").status_code == 422
    before = balance(client, order)
    res = switch(client, order, key="review")
    assert res.status_code == 201, res.text
    changed = res.json()
    assert switch(client, order, key="review").json() == changed
    assert changed["version_no"] == 2 and changed["mode"] == "three_way"
    assert changed["source_version_id"] == order["source_version_id"]
    assert changed["lines"] == order["lines"]
    assert balance(client, order, before["as_of"])["mode"] == "two_way"
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM mode_reviews") == 1
    receive(client)
    error(
        switch(client, balance(client, order), mode="two_way"), 409, "WAREHOUSE_HISTORY"
    )


def test_active_obligations_require_named_reversal(client):
    order = commit(client, preview(client).json()).json()
    path, view = linked(client, order=order)
    accepted = client.post(
        path + "/decisions", version=view["revision"], json=accept(view)
    ).json()
    (obligation,) = balance(client, order)["active_obligations"]
    assert obligation["decision_id"] == accepted["decisions"][-1]["id"]
    error(switch(client, order), 409, "ACTIVE_OBLIGATIONS")
    body = {
        "decision_id": obligation["decision_id"],
        "reason": "Пересмотр до смены режима",
    }
    assert (
        client.post(
            path + "/reverse", version=accepted["revision"], json=body
        ).status_code
        == 200
    )
    assert balance(client, order)["active_obligations"] == []
    assert switch(client, order).status_code == 201


def test_no_repeated_keys_in_warehouse(client):
    p = preview(client, book({}, ORDER_ROW), params={"keep_repeated": True}).json()
    error(commit(client, p, "three_way"), 422, "AMBIGUOUS_RECEIPT")
    order = commit(client, p).json()
    error(switch(client, order), 422, "AMBIGUOUS_RECEIPT")


def test_calendar_boundaries(client):
    order = three_way(client)
    assert stage(client, sheet(edits={"D2": "0001-01-01"})).status_code == 422
    lot = receive(client)["lines"][0]
    for date in (
        "0001-01-01T00:00:00+03:00",
        "9999-12-31T23:59:59-05:00",
        "1701000000",
    ):
        assert (
            client.get(
                "/orders/" + order["order_id"] + "/balance", params={"as_of": date}
            ).status_code
            == 422
        )
        assert (
            client.post(
                "/returns", version=2, json=returning(lot, returned_at=date)
            ).status_code
            == 422
        )
    assert balance(client, order)["ledger_revision"] == 2
