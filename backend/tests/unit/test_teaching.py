from copy import deepcopy

import pytest

from doclens.jobs.teaching import replay_price


def sample():
    return {
        "source_hash": "e" * 64,
        "invoice": {"lines": [{"price": "1000.00", "line_total": "2000.00"}]},
        "fields": [
            {
                "path": "invoice.lines.0.price",
                "normalized_value": "1000.00",
                "evidence": [{"page": 1}],
            }
        ],
        "diagnostics": [],
        "extractor_version": "text-1",
    }


def test_replay_is_never_available_for_local():
    data = sample()
    with pytest.raises(ValueError):
        replay_price(data, "local", "e" * 64 + ":1700.00")
    assert data == sample()


def test_only_the_deliberately_selected_file_can_be_simulated():
    data = sample()
    before = deepcopy(data)
    replay_price(data, "test", "a" * 64 + ":1700.00")
    assert data == before
    replay_price(data, "demo", "e" * 64 + ":1700.00")
    assert data["invoice"]["lines"] == [{"price": "1700.00", "line_total": "2000.00"}]
    assert data["diagnostics"] == ["Симуляция ошибки OCR"]
    assert data["fields"][0]["status"] == "uncertain"
    assert data["fields"][0]["evidence"] == before["fields"][0]["evidence"]
    assert data["fields"][0]["normalized_value"] == "1700.00"


def test_no_defect_by_default():
    data = sample()
    replay_price(data, "local", "")
    assert data == sample()
