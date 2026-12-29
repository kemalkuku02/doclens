"""Local aggregates with no document identifiers or free-text dimensions."""

import re
import shutil
import time
from pathlib import Path
from stat import S_ISREG
from typing import Any

from doclens.events import safe_code
from doclens.storage.db import Database


def storage_report(root: Path, registered: set[str]) -> dict[str, int]:
    """Read-only preview. Never list original names or follow links."""
    counts = {"unregistered_24h": 0, "unregistered_bytes": 0, "files_missing": 0}
    pending = registered.copy()
    cutoff = time.time() - 86400
    if root.is_symlink():
        raise OSError("Unexpected storage path")
    if root.is_dir():
        for path in root.iterdir():
            try:
                info = path.lstat()
            except FileNotFoundError:
                continue
            if not S_ISREG(info.st_mode):
                continue
            if path.name in registered:
                pending.discard(path.name)
            elif info.st_mtime < cutoff:
                counts["unregistered_24h"] += 1
                counts["unregistered_bytes"] += info.st_size
    counts["files_missing"] = len(pending)
    return counts


def diagnostics(db: Database) -> dict[str, Any]:
    alerts = []
    try:
        usage = shutil.disk_usage(db.settings.data_dir)
        free: float | None = 100 * usage.free / usage.total
    except OSError:
        free = None
    if free is not None and free < 15:
        alerts.append("DISK_LOW")
    ready = db.readiness()
    if not ready["volume"]:
        alerts.append("VOLUME_UNAVAILABLE")
    if not ready["database"] or not ready["migrations"]:
        return {"ready": ready, "alerts": [*alerts, "DATABASE_UNAVAILABLE"]}
    if not ready["worker"]:
        alerts.append("WORKER_MISSING")
    elif not ready["ocr"]:
        alerts.append("OCR_UNAVAILABLE")
    with db.open_uow(db.workspace_id) as u:
        metrics = dict(
            u.one("""SELECT count(*) FILTER(WHERE status='queued') AS queued,
            count(*) FILTER(WHERE status='processing') AS processing,
            count(*) FILTER(WHERE status='processing' AND leased_until<=now()) AS expired_leases,
            greatest(0,extract(epoch from now()-min(next_at) FILTER(WHERE status='queued')))::int AS oldest_seconds,
            count(*) FILTER(WHERE status='failed') AS failed_jobs
            FROM jobs WHERE workspace_id=:ws""")
        )
        if (
            metrics["oldest_seconds"] >= 900
            and not u.scalar("""SELECT EXISTS(
            SELECT FROM job_attempts WHERE workspace_id=:ws AND created_at>=now()-interval '15 minutes')""")
        ):
            alerts.append("QUEUE_STALLED")
        failures: dict[str, int] = {}
        for row in u.rows("""SELECT error_code,count(*) AS n FROM job_attempts
                        WHERE workspace_id=:ws AND error_code IS NOT NULL GROUP BY error_code"""):
            code = safe_code(row["error_code"]) or "UNKNOWN_ERROR"
            failures[code] = failures.get(code, 0) + row["n"]
        attempts = u.scalar("SELECT count(*) FROM job_attempts WHERE workspace_id=:ws")
        models: dict[str, int] = {}
        for row in u.rows(
            "SELECT extractor_version,count(*) AS n FROM extraction_runs WHERE workspace_id=:ws GROUP BY extractor_version"
        ):
            model = row["extractor_version"]
            if not re.fullmatch("(?:cpu-ocr|text)-[0-9]{1,4}", model):
                model = "other"
            models[model] = models.get(model, 0) + row["n"]
        metrics.update(
            u.one("""SELECT
            (SELECT count(*) FROM pages WHERE workspace_id=:ws AND
             (engine='unread' OR (engine='ocr' AND transforms#>>'{ocr,regions}'='0'))) AS unread_pages,
            (SELECT coalesce(sum(page_count),0) FROM jobs WHERE workspace_id=:ws AND status='failed') AS failed_pages,
            (SELECT count(DISTINCT field_id) FROM field_events WHERE workspace_id=:ws AND operation='correct_field') AS corrected_fields,
            (SELECT count(*) FROM field_values WHERE workspace_id=:ws) AS fields,
            (SELECT count(*) FROM invoices WHERE workspace_id=:ws) AS invoices,
            (SELECT count(*) FROM invoices i LEFT JOIN checks c ON i.workspace_id=c.workspace_id AND i.current_check_id=c.id
             WHERE i.workspace_id=:ws AND (i.closed_as='duplicate' OR jsonb_array_length(c.snapshot->'duplicates')>0)) AS duplicates,
            (SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY elapsed) FROM
               (SELECT extract(epoch from min(d.created_at)-i.created_at)::float AS elapsed
                FROM invoices i JOIN decisions d ON d.workspace_id=i.workspace_id AND d.invoice_id=i.id
                WHERE i.workspace_id=:ws GROUP BY i.id) times) AS median_decision_seconds""")
        )
        checks: dict[str, int] = {}
        decisions: dict[str, int] = {}
        for row in u.rows("""SELECT c.status,coalesce(d.decision,'pending') AS decision,count(*) AS n
            FROM invoices i JOIN checks c ON c.workspace_id=i.workspace_id AND c.id=i.current_check_id
            LEFT JOIN LATERAL (SELECT decision FROM decisions WHERE workspace_id=i.workspace_id
                AND check_id=c.id ORDER BY version DESC LIMIT 1) d ON true
            WHERE i.workspace_id=:ws GROUP BY c.status,d.decision"""):
            status, decision = row["status"], row["decision"]
            if status not in {"not_run", "blocked", "matched", "differences"}:
                status = "other"
            if decision not in {"accepted", "disputed"}:
                decision = "pending"
            checks[status] = checks.get(status, 0) + row["n"]
            decisions[decision] = decisions.get(decision, 0) + row["n"]
        registered = {
            str(row["storage_key"])
            for row in u.rows("SELECT storage_key FROM blobs WHERE workspace_id=:ws")
        }
    try:
        metrics.update(storage_report(db.settings.data_dir / "blobs", registered))
        if metrics["files_missing"]:
            alerts.append("MISSING_FILES")
    except OSError:
        if "VOLUME_UNAVAILABLE" not in alerts:
            alerts.append("VOLUME_UNAVAILABLE")
    return {
        **metrics,
        "ready": ready,
        "alerts": alerts,
        "disk_free_percent": round(free, 2) if free is not None else None,
        "attempts": attempts,
        "failures": failures,
        "failure_fraction": {
            key: round(value / attempts, 4) for key, value in failures.items()
        }
        if attempts
        else {},
        "duplicate_fraction": round(metrics["duplicates"] / metrics["invoices"], 4)
        if metrics["invoices"]
        else None,
        "checks": checks,
        "decisions": decisions,
        "extractors": models,
    }
