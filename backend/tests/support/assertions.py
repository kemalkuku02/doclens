def assert_check(actual, expected):
    codes = {item["code"] for item in actual["findings"]}
    assert set(expected.get("must_have", ())) <= codes
    assert not set(expected.get("must_not_have", ())) & codes
    assert actual["check_status"] == expected["check_status"]
    assert actual["decision_status"] == expected["decision_status"]
    if actual["check_status"] == "matched":
        assert not codes
    if "amounts" in expected:
        assert actual["amounts"] == expected["amounts"]
    if actual["check_status"] in {"blocked", "not_run"}:
        assert actual["amounts"] is None
        assert not actual["accept_allowed"]
    for path, status in expected.get("verification", {}).items():
        assert actual["verification"][path] == status
    for code, ids in expected.get("affected_lines", {}).items():
        assert sorted(
            f["line_id"] for f in actual["findings"] if f["code"] == code
        ) == sorted(ids)
    if "accept_allowed" in expected:
        assert actual["accept_allowed"] == expected["accept_allowed"]
