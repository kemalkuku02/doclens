"""Protocol checks use invented durations. They do not measure OCR."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from evaluate import checksum
from evaluation_report import check_files, latency


class BaselineTests(unittest.TestCase):
    def sample(self):
        names = [f"{n}.png" for n in range(30)]
        return [
            {
                "stage": stage,
                "ms": 100000 if stage != "measured" else i * 1000,
                "size": 10,
                "file": names[i % len(names)],
                "error": None,
                "child_max_kib": 700,
            }
            for i, stage in enumerate(["measured"] * 30 + ["cold"] + ["warmup"] * 5)
        ]

    def test_only_complete_durations(self):
        data = self.sample()
        data[4]["error"] = "DEMO_FAILURE"
        values = latency(data)
        self.assertEqual(values["p95_ms"], 28000)
        self.assertEqual(values["bytes"], 300)
        self.assertEqual(values["errors"], {"DEMO_FAILURE": 1})
        self.assertIsNone(values["queue_wait_ms"])
        with self.assertRaises(ValueError):
            latency(data[:-1])
        with self.assertRaises(ValueError):
            latency(data[1:])
        data[1]["file"] = data[2]["file"]
        with self.assertRaises(ValueError):
            latency(data)

    def test_record_rejects_modified_outputs(self):
        with TemporaryDirectory() as td:
            run = Path(td)
            p = run / "predictions.jsonl"
            p.write_text("{}\n", encoding="utf-8")
            (run / "complete.json").write_text(
                json.dumps({"predictions": checksum(p)}), encoding="utf-8"
            )
            manifests = {}
            for name in ("groups.json", "truth.json", "split.json"):
                m = run / name
                m.write_text("[]", encoding="utf-8")
                manifests[name] = checksum(m)
            (run / "provenance.json").write_text(
                json.dumps({"manifests": manifests}), encoding="utf-8"
            )
            check_files(run)
            p.write_text("edited", encoding="utf-8")
            with self.assertRaises(ValueError):
                check_files(run)
            p.write_text("{}\n", encoding="utf-8")
            (run / "truth.json").write_text("[0]", encoding="utf-8")
            with self.assertRaises(ValueError):
                check_files(run)
