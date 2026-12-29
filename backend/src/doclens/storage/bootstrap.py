"""One-off owner task. Application processes receive only their own login."""

import os
import re

from sqlalchemy import text

from doclens.settings import Settings
from doclens.storage.db import Database

API = "doclens_api"
WORKER = "doclens_worker"

GRANTS = (
    "GRANT USAGE ON SCHEMA public TO doclens_api,doclens_worker",
    "GRANT SELECT ON ALL TABLES IN SCHEMA public TO doclens_api",
    "GRANT USAGE ON ALL SEQUENCES IN SCHEMA public TO doclens_api,doclens_worker",
    """GRANT SELECT ON workspaces,alembic_version,worker_heartbeats,suppliers,
       jobs,invoices,document_versions,blobs,invoice_claims,checks,policies,decisions,
       invoice_lines,pages,orders,order_versions,stock_events,receipts,receipt_lines,returns,allocations,reversals,allocation_reviews TO doclens_worker""",
    """GRANT INSERT ON blobs,checks,check_lines,findings,policies,invoice_lines,
      invoice_claims,audit_events TO doclens_api,doclens_worker""",
    "GRANT UPDATE ON blobs,invoice_claims,invoices,jobs,invoice_lines TO doclens_api,doclens_worker",
    "GRANT DELETE ON invoice_claims TO doclens_api,doclens_worker",
    """GRANT INSERT ON worker_heartbeats,job_attempts,extraction_runs,pages,field_values,field_evidence
       TO doclens_worker""",
    "GRANT UPDATE ON worker_heartbeats TO doclens_worker",
    """GRANT INSERT ON sessions,login_codes,idempotency,suppliers,documents,document_versions,jobs,
       import_previews,orders,order_versions,order_lines,invoices,field_events,decisions,
       accepted_findings,active_acceptances,stock_events,receipts,receipt_lines,returns,mode_reviews,allocations,reversals,allocation_reviews TO doclens_api""",
    """GRANT UPDATE ON sessions,login_codes,suppliers,documents,orders,import_previews,
       field_values TO doclens_api""",
    "GRANT DELETE ON login_codes,active_acceptances TO doclens_api",
    # PostgreSQL requires UPDATE on at least one column for FOR SHARE.
    "GRANT UPDATE(id) ON users,memberships,order_lines,receipt_lines TO doclens_api",
)


def provision(db: Database, passwords: dict[str, str]) -> None:
    if set(passwords) != {API, WORKER} or len(set(passwords.values())) != 2:
        raise ValueError("Separate service credentials required")
    with db.migration_connection() as conn:
        for role in (API, WORKER):
            password = passwords[role]
            if not re.fullmatch("[a-f0-9]{64}", password):
                raise ValueError("Invalid service credential")
            if not conn.scalar(
                text("SELECT true FROM pg_roles WHERE rolname=:name"), {"name": role}
            ):
                conn.execute(text(f"CREATE ROLE {role} NOLOGIN"))
            # libpq prepares the verifier locally. No cleartext password in SQL.
            driver = conn.connection.driver_connection
            if driver is None:
                raise RuntimeError("Missing connection")
            verifier = driver.pgconn.encrypt_password(
                password.encode(), role.encode(), b"scram-sha-256"
            ).decode("ascii")
            if "'" in verifier or not verifier.startswith("SCRAM-SHA-256$"):
                raise RuntimeError("Unsupported PostgreSQL password format")
            conn.exec_driver_sql(
                f"ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS PASSWORD '{verifier}'"
            )
            conn.execute(text(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}"))
            conn.execute(
                text(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role}")
            )
        for grant in GRANTS:
            conn.execute(text(grant))


def main() -> None:
    db = Database(Settings.from_env())
    try:
        db.migrate()
        provision(
            db,
            {
                API: os.environ["DOCLENS_API_PASSWORD"],
                WORKER: os.environ["DOCLENS_WORKER_PASSWORD"],
            },
        )
    except Exception:  # noqa: BLE001 - do not log driver errors containing credentials
        raise SystemExit(
            "Не удалось подготовить схему и права служб. Проверьте профиль, миграции и доступ к БД"
        ) from None
    finally:
        db.dispose()


if __name__ == "__main__":
    main()
