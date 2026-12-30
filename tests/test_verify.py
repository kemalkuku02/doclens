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


class ReleaseMatrixTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.fast = [
            f'<testcase classname="tests.contract.test_three_way" name="test_three_way[R{i:02}]"/>'
            for i in range(1, 13)
        ]
        self.integration = [
            f'<testcase classname="tests.contract.test_release_v1" name="test_release_matrix[T{i:02}]"/>'
            for i in range(1, 32)
        ]
        for name in (
            "test_r13_fifo_retried_accept_and_reverse",
            "test_r14_stale_even_when_caller_substitutes_fresh_revision",
        ):
            self.integration.append(
                f'<testcase classname="tests.integration.test_allocation_race" name="{name}"/>'
            )

    def read(self, fast, integration):
        for suite, cases in (("fast", fast), ("integration", integration)):
            (self.root / (suite + ".xml")).write_text(
                "<testsuites><testsuite>"
                + "".join(cases)
                + "</testsuite></testsuites>",
                encoding="utf-8",
            )
        return verify.case_matrix(self.root)

    def test_exact_release_cases_and_only_successes(self):
        result = self.read(
            self.fast + ['<testcase name="unrelated"/>'], self.integration
        )
        self.assertEqual(result["two_way"], [f"T{i:02}" for i in range(1, 32)])
        self.assertEqual(result["three_way"], [f"R{i:02}" for i in range(1, 15)])

    def test_duplicates_missing_and_unrelated_lookalikes_are_rejected(self):
        for broken in (
            self.integration[:-1],
            self.integration + self.integration[:1],
            [*self.integration[1:], self.integration[0].replace("release_v1", "other")],
            [*self.integration[1:], self.integration[1]],
        ):
            with self.assertRaises(ValueError):
                self.read(self.fast, broken)
        with self.assertRaises(ValueError):
            self.read(self.fast[:-1], [*self.integration, self.fast[-1]])

    def test_skipped_or_failed_case_does_not_count(self):
        for element in ("skipped", "failure", "error"):
            broken = self.fast[-1].replace("/>", f"><{element}/></testcase>")
            with self.assertRaises(ValueError):
                self.read([*self.fast[:-1], broken], self.integration)
