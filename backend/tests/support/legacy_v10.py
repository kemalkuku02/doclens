"""Run in an isolated interpreter with a pinned copy of DocLens 1.0 on sys.path.

Only synthetic test databases and fixtures are accepted. Connection parameters
arrive on stdin. The returned document never contains a cookie or login code.
"""

import json
import re
import subprocess
import sys
from pathlib import Path


def main():
    root = Path.cwd()
    sys.path[:0] = [str(root / "src"), str(root)]
    import doclens
    from doclens.settings import Settings
    from doclens.storage.backup import backup_snapshot, dump_args, recover, write_blobs
    from doclens.storage.db import Database
    from tests.integration.test_orders import commit, preview
    from tests.integration.test_pipeline import linked
    from tests.support.api import Client
    from tests.support.assets import book

    assert doclens.__version__ == "1.0.0"
    assert Path(doclens.__file__).resolve().is_relative_to(root / "src")
    config = json.load(sys.stdin)
    settings = Settings(**config["database"])
    assert settings.profile == "test" and settings.db_host == "127.0.0.1"
    assert re.fullmatch("doclens_test_[a-f0-9]{12}", settings.db_name)
    db = Database(settings)
    assert db.head == "007_decisions"
    archive = Path(config["directory"])
    if config["operation"] == "restore":
        with (archive / "files").open("rb") as stream:
            recover(db, config["inventory"], stream)
        client = Client(db)
        path = config["path"]
        result = observations(client, path)
    else:
        db.migrate()
        client = Client(db)
        mode = config["mode"]
        # A previous revision must also be addressable by date after the upgrade.
        previous = commit(
            client, preview(client, book({"K2": 9, "N2": "46800.00"})).json(), mode
        )
        assert previous.status_code == 201, previous.text
        staged = preview(client).json()
        response = commit(client, staged, mode, version=staged["revision"])
        assert response.status_code == 201, response.text
        order = response.json()
        path, view = linked(client, "invoice-a.pdf", order=order)
        request = None
        if mode == "two_way":
            assert view["check"]["check_status"] == "matched"
            request = {
                "key": "v10-accept",
                "version": view["revision"],
                "json": {
                    "check_id": view["check"]["id"],
                    "decision": "accepted",
                    "reason_by_finding": {},
                },
            }
            saved = client.post(path + "/decisions", **request)
            assert saved.status_code == 200, saved.text
            assert saved.json()["check"]["decision_status"] == "accepted"
        else:
            assert view["check"]["check_status"] == "blocked"
            assert any(
                f["code"] == "UNSUPPORTED_TERMS" for f in view["check"]["findings"]
            )
        source = observations(client, path)
        with backup_snapshot(db) as (snapshot, inventory):
            assert inventory["version"] == "1.0.0"
            with (archive / "db").open("xb") as dump:
                subprocess.run(
                    [
                        "docker",
                        "exec",
                        config["cid"],
                        *dump_args(settings.db_name, snapshot),
                    ],
                    stdout=dump,
                    check=True,
                    timeout=60,
                )
            with (archive / "files").open("xb") as stream:
                write_blobs(db, inventory, stream)
        result = {
            "records": source,
            "path": path,
            "inventory": inventory,
            "previous": previous.json(),
            "order": order,
            "request": request,
        }
    client.app.state.db.dispose()
    db.dispose()
    print(json.dumps(result, ensure_ascii=True, default=str))


def observations(client, path):
    import hashlib

    view = client.get(path).json()
    original = client.get(
        path + "/versions/" + view["document_version_id"] + "/original"
    )
    assert original.status_code == 200 and original.content.startswith(b"%PDF")
    report = client.get("/checks/" + view["check"]["id"] + "/export?format=json").json()
    assert report.pop("generated_at")
    return {
        "invoice": view,
        "history": client.get(path + "/history").json(),
        "original": hashlib.sha256(original.content).hexdigest(),
        "report": report,
    }


if __name__ == "__main__":
    main()
