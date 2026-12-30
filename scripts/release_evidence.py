"""Check release numbers against local evidence. No network or original files."""

import argparse
import json
import math
from datetime import datetime
from pathlib import Path

if __package__:
    from .load_check import aggregate, verify_result
    from .verify import case_matrix
else:
    from load_check import aggregate, verify_result
    from verify import case_matrix

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "var/release"
SUITES = {"fast", "integration", "ocr", "web", "offline", "load", "e2e"}


def require_suites(result):
    commands = result["commands"]
    if (
        result["ok"] is not True
        or set(result["profiles"]) != SUITES
        or any(result["profiles"].values())
        or {command["profile"] for command in commands} != SUITES
        or any(
            c["code"] or not math.isfinite(c["seconds"]) or c["seconds"] < 0
            for c in commands
        )
    ):
        raise ValueError("Check all verification suites")


def coverage_counts(report):
    result = {}
    for area, minimum in (("domain", 95), ("backend", 80)):
        files = [
            data["summary"]
            for name, data in report["files"].items()
            if "domain" in name.replace("\\", "/").split("/") or area == "backend"
        ]
        totals = {
            key: sum(row[key] for row in files)
            for key in (
                "covered_lines",
                "num_statements",
                "covered_branches",
                "num_branches",
            )
        }
        if (
            not totals["num_branches"]
            or totals["covered_branches"] * 100 < totals["num_branches"] * minimum
        ):
            raise ValueError(f"Check branch coverage: {area}")
        result[area] = totals
    return result


def highlight(ui):
    measured = aggregate(ui["samples_ms"])
    if (
        ui["warmups"] != 5
        or any(ui[k] != v for k, v in measured.items())
        or max(ui["samples_ms"]) > 200
        or min(ui["samples_ms"]) <= 0
    ):
        raise ValueError("Check loaded-page timing and budget")


def collect(path):
    def read(name):
        return json.loads((OUT / name).read_text(encoding="utf-8"))

    verify = read("verify-all.json")
    require_suites(verify)
    start = datetime.fromisoformat(verify["start_utc"]).timestamp()
    end = (OUT / "verify-all.json").stat().st_mtime
    for name in ("highlight.json", "load.json", "fast.xml", "integration.xml"):
        if not start <= (OUT / name).stat().st_mtime <= end:
            raise ValueError(f"Fresh result needed: {name}")
    if verify.get("cases") != case_matrix(OUT):
        raise ValueError("Check release matrix")
    ui = read("highlight.json")
    highlight(ui)
    load = read("load.json")
    if (
        load["failures"]
        or verify_result(load)
        or load["rows"] != 100
        or load["warmups"] != 5
    ):
        raise ValueError("Check load tests")
    for key in ("recheck_ms", "correction_ms", "feed_ms"):
        if aggregate(load["observations_ms"][key]) != load[key]:
            raise ValueError(f"Numbers differ from observations: {key}")
    coverage = coverage_counts(json.loads(path.read_text(encoding="utf-8")))
    return {"verify": verify, "coverage": coverage, "load": load, "highlight": ui}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--coverage", type=Path, required=True)
    evidence = collect(parser.parse_args().coverage)
    target = OUT / "evidence.json"
    target.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence["coverage"]))
