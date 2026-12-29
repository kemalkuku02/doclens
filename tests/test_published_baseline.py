"""An offline reviewer can cross-check published numbers without the private workdir."""

import json
import sys
import unittest
from collections import Counter
from math import ceil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from evaluation_report import markdown

REPORTS = ROOT / "docs/quality"


class PublicReportTests(unittest.TestCase):
    def test_numeric_and_human_reports_match(self):
        doc = json.loads((REPORTS / "baseline.json").read_bytes())
        written = (REPORTS / "baseline.md").read_text(encoding="utf-8")
        self.assertEqual(markdown(doc), written)
        self.assertIn("Отложенный макет", written)
        self.assertIn("Критических ошибок вне очереди", written)
        self.assertIn("отложенных страниц", written)
        self.assertIn("Первая рамка у числовых полей",written)
        self.assertIn("90/90 (100.0 %)",written)

    def test_identical_inputs_and_coverage(self):
        initial, followup = [
            json.loads((REPORTS / f).read_bytes())
            for f in ("baseline-initial.json", "baseline.json")
        ]
        self.assertEqual(initial["membership"], followup["membership"])
        self.assertEqual(initial["fonts"], followup["fonts"])
        self.assertEqual(
            initial["measurement"]["manifests"], followup["measurement"]["manifests"]
        )
        for doc in (initial, followup):
            self.assertTrue(doc["simulated_suppliers"])
            self.assertEqual(len(doc["membership"]), 90)
            self.assertEqual(len({x["hash"] for x in doc["membership"]}), 90)
            self.assertEqual(len({x["id"] for x in doc["samples"]}), 90)
            by_id = {s["id"]: s for s in doc["samples"]}
            self.assertEqual(set(by_id), {a["id"] for a in doc["membership"]})
            self.assertTrue(all(x["simulated"] for x in doc["membership"]))
            for key in ["supplier", "layout", "group"]:
                for val in {x[key] for x in doc["membership"]}:
                    parts = {x["split"] for x in doc["membership"] if x[key] == val}
                    self.assertEqual(len(parts), 1)
            for medium, data in doc["by_medium"].items():
                cohort = [a for a in doc["membership"] if a["medium"] == medium]
                self.assertEqual(len(cohort), 30)
                timing = doc["timing"][medium]
                durations = sorted(by_id[a["id"]]["ms"] for a in cohort)
                self.assertEqual(timing["p50_ms"], durations[14])
                self.assertEqual(timing["p95_ms"], durations[28])
                self.assertEqual(
                    sum(by_id[a["id"]]["bytes"] for a in cohort), timing["bytes"]
                )
                self.assertEqual(data["rows"], 90)
                self.assertEqual(data["changes"], 20)
                self.assertEqual(
                    sum(
                        f["readable"] + f["unreadable"] for f in data["fields"].values()
                    ),
                    750,
                )
                for only_test in [False, True]:
                    ids = {
                        a["id"]
                        for a in cohort
                        if not only_test or a["split"] == "holdout"
                    }
                    group = doc["holdout"][medium] if only_test else data
                    self.assertEqual(group["documents"], len(ids))
                    self.assertEqual(
                        group["changes"],
                        sum(
                            group["changes_" + status]
                            for status in ("found", "blocked", "silent")
                        ),
                    )
                    counts = Counter(
                        x["kind"] for x in doc["issues"] if x["document"] in ids
                    )
                    self.assertEqual(
                        counts["reference"],
                        group["geometry"]["annotated"] - group["geometry"]["hits"],
                    )
                    self.assertEqual(
                        counts["extra"],
                        sum(f["extra"] for f in group["fields"].values()),
                    )
                    self.assertEqual(
                        counts["wrong"] + counts["missing"],
                        sum(
                            f["readable"] - f["correct"]
                            for f in group["fields"].values()
                        ),
                    )
                    self.assertEqual(
                        counts["missing"],
                        sum(f["missing"] for f in group["fields"].values()),
                    )
                    q = group["queue"]
                    self.assertEqual(len({v["mandatory"] for v in q.values()}), 1)
                    self.assertLessEqual(q["30"]["missed"], q["20"]["missed"])
                    self.assertLessEqual(q["20"]["missed"], q["10"]["missed"])
                    if only_test:
                        self.assertEqual(len(ids), 6)
                        ms = sorted(by_id[x]["ms"] for x in ids)
                        if doc is followup:
                            self.assertEqual(
                                doc["holdout_timing"][medium]["p95_ms"],
                                ms[ceil(len(ms) * 0.95) - 1],
                            )
