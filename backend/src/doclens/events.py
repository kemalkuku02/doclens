"""Allow only stable metadata in process logs. Never pass an exception or a URL."""

import json
import logging
import re
import time
from typing import Literal
from uuid import UUID

from doclens.storage.transactions import PIPELINE


class JsonEvent(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(record.__dict__["event"], separators=(",", ":"))


log = logging.getLogger("doclens.events")
log.setLevel(logging.INFO)
if not log.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonEvent())
    log.addHandler(handler)


def safe_code(code: str | None) -> str | None:
    if code is None or re.fullmatch("[A-Z][A-Z_]{1,63}", code):
        return code
    return "UNKNOWN_ERROR"


def event(
    stage: Literal["request", "extract", "heartbeat", "worker"],
    outcome: Literal["ok", "failed", "rejected", "queued", "cancelled", "stale"],
    *,
    start: float | None = None,
    request_id: UUID | None = None,
    job_id: UUID | None = None,
    attempt: int | None = None,
    error_code: str | None = None,
    pipeline_version: str = PIPELINE,
) -> None:
    payload = {
        "request_id": str(request_id) if request_id else None,
        "job_id": str(job_id) if job_id else None,
        "stage": stage,
        "attempt": attempt,
        "duration_ms": round((time.monotonic() - start) * 1000) if start else 0,
        "outcome": outcome,
        "error_code": safe_code(error_code),
        "pipeline_version": pipeline_version
        if re.fullmatch("document-[0-9]{1,4}", pipeline_version)
        else "unknown",
    }
    # Keep a logfmt representation for Python log consumers and a structured
    # record for the JSON stream emitted by the container.
    log.info(
        " ".join(
            f"{key}={value}" for key, value in payload.items() if value is not None
        ),
        extra={"event": payload},
    )
