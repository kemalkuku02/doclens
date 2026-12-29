"""Synthetic workload in a disposable, resource-limited test profile."""

import json
import math
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
COLD_AND_WARMUPS = 6
SAMPLES = 30


def aggregate(series):
    if len(series) != COLD_AND_WARMUPS + SAMPLES or any(
        not math.isfinite(x) or x < 0 for x in series
    ):
        raise ValueError("Incomplete measurement")
    ordered = sorted(series[COLD_AND_WARMUPS:])
    return {
        "cold": series[0],
        "count": len(ordered),
        **{f"p{p}": ordered[math.ceil(p * len(ordered) / 100) - 1] for p in (50, 95)},
        "max": ordered[-1],
    }


def verify_result(report):
    failures = []
    for key, limit in (("feed_ms", 500), ("recheck_ms", 1000), ("correction_ms", 1000)):
        if report[key]["p95"] > limit or report[key]["count"] != SAMPLES:
            failures.append(key)
    if report["history"] != 10000:
        failures.append("history")
    batch = report["batch"]
    if batch["ready"] != 10 or batch["pages"] != 10 or batch["peak_rss_mib"] <= 0:
        failures.append("batch")
    return failures


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def projection(session, sql):
    prefix, env = session.config
    require(
        env["DB_NAME"] == "doclens_test_" + session.run
        and env["DOCLENS_PROFILE"] == "test",
        "Test only",
    )
    return (
        subprocess.check_output(
            [
                *prefix,
                "exec",
                "-T",
                "db",
                "psql",
                "-X",
                "-qAt",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                "doclens",
                "-d",
                env["DB_NAME"],
            ],
            cwd=ROOT,
            env=env,
            input=sql.encode(),
            timeout=120,
        )
        .decode()
        .strip()
    )


