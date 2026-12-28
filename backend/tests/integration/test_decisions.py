from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from sqlalchemy.exc import DBAPIError

from tests.integration.test_pipeline import import_order, linked, process
from tests.support.api import Client
from tests.support.assertions import assert_check
from tests.support.field_scenario import execute_field, scenario


def accept(view, reason="Подтверждено отделом закупок"):
    return {
        "check_id": view["check"]["id"],
        "decision": "accepted",
        "reason_by_finding": {f["id"]: reason for f in view["check"]["findings"]},
    }


@pytest.mark.parametrize("identifier", ["T05", "T06", "T07", "T30", "T31"])
def test_separate_business_decision(client, monkeypatch, identifier):
    case, path, view = scenario(client, monkeypatch, identifier)
    for step in case.actions:
        if step["op"] == "confirm_field":
            assert "accept_with_reason" not in view["allowed_actions"]
            assert (
                client.post(
                    path + "/decisions", version=view["revision"], json=accept(view)
                ).status_code
                == 422
            )
            changed = execute_field(client, path, view, step)
            assert changed.status_code == 200, changed.text
            view = changed.json()
            assert view["check"]["decision_status"] == "pending"
            assert "accept_with_reason" in view["allowed_actions"]
            continue
        data = (
            accept(view, step["reason"])
            if step["op"] == "accept"
            else {
                "check_id": view["check"]["id"],
                "decision": "disputed",
                "reason": step["reason"],
            }
        )
        kwargs = {"json": data, "key": "business-decision", "version": view["revision"]}
        url = path + "/decisions"
        response = client.post(url, **kwargs)
        if error := case.expect.get("action_error"):
            assert response.status_code == error["http"]
            assert response.json()["error"]["code"] == error["code"]
            assert client.get(path).json() == view
            continue
        assert response.status_code == 200, response.text
        assert client.post(url, **kwargs).json() == response.json()
        assert (
            client.post(
                url, **{**kwargs, "json": {**data, "reason": "Другое"}}
            ).status_code
            == 409
        )
        saved = response.json()
        assert saved["revision"] == view["revision"] + 1
        assert saved["check"]["findings"] == view["check"]["findings"]
        assert saved["check"]["id"] == view["check"]["id"]
        assert saved["decisions"][0]["actor"] and "reverse" in saved["allowed_actions"]
        assert not saved["check"]["accept_allowed"]
        assert client.get(path).json() == saved
        assert (
            client.get("/invoices?status=" + case.expect["decision_status"]).json()[
                "items"
            ][0]["decision_status"]
            == case.expect["decision_status"]
        )
        view = saved
    assert_check(view["check"], case.expect)


def test_reverse_and_export_are_versioned(client):
    path, initial = linked(client)
    check_id = initial["check"]["id"]
    saved_path = "/checks/" + check_id
    url = saved_path + "/export?format=json"
    for data in (
        {"reason_by_finding": {"fake": "Утверждено"}},
        {"total": "0.00"},
        {"reason_by_finding": {}},
        {"reason_by_finding": {initial["check"]["findings"][0]["id"]: "  "}},
    ):
        response = client.post(
            path + "/decisions",
            version=initial["revision"],
            json={**accept(initial), **data},
        )
        assert response.status_code == 422, response.text
    stale = client.post(
        path + "/decisions",
        version=initial["revision"],
        json={**accept(initial), "check_id": str(uuid4())},
    )
    assert stale.status_code == 409
    final = client.post(
        path + "/decisions", version=initial["revision"], json=accept(initial)
    ).json()
    assert client.get(saved_path).json() == final
    rev = final["revision"]
    assert client.post(path + "/recheck", version=rev, json={}).status_code == 409
    assert (
        client.post(
            path + "/link-order", version=rev, json={"order_version_id": None}
        ).status_code
        == 409
    )
    body = {"decision_id": final["decisions"][-1]["id"], "reason": "Основание отозвано"}
    assert (
        client.post(
            path + "/reverse", version=rev, json={**body, "reason": " "}
        ).status_code
        == 422
    )
    assert (
        client.post(
            path + "/reverse", version=rev, json={**body, "decision_id": str(uuid4())}
        ).status_code
        == 409
    )
    undo = client.post(path + "/reverse", version=rev, json=body, key="reverse")
    assert undo.status_code == 200, undo.text
    assert (
        client.post(path + "/reverse", version=rev, json=body, key="reverse").json()
        == undo.json()
    )
    pending = undo.json()
    assert (
        pending["check"]["decision_status"] == "pending"
        and pending["check"]["accept_allowed"]
    )
    assert pending["decisions"][-1]["previous_decision_id"] == body["decision_id"]
    assert (
        client.post(path + "/recheck", version=pending["revision"], json={}).json()
        == pending
    )
    for v, status, opened in ((0, "pending", 1), (1, "accepted", 0), (2, "pending", 1)):
        report = client.get(url + "&decision_version=" + str(v)).json()
        assert (
            report["decision_status"] == status
            and len(report["open_questions"]) == opened
        )
        assert len(report["decisions"]) == report["decision_version"] == v
        assert (
            len(
                [
                    e
                    for e in report["history"]
                    if e["command"] in ("decide_check", "reverse_decision")
                ]
            )
            == v
        )
    book = load_workbook(
        BytesIO(
            client.get(saved_path + "/export?format=xlsx&decision_version=1").content
        )
    )
    assert any(
        "Подтверждено отделом закупок" in str(c.value)
        for row in book["Вопросы"]
        for c in row
    )
    reversed_report = load_workbook(
        BytesIO(client.get(saved_path + "/export?format=xlsx").content)
    )
    history = {str(c.value) for row in reversed_report["История"] for c in row}
    assert {
        "Подтверждено отделом закупок",
        "Основание отозвано",
        "Решение отменено",
    } <= history
    with pytest.raises(DBAPIError), client.db.open_uow(client.db.workspace_id) as u:
        u.execute("UPDATE decisions SET reason='перезапись' WHERE workspace_id=:ws")
    with client.db.open_uow(client.db.workspace_id) as u:
        assert not u.scalar(
            "SELECT count(*) FROM active_acceptances WHERE workspace_id=:ws"
        )
        assert (
            u.scalar(
                "SELECT snapshot->'check'->>'decision_status' FROM checks WHERE workspace_id=:ws AND id=:id",
                id=check_id,
            )
            == "pending"
        )
    assert (
        client.post(
            path + "/decisions", version=pending["revision"], json=accept(pending)
        ).status_code
        == 200
    )


