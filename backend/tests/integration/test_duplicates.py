from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from tests.integration.test_orders import commit, preview
from tests.integration.test_pipeline import linked, process
from tests.support.assets import ORDER_ROW, SAMPLES, book
from tests.support.case_loader import load_cases


def findings(view):
    return {f["code"] for f in view["check"]["findings"]}


def edit(client, view, key, value):
    field = next(f for f in view["fields"] if f["field_type"] == key)
    response = client.post(
        "/invoices/" + view["invoice_id"] + "/fields/" + field["id"] + "/correct",
        version=view["revision"],
        json={"value": value, "reason": "По исходному счёту"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def duplicate(client, label="copy"):
    return process(
        client,
        label + ".pdf",
        (SAMPLES / "invoice-a.pdf").read_bytes() + b"\n% " + label.encode() + b"\n",
    )


def resolution(view, original, action="link"):
    return {
        "other_invoice_id": original["invoice_id"],
        "other_revision": original["revision"],
        "action": action,
        "reason": "Сверены оригиналы",
        "confirmed": True,
    }


def repeated_order(client):
    content = book(extra=ORDER_ROW)
    assert preview(client, content).status_code == 422
    response = client.post(
        "/imports/orders/preview?keep_repeated=true",
        files={"file": ("order.xlsx", content)},
    )
    assert response.status_code == 201, response.text
    staged = response.json()
    assert staged["repeated_skus"] == ["D-10"]
    assert commit(client, staged, mode="three_way").status_code == 422
    saved = commit(client, staged, version=staged["revision"] or None)
    assert saved.status_code == 201, saved.text
    order = saved.json()
    assert len({line["line_id"] for line in order["lines"]}) == 2
    return order


def pair(view, index=0):
    return {
        "order_version_id": view["order"]["version_id"],
        "order_line_id": view["order"]["lines"][index]["line_id"],
        "confirmed": True,
        "reason": "Сверены спецификация и оригинал",
    }


def test_business_duplicate(client):
    cases = {c.id: c for c in load_cases() if c.id in {"T21", "T22", "T18"}}
    original_path, original = linked(client, "invoice-a.pdf")
    same = client.post(
        "/invoices",
        files={"files": ("renamed.pdf", (SAMPLES / "invoice-a.pdf").read_bytes())},
    ).json()["items"][0]
    assert same["existing"] and same["invoice_id"] == original["invoice_id"]
    assert (same["revision"] == original["revision"]) == cases["T22"].expect[
        "same_revision"
    ]
    assert original["check"]["check_status"] == cases["T22"].expect["check_status"]
    path, copy = duplicate(client)
    assert copy["check"]["check_status"] == cases["T21"].expect["check_status"]
    assert set(cases["T21"].expect["must_have"]) <= findings(copy)
    assert copy["check"]["amounts"] is None and not copy["check"]["accept_allowed"]
    assert copy["duplicates"][0]["invoice_id"] == original["invoice_id"]
    assert copy["duplicates"][0]["filename"] == "invoice-a.pdf"
    body = resolution(copy, original)
    url = path + "/resolve-duplicate"
    for patch, status in [
        ({"confirmed": False}, 422),
        ({"reason": " "}, 422),
        ({"other_revision": 9}, 409),
        ({"other_invoice_id": str(uuid4())}, 409),
    ]:
        res = client.post(url, json={**body, **patch}, version=copy["revision"])
        assert res.status_code == status, res.text
    saved = client.post(url, json=body, version=copy["revision"], key="first")
    assert saved.status_code == 200, saved.text
    assert (
        client.post(url, json=body, version=copy["revision"], key="first").json()
        == saved.json()
    )
    closed = client.get(path).json()
    assert closed == saved.json() and closed["closed_as"] == "duplicate"
    assert closed["canonical_id"] == original["invoice_id"] and closed[
        "allowed_actions"
    ] == ["export"]
    assert (
        client.post(path + "/recheck", json={}, version=closed["revision"]).status_code
        == 409
    )
    assert client.get(original_path).json()["check"]["id"] == original["check"]["id"]
    assert (
        client.get(path + "/history").json()["items"][0]["command"]
        == "resolve_duplicate"
    )
    # T18 uses two identical rows on the order side.
    repeated = repeated_order(client)
    assert repeated["total"] == cases["T18"].input["order"]["total"]
    repeated_bill = client.post(
        original_path + "/link-order",
        json={"order_version_id": repeated["version_id"]},
        version=original["revision"],
    ).json()
    assert findings(repeated_bill) == set(cases["T18"].expect["must_have"])
    assert repeated_bill["check"]["amounts"] is None
    line = repeated_bill["invoice"]["lines"][0]["line_id"]
    command = original_path + "/lines/" + line + "/link"
    link = pair(repeated_bill, 1)
    resolved = client.post(command, json=link, version=repeated_bill["revision"])
    assert resolved.status_code == 200, resolved.text
    manual = resolved.json()
    assert manual["manual_links"] == {line: link["order_line_id"]}
    assert findings(manual) == {"ORDER_LINE_MISSING"}
    assert manual["check"]["pairs"][0]["order_line_id"] == link["order_line_id"]
    event = client.get(original_path + "/history").json()["items"][0]
    assert event["command"] == "link_line" and event["reason"] == link["reason"]
    assert event["details"]["order_version_id"] == link["order_version_id"]
    unlinked = client.post(
        command, json={**link, "order_line_id": None}, version=manual["revision"]
    ).json()
    assert not unlinked["manual_links"] and "SKU_AMBIGUOUS" in findings(unlinked)


def test_replacement_retains_checks_and_originals(client):
    path, original = linked(client, "invoice-a.pdf")
    other, new = linked(client, "invoice-c.pdf", order=original["order"])
    assert "POSSIBLE_DUPLICATE" in findings(
        new
    )  # same full two-way order, even a different number
    new = edit(client, new, "number", "147")
    assert "POSSIBLE_DUPLICATE" in findings(new)
    assert new["invoice"]["total"] != "52000.00"
    body = resolution(new, original, "replace")
    res = client.post(other + "/resolve-duplicate", json=body, version=new["revision"])
    assert res.status_code == 200, res.text
    current = res.json()
    assert (
        current["edition"] == 2
        and current["previous_invoice_id"] == original["invoice_id"]
    )
    assert findings(current) == {"PRICE_MISMATCH"}
    assert (
        current["check"]["decision_status"] == "pending"
        and current["check"]["amounts"]["total_delta"] == "5000.00"
    )
    old = client.get(path).json()
    assert old["closed_as"] == "replaced" and old["check"]["freshness"] == "superseded"
    assert old["allowed_actions"] == ["export"]
    assert (
        client.get("/checks/" + original["check"]["id"]).json()["check"][
            "accept_allowed"
        ]
        is False
    )
    assert (
        client.get(
            path + "/versions/" + original["document_version_id"] + "/original"
        ).content
        == (SAMPLES / "invoice-a.pdf").read_bytes()
    )
    assert (
        client.get(other + "/history").json()["items"][0]["details"]["other_invoice_id"]
        == original["invoice_id"]
    )
    _, third = duplicate(client, "third")
    assert third["duplicates"][0]["invoice_id"] == new["invoice_id"]


def test_keys_preserve_leading_zero_and_check_again_after_change(client):
    _, a = linked(client, "invoice-a.pdf")
    url, b = duplicate(client)
    b = edit(client, b, "number", "0147")
    assert "POSSIBLE_DUPLICATE" not in findings(b)
    b = edit(client, b, "number", "147")
    assert "POSSIBLE_DUPLICATE" in findings(b)
    a = edit(client, a, "date", "2026-03-11")
    stale = client.post(
        url + "/resolve-duplicate", json=resolution(b, a), version=b["revision"]
    )
    assert stale.status_code == 409
    new = client.post(url + "/recheck", json={}, version=b["revision"]).json()
    assert "POSSIBLE_DUPLICATE" not in findings(new)
    assert new["revision"] > b["revision"]


def test_manual_pair_requires_confirmation_and_compatible_units(client):
    path, data = linked(client, "invoice-c.pdf")
    data = edit(client, data, "sku", "D-10-A")
    assert findings(data) == {"SKU_NOT_FOUND"}
    line = data["invoice"]["lines"][0]["line_id"]
    url = path + "/lines/" + line + "/link"
    body = pair(data)
    for patch, status in [
        ({"confirmed": False}, 422),
        ({"reason": ""}, 422),
        ({"order_version_id": str(uuid4())}, 409),
        ({"order_line_id": str(uuid4())}, 404),
    ]:
        res = client.post(url, json={**body, **patch}, version=data["revision"])
        assert res.status_code == status, res.text

    def send(key):
        return client.post(url, json=body, version=data["revision"], key=key)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(send, ["one", "two"]))
    assert sorted(r.status_code for r in results) == [200, 409]
    linked_view = client.get(path).json()
    assert findings(linked_view) == {"PRICE_MISMATCH"}
    unit = edit(client, linked_view, "unit", "упак")
    assert not unit["manual_links"]
    blocked = client.post(url, json=body, version=unit["revision"])
    assert (
        blocked.status_code == 422
        and blocked.json()["error"]["code"] == "UNIT_MISMATCH"
    )
    assert client.get(path).json()["check"]["amounts"] is None


def test_disputed_copy_after_other_invoice_changed_gets_one_new_revision(client):
    _, original = linked(client, "invoice-a.pdf")
    url, candidate = duplicate(client)
    assert "POSSIBLE_DUPLICATE" in findings(candidate)
    disputed = client.post(
        url + "/decisions",
        version=candidate["revision"],
        json={
            "check_id": candidate["check"]["id"],
            "decision": "disputed",
            "reason": "Проверить реквизиты",
        },
    )
    assert disputed.status_code == 200, disputed.text
    before = disputed.json()
    edit(client, original, "date", "2026-03-11")
    fresh = client.post(url + "/recheck", version=before["revision"], json={})
    assert fresh.status_code == 200, fresh.text
    view = fresh.json()
    assert "POSSIBLE_DUPLICATE" not in findings(view)
    assert view["revision"] == before["revision"] + 1
    assert view["check"]["input_versions"]["invoice_revision"] == view["revision"]
    assert (
        client.post(url + "/recheck", version=before["revision"], json={}).status_code
        == 409
    )
    assert (
        client.post(url + "/recheck", version=view["revision"], json={}).json() == view
    )
    saved = client.get("/checks/" + before["check"]["id"]).json()
    assert saved["check"]["decision_status"] == "disputed"
    assert "POSSIBLE_DUPLICATE" in findings(saved)
