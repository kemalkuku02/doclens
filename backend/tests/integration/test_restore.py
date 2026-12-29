"""Back up a committed decision and recover in a second, empty PostgreSQL database."""

import errno
import hashlib
import subprocess
from io import BytesIO

import pytest

from doclens.jobs.leases import JobQueue
from doclens.storage.backup import (
    backup_snapshot,
    dump_args,
    recover,
    restore_args,
    write_blobs,
)
from tests.integration.test_decisions import accept
from tests.integration.test_pipeline import linked
from tests.support.api import Client
from tests.support.postgres import fresh_database


def test_restore_roundtrip(client, postgres_cluster, tmp_path):
    params, cid = postgres_cluster
    db = client.db
    path, view = linked(client)
    decision = {
        "key": "same-decision",
        "json": accept(view),
        "version": view["revision"],
    }
    saved = client.post(path + "/decisions", **decision)
    assert saved.status_code == 200
    history = client.get(path + "/history").json()
    base = path + "/versions/" + view["document_version_id"]
    original = client.get(base + "/original").content
    preview = client.get(base + "/pages/1").content
    files = BytesIO()
    with backup_snapshot(db) as (snapshot, inventory):
        assert client.get(path).json() == saved.json()
        assert client.post(path + "/decisions", **decision).status_code == 503
        assert JobQueue(db).claim_job("paused") is None
        dump = subprocess.check_output(
            ["docker", "exec", cid, *dump_args(db.settings.db_name, snapshot)],
            timeout=30,
        )
        write_blobs(db, inventory, files)
    assert inventory["counts"]["decisions"] == 1
    assert inventory["counts"]["checks"] == 2
    assert inventory["counts"]["blobs"] >= 3
    assert client.post(path + "/decisions", **decision).json() == saved.json()
    with fresh_database(params, tmp_path / "restored") as target:
        subprocess.run(
            ["docker", "exec", "-i", cid, *restore_args(target.settings.db_name)],
            input=dump,
            check=True,
            timeout=30,
        )
        with pytest.raises(ValueError, match="Unexpected contents"):
            recover(target, {**inventory, "counts": {}}, BytesIO(files.getvalue()))
        with pytest.raises(ValueError, match="Unsupported source"):
            recover(
                target, {**inventory, "version": "99.0.0"}, BytesIO(files.getvalue())
            )
        files.seek(0)
        recover(target, inventory, files)
        with target.open_uow(target.workspace_id) as u:
            assert u.scalar("SELECT count(*) FROM sessions") == 0
            assert u.scalar("SELECT count(*) FROM login_codes") == 0
            assert u.scalar("SELECT count(*) FROM worker_heartbeats") == 0
        restored = Client(target)
        try:
            assert restored.call("GET", path).json() == saved.json()
            assert restored.get(path + "/history").json() == history
            assert restored.get(base + "/original").content == original
            assert restored.get(base + "/pages/1").content == preview
            assert hashlib.sha256(original).hexdigest() == view["source_hash"]
            assert (
                restored.get(path).json()["check"]["amounts"]["total_delta"]
                == "5000.00"
            )
            assert restored.post(path + "/decisions", **decision).json() == saved.json()
            with target.open_uow(target.workspace_id) as u:
                assert u.scalar("SELECT count(*) FROM decisions") == 1
                assert u.scalar("SELECT count(*) FROM active_acceptances") > 0
            with pytest.raises(ValueError):
                recover(target, inventory, BytesIO(files.getvalue()))
        finally:
            restored.app.state.db.dispose()


def test_restore_full_disk_releases_writer(client):
    class Full:
        def write(self, data):
            raise OSError(errno.ENOSPC, "full")

    path, view = linked(client)
    with pytest.raises(OSError) as exc, backup_snapshot(client.db) as (_, inventory):
        write_blobs(client.db, inventory, Full())
    assert exc.value.errno == errno.ENOSPC
    assert (
        client.post(
            path + "/decisions", json=accept(view), version=view["revision"]
        ).status_code
        == 200
    )


