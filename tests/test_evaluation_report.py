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

    def test_execution_profile_and_file_order(self):
        from evaluation_report import validate_series

        data = self.sample()
        files = sorted(row["file"] for row in data[:30])
        measured = sorted(data[:30], key=lambda row: row["file"])
        correct = [
            dict(measured[0], stage="cold"),
            *[dict(r, stage="warmup") for r in measured[1:6]],
            *measured,
        ]
        validate_series(correct, files)
        for incomplete in (
            data,
            correct[1:],
            [correct[0], *correct[2:], correct[1]],
            [*correct[:6], *measured[:-1], measured[0]],
        ):
            with self.assertRaises(ValueError):
                validate_series(incomplete, files)

    def test_each_raster_must_prove_its_engine(self):
        from evaluation_report import validate_engines

        runtime = {
            "detector": "abc",
            "recognizer": "def",
            "versions": {"rapidocr": "one", "onnxruntime": "two"},
        }
        ocr = {
            "detector_sha256": "abc",
            "recognizer_sha256": "def",
            "rapidocr": "one",
            "onnxruntime": "two",
        }
        raster = {"engine": "ocr", "transforms": {"ocr": ocr}}
        text = {"engine": "text", "transforms": {}}
        validate_engines([raster], runtime, "photo")
        validate_engines([text], runtime, "text")
        for empty in [[], [text], [{"engine": "ocr", "transforms": {}}]]:
            with self.assertRaises(ValueError):
                validate_engines(empty, runtime, "scan")
        for key in ocr:
            page = dict(raster, transforms={"ocr": ocr | {key: "changed"}})
            with self.assertRaises(ValueError):
                validate_engines([page], runtime, "photo")
        with self.assertRaises(ValueError):
            validate_engines([raster], runtime, "text")

    def test_scoring_fails_cleanly_on_incomplete_or_stale_runs(self):
        from unittest.mock import patch

        from evaluate import score_run

        with TemporaryDirectory() as td:
            run = Path(td)
            with self.assertRaisesRegex(SystemExit, "Незавершённый") as missing:
                score_run(run)
            self.assertNotIn(td, str(missing.exception))
            (run / "complete.json").write_text("{}", encoding="utf-8")
            with (
                patch(
                    "evaluation_report.report", side_effect=ValueError("private path")
                ),
                self.assertRaisesRegex(SystemExit, "провер") as changed,
            ):
                score_run(run)
            self.assertNotIn("private path", str(changed.exception))
            self.assertFalse((run / "baseline.json").exists())
