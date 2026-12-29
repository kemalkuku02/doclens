"""Check release runner behavior without launching the containers."""

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts import verify


class ReleaseRunnerTests(unittest.TestCase):
    def test_runs_remaining_profiles_on_error_and_omits_absolute_paths(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            plan = {
                "broken": [(root, [str(root / "tool"), "arg"]), (root, ["later"])],
                "independent": [(root, ["other"])],
            }
            with (
                patch.object(verify, "checks", return_value=plan),
                patch.object(verify, "ROOT", root),
                patch.object(verify.subprocess, "run") as runner,
                patch("builtins.print"),
            ):
                runner.side_effect = [
                    FileNotFoundError(),
                    verify.subprocess.CompletedProcess([], 0),
                ]
                self.assertEqual(verify.run("all"), 1)
            self.assertEqual(runner.call_count, 2)
            text = (root / "var/release/verify-all.json").read_text(encoding="utf-8")
            self.assertNotIn(root.name, text)
            report = json.loads(text)
            self.assertFalse(report["ok"])
            self.assertEqual([cmd["code"] for cmd in report["commands"]], [1, 0])
            self.assertEqual(report["commands"][0]["argv"], ["tool", "arg"])
            self.assertEqual(report["commands"][1]["profile"], "independent")
            for cmd in report["commands"]:
                self.assertGreaterEqual(cmd["seconds"], 0)

    def test_all_requires_live_matrix_offline_and_load(self):
        suites = verify.checks()
        self.assertIn("tests/contract/test_release_v1.py", suites["integration"][0][1])
        for name in ("offline", "load", "e2e", "fast", "ocr", "web"):
            self.assertTrue(suites[name])