def test_backup_waits_for_worker_and_fails_closed(client):
    from tests.support.assets import SAMPLES

    assert (
        client.post(
            "/invoices",
            files={"files": ("a.pdf", (SAMPLES / "invoice-a.pdf").read_bytes())},
        ).status_code
        == 202
    )
    queue = JobQueue(client.db)
    with backup_snapshot(client.db):
        assert queue.claim_job("worker") is None
        with pytest.raises(RuntimeError), backup_snapshot(client.db):
            pytest.fail("overlapping snapshot")
    lease = queue.claim_job("worker")
    assert lease
    with pytest.raises(TimeoutError), backup_snapshot(client.db, timeout=0):
        pytest.fail("worker did not drain")
    assert queue.finish_job(lease, {"error_code": "TEMPORARY"})
    with backup_snapshot(client.db) as (_, inventory):
        assert inventory["counts"]["job_attempts"] == 1


def test_restore_stock_with_history_reversal_and_current_effect(
    client, postgres_cluster, tmp_path
):
    from tests.integration.test_allocation_race import accepted, part, reverse, submit
    from tests.integration.test_receipts import balance, receive, returning, three_way
    from tests.integration.test_stock_checks import again

    params, cid = postgres_cluster
    db = client.db
    order = three_way(client)
    batch = receive(client, qty=10)
    path, view = part(client, order, tmp_path, 617, 6)
    historical = again(client, path, view, as_of=batch["posted_at"])
    past = "/checks/" + historical["check"]["id"]
    saved = accepted(submit(client, path, view, "allocate-before-backup"))
    at_decision = balance(client, order)
    returned = client.post(
        "/returns",
        version=at_decision["ledger_revision"],
        json=returning(batch["lines"][0], 5),
    )
    assert returned.status_code == 201
    warning = client.get(path).json()
    assert warning["stock_warnings"][0]["available"] == -1
    cancelled = reverse(client, path, warning, "reverse-before-backup")
    assert cancelled.status_code == 200
    blocked = again(client, path, cancelled.json())
    assert not blocked["check"]["accept_allowed"]
    second, other = part(client, order, tmp_path, 618, 3)
    current = accepted(submit(client, second, other, "second-before-backup"))
    assert balance(client, order)["lines"][0]["receipt_available"] == 2
    original = path + "/versions/" + view["document_version_id"] + "/original"
    responses = {
        p: client.get(p).json()
        for p in (path, second, path + "/history", second + "/history", past)
    }
    files = BytesIO()
    with backup_snapshot(db) as (snapshot, inventory):
        dump = subprocess.check_output(
            ["docker", "exec", cid, *dump_args(db.settings.db_name, snapshot)],
            timeout=30,
        )
        write_blobs(db, inventory, files)
    assert inventory["counts"]["allocations"] == 2
    assert (
        inventory["counts"]["reversals"]
        == inventory["counts"]["allocation_reviews"]
        == 1
    )
    with fresh_database(params, tmp_path / "stock-restored") as target:
        subprocess.run(
            ["docker", "exec", "-i", cid, *restore_args(target.settings.db_name)],
            input=dump,
            check=True,
            timeout=30,
        )
        files.seek(0)
        recover(target, inventory, files)
        restored = Client(target)
        try:
            for url, expected in responses.items():
                assert restored.get(url).json() == expected
            assert (
                hashlib.sha256(restored.get(original).content).hexdigest()
                == view["source_hash"]
            )
            assert (
                balance(restored, order, at_decision["as_of"])["lines"]
                == at_decision["lines"]
            )
            assert (
                submit(restored, path, view, "allocate-before-backup").json() == saved
            )
            assert (
                reverse(restored, path, warning, "reverse-before-backup").json()
                == cancelled.json()
            )
            assert (
                submit(restored, second, other, "second-before-backup").json()
                == current
            )
            assert balance(restored, order)["lines"][0]["receipt_available"] == 2
            assert reverse(restored, second, current).status_code == 200
            assert balance(restored, order)["lines"][0]["receipt_available"] == 5
            assert balance(client, order)["lines"][0]["receipt_available"] == 2
        finally:
            restored.app.state.db.dispose()
