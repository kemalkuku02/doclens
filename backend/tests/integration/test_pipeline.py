from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image
from sqlalchemy.exc import DBAPIError

from doclens.jobs.handlers import process_invoice
from doclens.jobs.runner import run_once
from tests.integration.test_orders import commit, preview
from tests.support.api import Client, request
from tests.support.assets import SAMPLES


def import_order(client, data=None, **kw):
    response = commit(client, preview(client, data).json(), **kw)
    assert response.status_code == 201, response.text
    return response.json()


def process(client, file="invoice-c.pdf", content=None):
    uploaded = client.post(
        "/invoices", files={"files": (file, content or (SAMPLES / file).read_bytes())}
    )
    item = uploaded.json()["items"][0]
    path = "/invoices/" + item["invoice_id"]
    assert client.get(path).json()["check"] is None
    assert run_once(client.db, owner="pipeline", handler=process_invoice)
    job = client.get("/jobs/" + item["job_id"]).json()
    assert job["status"] == "ready", job
    response = client.get(path)
    assert response.status_code == 200, response.text
    data = response.json()
    assert response.headers["etag"] == f'"{data["revision"]}"'
    return path, data


def linked(client, file="invoice-c.pdf", order=None):
    order = order or import_order(client)
    path, initial = process(client, file)
    response = client.post(
        path + "/link-order",
        json={"order_version_id": order["version_id"]},
        version=initial["revision"],
    )
    assert response.status_code == 200, response.text
    return path, response.json()


@pytest.mark.parametrize(
    "file,status,delta",
    [("invoice-a.pdf", "matched", "0.00"), ("invoice-c.pdf", "differences", "5000.00")],
)
def test_real_text_path(client, file, status, delta):
    order = import_order(client)
    path, data = process(client, file)
    assert data["check"]["check_status"] == "not_run"
    assert data["processing_status"] == "ready" and data["check"]["amounts"] is None
    assert data["order"] is None and data["fields"] and data["pages"]
    supplier = client.get("/suppliers").json()["items"][0]
    body = {"order_version_id": order["version_id"], "supplier_id": supplier["id"]}
    link = path + "/link-order"
    response = client.post(link, json=body, version=data["revision"], key="choice")
    assert response.status_code == 200, response.text
    result = response.json()
    assert (
        client.post(link, json=body, version=data["revision"], key="choice").json()
        == result
    )
    assert client.post(link, json=body, version=data["revision"]).status_code == 409
    check = result["check"]
    assert check["check_status"] == status and check["amounts"]["total_delta"] == delta
    assert check["decision_status"] == "pending" and check["freshness"] == "current"
    assert result["revision"] == data["revision"] + 1
    assert result["order"]["version_id"] == order["version_id"]
    assert (
        check["input_digest"]
        and check["input_versions"]["order"] == order["version_id"]
    )
    price = next(f for f in data["fields"] if f["field_type"] == "price")
    if status == "differences":
        (finding,) = check["findings"]
        assert (
            finding["field_id"] == price["id"] and finding["code"] == "PRICE_MISMATCH"
        )
        assert finding["expected"] == "5200.00" and finding["actual"] == "5700.00"
        assert finding["evidence_refs"] == price["evidence"]
        assert finding["total_delta"] == delta
    restarted = Client(client.db)
    assert restarted.get(path).json() == result
    response = restarted.post(path + "/recheck", json={}, version=result["revision"])
    assert response.status_code == 200 and response.json() == result
    saved = restarted.get("/checks/" + data["check"]["id"]).json()
    assert saved["check"]["freshness"] == "superseded" and not saved["order"]
    base = path + "/versions/" + price["evidence"][0]["version_id"]
    page = base + "/pages/1"
    assert request(client.app, "GET", "/api/v1" + page).status_code == 401
    image = restarted.get(page)
    assert (
        image.headers["cache-control"] == "no-store"
        and image.headers["content-type"] == "image/png"
    )
    assert Image.open(BytesIO(image.content)).size == (
        result["pages"][0]["width"],
        result["pages"][0]["height"],
    )
    assert restarted.get(page).content == image.content
    assert restarted.get(base + "/pages/2").status_code == 404
    assert (
        restarted.get(path + "/versions/" + str(uuid4()) + "/pages/1").status_code
        == 404
    )
    source = client.get(base + "/original")
    assert (
        source.content == (SAMPLES / file).read_bytes()
        and "attachment" in source.headers["content-disposition"]
    )
    assert len(client.get(path + "/history").json()["items"]) >= 2
    assert client.get("/invoices").json()["items"][0]["check_status"] == status
    with client.db.open_uow(client.db.workspace_id) as u:
        for table, count in {
            "checks": 2,
            "pages": 1,
            "extraction_runs": 1,
            "field_values": len(data["fields"]),
            "invoice_lines": 1,
        }.items():
            assert u.scalar("SELECT count(*) FROM " + table) == count
    with pytest.raises(DBAPIError), client.db.open_uow(client.db.workspace_id) as u:
        u.execute("UPDATE checks SET snapshot='{}'")


def test_link_is_explicit_and_versioned(client):
    order = import_order(client)
    path, data = process(client)
    target = path + "/link-order"
    body = {"order_version_id": order["version_id"]}
    rev = data["revision"]
    assert client.post(target, json={}).status_code == 422
    assert client.post(target, json=body).status_code == 428
    assert (
        client.post(
            target, json={**body, "supplier_id": str(uuid4())}, version=rev
        ).status_code
        == 404
    )
    assert (
        client.post(target, json={**body, "mode": "three_way"}, version=rev).status_code
        == 422
    )
    view = client.post(target, json=body, version=rev).json()
    assert view["check"]["check_status"] == "differences"
    unlinked = client.post(
        target, json={"order_version_id": None}, version=view["revision"]
    ).json()
    assert unlinked["order"] is None and unlinked["check"]["check_status"] == "not_run"
    assert unlinked["check"]["id"] != data["check"]["id"]
    assert client.get("/invoices?limit=101").status_code == 422


