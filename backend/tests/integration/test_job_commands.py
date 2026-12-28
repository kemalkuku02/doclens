from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from doclens.jobs.leases import JobQueue
from doclens.jobs.runner import run_once
from tests.integration.test_jobs import upload
from tests.integration.test_pipeline import linked
from tests.support.api import Client


def test_cancel_before_claim_and_idempotent_retry(client):
    item = upload(client).json()["items"][0]
    path = "/jobs/" + item["job_id"]
    assert client.post(path + "/cancel", json={}).status_code == 428
    stopped = client.post(path + "/cancel", version=1, json={}, key="stop")
    assert stopped.status_code == 200, stopped.text
    assert stopped.json()["status"] == "cancelled" and stopped.json()[
        "allowed_actions"
    ] == ["retry"]
    assert not JobQueue(client.db).claim_job("worker")
    assert (
        client.post(path + "/cancel", version=1, json={}, key="stop").json()
        == stopped.json()
    )
    retry = client.post(path + "/retry", version=1, json={}, key="once")
    assert retry.status_code == 200, retry.text
    latest = retry.json()
    assert latest["id"] != item["job_id"] and latest["revision"] == 2
    assert latest["status"] == "queued" and latest["allowed_actions"] == ["cancel"]
    assert client.post(path + "/retry", version=1, json={}, key="once").json() == latest
    assert client.post(path + "/retry", version=1, json={}).status_code == 409
    assert client.get(path).json()["allowed_actions"] == []
    assert upload(client).json()["items"][0]["job_id"] == latest["id"]
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(DISTINCT run_id) FROM jobs") == 2
        assert u.scalar("SELECT count(*) FROM invoices") == 1
        assert (
            u.scalar(
                "SELECT count(*) FROM audit_events WHERE command IN ('job.retry','job.cancel')"
            )
            == 2
        )


def test_cancel_in_processing_and_discard_late_result(client):
    item = upload(client).json()["items"][0]
    path = "/jobs/" + item["job_id"]
    queue = JobQueue(client.db)
    current = queue.claim_job("worker")
    assert queue.renew(current, page_no=1)
    assert client.post(path + "/cancel", version=1, json={}).json()["cancel_requested"]
    assert not queue.renew(current, page_no=1)

    def no_save(*_):
        raise AssertionError("cancelled result must be discarded")

    assert queue.finish_job(current, {}, save=no_save)
    assert client.get(path).json()["status"] == "cancelled"
    retried = client.post(path + "/retry", version=1, json={}).json()
    assert not queue.finish_job(current, {}, save=no_save)
    assert client.get("/jobs/" + retried["id"]).json()["status"] == "queued"


def test_failed_job_can_be_restarted_once(client):
    path = "/jobs/" + upload(client).json()["items"][0]["job_id"]
    assert run_once(client.db, owner="worker", handler=None)
    barrier = Barrier(2)

    def restart(operator):
        barrier.wait(timeout=10)
        return operator.post(path + "/retry", version=1, json={}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(restart, [client, Client(client.db)])) == [200, 409]


def test_ready_invoice_retains_human_revision_and_queue(client):
    path, view = linked(client)
    queue = view["review_queue"]
    assert queue["mandatory"][0]["total_delta"] == "5000.00"
    assert client.get("/checks/" + view["check"]["id"]).json()["review_queue"] == queue
    for action in ["retry", "cancel"]:
        assert (
            client.post(
                "/jobs/" + view["job_id"] + "/" + action,
                version=view["revision"],
                json={},
            ).status_code
            == 409
        )
    assert client.get(path).json() == view


def test_handler_failure_is_isolated_and_logs_only_reference(client, caplog):
    upload(client)
    upload(client, "black")

    def failed(*args):
        raise ValueError("private content in decoder")

    assert run_once(client.db, owner="worker", handler=failed)
    assert "private content" not in caplog.text and "job_id=" in caplog.text
    assert JobQueue(client.db).claim_job("worker")
    with client.db.open_uow(client.db.workspace_id) as u:
        assert (
            u.scalar(
                "SELECT count(*) FROM jobs WHERE workspace_id=:ws AND status='failed' AND error_code='PROCESSING_FAILED'"
            )
            == 1
        )
