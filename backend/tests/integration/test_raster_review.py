"""Exercise the acceptance guard independently of engine confidence."""

import pytest

from doclens.application import decisions, raster
from doclens.jobs import handlers
from tests.integration.test_pipeline import linked


def install_mixed(monkeypatch):
    # Generate a deterministic mixed-source response with confidence 1.0.
    # The independent browser suite also runs the ONNX engine against real pixels.
    extract = handlers.parse_file

    def mixed(*args, **kwargs):
        raw = extract(*args, **kwargs)
        raw["pages"][0]["engine"] = "mixed"
        for f in raw["fields"]:
            if f["field_type"] not in {"price", "qty", "line_total", "total"}:
                continue
            f.update(engine="ocr", confidence=1.0)
            for box in f["evidence"]:
                box["engine"] = "ocr"
        return raw

    monkeypatch.setattr(handlers, "parse_file", mixed)


def test_review_even_when_confidence_is_high(client, monkeypatch):
    install_mixed(monkeypatch)
    route, data = linked(client)
    check = data["check"]
    assert check["check_status"] == "blocked"
    assert not check["accept_allowed"]
    critical = [f for f in data["fields"] if f["engine"] == "ocr"]
    assert len(critical) == 4
    mandatory = {m["field_id"] for m in data["review_queue"]["mandatory"]}
    for f in critical:
        assert "RASTER_REVIEW_REQUIRED" in f["reasons"]
        assert f["id"] in mandatory
        assert f["normalized_value"] == f["effective_value"]
    denied = client.post(
        route + "/decisions",
        version=data["revision"],
        json={"decision": "accepted", "check_id": check["id"]},
    )
    assert denied.status_code == 422
    for i, f in enumerate(critical):
        response = client.post(
            route + "/fields/" + f["id"] + "/confirm", version=data["revision"], json={}
        )
        assert response.status_code == 200, response.text
        data = response.json()
        assert data["check"]["decision_status"] == "pending"
        if i + 1 < len(critical):
            assert not data["check"]["accept_allowed"]
    assert data["check"]["check_status"] == "differences"
    assert data["check"]["amounts"]["total_delta"] == "5000.00"
    assert data["check"]["findings"][0]["code"] == "PRICE_MISMATCH"
    with client.db.open_uow(client.db.workspace_id) as u:
        stored = u.rows(
            """SELECT id, confidence, normalized_value,status,reasons,verification
               FROM field_values WHERE workspace_id=:ws AND run_id=:run AND engine='ocr'""",
            run=check["input_versions"]["run"],
        )
    expected = {f["id"]: f["normalized_value"] for f in critical}
    assert {str(f["id"]): f["normalized_value"] for f in stored} == expected
    for row in stored:
        assert row["confidence"] == 1 and row["status"] == "parsed"
        assert raster.REASON not in row["reasons"]
        assert row["verification"] == "confirmed"
    assert (
        client.get("/checks/" + check["id"]).json()["check"]["check_status"]
        == "blocked"
    )


def test_legacy_check_cannot_bypass_review(client, monkeypatch):
    install_mixed(monkeypatch)
    with monkeypatch.context() as m:
        m.setattr(raster, "needs_review", lambda f: False)
        route, old = linked(client, file="invoice-a.pdf")
        assert old["check"]["accept_allowed"] and "accept" in old["allowed_actions"]
    check_id = old["check"]["id"]
    for url in [route, "/checks/" + check_id]:
        current = client.get(url).json()
        assert not current["check"]["accept_allowed"], url
        assert "accept" not in current["allowed_actions"]
        assert any("заново" in diag for diag in current["diagnostics"])
    stale = client.post(
        route + "/decisions",
        version=old["revision"],
        json={"decision": "accepted", "check_id": check_id},
    )
    assert stale.status_code == 422
    updated = client.post(route + "/recheck", version=old["revision"], json={})
    assert updated.status_code == 200, updated.text
    new = updated.json()
    assert new["check"]["id"] != check_id
    assert new["check"]["check_status"] == "blocked"
    assert new["revision"] == old["revision"] + 1
    assert new["check"]["input_versions"]["raster_review"] == raster.VERSION
    assert (
        client.post(route + "/recheck", version=new["revision"], json={}).json()[
            "check"
        ]["id"]
        == new["check"]["id"]
    )
    stored = client.get("/checks/" + check_id).json()
    assert stored["check"]["freshness"] == "superseded"
    assert stored["check"]["check_status"] == "matched"
    assert stored["check"]["input_digest"] == old["check"]["input_digest"]


