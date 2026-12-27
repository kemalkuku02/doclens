import json
from io import BytesIO

from openpyxl import load_workbook

from tests.integration.test_pipeline import linked
from tests.support.api import request
from tests.support.field_scenario import value


def test_export_from_immutable_check(client):
    path, data = linked(client)
    url = "/checks/" + data["check"]["id"] + "/export"
    assert (
        request(client.app, "GET", "/api/v1" + url + "?format=json").status_code == 401
    )
    first = client.get(url + "?format=json")
    assert (
        first.status_code == 200
        and first.headers["cache-control"] == "no-store"
        and "attachment" in first.headers["content-disposition"]
    )
    original = json.loads(first.content)
    assert original["amounts"]["total_delta"] == "5000.00" and original["audit_refs"]
    assert "private" not in first.text and "storage_key" not in first.text
    changed = client.post(
        path + "/fields/" + value(data)["id"] + "/correct",
        version=data["revision"],
        json={"value": "5000.00", "reason": "Проверка пересчёта"},
    )
    assert changed.status_code == 200
    latest = client.get(
        "/checks/" + changed.json()["check"]["id"] + "/export?format=json"
    ).json()
    event = latest["history"][-1]
    assert event["previous_value"] == "5700.00" and event["value"] == "5000.00"
    assert event["path"] == "invoice.lines.0.price"
    after = client.get(url + "?format=json").json()
    assert after["freshness"] == "superseded"
    for key in [
        "fields",
        "lines",
        "check_id",
        "input_versions",
        "audit_refs",
        "as_of",
        "open_questions",
        "amounts",
    ]:
        assert after[key] == original[key]
    file = client.get(url + "?format=xlsx")
    assert file.status_code == 200
    assert "Сводка" in load_workbook(BytesIO(file.content)).sheetnames
    assert client.get(url + "?format=csv").status_code == 422
    assert client.get(url + "?format=json&decision_version=99").status_code == 404
