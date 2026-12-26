from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from io import BytesIO

from PIL import Image

from doclens.jobs.leases import JobQueue
from doclens.jobs.runner import run_once
from tests.support.case_loader import load_cases


def image(color):
    data = BytesIO()
    Image.new("RGB", (32, 32), color).save(data, "PNG")
    return data.getvalue()


def upload(client, color="white", key=None):
    return client.post(
        "/invoices", files={"files": ("file.png", image(color))}, key=key
    )


def test_repeat_upload(client):
    case = next(c for c in load_cases() if c.id == "T22")
    assert case.actions == [{"op": "repeat_upload"}]
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(lambda k: upload(client, key=k), ("key1", "key2"))
    assert a.status_code == b.status_code == 202
    original = a.json()["items"][0]
    repeated = b.json()["items"][0]
    assert original["invoice_id"] == repeated["invoice_id"]
    assert original["job_id"] == repeated["job_id"]
    assert (original["revision"] == repeated["revision"]) == case.expect[
        "same_revision"
    ]
    assert upload(client, key="key1").json() == a.json()
    conflict = upload(client, "blue", "key1")
    assert (
        conflict.status_code == 409
        and conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
    )
    with client.db.open_uow(client.db.workspace_id) as u:
        for table in ["document_versions", "invoices", "jobs"]:
            assert u.scalar("SELECT count(*) FROM " + table) == 1


def test_expired_result(client):
    job_id = upload(client).json()["items"][0]["job_id"]
    now = datetime.now(UTC) + timedelta(seconds=5)
    queue = JobQueue(client.db, clock=lambda: now)
    first = queue.claim_job("one")
    assert first and str(first.id) == job_id
    assert queue.claim_job("other") is None
    now += timedelta(seconds=90)
    assert queue.renew(first, page_no=1)
    now += timedelta(seconds=60)
    assert queue.claim_job("other") is None
    now += timedelta(seconds=61)
    second = queue.claim_job("other")
    assert second.token != first.token
    assert not queue.renew(first)
    assert not queue.finish_job(first, {"error_code": "OLD"})
    assert queue.finish_job(second, {"error_code": "NO_HANDLER"})
    assert not queue.finish_job(first, {"error_code": "OLD"})
    actual = client.get("/jobs/" + job_id).json()
    assert (
        actual["status"] == "failed"
        and actual["error_code"] == "NO_HANDLER"
        and actual["attempt"] == 2
    )
    assert "lease_token" not in actual


def test_batch_and_limits(client):
    files = [
        ("files[]", ("f.png", image("black"))),
        ("files[]", ("bad.pdf", b"bad")),
        ("files[]", ("w.png", image("white"))),
    ]
    r = client.post("/invoices", files=files)
    assert r.status_code == 202, r.text
    a, b, c = r.json()["items"]
    assert a["status"] == c["status"] == "queued"
    assert b["status"] == "failed" and b["error"]["code"] == "INVALID_FILE"
    assert client.post("/invoices", files=files * 4).status_code == 413
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM jobs") == 2


def test_unhandled_job(client):
    item = upload(client).json()["items"][0]
    assert run_once(client.db, owner="worker", handler=None)
    job = client.get("/jobs/" + item["job_id"]).json()
    assert job["error_code"] == "NO_HANDLER" and job["status"] == "failed"
    assert not run_once(client.db, owner="worker", handler=None)


def test_retry_schedule(client):
    upload(client)
    now = datetime.now(UTC) + timedelta(seconds=5)
    queue = JobQueue(client.db, clock=lambda: now)
    for delay in (10, 60):
        lease = queue.claim_job("worker")
        assert lease and queue.finish_job(
            lease, {"error_code": "TEMPORARY", "retryable": True}
        )
        now += timedelta(seconds=delay - 1)
        assert not queue.claim_job("worker")
        now += timedelta(seconds=1)
    last = queue.claim_job("worker")
    assert last.attempt == 3
    assert queue.finish_job(last, {"error_code": "TEMPORARY", "retryable": True})
    now += timedelta(hours=1)
    assert queue.claim_job("worker") is None


def test_skip_locked_and_reject_dirty_source(client):
    upload(client)
    upload(client, "black")
    now = datetime.now(UTC) + timedelta(seconds=30)
    queue = JobQueue(client.db, clock=lambda: now)
    with client.db.open_uow(client.db.workspace_id) as u:
        held = u.scalar("SELECT id FROM jobs ORDER BY next_at,id LIMIT 1 FOR UPDATE")
        other = queue.claim_job("other")
        assert other.id != held
    first = queue.claim_job("first")
    assert first.id == held
    with client.db.open_uow(client.db.workspace_id) as u:
        u.execute(
            "UPDATE invoices SET revision=revision+1 WHERE id=:id", id=first.invoice_id
        )

    def reject_save(*args):
        raise AssertionError("an obsolete result must not persist")

    assert not queue.finish_job(first, {}, save=reject_save)
    assert client.get("/jobs/" + str(first.id)).json()["error_code"] == "STALE_RESULT"
