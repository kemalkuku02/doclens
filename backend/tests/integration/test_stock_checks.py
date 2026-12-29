from copy import deepcopy
from datetime import datetime

import pytest

from doclens.storage.backup import replay
from tests.integration.test_decisions import accept
from tests.integration.test_pipeline import linked
from tests.integration.test_receipts import (
    balance,
    error,
    receive,
    returning,
    three_way,
)
from tests.support.assets import book


def again(client, path, view, **changes):
    result = client.post(path + "/recheck", version=view["revision"], json=changes)
    assert result.status_code == 200, result.text
    return result.json()


def test_link_and_recheck_stock_pin_prices_and_quantities(client):
    order = three_way(client)
    path, initial = linked(client, order=order)
    check = initial["check"]
    assert check["mode"] == "three_way"
    assert check["amounts"] is None and not check["accept_allowed"]
    assert "RECEIPT_MISSING" in {f["code"] for f in check["findings"]}
    assert check["stock"][0]["receipt_available"] is None
    r = receive(client)
    stale = client.get(path).json()
    assert stale["check"]["freshness"] == "stale"
    assert stale["check"]["id"] == check["id"] and "recheck" in stale["allowed_actions"]
    view = again(client, path, initial)
    assert view["revision"] == initial["revision"] + 1
    assert again(client, path, view) == view
    c = view["check"]
    assert c["input_versions"]["ledger_revision"] == 2
    assert c["input_versions"]["receipts"] == [r["source_version_id"]]
    assert (
        c["source_hashes"]["receipts"][0]
        == balance(client, order)["lines"][0]["lots"][0]["source_hash"]
    )
    assert c["amounts"] == {
        "price_delta": "4000.00",
        "quantity_delta": "11400.00",
        "total_delta": "15400.00",
    }
    assert c["pairs"][0]["covered"] == 8 and not c["accept_allowed"]
    assert c["allocation_plan"] == [] and "receipts" in c["performed"]
    assert (
        c["stock"][0]["lots"][0]["receipt_line_id"] == r["lines"][0]["receipt_line_id"]
    )
    assert client.get("/checks/" + c["id"]).json() == view
    replay(view)
    corrupted = deepcopy(view)
    corrupted["inventory"]["receipts"][0]["lines"][0]["qty"] += 1
    with pytest.raises(ValueError):
        replay(corrupted)
    second = receive(client, "GR-B", 2)
    full = again(client, path, view)
    assert full["check"]["amounts"]["total_delta"] == "5000.00"
    plan = full["check"]["allocation_plan"]
    assert {p["receipt_line_id"]: p["qty"] for p in plan} == {
        r["lines"][0]["receipt_line_id"]: 8,
        second["lines"][0]["receipt_line_id"]: 2,
    }
    assert balance(client, order)["lines"][0]["allocated_qty"] == 0
    archived = client.get("/checks/" + c["id"]).json()
    assert (
        archived["check"]["freshness"] == "superseded"
        and archived["check"]["amounts"] == c["amounts"]
    )
    replay(archived)
    old = balance(client, order)
    lot = r["lines"][0]
    assert (
        client.post(
            "/returns", version=old["ledger_revision"], json=returning(lot, 3)
        ).status_code
        == 201
    )
    after = again(client, path, full)
    assert after["check"]["stock"][0]["receipt_available"] == 7
    assert after["check"]["amounts"]["total_delta"] == "20600.00"
    assert not after["check"]["allocation_plan"]
    replay(after)
    unlinked = client.post(
        path + "/link-order", version=after["revision"], json={"order_version_id": None}
    ).json()
    assert unlinked["order"] is None and "inventory" not in unlinked
    assert "stock" not in unlinked["check"]


