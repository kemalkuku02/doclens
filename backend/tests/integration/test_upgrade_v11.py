"""Upgrade a real 1.0 workspace and roll back using its original backup."""

import hashlib
import json
import os
import subprocess
import sys
import tarfile
from contextlib import contextmanager
from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import load_workbook

from doclens.storage.backup import recover, replay, restore_args
from tests.integration.test_receipts import balance, error, receive, switch
from tests.integration.test_stock_checks import again
from tests.support.api import Client
from tests.support.assets import ROOT, SAMPLES
from tests.support.postgres import fresh_database

V1 = "c5df1044d8f8eee8892218e4268382c9b15735eb"


@pytest.fixture(scope="module")
def legacy(tmp_path_factory):
    directory = tmp_path_factory.mktemp("v10")
    # Read only local, pinned source. No remote, checkout, or binary dump in Git.
    source = subprocess.run(
        ["git", "archive", "--format=tar", V1, "backend"],
        cwd=ROOT,
        capture_output=True,
        check=False,
    )
    if source.returncode:
        pytest.fail(
            "Для проверки обновления нужен локальный коммит v1.0.0. Выполните git fetch origin tag v1.0.0 перед отключением сети."
        )
    with tarfile.open(fileobj=BytesIO(source.stdout)) as tar:
        tar.extractall(directory, filter="data")
    return directory / "backend"


def old_process(source, db, directory, **arguments):
    settings = db.settings
    payload = settings.model_dump(
        mode="json", include={"profile", "db_host", "db_port", "db_name", "data_dir"}
    )
    payload["db_password"] = settings.db_password.get_secret_value()
    cmd = [
        sys.executable,
        "-I",
        str(Path(__file__).parents[1] / "support" / "legacy_v10.py"),
    ]
    result = subprocess.run(
        cmd,
        cwd=source,
        env={**os.environ, "DOCLENS_TEST_INPUTS": str(SAMPLES.resolve())},
        input=json.dumps(
            {"database": payload, "directory": str(directory), **arguments}
        ).encode("ascii"),
        stdout=subprocess.PIPE,
        timeout=120,
        check=True,
    )
    return json.loads(result.stdout.splitlines()[-1])


def load_dump(db, cid, directory):
    with (directory / "db").open("rb") as dump:
        subprocess.run(
            ["docker", "exec", "-i", cid, *restore_args(db.settings.db_name)],
            stdin=dump,
            check=True,
            timeout=60,
        )


@contextmanager
def upgrade(legacy, cluster, directory, mode):
    params, cid = cluster
    with fresh_database(params, directory / "old") as source:
        v1 = old_process(
            legacy, source, directory, operation="seed", cid=cid, mode=mode
        )
    inventory = v1["inventory"]
    assert inventory["schema"] == "007_decisions"
    with fresh_database(params, directory / "copy") as db:
        load_dump(db, cid, directory)
        with (directory / "files").open("rb") as stream:
            recover(db, inventory, stream)
        db.migrate()
        with db.open_uow(db.workspace_id) as u:
            assert u.scalar("SELECT version_num FROM alembic_version") == db.head
            rows = u.rows(
                "SELECT revision,order_version_id,posted_at FROM stock_events WHERE workspace_id=:ws ORDER BY revision"
            )
            assert [(r["revision"], str(r["order_version_id"])) for r in rows] == [
                (1, v1["previous"]["version_id"]),
                (2, v1["order"]["version_id"]),
            ]
            assert u.scalar("SELECT count(*) FROM allocations") == 0
        client = Client(db)
        try:
            assert (
                balance(client, v1["order"], rows[0]["posted_at"].isoformat())["lines"][
                    0
                ]["ordered_qty"]
                == 9
            )
            yield client, v1
        finally:
            client.app.state.db.dispose()
    # A rollback runs the 1.0 executable on another *fresh* copy, never on a migrated schema.
    with fresh_database(params, directory / "rollback") as rollback:
        load_dump(rollback, cid, directory)
        restored = old_process(
            legacy,
            rollback,
            directory,
            operation="restore",
            inventory=inventory,
            path=v1["path"],
        )
        assert restored == v1["records"]


