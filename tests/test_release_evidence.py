import unittest

from scripts.release_evidence import coverage_counts, highlight, require_suites


class ReleaseEvidenceTests(unittest.TestCase):
    def test_domain_and_backend_are_weighted_by_actual_branches(self):
        def stats(covered, total):
            return {
                "summary": {
                    "covered_lines": 10,
                    "num_statements": 10,
                    "covered_branches": covered,
                    "num_branches": total,
                }
            }

        files = {
            "src/doclens/domain/a.py": stats(94, 99),
            r"src\doclens\domain\b.py": stats(1, 1),
            "src/doclens/api.py": stats(65, 100),
        }
        result = coverage_counts({"files": files})
        self.assertEqual(result["backend"]["covered_branches"], 160)
        self.assertEqual(result["domain"]["covered_branches"], 95)
        files["src/doclens/domain/a.py"] = stats(93, 99)
        files["src/doclens/api.py"] = stats(98, 100)
        with self.assertRaises(ValueError):
            coverage_counts({"files": files})
        with self.assertRaises(ValueError):
            coverage_counts({"files": {"other.py": stats(100, 100)}})

    def test_reject_incomplete_or_failed_suites(self):
        suites = {
            k: 0
            for k in ("fast", "integration", "ocr", "web", "offline", "e2e", "load")
        }
        success = {
            "ok": True,
            "profiles": suites,
            "commands": [
                {"profile": name, "code": 0, "seconds": 0.1} for name in suites
            ],
        }
        require_suites(success)
        for faulty in [
            {**success, "ok": False},
            {**success, "profiles": {**suites, "load": 1}},
            {**success, "commands": success["commands"][:-1]},
            {
                **success,
                "commands": success["commands"]
                + [{"profile": "fast", "code": 1, "seconds": 1.0}],
            },
        ]:
            with self.assertRaises(ValueError):
                require_suites(faulty)

    def test_no_hidden_slow_click_or_stale_percentile(self):
        ui = {
            "samples_ms": [20] * 36,
            "cold": 20,
            "count": 30,
            "warmups": 5,
            "p50": 20,
            "p95": 20,
            "max": 20,
        }
        highlight(ui)
        for faulty in [
            {**ui, "p50": 10},
            {**ui, "samples_ms": [20] * 35 + [201], "max": 201},
            {**ui, "samples_ms": [20] * 35},
        ]:
            with self.assertRaises(ValueError):
                highlight(faulty)
