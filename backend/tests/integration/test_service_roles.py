import secrets
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy.exc import ProgrammingError

from doclens.jobs.handlers import process_invoice
from doclens.jobs.leases import JobQueue
from doclens.storage.bootstrap import provision
from doclens.storage.db import Database
from tests.integration.test_pipeline import import_order
from tests.support.api import Client, request
from tests.support.assets import SAMPLES


def test_separate_service_permissions(database):
    passwords = {
        name: secrets.token_hex(32) for name in ("doclens_api", "doclens_worker")
    }
    provision(database, passwords)
    provision(database, passwords)

    def service(name):
        return Database(
            database.settings.model_copy(
                update={"db_user": name, "db_password": SecretStr(passwords[name])}
            )
        )

    worker = service("doclens_worker")
    api = service("doclens_api")
    client = Client(api)
    try:
        for db in (worker, api):
            with db.open_uow(db.workspace_id) as u:
                assert not u.scalar(
                    "SELECT rolsuper OR rolcreatedb OR rolcreaterole FROM pg_roles WHERE rolname=current_user"
                )
                assert not u.scalar(
                    "SELECT has_table_privilege('memberships','DELETE')"
                )
                assert not u.scalar(
                    "SELECT has_column_privilege('users','active','UPDATE')"
                )
                assert not u.scalar("SELECT has_table_privilege('checks','UPDATE')")
        for query in (
            "SELECT * FROM sessions",
            "SELECT * FROM login_codes",
            "UPDATE users SET active=false",
            "DELETE FROM decisions",
        ):
            with (
                pytest.raises(ProgrammingError),
                worker.open_uow(worker.workspace_id) as u,
            ):
                u.execute(query)
        worker.heartbeat("worker", ocr=False)
        assert api.readiness()["worker"]
        order = import_order(client)
        files = {"files": ("safe.pdf", (SAMPLES / "invoice-a.pdf").read_bytes())}
        uploaded = client.post("/invoices", files=files)
        assert uploaded.status_code == 202, uploaded.text
        item = uploaded.json()["items"][0]
        queue = JobQueue(worker)
        lease = queue.claim_job("worker")
        assert lease
        process_invoice(queue, lease)
        path = "/invoices/" + item["invoice_id"]
        view = client.get(path).json()
        assert view["processing_status"] == "ready", client.get(
            "/jobs/" + item["job_id"]
        ).json()
        result = client.post(
            path + "/link-order",
            json={"order_version_id": order["version_id"]},
            version=view["revision"],
        )
        assert result.status_code == 200, result.text
        view = result.json()
        assert view["check"]["check_status"] == "matched"
        with database.open_uow(database.workspace_id) as u:
            u.execute("UPDATE memberships SET active=false")
        base = path + "/versions/" + view["document_version_id"]
        for url in (
            path,
            base + "/original",
            base + "/pages/1",
            "/checks/" + view["check"]["id"] + "/export?format=xlsx",
            "/orders",
            "/imports/orders/template",
        ):
            assert client.get(url).status_code == 401
        assert client.post("/invoices", files=files).status_code == 401
        assert (
            request(
                client.app,
                "GET",
                "/api/v1/checks/" + str(uuid4()) + "/export?format=json",
            ).status_code
            == 401
        )
    finally:
        client.app.state.db.dispose()
        worker.dispose()
        api.dispose()