def test_concurrent_full_order_and_same_check(client):
    order = import_order(client)
    first = linked(client, "invoice-a.pdf", order)
    second = linked(client, "invoice-c.pdf", order)
    sessions = [Client(client.db), Client(client.db)]
    barrier = Barrier(3)

    def submit(pair, operator):
        path, view = pair
        barrier.wait(timeout=10)
        return operator.post(
            path + "/decisions", version=view["revision"], json=accept(view)
        )

    with ThreadPoolExecutor(3) as pool:
        results = list(pool.map(submit, [first, first, second], [client, *sessions]))
    assert sorted(r.status_code for r in results) == [200, 409, 422]
    assert client.get(first[0]).json()["check"]["decision_status"] == "accepted"
    assert client.get(second[0]).json()["check"]["decision_status"] == "pending"
    with client.db.open_uow(client.db.workspace_id) as u:
        assert (
            u.scalar(
                "SELECT count(*) FROM active_acceptances WHERE workspace_id=:ws AND purpose='order'"
            )
            == 1
        )
        assert u.scalar("SELECT count(*) FROM decisions WHERE workspace_id=:ws") == 1


def test_draft_is_local_and_minimal(client):
    path, view = linked(client)
    draft = client.post("/checks/" + view["check"]["id"] + "/draft", json={})
    assert draft.status_code == 200, draft.text
    text = draft.json()["text"].replace("\u00a0", " ").replace("\u202f", " ")
    for expected in ["148", "42", "D-10", "5 700", "5 200", "5 000", "10"]:
        assert expected in text
    assert view["invoice"]["supplier_inn"] not in text and view["filename"] not in text
    assert client.get(path).json() == view


def test_cannot_accept_without_comparison(client):
    path, view = process(client)
    response = client.post(
        path + "/decisions", json=accept(view), version=view["revision"]
    )
    assert response.status_code == 422
    assert (
        "accept" not in view["allowed_actions"]
        and "accept_with_reason" not in view["allowed_actions"]
    )


def test_all_findings_and_atomic_commit(client, monkeypatch):
    from doclens.application.commands import Command
    from tests.support.assets import book

    order = import_order(client, book({"K2": 9, "N2": "46800.00"}))
    path, view = linked(client, order=order)
    payload = accept(view)
    reasons = payload["reason_by_finding"]
    assert len(reasons) == 2
    partial = {**payload, "reason_by_finding": {next(iter(reasons)): "Принято"}}
    url = path + "/decisions"
    after = client.post(url, version=view["revision"], json=partial)
    assert (
        after.status_code == 422 and after.json()["error"]["code"] == "REASON_REQUIRED"
    )
    kwargs = {"version": view["revision"], "json": payload, "key": "recover"}
    with monkeypatch.context() as patch:

        def abort(*args, **kwargs):
            raise RuntimeError("audit failed")

        patch.setattr(Command, "audit", abort)
        with pytest.raises(RuntimeError, match="audit failed"):
            client.post(url, **kwargs)
    assert client.get(path).json() == view
    with client.db.open_uow(client.db.workspace_id) as u:
        for table in ["decisions", "active_acceptances", "accepted_findings"]:
            assert not u.scalar(f"SELECT count(*) FROM {table} WHERE workspace_id=:ws")
    assert client.post(url, **kwargs).status_code == 200


def test_stale_order_and_dispute_edit(client):
    from tests.support.assets import book

    path, view = linked(client)
    dispute = client.post(
        path + "/decisions",
        version=view["revision"],
        json={
            "check_id": view["check"]["id"],
            "decision": "disputed",
            "reason": "Проверить цену",
        },
    ).json()
    repeated = client.post(
        path + "/recheck", version=dispute["revision"], json={}
    ).json()
    assert repeated == dispute
    updated = import_order(client, book({"M2": "5700.00", "N2": "57000.00"}), version=1)
    different = client.post(
        path + "/link-order",
        version=dispute["revision"],
        json={"order_version_id": updated["version_id"]},
    ).json()
    assert (
        different["check"]["decision_status"] == "pending"
        and not different["decisions"]
    )
    old = client.get("/checks/" + view["check"]["id"]).json()
    assert old["check"]["decision_status"] == "disputed" and old["allowed_actions"] == [
        "export"
    ]
    import_order(client, book({"M2": "5700.01", "N2": "57000.10"}), version=2)
    assert (
        client.post(
            path + "/decisions", version=different["revision"], json=accept(different)
        ).status_code
        == 409
    )