def test_failed_save_is_atomic(client, monkeypatch):
    from doclens.application import checks
    from doclens.jobs.leases import JobQueue

    item = client.post(
        "/invoices",
        files={"files": ("original.pdf", (SAMPLES / "invoice-c.pdf").read_bytes())},
    ).json()["items"][0]
    queue = JobQueue(client.db)
    lease = queue.claim_job("source")

    def abort(*_):
        raise RuntimeError("interrupted")

    with monkeypatch.context() as patch:
        patch.setattr(checks, "store_snapshot", abort)
        with pytest.raises(RuntimeError, match="interrupted"):
            process_invoice(queue, lease)
    with client.db.open_uow(client.db.workspace_id) as u:
        for table in [
            "extraction_runs",
            "pages",
            "field_values",
            "checks",
            "job_attempts",
        ]:
            assert u.scalar("SELECT count(*) FROM " + table) == 0
    assert client.get("/jobs/" + item["job_id"]).json()["status"] == "processing"
    process_invoice(queue, lease)
    assert client.get("/jobs/" + item["job_id"]).json()["status"] == "ready"


def test_new_order_does_not_replace_pinned_input(client):
    from tests.support.assets import book

    path, data = linked(client)
    order = import_order(client, book({"M2": "5700.00", "N2": "57000.00"}), version=1)
    view = client.get(path).json()
    assert view["order"]["version_no"] == 1 and view["check"]["freshness"] == "stale"
    assert not view["check"]["accept_allowed"]
    assert (
        client.post(path + "/recheck", version=data["revision"], json={}).status_code
        == 409
    )
    updated = client.post(
        path + "/link-order",
        version=data["revision"],
        json={"order_version_id": order["version_id"]},
    ).json()
    assert updated["check"]["check_status"] == "matched"
    assert (
        client.get("/checks/" + data["check"]["id"]).json()["check"]["amounts"][
            "total_delta"
        ]
        == "5000.00"
    )


def test_feed_and_tamper_checks(client):
    order = import_order(client)
    path, view = linked(client, order=order)
    linked(client, "invoice-a.pdf", order)
    page = client.get("/invoices?limit=1").json()
    second = client.get("/invoices?limit=1&cursor=" + page["next_cursor"]).json()
    assert (
        second["items"][0]["invoice_id"] == view["invoice_id"]
        and second["next_cursor"] is None
    )
    for criteria in ("q=148", "status=differences", "question=PRICE_MISMATCH"):
        assert client.get("/invoices?" + criteria).json()["items"] == second["items"]
    assert not client.get("/invoices?since=2026-03-11").json()["items"]
    with client.db.open_uow(client.db.workspace_id) as u:
        name = u.scalar(
            """SELECT b.storage_key FROM blobs b JOIN document_versions d ON d.blob_id=b.id WHERE d.id=:v""",
            v=view["document_version_id"],
        )
    (client.db.settings.data_dir / "blobs" / str(name)).write_bytes(b"tamper")
    assert (
        client.get(
            path + "/versions/" + view["document_version_id"] + "/original"
        ).status_code
        == 409
    )


def test_worker_missing_models_no_retry(client, tmp_path, monkeypatch):
    monkeypatch.setenv("DOCLENS_WEIGHTS", str(tmp_path))
    response = client.post(
        "/invoices",
        files={"files": ("page.png", (SAMPLES / "scan-a.png").read_bytes())},
    )
    item = response.json()["items"][0]
    assert run_once(client.db, owner="no-ocr", handler=process_invoice)
    job = client.get("/jobs/" + item["job_id"]).json()
    assert job["status"] == "failed" and job["error_code"] == "MODEL_UNAVAILABLE"
    invoice = client.get("/invoices/" + item["invoice_id"]).json()
    assert invoice["check"] is None and invoice["error_code"] == "MODEL_UNAVAILABLE"
    _, view = process(client, "invoice-a.pdf")
    assert view["processing_status"] == "ready"


def test_multipage_fragment_preserves_source_until_replacement(client, tmp_path):
    from tests.support.page_cases import pages_pdf

    path, data = process(
        client, "test.pdf", pages_pdf(tmp_path, ambiguous=True).read_bytes()
    )
    assert len(data["pages"]) == 2 and len(data["invoice"]["lines"]) == 2
    assert data["pages"][1]["transforms"]["tables"][0][0]["name"] == "sku"
    check = data["check"]
    assert check["check_status"] == "blocked" and check["amounts"] is None
    finding = next(f for f in check["findings"] if f["code"] == "OCR_UNCERTAIN")
    assert finding["evidence_refs"][0]["page_no"] == 2
    frag = next(f for f in data["fields"] if f["id"] == finding["field_id"])
    assert frag["raw_text"] == "Возможная позиция" and frag["field_type"] == "fragment"
    for command, body in [
        ("confirm", {}),
        ("correct", {"reason": "по оригиналу", "value": "1"}),
    ]:
        response = client.post(
            path + "/fields/" + frag["id"] + "/" + command,
            version=data["revision"],
            json=body,
        )
        assert (
            response.status_code == 422
            and response.json()["error"]["code"] == "UNRESOLVED_FRAGMENT"
        )
    assert client.get(path).json() == data
