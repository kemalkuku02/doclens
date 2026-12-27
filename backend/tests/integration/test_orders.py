import pytest

from tests.support.assets import ORDER_ROW, book, order_data

BASE = "/imports/orders/preview"


def preview(client, content=None, **kwargs):
    return client.post(
        BASE, files={"file": ("order.xlsx", content or order_data())}, **kwargs
    )


def commit(client, p, mode="two_way", **kwargs):
    return client.post(
        f"/imports/{p['preview_id']}/commit",
        json={"mode": mode, "payment_basis": "on_receipt"},
        **kwargs,
    )


def test_order_42(client):
    response = preview(client, key="X")
    assert response.status_code == 201, response.text
    data = response.json()
    assert data["supplier_id"] == "S1" and data["supplier_inn"] == "0000000000"
    (line,) = data["lines"]
    assert (line["sku"], line["qty"], line["price"]) == ("D-10", 10, "5200.00")
    assert client.get("/orders").json()["items"] == []
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM suppliers") == 0
    assert preview(client, key="X").json() == data
    order = commit(client, data, key="A")
    assert order.status_code == 201, order.text
    assert commit(client, data, key="A").json() == order.json()
    conflict = commit(client, data, key="A", mode="three_way")
    assert (
        conflict.status_code == 409
        and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    assert order.json()["version_no"] == 1
    assert len(client.get("/orders").json()["items"]) == 1
    assert (
        client.get("/orders/" + order.json()["order_id"]).json()["total"] == "52000.00"
    )


@pytest.mark.parametrize(
    "changes,extra,badcell",
    [
        ({"M2": "=1+1"}, None, "M2"),
        ({"A3": "S2"}, ORDER_ROW, "A3"),
        ({"L2": "кор"}, None, "L2"),
        ({"N2": "52001.00"}, None, "N2"),
        ({"K2": 10.2}, None, "K2"),
        ({"I2": "   "}, None, "I2"),
        ({"M2": 5200}, None, "M2"),
        ({"C2": 123}, None, "C2"),
        ({"I3": "D-10"}, ORDER_ROW, "I3"),
        ({"E2": "2026-02-29"}, None, "E2"),
        ({"A1": "number"}, None, "A1"),
    ],
)
def test_bad_row(client, changes, extra, badcell):
    response = preview(client, book(changes, extra))
    assert response.status_code == 422, response.text
    assert response.json()["error"]["details"]["cell"] == badcell
    assert not client.get("/orders").json()["items"]


def test_revisions(client):
    first = commit(client, preview(client).json()).json()
    new = preview(client, book({"M2": "5200.01", "N2": "52000.10"})).json()
    assert new["revision"] == 1
    assert commit(client, new).status_code == 428
    assert commit(client, new, version=2).status_code == 409
    updated = commit(client, new, version=1, key="v2")
    assert updated.status_code == 201 and updated.json()["version_no"] == 2
    assert commit(client, new, version=1, key="v2").json() == updated.json()
    assert first["lines"][0]["line_id"] == updated.json()["lines"][0]["line_id"]
    assert first["version_id"] != updated.json()["version_id"]
    assert (
        client.get("/orders/" + first["order_id"] + "?version=1").json()["total"]
        == "52000.00"
    )


def test_expired_preview(client):
    p = preview(client).json()
    with client.db.open_uow(client.db.workspace_id) as u:
        u.execute("UPDATE import_previews SET expires_at=now()-interval '1 minute'")
    assert commit(client, p).status_code == 409
    assert not client.get("/orders").json()["items"]


def test_tampered_preview(client):
    data = preview(client).json()
    with client.db.open_uow(client.db.workspace_id) as u:
        key = u.scalar("SELECT storage_key FROM blobs WHERE workspace_id=:ws")
    (client.db.settings.data_dir / "blobs" / str(key)).write_bytes(
        b"synthetic test change"
    )
    response = commit(client, data)
    assert (
        response.status_code == 409
        and response.json()["error"]["code"] == "SOURCE_CHANGED"
    )
    assert client.get("/orders").json()["items"] == []


def test_concurrent_confirmation(client):
    from concurrent.futures import ThreadPoolExecutor

    p = preview(client).json()
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda _: commit(client, p, key="concurrent"), range(2))
    assert a.status_code == b.status_code == 201
    assert a.json() == b.json()
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM order_versions") == 1
        assert (
            u.scalar("SELECT count(*) FROM audit_events WHERE command='order.import'")
            == 1
        )


def test_old_preview_after_new_import(client):
    old = preview(client).json()
    other = preview(client, book({"M2": "5300.00", "N2": "53000.00"})).json()
    assert commit(client, other).status_code == 201
    assert commit(client, old).status_code == 409
    updated = preview(client, book({"M2": "5400.00", "N2": "54000.00"})).json()
    assert commit(client, updated, mode="three_way", version=1).status_code == 409
    assert client.get("/orders").json()["items"][0]["total"] == "53000.00"


def test_empty_template_roundtrip(client):
    from io import BytesIO

    from openpyxl import load_workbook

    response = client.get("/imports/orders/template")
    assert response.status_code == 200
    wb = load_workbook(BytesIO(response.content))
    assert wb.sheetnames == ["Order"]
    assert wb.active.max_row == 1
    wb.active.append(ORDER_ROW)
    out = BytesIO()
    wb.save(out)
    assert preview(client, out.getvalue()).status_code == 201