def test_upgrade_existing_order(legacy, postgres_cluster, tmp_path):
    with upgrade(legacy, postgres_cluster, tmp_path, "two_way") as (client, source):
        order = source["order"]
        path = source["path"]
        records = source["records"]
        view = client.get(path).json()
        assert view == records["invoice"]
        assert view["check"]["decision_status"] == "accepted"
        assert client.get(path + "/history").json() == records["history"]
        original = client.get(
            path + "/versions/" + view["document_version_id"] + "/original"
        )
        assert hashlib.sha256(original.content).hexdigest() == records["original"]
        saved = "/checks/" + view["check"]["id"]
        report = client.get(saved + "/export?format=json").json()
        assert report.pop("generated_at")
        assert report == records["report"]
        assert client.post(path + "/decisions", **source["request"]).json() == view
        state = balance(client, order)
        assert state["mode"] == "two_way" and state["ledger_revision"] == 2
        (active,) = state["active_obligations"]
        assert active["decision_id"] == view["decisions"][-1]["id"]
        error(switch(client, order), 409, "ACTIVE_OBLIGATIONS")
        error(
            client.post(
                path + "/decisions",
                json=source["request"]["json"],
                version=view["revision"],
            ),
            409,
            "ACTIVE_DECISION",
        )
        assert client.get(path + "/history").json() == records["history"]
        response = client.post(
            path + "/reverse",
            version=view["revision"],
            json={
                "decision_id": active["decision_id"],
                "reason": "Пересмотр до смены режима",
            },
        )
        assert response.status_code == 200, response.text
        assert balance(client, order)["active_obligations"] == []
        changed = switch(client, order)
        assert changed.status_code == 201, changed.text
        newer = changed.json()
        assert newer["mode"] == "three_way" and newer["ledger_revision"] == 3
        assert balance(client, newer)["lines"][0]["receipt_available"] is None
        stale = client.get(path).json()
        assert stale["check"]["freshness"] == "stale"
        error(
            client.post(
                path + "/decisions",
                json=source["request"]["json"],
                version=stale["revision"],
            ),
            409,
            "STALE_ORDER",
        )
        assert client.post(path + "/decisions", **source["request"]).json() == view
        assert balance(client, newer)["active_obligations"] == []
        previous = client.get(saved).json()
        assert previous["check"]["mode"] == "two_way"
        assert [d["decision"] for d in previous["decisions"]] == [
            "accepted",
            "reversed",
        ]
        assert "accept" not in previous["allowed_actions"]
        relink = client.post(
            path + "/link-order",
            json={"order_version_id": newer["version_id"]},
            version=stale["revision"],
        )
        assert relink.status_code == 200, relink.text
        assert "RECEIPT_MISSING" in {
            f["code"] for f in relink.json()["check"]["findings"]
        }
        assert not relink.json()["check"]["accept_allowed"]
        receive(client, qty=8)
        updated = again(client, path, client.get(path).json())
        assert not updated["check"]["accept_allowed"]
        assert updated["check"]["amounts"]["total_delta"] == "10400.00"
        assert balance(client, newer)["lines"][0]["allocated_qty"] == 0


def test_upgrade_unsupported_three_way_snapshot(legacy, postgres_cluster, tmp_path):
    with upgrade(legacy, postgres_cluster, tmp_path, "three_way") as (client, source):
        path = source["path"]
        check = source["records"]["invoice"]["check"]
        assert check["check_status"] == "blocked"
        original = client.get("/checks/" + check["id"]).json()
        assert original["check"]["findings"] == check["findings"]
        assert not original["check"]["accept_allowed"]
        assert original["check"]["policy_version"] == "1.0"
        assert "recheck" in original["allowed_actions"]
        replay(original)
        for key, value in (
            ("accept_allowed", True),
            ("findings", []),
            ("allocation_plan", [{}]),
        ):
            bad = deepcopy(original)
            bad["check"][key] = value
            with pytest.raises(ValueError):
                replay(bad)
        report_url = "/checks/" + check["id"] + "/export?format="
        exported = client.get(report_url + "json").json()
        assert exported["schema_version"] == "1.0"
        assert "inventory" not in exported
        assert exported["mode"] == "three_way" and exported["amounts"] is None
        assert exported["findings"] == source["records"]["report"]["findings"]
        book = load_workbook(
            BytesIO(client.get(report_url + "xlsx").content), read_only=True
        )
        assert book.sheetnames == ["Сводка", "Строки", "Вопросы", "История"]
        assert any("Склад не проверялся" in str(row) for row in book["Сводка"].values)
        book.close()
        latest = again(client, path, client.get(path).json())
        assert latest["check"]["id"] != check["id"]
        assert latest["check"]["policy_version"] == "1.1"
        assert (
            client.get(report_url + "json").json()["findings"] == exported["findings"]
        )
        without_stock = deepcopy(latest)
        del without_stock["inventory"]
        with pytest.raises(ValueError):
            replay(without_stock)
        assert "RECEIPT_MISSING" in {f["code"] for f in latest["check"]["findings"]}
        assert balance(client, source["order"])["lines"][0]["receipt_available"] is None
