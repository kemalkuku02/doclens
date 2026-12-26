from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy.exc import DBAPIError

from doclens.jobs import handlers
from tests.integration.test_pipeline import linked
from tests.support.assertions import assert_check
from tests.support.field_scenario import PRICE, execute_field, scenario, value


@pytest.mark.parametrize("case_id", ["T04", "T05"])
def test_field_is_not_approval(client, monkeypatch, case_id):
    case, path, view = scenario(client, monkeypatch, case_id)
    assert view["check"]["check_status"] == "blocked"
    assert "OCR_UNCERTAIN" in [f["code"] for f in view["check"]["findings"]]
    (action,) = case.actions
    response = execute_field(client, path, view, action, key="field")
    assert response.status_code == 200, response.text
    result = response.json()
    assert_check(result["check"], case.expect)
    assert response.headers["etag"] == f'"{view["revision"] + 1}"'
    assert result["check"]["id"] != view["check"]["id"]
    f = value(result)
    assert (
        f["raw_text"] == value(view)["raw_text"] and f["normalized_value"] == "5700.00"
    )
    assert (
        f["effective_value"]
        == result["invoice"]["lines"][0]["price"]
        == action.get("value", "5700.00")
    )
    assert (
        f["evidence"] == value(view)["evidence"]
        and f["review"]["actor_id"]
        and f["review"]["at"]
    )
    assert f["verification"] == case.expect["verification"][PRICE]
    if "reason" in action:
        assert action["reason"] == f["review"]["reason"]
    history = client.get(path + "/history").json()
    assert history["items"][0]["command"] == action["op"]
    assert history["items"][0]["details"]["field_id"] == f["id"]
    assert execute_field(client, path, view, action, key="field").json() == result
    assert execute_field(client, path, view, action).status_code == 409
    assert client.get(path + "/history").json() == history
    assert value(client.get("/checks/" + view["check"]["id"]).json()) == value(view)
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM field_events") == 1
        assert (
            u.scalar(
                "SELECT effective_value FROM field_values WHERE id=:id", id=f["id"]
            )
            == f["effective_value"]
        )
    for sql in (
        "UPDATE field_events SET reason='overwrite'",
        "UPDATE field_values SET raw_text='new'",
    ):
        with pytest.raises(DBAPIError), client.db.open_uow(client.db.workspace_id) as u:
            u.execute(sql)


def test_same_revision_cannot_be_overwritten(client):
    path, view = linked(client)
    url = path + "/fields/" + value(view)["id"] + "/correct"
    barrier = Barrier(2)

    def change(amount):
        barrier.wait(timeout=10)
        return client.post(
            url,
            version=view["revision"],
            json={"value": amount, "reason": "Сверено с документом"},
        )

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(change, ["5400.00", "5300.00"]))
    assert sorted(x.status_code for x in responses) == [200, 409]
    winner = next(x.json() for x in responses if x.status_code == 200)
    assert client.get(path).json() == winner
    assert winner["check"]["check_status"] == "blocked"
    assert "LINE_TOTAL_MISMATCH" in {i["code"] for i in winner["check"]["findings"]}


def test_missing_cannot_be_confirmed_and_correction_needs_reason(client, monkeypatch):
    parse = handlers.parse_file

    def missing(*args, **kwargs):
        data = parse(*args, **kwargs)
        value(data).update(
            raw_text=None,
            normalized_value=None,
            status="missing",
            evidence=[],
            reasons=["FIELD_MISSING"],
        )
        data["invoice"]["lines"][0]["price"] = None
        return data

    monkeypatch.setattr(handlers, "parse_file", missing)
    path, view = linked(client)
    url = path + "/fields/" + value(view)["id"]
    rev = view["revision"]
    assert client.post(url + "/confirm", version=rev, json={}).status_code == 422
    for invalid in [
        True,
        {},
        1.50,
        "12,512",
        "NaN",
        "-5",
        "0.00",
        None,
        5700,
        "5 700,00",
    ]:
        assert (
            client.post(
                url + "/correct",
                version=rev,
                json={"value": invalid, "reason": "Проверено"},
            ).status_code
            == 422
        )
    empty = client.post(
        url + "/correct", version=rev, json={"value": "5700.00", "reason": " "}
    )
    assert (
        empty.status_code == 422 and empty.json()["error"]["code"] == "REASON_REQUIRED"
    )
    assert client.get(path).json() == view
    payload = {"value": "5700.00", "reason": "Введено по оригиналу"}
    assert (
        client.post(
            url + "/correct",
            version=rev,
            json={**payload, "evidence": {"page_no": 8, "bbox": [0, 0, 1, 1]}},
        ).status_code
        == 422
    )
    payload["evidence"] = {"page_no": 1, "bbox": [0.6, 0.47, 0.77, 0.53]}
    response = client.post(url + "/correct", version=rev, json=payload)
    assert response.status_code == 200, response.text
    result = response.json()
    assert value(result)["review"]["origin"] == "manual"
    assert value(result)["evidence"][0]["engine"] == "manual"
    assert (
        value(result)["raw_text"] is None
        and result["check"]["check_status"] == "differences"
    )