def batch(session):
    # All ten one-page text PDFs contain the same table and a different study number.
    from build_examples import invoice
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    font = os.getenv(
        "PROBE_FONT",
        "C:/Windows/Fonts/arial.ttf"
        if os.name == "nt"
        else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    )
    pdfmetrics.registerFont(TTFont("Demo", font))
    files = []
    with TemporaryDirectory() as work:
        for i in range(10):
            path = Path(work) / f"invoice-{i}.pdf"
            invoice(path, str(801 + i), "5 200,00", "52 000,00", "8 666,67")
            files.append((path.name, path.read_bytes()))
    prefix, env = session.config
    monitor = """import time,sys,pathlib,threading
stop=threading.Event()
def finish():
    sys.stdin.buffer.read(1)
    stop.set()
threading.Thread(target=finish,daemon=True).start()
peak=0
while not stop.wait(.05):
    total=0
    for p in pathlib.Path('/proc').glob('[0-9]*/status'):
        try:
            total+=sum(int(s.split()[1]) for s in p.read_text().splitlines() if s.startswith('VmRSS:'))
        except OSError:
            pass
    peak=max(peak,total)
print(peak)
"""
    with subprocess.Popen(
        [*prefix, "exec", "-T", "worker", "python", "-c", monitor],
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as sensor:
        try:
            start = time.monotonic()
            items = session.upload(files)["items"]
            require(len({i["job_id"] for i in items}) == 10, "Batch lost jobs")
            for item in items:
                record = session.wait(item)
                require(
                    len(record["pages"]) == 1
                    and record["invoice"]["total"] == "52000.00",
                    "Page lost",
                )
            elapsed = round(time.monotonic() - start, 3)
        finally:
            peak = int(sensor.communicate(input=b"x", timeout=10)[0])
    logs = subprocess.check_output(
        [*prefix, "logs", "--no-color", "--no-log-prefix", "worker"],
        cwd=ROOT,
        env=env,
        timeout=10,
        text=True,
    )
    by_id = {}
    for line in logs.splitlines():
        if line.startswith("{"):
            event = json.loads(line)
            if event["stage"] == "extract" and event["outcome"] == "ok":
                by_id[event["job_id"]] = event["duration_ms"]
    rows = projection(
        session,
        """SELECT j.id, j.page_count, round(extract(epoch from (a.created_at-j.created_at))*1000)
        FROM jobs j JOIN job_attempts a ON j.id=a.job_id WHERE j.status='ready' AND a.outcome='ready'
        ORDER BY a.created_at""",
    ).splitlines()
    require(len(rows) == 10 and len(by_id) == 10, "Missing extraction event")
    waits = [
        max(0, int(ms) - by_id[identifier])
        for identifier, _, ms in (r.split("|") for r in rows)
    ]
    return {
        "ready": len(rows),
        "pages": sum(int(r.split("|")[1]) for r in rows),
        "seconds": elapsed,
        "peak_rss_mib": round(peak / 1024, 1),
        "worst_processing_ms": max(by_id.values()),
        "median_queue_ms": median(waits),
        "max_queue_ms": max(waits),
    }


def hundred_rows(session):
    from openpyxl import Workbook

    from tests.support.assets import ORDER_HEADER
    from tests.support.page_cases import large_invoice

    book = Workbook()
    tab = book.active
    tab.title = "Order"
    tab.append(ORDER_HEADER)
    for i in range(1, 101):
        price = f"{1000 + i}.00"
        tab.append(
            [
                "S8",
                "ООО Весна",
                "0123456789",
                "42",
                "2026-10-09",
                "RUB",
                "no",
                None,
                f"R-{i:04}",
                "Кабель монтажный",
                1,
                "шт",
                price,
                price,
            ]
        )
    out = BytesIO()
    book.save(out)
    preview = session.upload([("order.xlsx", out.getvalue())], kind="orders")
    order = session.post(
        "/imports/" + preview["preview_id"] + "/commit",
        {"mode": "two_way", "payment_basis": "on_receipt"},
    )
    with TemporaryDirectory() as work:
        payload = large_invoice(Path(work), count=100).read_bytes()
    item = session.upload([("positions.pdf", payload)])["items"][0]
    view = session.wait(item)
    path = "/invoices/" + item["invoice_id"]
    view = session.post(
        path + "/link-order",
        {"order_version_id": order["version_id"]},
        version=view["revision"],
    )
    require(
        view["check"]["check_status"] == "matched"
        and len(view["check"]["pairs"]) == 100,
        "Initial reconciliation failed "
        + str({i["code"] for i in view["check"]["findings"]}),
    )
    field = next(f["id"] for f in view["fields"] if f["path"] == "invoice.lines.0.name")
    durations = {"recheck_ms": [], "correction_ms": []}
    for i in range(COLD_AND_WARMUPS + SAMPLES):
        check = view["check"]["id"]
        start = time.perf_counter()
        view = session.post(path + "/recheck", {}, version=view["revision"])
        durations["recheck_ms"].append(round((time.perf_counter() - start) * 1000, 1))
        require(
            view["check"]["id"] == check and len(view["check"]["pairs"]) == 100,
            "Recheck not idempotent",
        )
        start = time.perf_counter()
        view = session.post(
            path + "/fields/" + field + "/correct",
            {
                "value": "Кабель монтажный" + (" А" if i % 2 == 0 else ""),
                "reason": "Синтетическая поправка к названию",
            },
            version=view["revision"],
        )
        durations["correction_ms"].append(
            round((time.perf_counter() - start) * 1000, 1)
        )
        require(
            view["check"]["id"] != check and len(view["check"]["pairs"]) == 100,
            "Correction not saved",
        )
    return durations


def measure():
    from study import study

    with study(measure=True) as session:
        host = projection(session, "SELECT current_setting('server_version_num')")
        version = session.get("/health/live")["version"]
        print("Batch", flush=True)
        ten = batch(session)
        print("100 lines", flush=True)
        timings = hundred_rows(session)
        print("10 000 list rows", flush=True)
        count = int(
            projection(
                session,
                (ROOT / "scripts/history_study.sql").read_text(encoding="utf-8"),
            )
        )
        timings["feed_ms"] = []
        for _ in range(COLD_AND_WARMUPS + SAMPLES):
            start = time.perf_counter()
            listing = session.get("/invoices?limit=50")
            timings["feed_ms"].append(round((time.perf_counter() - start) * 1000, 1))
            require(
                len(listing["items"]) == 50 and listing.get("next_cursor"),
                "Page incomplete",
            )
        report = {
            "version": version,
            "postgres": host,
            "utc": datetime.now(UTC).isoformat(),
            "batch": ten,
            "history": count,
            "rows": 100,
            "warmups": 5,
            **{name: aggregate(series) for name, series in timings.items()},
            "observations_ms": timings,
        }
        report["failures"] = verify_result(report)
        return report


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "backend"))
    result = measure()
    path = ROOT / "var/release/load.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "observations_ms"}))
    sys.exit(int(bool(result["failures"])))
