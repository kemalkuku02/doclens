"""Run inside the offline CPU worker with a read-only directory of opaque files.

This executable does not receive purchase orders, reference fields, templates,
splits, document labels, or the path to the host repository.
"""

import json
import resource
import sys
import time
from importlib.metadata import version
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from doclens.application.errors import Problem
from doclens.extraction.isolated import parse_file
from doclens.extraction.models import DETECTORS, RECOGNIZER, checked_models


def info():
    import onnxruntime

    onnxruntime.disable_telemetry_events()

    if (
        "CPUExecutionProvider" not in onnxruntime.get_available_providers()
        or checked_models() is None
    ):
        raise SystemExit("Local CPU OCR is unavailable")
    cpu = next(
        (
            s.split(":", 1)[1].strip()
            for s in Path("/proc/cpuinfo").read_text().splitlines()
            if s.startswith("model name")
        ),
        "unknown",
    )
    meta = {
        "cpu": cpu,
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "ocr_threads": 2,
        "cpu_max": Path("/sys/fs/cgroup/cpu.max").read_text().strip(),
        "memory_max": Path("/sys/fs/cgroup/memory.max").read_text().strip(),
        "vm_memory": Path("/proc/meminfo").read_text().splitlines()[0],
        "detector": DETECTORS["v6"].sha256,
        "recognizer": RECOGNIZER.sha256,
        "versions": {
            k: version(k)
            for k in (
                "onnxruntime",
                "rapidocr",
                "opencv-python-headless",
                "pypdfium2",
                "pillow",
            )
        },
    }
    print(json.dumps({"runtime": meta}), flush=True)


def process(path, stage):
    options = {
        "enable_ocr": True,
        "version_id": str(uuid5(NAMESPACE_URL, path.name)),
        "dpi": 200,
    }
    start = time.perf_counter_ns()
    error = None
    output = None
    try:
        output = parse_file(path, "extract", options=options)
    except Problem as exc:
        error = exc.code
    elapsed = (time.perf_counter_ns() - start) / 1e6
    peak = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    row = {
        "stage": stage,
        "file": path.name,
        "ms": round(elapsed, 3),
        "size": path.stat().st_size,
        "child_max_kib": peak,
        "error": error,
    }
    if stage == "measured":
        row["prediction"] = output
    if output and output["source_hash"] != path.stem:
        raise RuntimeError("Inputs changed during evaluation")
    if error == "MODEL_UNAVAILABLE":
        raise RuntimeError(error)
    print(json.dumps(row, ensure_ascii=False, allow_nan=False), flush=True)


def main():
    info()
    for extension in ("pdf", "png", "jpg"):
        files = sorted(Path("/inputs").glob("*." + extension))
        if len(files) != 30:
            raise SystemExit("Incomplete input set")
        process(files[0], "cold")
        for path in files[1:6]:
            process(path, "warmup")
        for path in files:
            process(path, "measured")


if __name__ == "__main__":
    main()
