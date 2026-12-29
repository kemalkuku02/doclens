"""One CPU-bound document at a time. Parsing never keeps transactions open."""

import time
from collections.abc import Callable
from threading import Event, Thread
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from doclens.application.errors import Problem
from doclens.events import event
from doclens.extraction.models import checked_models
from doclens.jobs.handlers import process_invoice
from doclens.jobs.leases import JobQueue, Lease
from doclens.settings import Settings
from doclens.storage.db import Database

Handler = Callable[[JobQueue, Lease], None]


def run_once(db: Database, *, owner: str, handler: Handler | None) -> bool:
    queue = JobQueue(db)
    lease = queue.claim_job(owner)
    if not lease:
        return False
    start = time.monotonic()
    stop = Event()

    def keep() -> None:
        while not stop.wait(30):
            try:
                db.heartbeat(owner, ocr=checked_models() is not None)
                if not queue.renew(lease):
                    return
            except SQLAlchemyError:
                event(
                    "heartbeat",
                    "failed",
                    job_id=lease.id,
                    attempt=lease.attempt,
                    error_code="LEASE_RENEWAL_FAILED",
                )

    thread = Thread(target=keep, daemon=True)
    thread.start()
    try:
        if handler is None:
            queue.finish_job(lease, {"error_code": "NO_HANDLER"})
        else:
            handler(queue, lease)
    except Problem as exc:
        queue.finish_job(
            lease, {"error_code": exc.code, "retryable": exc.status == 503}
        )
    except (SQLAlchemyError, OSError):
        queue.finish_job(lease, {"error_code": "TEMPORARY", "retryable": True})
    except Exception:  # noqa: BLE001 - isolate handler failures without logging document content
        queue.finish_job(lease, {"error_code": "PROCESSING_FAILED"})
    finally:
        stop.set()
        thread.join(timeout=3)
    state, error = queue.last_attempt or ("failed", "NO_RESULT")
    event(
        "extract",
        "ok"
        if state == "ready"
        else "queued"
        if state == "queued"
        else "cancelled"
        if state == "cancelled"
        else "stale"
        if state == "stale"
        else "failed",
        job_id=lease.id,
        attempt=lease.attempt,
        start=start,
        error_code=error,
        pipeline_version=lease.pipeline_version,
    )
    return True


def run() -> None:
    db = Database(Settings.from_env())
    owner = str(uuid4())
    heartbeat = 0.0
    while True:
        try:
            if time.monotonic() >= heartbeat:
                db.heartbeat(owner, ocr=checked_models() is not None)
                heartbeat = time.monotonic() + 25
            if not run_once(db, owner=owner, handler=process_invoice):
                time.sleep(0.8)
        except (SQLAlchemyError, OSError):
            event("worker", "failed", error_code="WORKER_DEPENDENCY_UNAVAILABLE")
            time.sleep(5)


if __name__ == "__main__":
    run()
