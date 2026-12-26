from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from fixtures.validate import load_cases as expand_cases


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    mode: str
    input: dict[str, Any]
    expect: dict[str, Any]
    actions: list[dict[str, Any]]


def load_cases() -> list[Case]:
    return [Case(**row) for row in expand_cases()]


def to_snapshot_input(case: Case) -> dict[str, Any]:
    data = deepcopy(case.input)
    for name in ("order", "invoice"):
        if data.get(name) is not None:
            data[name]["vat_total"] = data[name].pop("vat_amount", None)
    return {"mode": case.mode, "input": data}