@pytest.mark.parametrize("event", ["accepted", "disputed"])
def test_old_decision_then_policy_update_has_a_unique_etag(client, monkeypatch, event):
    install_mixed(monkeypatch)
    with monkeypatch.context() as old_profile:
        old_profile.setattr(raster, "needs_review", lambda _: False)
        old_profile.setattr(decisions, "needs_review", lambda _: False)
        route, original = linked(client, file="invoice-a.pdf")
        check_id = original["check"]["id"]
        decided = client.post(
            route + "/decisions",
            version=original["revision"],
            json={
                "check_id": check_id,
                "decision": event,
                "reason": "Решение до обновления",
            },
        )
        assert decided.status_code == 200, decided.text
    latest = client.get(route).json()
    assert latest["check"]["decision_status"] == event
    if event == "accepted":
        assert (
            client.post(
                route + "/recheck", version=latest["revision"], json={}
            ).status_code
            == 409
        )
        reversed_check = client.post(
            route + "/reverse",
            version=latest["revision"],
            json={
                "decision_id": latest["decisions"][-1]["id"],
                "reason": "Заново прочитать оригинал",
            },
        )
        assert reversed_check.status_code == 200, reversed_check.text
        latest = reversed_check.json()
        assert not latest["check"]["accept_allowed"]
    revision = latest["revision"]
    response = client.post(route + "/recheck", version=revision, json={})
    assert response.status_code == 200, response.text
    current = response.json()
    assert current["check"]["id"] != check_id
    assert current["check"]["decision_status"] == "pending"
    assert current["check"]["check_status"] == "blocked"
    assert current["revision"] == revision + 1
    assert current["check"]["input_versions"]["invoice_revision"] == current["revision"]
    assert client.post(route + "/recheck", version=revision, json={}).status_code == 409
    repeat = client.post(route + "/recheck", version=current["revision"], json={})
    assert repeat.status_code == 200, repeat.text
    assert repeat.json() == current
    history = client.get("/checks/" + check_id).json()
    assert history["decisions"][0]["decision"] == event


def test_mixed_evidence_protects_the_amount_even_if_text_is_primary(
    client, monkeypatch
):
    extract = handlers.parse_file

    def overlaid(*args, **kwargs):
        raw = extract(*args, **kwargs)
        raw["pages"][0]["engine"] = "mixed"
        price = next(f for f in raw["fields"] if f["field_type"] == "price")
        price["evidence"] = [
            *price["evidence"],
            {**price["evidence"][0], "engine": "ocr"},
        ]
        return raw

    monkeypatch.setattr(handlers, "parse_file", overlaid)
    route, data = linked(client, file="invoice-a.pdf")
    f = next(f for f in data["fields"] if f["field_type"] == "price")
    assert f["engine"] == "text" and [b["engine"] for b in f["evidence"]] == [
        "text",
        "ocr",
    ]
    assert f["status"] == "uncertain" and raster.REASON in f["reasons"]
    assert not data["check"]["accept_allowed"]
    updated = client.post(
        route + "/fields/" + f["id"] + "/confirm", version=data["revision"], json={}
    )
    assert updated.status_code == 200, updated.text
    result = updated.json()
    assert result["check"]["check_status"] == "matched"
    assert result["check"]["decision_status"] == "pending"
    assert result["check"]["accept_allowed"]
