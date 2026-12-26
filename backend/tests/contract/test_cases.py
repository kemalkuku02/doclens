import ast
from pathlib import Path

import pytest

from tests.support.case_loader import load_cases, to_snapshot_input


def test_catalog():
    cases = load_cases()
    ids = {c.id for c in cases}
    assert len(cases) == len(ids) == 45
    assert ids == {
        f"{p}{i:02}" for p, count in (("T", 31), ("R", 14)) for i in range(1, count + 1)
    }


@pytest.mark.parametrize("case", load_cases(), ids=lambda c: c.id)
def test_isolated(case):
    data = to_snapshot_input(case)
    assert set(data) == {"input", "mode"}
    assert data["mode"] == ("two_way" if case.id.startswith("T") else "three_way")
    from copy import deepcopy

    copy = deepcopy(data["input"])
    for key in ("order", "invoice"):
        if copy.get(key) is not None:
            assert copy[key]["vat_total"] == case.input[key]["vat_amount"]
            copy[key]["vat_amount"] = copy[key].pop("vat_total")
    assert copy == case.input
    data["input"]["invoice"].clear()
    assert case.input["invoice"]


def test_confirmation():
    case = next(c for c in load_cases() if c.id == "T05")
    assert to_snapshot_input(case)["input"]["invoice"]["lines"][0]["price"] == "5700.00"
    assert case.actions == [{"op": "confirm_field", "path": "invoice.lines.0.price"}]
    assert case.expect["amounts"]["total_delta"] == "5000.00"


def test_application_boundary():
    for path in (Path(__file__).parents[2] / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert node.value != "expect" and "cases.json" not in node.value, path
            if isinstance(node, (ast.Name, ast.Attribute)):
                assert getattr(node, "id", getattr(node, "attr", None)) != "expect", (
                    path
                )
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [
                    getattr(node, "module", "") or ""
                ]
                assert all(
                    n.split(".")[0] not in {"fixtures", "tests", "case_loader"}
                    for n in names
                )
