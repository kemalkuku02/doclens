"""Drive immutable snapshots and real HTTP commands without passing expected results."""

from doclens.domain.reconcile import reconcile
from doclens.domain.types import Policy, Snapshot
from tests.integration.test_decisions import accept
from tests.integration.test_duplicates import duplicate
from tests.integration.test_pipeline import linked
from tests.support.assets import SAMPLES
from tests.support.field_scenario import execute_field, recorded


def exercise_two_way(client, monkeypatch, data, actions):
    source = data["input"]
    evidence = source["evidence"]
    if not actions and not evidence["seen"]:
        result = reconcile(Snapshot.from_input(**data), Policy())
        assert result == reconcile(Snapshot.from_input(**data), Policy())
        return {"check": result.to_dict()}
    if evidence["seen"]:
        (old,) = evidence["seen"]
        assert old["file_id"] != evidence["file_id"]
        _, first = linked(client, "invoice-a.pdf")
        for key in ("supplier_id", "number", "date", "currency", "total"):
            assert first["invoice"][key] == old[key]
        path, view = duplicate(client, evidence["file_id"])
        assert [x["invoice_id"] for x in view["duplicates"]] == [first["invoice_id"]]
        response = client.post(
            path + "/link-order",
            json={"order_version_id": first["order"]["version_id"]},
            version=view["revision"],
        )
        assert response.status_code == 200, response.text
        view = response.json()
    else:
        path, view = recorded(client, monkeypatch, source)
    assert view["order"]["total"] == source["order"]["total"]
    for key in ("currency", "total", "vat_total", "supplier_id"):
        assert view["invoice"][key] == source["invoice"][key]
    for key in ("price", "qty", "line_total", "sku"):
        assert view["invoice"]["lines"][0][key] == source["invoice"]["lines"][0][key]
    outcome = {}
    for index, step in enumerate(actions):
        op = step["op"]
        if op == "repeat_upload":
            response = client.post(
                "/invoices",
                files={"files": ("copy.pdf", (SAMPLES / "invoice-a.pdf").read_bytes())},
            )
            assert response.status_code == 202
            (item,) = response.json()["items"]
            assert item["existing"] and item["invoice_id"] == view["invoice_id"]
            outcome["same_revision"] = item["revision"] == view["revision"]
            assert client.get(path).json() == view
            continue
        if op in ("correct_field", "confirm_field"):
            assert view["check"]["check_status"] == "blocked"
            response = execute_field(client, path, view, step)
        elif op in ("accept", "dispute"):
            payload = (
                accept(view, step["reason"])
                if op == "accept"
                else {
                    "check_id": view["check"]["id"],
                    "decision": "disputed",
                    "reason": step["reason"],
                }
            )
            response = client.post(
                path + "/decisions", version=view["revision"], json=payload
            )
        else:
            raise AssertionError(f"Unknown action {op}")
        if response.status_code != 200:
            assert index == len(actions) - 1
            outcome["action_error"] = {
                "http": response.status_code,
                "code": response.json()["error"]["code"],
            }
            assert client.get(path).json() == view
        else:
            view = response.json()
            assert view == client.get(path).json()
    outcome["check"] = client.get(path).json()["check"]
    return outcome