def test_past_cutoff_is_detached_and_cannot_drive_a_decision(client):
    order = three_way(client)
    path, first = linked(client, "invoice-a.pdf", order)
    receipt = receive(client, qty=10)
    moment = receipt["posted_at"]
    assert (
        client.post(
            "/returns", version=2, json=returning(receipt["lines"][0], 2)
        ).status_code
        == 201
    )
    now = again(client, path, first)
    assert now["check"]["amounts"]["total_delta"] == "10400.00"
    past = again(client, path, now, as_of=moment)
    assert past["check"]["historical"] is True
    assert past["allowed_actions"] == ["export"]
    assert not past["check"]["accept_allowed"]
    assert past["check"]["check_status"] == "matched"
    assert past["check"]["input_versions"]["ledger_revision"] == 2
    assert past["check"]["stock"][0]["receipt_available"] == 10
    assert datetime.fromisoformat(past["check"]["as_of"]) == datetime.fromisoformat(
        moment
    )
    assert past == again(client, path, now, as_of=moment)
    assert client.get(path).json() == now
    assert client.get("/checks/" + past["check"]["id"]).json() == past
    report = client.get("/checks/" + past["check"]["id"] + "/export?format=json")
    assert (
        report.status_code == 200 and report.json()["amounts"]["total_delta"] == "0.00"
    )
    error(
        client.post(path + "/decisions", version=now["revision"], json=accept(past)),
        409,
        "VERSION_CONFLICT",
    )
    assert client.get(path).json() == now
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM checks WHERE historical") == 1
        assert u.scalar("SELECT count(*) FROM decisions") == 0
    replay(past)
    error(
        client.post(
            path + "/recheck",
            version=now["revision"],
            json={"as_of": "2099-12-01T10:00:00Z"},
        ),
        422,
        "FUTURE_CUTOFF",
    )
    error(
        client.post(
            path + "/recheck", version=now["revision"], json={"mode": "two_way"}
        ),
        422,
        "MODE_MISMATCH",
    )
    assert client.get(path).json() == now


def test_current_and_past_versions_are_not_interchangeable(client):
    order = three_way(client)
    saved = receive(client)
    path, first = linked(client, "invoice-a.pdf", order)
    newer = three_way(client, book({"M2": "5000.00", "N2": "50000.00"}))
    assert "recheck" not in client.get(path).json()["allowed_actions"]
    error(
        client.post(path + "/recheck", version=first["revision"], json={}),
        409,
        "STALE_ORDER",
    )
    now = client.post(
        path + "/link-order",
        version=first["revision"],
        json={"order_version_id": newer["version_id"]},
    ).json()
    assert now["check"]["amounts"]["total_delta"] == "12000.00"
    error(
        client.post(
            path + "/recheck",
            version=now["revision"],
            json={"as_of": saved["posted_at"]},
        ),
        409,
        "STALE_ORDER",
    )
    assert client.get(path).json() == now


def test_historical_link_reads_the_matching_order_version_only(client):
    order = three_way(client)
    receipt = receive(client)
    newer = three_way(client, book({"M2": "5000.00", "N2": "50000.00"}))
    path, initial = linked(client, "invoice-a.pdf", newer)
    earlier = {
        "order_version_id": order["version_id"],
        "mode": "three_way",
        "as_of": receipt["posted_at"],
    }
    past = client.post(path + "/link-order", version=initial["revision"], json=earlier)
    assert past.status_code == 200, past.text
    result = past.json()
    assert result["revision"] == initial["revision"] and result["allowed_actions"] == [
        "export"
    ]
    assert result["order"]["version_id"] == order["version_id"]
    assert result["check"]["amounts"]["total_delta"] == "10400.00"
    assert client.get(path).json() == initial
    assert client.get("/checks/" + result["check"]["id"]).json() == result
    for changes in ({"as_of": None}, {"order_version_id": newer["version_id"]}):
        error(
            client.post(
                path + "/link-order",
                version=initial["revision"],
                json={**earlier, **changes},
            ),
            409,
            "STALE_ORDER",
        )
    assert client.get(path).json() == initial
