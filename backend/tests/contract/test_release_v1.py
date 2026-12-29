"""Exhaustive v1 release gate. All stateful cases use a new PostgreSQL database."""

from copy import deepcopy

import pytest

from tests.support.assertions import assert_check
from tests.support.case_loader import load_cases, to_snapshot_input
from tests.support.release import exercise_two_way

EXAMPLES = [case for case in load_cases() if case.mode == "two_way"]


def test_v1_matrix_is_complete():
    assert len(EXAMPLES) == 31
    assert {case.id for case in EXAMPLES} == {f"T{i:02}" for i in range(1, 32)}


@pytest.mark.parametrize("case", EXAMPLES, ids=lambda c: c.id)
def test_release_matrix(case, request, monkeypatch):
    data = to_snapshot_input(case)
    reference = deepcopy(data)
    client = (
        request.getfixturevalue("client")
        if case.actions or data["input"]["evidence"]["seen"]
        else None
    )
    outcome = exercise_two_way(client, monkeypatch, data, deepcopy(case.actions))
    assert data == reference
    assert outcome.get("action_error") == case.expect.get("action_error")
    if "same_revision" in case.expect:
        assert outcome["same_revision"] == case.expect["same_revision"]
    assert_check(outcome["check"], case.expect)
