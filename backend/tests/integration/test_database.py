from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from doclens.main import create_app
from doclens.settings import Settings
from doclens.storage.db import Database
from tests.support.api import request


def test_migrate_twice(empty_database):
    db = empty_database
    db.migrate()
    workspace = db.workspace_id
    db.migrate()
    assert db.workspace_id == workspace
    with db.open_uow(workspace) as u:
        assert u.scalar("SELECT count(*) FROM workspaces") == 1
        assert u.scalar("SELECT current_database()").startswith("doclens_test_")
        assert u.scalar("SELECT version_num FROM alembic_version") == db.head
    with pytest.raises(RuntimeError, match="abort"), db.open_uow(workspace) as u:
        u.execute(
            "INSERT INTO suppliers(workspace_id,external_id,name,inn) VALUES (:ws,'s','supplier','0000000000')"
        )
        raise RuntimeError("abort")
    with db.open_uow(workspace) as u:
        assert u.scalar("SELECT count(*) FROM suppliers") == 0
    with pytest.raises(LookupError), db.open_uow(uuid4()):
        pytest.fail("unknown workspace opened")


def test_cross_workspace_reference(database):
    with pytest.raises(IntegrityError), database.open_uow(database.workspace_id) as u:
        supplier = u.scalar(
            "INSERT INTO suppliers(workspace_id,external_id,name,inn) VALUES (:ws,'s','supplier','0000000000') RETURNING id"
        )
        u.execute(
            "INSERT INTO supplier_aliases(workspace_id,supplier_id,alias) VALUES (:other,:id,'alias')",
            other=uuid4(),
            id=supplier,
        )


def test_wrong_profile_rejected(database):
    with pytest.raises(ValueError):
        Database(database.settings.model_copy(update={"profile": "demo"}))
    assert database.settings.data_dir.is_dir()


def test_ready(empty_database):
    db = empty_database
    app = create_app(db.settings)

    def ready():
        return request(app, "GET", "/api/v1/health/ready")

    response = ready()
    assert response.status_code == 503
    assert response.json()["database"] and not response.json()["migrations"]
    db.migrate()
    response = ready()
    assert response.status_code == 503 and response.json()["migrations"]
    assert not response.json()["worker"]
    db.heartbeat("test", ocr=False)
    response = ready()
    assert response.status_code == 200 and response.json()["volume"]
    assert response.json()["ocr"] is False
    with db.engine.begin() as conn:
        conn.execute(
            text("UPDATE worker_heartbeats SET seen_at=now()-interval '10 minutes'")
        )
    assert ready().status_code == 503
    app.state.db.dispose()
    down = create_app(Settings(profile="test"))
    response = request(down, "GET", "/api/v1/health/ready")
    assert response.status_code == 503 and not response.json()["database"]
