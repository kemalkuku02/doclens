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
    from tests.integration.test_allocation_race import accepted, reverse, submit
    from tests.integration.test_receipts import balance, receive, returning, switch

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
                for table in (
                    "stock_events",
                    "allocations",
                    "reversals",
                    "allocation_reviews",
                    "returns",
                ):
                    assert not u.scalar(
                        f"SELECT has_table_privilege('{table}','UPDATE, DELETE')"
                    )
                    if db is worker:
                        assert not u.scalar(
                            f"SELECT has_table_privilege('{table}','INSERT')"
                        )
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
        changed = switch(client, order)
        assert changed.status_code == 201, changed.text
        receipt = receive(client, qty=10)
        check = client.post(
            path + "/link-order",
            version=view["revision"],
            json={"order_version_id": changed.json()["version_id"]},
        )
        assert check.status_code == 200, check.text
        saved = accepted(submit(client, path, check.json(), "limited"))
        response = client.post(
            "/returns",
            version=saved["current_ledger_revision"],
            json=returning(receipt["lines"][0]),
        )
        assert response.status_code == 201, response.text
        warning = client.get(path).json()
        assert warning["stock_warnings"][0]["available"] == -3
        assert reverse(client, path, warning).status_code == 200
        assert balance(client, order)["lines"][0]["receipt_available"] == 7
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
            "/orders/" + order["order_id"] + "/balance",
            "/receipts/" + receipt["receipt_id"] + "/original",
            "/imports/receipts/template",
        ):
            assert client.get(url).status_code == 401
        assert client.post("/invoices", files=files).status_code == 401
        assert submit(client, path, check.json(), "limited").status_code == 401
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
