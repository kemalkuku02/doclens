from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from doclens.application.errors import Problem
from doclens.application.sessions import issue_code
from doclens.main import create_app
from doclens.storage.blobs import BlobStore, Limits
from tests.support.api import request


def png():
    stream = BytesIO()
    Image.new("RGB", (32, 24), "white").save(stream, "PNG")
    return stream.getvalue()


def test_bounded_upload(database):
    store = BlobStore(database)
    for name, payload, code in [
        ("ok.png", b"x" * 65, 413),
        ("bad.png", b"not an image", 415),
        ("../evil.png", png(), 422),
        (r"C:\file.png", png(), 422),
        ("photo.pdf", png(), 415),
        ("bad.png", png()[:45], 415),
    ]:
        with pytest.raises(Problem) as failure:
            store.put_stream(
                BytesIO(payload),
                Limits(max_bytes=64 if name == "ok.png" else 1024),
                filename=name,
            )
        assert failure.value.status == code
    with database.open_uow(database.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM documents") == 0
        assert u.scalar("SELECT count(*) FROM blobs") == 0
    assert not list(database.settings.data_dir.rglob("*.part"))


def test_blob_dedup_and_isolation(database):
    store = BlobStore(database)

    def upload(n):
        return store.put_stream(BytesIO(png()), filename=f"scan{n}.png")

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(upload, range(2))
    assert a.id == b.id and a.sha256 == b.sha256
    assert a.path.read_bytes() == png() and "scan" not in a.path.name
    assert store.get(database.workspace_id, a.id).path == a.path
    with pytest.raises(Problem) as failure:
        store.get(uuid4(), a.id)
    assert failure.value.status == 404
    assert len(list((database.settings.data_dir / "blobs").iterdir())) == 1


ORIGIN = "http://127.0.0.1:8171"


def test_sessions(database):
    app = create_app(database.settings)
    code = issue_code(database)

    def login():
        return request(
            app,
            "POST",
            "/api/v1/sessions",
            json={"code": code},
            headers={"Origin": ORIGIN},
        )

    assert request(app, "GET", "/api/v1/me").status_code == 401
    assert (
        request(
            app,
            "POST",
            "/api/v1/sessions",
            json={"code": code},
            headers={"Origin": "http://bad.example"},
        ).status_code
        == 403
    )
    assert request(
        app, "GET", "/api/v1/me", headers={"Host": "bad.example"}
    ).status_code in {400, 403}
    session = login()
    assert session.status_code == 201
    assert "httponly" in session.headers["set-cookie"].lower()
    assert "samesite=strict" in session.headers["set-cookie"].lower()
    assert login().status_code == 401
    assert code not in session.text
    headers = {
        "Cookie": session.headers["set-cookie"].split(";")[0],
        "Origin": ORIGIN,
        "Idempotency-Key": str(uuid4()),
    }
    me = request(app, "GET", "/api/v1/me", headers=headers)
    assert me.status_code == 200 and me.json()["role"] == "operator"
    assert (
        request(app, "DELETE", "/api/v1/sessions/current", headers=headers).status_code
        == 403
    )
    headers["X-CSRF-Token"] = me.json()["csrf"]
    assert (
        request(app, "DELETE", "/api/v1/sessions/current", headers=headers).status_code
        == 204
    )
    assert request(app, "GET", "/api/v1/me", headers=headers).status_code == 401
    app.state.db.dispose()


def test_login_is_atomic(database):
    app = create_app(database.settings)
    code = issue_code(database)

    def redeem(_):
        return request(
            app,
            "POST",
            "/api/v1/sessions",
            headers={"origin": ORIGIN},
            json={"code": code},
        ).status_code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(redeem, range(2))) == [201, 401]
    app.state.db.dispose()


@pytest.mark.parametrize("reason", ["deactivated", "expired", "removed"])
def test_access_rechecked(database, reason):
    app = create_app(database.settings)
    code = issue_code(database)
    session = request(
        app, "POST", "/api/v1/sessions", json={"code": code}, headers={"Origin": ORIGIN}
    )
    assert session.status_code == 201
    headers = {"Cookie": session.headers["set-cookie"].split(";")[0]}
    with database.open_uow(database.workspace_id) as u:
        if reason == "deactivated":
            u.execute("UPDATE users SET active=false WHERE workspace_id=:ws")
        elif reason == "removed":
            u.execute("UPDATE memberships SET active=false WHERE workspace_id=:ws")
        else:
            u.execute(
                "UPDATE sessions SET expires_at=now()-interval '1 minute' WHERE workspace_id=:ws"
            )
    response = request(app, "GET", "/api/v1/me", headers=headers)
    assert (
        response.status_code == 401 and response.headers["cache-control"] == "no-store"
    )
    app.state.db.dispose()


def test_no_credentials_or_validation_echo(database):
    app = create_app(database.settings)
    code = issue_code(database)
    first = request(
        app,
        "POST",
        "/api/v1/sessions",
        json={"code": code, "unexpected": code},
        headers={"Origin": ORIGIN},
    )
    assert first.status_code == 422 and code not in first.text
    assert first.json()["error"]["request_id"] == first.headers["x-request-id"]
    session = request(
        app, "POST", "/api/v1/sessions", json={"code": code}, headers={"Origin": ORIGIN}
    )
    stored = session.headers["set-cookie"].split(";")[0].split("=")[1]
    with database.open_uow(database.workspace_id) as u:
        assert stored != u.scalar(
            "SELECT fingerprint FROM sessions WHERE workspace_id=:ws"
        )
        assert u.scalar("SELECT count(*) FROM login_codes") == 0
    app.state.db.dispose()
