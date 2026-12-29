import errno
import json
import logging
from uuid import UUID

from doclens.events import JsonEvent
from doclens.jobs.runner import run_once
from doclens.storage.blobs import BlobStore
from doclens.storage.diagnostics import diagnostics
from tests.integration.test_decisions import accept
from tests.integration.test_pipeline import linked
from tests.support.assets import SAMPLES


def test_volume_failure_and_local_events(client, caplog, monkeypatch):
    caplog.set_level(logging.INFO, logger="doclens.events")
    sentinel = "ConfidentialX9942"

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, sentinel)

    original = BlobStore.put_stream
    monkeypatch.setattr(BlobStore, "put_stream", full)
    kwargs = {
        "files": {
            "files": (sentinel + ".pdf", (SAMPLES / "invoice-a.pdf").read_bytes())
        },
        "key": sentinel,
    }
    result = client.post("/invoices?q=" + sentinel, **kwargs)
    assert (
        result.status_code == 503 and result.json()["error"]["code"] == "STORAGE_FULL"
    )
    assert sentinel not in result.text
    assert client.get("/invoices").json()["items"] == []
    monkeypatch.setattr(BlobStore, "put_stream", original)
    uploaded = client.post("/invoices", **kwargs)
    job = uploaded.json()["items"][0]["job_id"]

    def broken(queue, lease):
        raise RuntimeError(sentinel)

    assert run_once(client.db, owner=sentinel, handler=broken)
    assert client.get("/jobs/" + job).json()["status"] == "failed"
    events = [
        json.loads(JsonEvent().format(r))
        for r in caplog.records
        if r.name == "doclens.events"
    ]
    first = next(e for e in events if e["request_id"] == result.headers["x-request-id"])
    assert first["error_code"] == "STORAGE_FULL" and first["outcome"] == "failed"
    assert UUID(first["request_id"])
    item = next(e for e in events if e["job_id"] == job)
    assert (
        item["stage"] == "extract"
        and item["attempt"] == 1
        and item["error_code"] == "PROCESSING_FAILED"
    )
    assert all(
        set(e)
        == {
            "request_id",
            "job_id",
            "stage",
            "attempt",
            "duration_ms",
            "outcome",
            "error_code",
            "pipeline_version",
        }
        for e in events
    )
    assert sentinel not in caplog.text and client.headers["Cookie"] not in caplog.text
    stats = diagnostics(client.db)
    assert stats["failures"] == {"PROCESSING_FAILED": 1}
    assert sentinel not in json.dumps(stats)


def test_diagnostics_is_aggregate_and_triggers(client):
    db = client.db
    stats = diagnostics(db)
    assert "WORKER_MISSING" in stats["alerts"] and stats["queued"] == 0
    client.post(
        "/invoices",
        files={"files": ("private.pdf", (SAMPLES / "invoice-a.pdf").read_bytes())},
    )
    with db.open_uow(db.workspace_id) as u:
        u.execute("UPDATE jobs SET next_at=now()-interval '16 minutes'")
    assert "QUEUE_STALLED" in diagnostics(db)["alerts"]


def test_diagnostics_after_decision(client):
    path, view = linked(client)
    assert (
        client.post(
            path + "/decisions", version=view["revision"], json=accept(view)
        ).status_code
        == 200
    )
    client.db.heartbeat("ok", ocr=True)
    stats = diagnostics(client.db)
    assert stats["checks"] == {"differences": 1}
    assert stats["decisions"] == {"accepted": 1}
    assert (
        stats["median_decision_seconds"] >= 0
        and "WORKER_MISSING" not in stats["alerts"]
    )
    assert stats["duplicates"] == 0 and stats["unread_pages"] == 0
    for secret in (
        view["invoice_id"],
        view["filename"],
        view["invoice"]["supplier_inn"],
        view["invoice"]["total"],
    ):
        assert secret not in json.dumps(stats)


def test_internal_failure_is_not_printed_or_exposed(client, monkeypatch, caplog):
    from doclens.http.middleware import ServerBoundary
    from tests.support.api import request

    def fail(*args, **kwargs):
        raise RuntimeError("InternalSensitiveDetail")

    monkeypatch.setattr(BlobStore, "put_stream", fail)
    response = request(
        ServerBoundary(client.app),
        "POST",
        "/api/v1/invoices",
        headers={**client.headers, "Idempotency-Key": "try-once"},
        files={"files": ("a.pdf", b"x")},
    )
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "INTERNAL_ERROR"
    assert response.headers["x-request-id"] == response.json()["error"]["request_id"]
    assert "InternalSensitiveDetail" not in response.text + caplog.text


def test_storage_report_preserves_files_and_alarm_on_low_space(client, monkeypatch):
    import os
    import shutil
    import time
    from types import SimpleNamespace
    from uuid import uuid4

    root = BlobStore(client.db).root
    root.mkdir(exist_ok=True)
    old = root / str(uuid4())
    old.write_bytes(b"uncommitted")
    recent = root / "stage.part"
    recent.write_bytes(b"upload")
    before = time.time() - 90000
    os.utime(old, (before, before))
    monkeypatch.setattr(
        shutil, "disk_usage", lambda path: SimpleNamespace(free=14, total=100)
    )
    stats = diagnostics(client.db)
    assert "DISK_LOW" in stats["alerts"]
    assert stats["unregistered_24h"] == 1 and stats["unregistered_bytes"] == 11
    assert old.name not in json.dumps(stats)
    assert old.exists() and recent.exists()
