"""Exercise the acceptance guard independently of engine confidence."""

from doclens.application import raster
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
