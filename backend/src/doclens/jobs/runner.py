"""One CPU-bound document at a time. Parsing never keeps transactions open."""

import logging
import time
from collections.abc import Callable
from threading import Event, Thread
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError

from doclens.application.errors import Problem
from doclens.extraction.models import checked_models
from doclens.jobs.handlers import process_invoice
from doclens.jobs.leases import JobQueue, Lease
from doclens.settings import Settings
from doclens.storage.db import Database

Handler = Callable[[JobQueue, Lease], None]
log = logging.getLogger(__name__)


def run_once(db: Database, *, owner: str, handler: Handler | None) -> bool:
    queue = JobQueue(db)
    lease = queue.claim_job(owner)
    if not lease:
        return False
    if handler is None:
        queue.finish_job(lease, {"error_code": "NO_HANDLER"})
        return True
    stop = Event()

    def keep() -> None:
        while not stop.wait(30):
            try:
                db.heartbeat(owner, ocr=checked_models() is not None)
                if not queue.renew(lease):
                    return
            except SQLAlchemyError:
                log.warning("lease_renewal_failed job_id=%s", lease.id)

    thread = Thread(target=keep, daemon=True)
    thread.start()
    try:
        handler(queue, lease)
    except Problem as exc:
        queue.finish_job(
            lease, {"error_code": exc.code, "retryable": exc.status == 503}
        )
    except (SQLAlchemyError, OSError):
        queue.finish_job(lease, {"error_code": "TEMPORARY", "retryable": True})
    except Exception:  # noqa: BLE001 - isolate handler failures without logging document content
        log.error("processing_failed job_id=%s", lease.id)
        queue.finish_job(lease, {"error_code": "PROCESSING_FAILED"})
    finally:
        stop.set()
        thread.join(timeout=3)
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
            log.warning("worker_dependency_unavailable")
            time.sleep(5)


if __name__ == "__main__":
    run()
