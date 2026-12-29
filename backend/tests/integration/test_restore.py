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
