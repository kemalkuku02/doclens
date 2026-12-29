"""Make the repository's synthetic validator available only during testing."""

import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[2]))
pytest_plugins = ("tests.support.postgres",)


def pytest_sessionfinish(session, exitstatus):
    """A release cannot be green if a required case was skipped or marked xfail."""
    terminal = session.config.pluginmanager.get_plugin("terminalreporter")
    if (
        exitstatus == 0
        and terminal is not None
        and any(terminal.stats.get(code) for code in ("skipped", "xfailed", "xpassed"))
    ):
        terminal.write_line("DocLens: unexpected skipped / xfail / xpass results")
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
