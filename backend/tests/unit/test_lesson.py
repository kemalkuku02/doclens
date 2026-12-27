from pathlib import Path

import pytest

from doclens.application.errors import Problem
from doclens.http.routes.lesson import lesson_path


@pytest.mark.parametrize("profile", ["local", "test"])
def test_profile_must_be_demo(tmp_path, profile):
    (tmp_path / "order-42.xlsx").write_bytes(b"synthetic")
    with pytest.raises(Problem) as e:
        lesson_path(profile, "order", tmp_path)
    assert e.value.status == 404


def test_fixed_example_names_only(tmp_path: Path):
    order = tmp_path / "order-42.xlsx"
    order.write_bytes(b"synthetic")
    assert lesson_path("demo", "order", tmp_path) == order
    for name in ("invoice", "../secrets", "order-42.xlsx"):
        with pytest.raises(Problem):
            lesson_path("demo", name, tmp_path)
