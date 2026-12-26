"""Run with python -m tests.support.run_probe from backend (PYTHONPATH=src)."""

import json
import os
import platform
import socket
import sys
import tempfile
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

from doclens.extraction.ocr_adapter import _load
from doclens.extraction.probe import probe
from tests.support.probe_set import build

ROOT = Path(__file__).resolve().parents[3]


def run(report_path: Path):
    data = {
        "scope": "Synthetic development set only, no held-out evaluation",
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "cpu": platform.processor(),
        "threads": 2,
        "packages": {
            n: version(n)
            for n in [
                "rapidocr",
                "onnxruntime",
                "opencv-python-headless",
                "pdfplumber",
                "pypdfium2",
                "pillow",
                "reportlab",
            ]
        },
        "weights": json.loads((ROOT / "var/weights/manifest.json").read_text()),
        "comparison": {},
    }
    with (
        tempfile.TemporaryDirectory() as work,
        patch.object(socket.socket, "connect", side_effect=AssertionError("network")),
        patch.dict(os.environ, {"HOME": work, "USERPROFILE": work}),
    ):
        cases = build(Path(work))
        for detector in ("v6", "v5"):
            _load.cache_clear()
            tests = {}
            data["comparison"][detector] = tests
            for phase in ("first", "repeat"):
                report = probe(
                    [ROOT / "samples/invoice-a.pdf", ROOT / "samples/scan-a.png"],
                    detector=detector,
                )
                tests[phase] = {
                    "seconds": round(report.seconds, 3),
                    "rss_bytes": report.ram_bytes,
                    "pages": len(report.pages),
                    "lines": [p.text.splitlines() for p in report.pages],
                    "cyrillic": [
                        any("А" <= c <= "я" for c in p.text) for p in report.pages
                    ],
                }
            rows = []
            for case in cases:
                report = probe([case.path], detector=detector)
                page = report.pages[case.page - 1]
                x = [p[0] for p in case.polygon]
                y = [p[1] for p in case.polygon]
                hit = [
                    r
                    for r in page.regions
                    if min(x) <= sum(p[0] for p in r.polygon) / 4 <= max(x)
                    and min(y) <= sum(p[1] for p in r.polygon) / 4 <= max(y)
                ]
                rows.append(
                    dict(
                        asdict(case),
                        path=case.path.name,
                        seconds=round(report.seconds, 3),
                        rss_bytes=report.ram_bytes,
                        pages=len(report.pages),
                        price_read=case.price
                        in (
                            page.text
                            if page.method == "text"
                            else "".join(r.text for r in hit)
                        ).replace(" ", ""),
                        region=[asdict(r) for r in hit],
                    )
                )
            tests["documents"] = rows
            print(
                detector,
                tests["first"]["seconds"],
                tests["repeat"]["seconds"],
                [(r["path"], r["price_read"]) for r in rows],
                flush=True,
            )
    report_path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    run(ROOT / "docs/quality/probe.json")
