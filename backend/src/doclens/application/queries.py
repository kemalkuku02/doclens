"""Read the same saved result for review, evidence, and reports."""

from datetime import date
from uuid import UUID

from doclens.application import ledger
from doclens.application.checks import actions
from doclens.application.commands import Command, Data
from doclens.application.errors import Problem, missing
from doclens.application.raster import legacy
from doclens.ml.risk_queue import pin_queue
from doclens.storage.blobs import BlobRef, BlobStore
from doclens.storage.db import Database, UnitOfWork
from doclens.storage.repositories import decision_movements

# Fetch events and the check in the same statement so parallel commits cannot
# mix two invoice versions in one HTTP response. Always scope by check id.
DECISION_LOG = """(SELECT coalesce(jsonb_agg(to_jsonb(d)-'workspace_id'-'invoice_id'
    || jsonb_build_object('login',p.login) ORDER BY d.version),'[]'::jsonb)
    FROM decisions d JOIN users p ON p.workspace_id=d.workspace_id AND p.id=d.actor
    WHERE d.workspace_id=c.workspace_id AND d.check_id=c.id) AS decision_log"""


def project_decisions(
    view: Data, events: list[Data], version: int | None = None
) -> None:
    if version is not None and not 0 <= version <= len(events):
        raise missing()
    if "review_queue" not in view:
        pin_queue(view)
    decisions = events[:version]
    view.update(decisions=decisions, decision_version=len(decisions))
    if decisions:
        last = decisions[-1]
        view["revision"] = last["revision"]
        if last["decision"] != "reversed":
            view["check"].update(decision_status=last["decision"], accept_allowed=False)


def project_raster_policy(view: Data, *, explain: bool) -> None:
    if view["check"]["freshness"] != "current" or not legacy(view):
        return
    view["check"]["accept_allowed"] = False
    if explain:
        view["diagnostics"] = [
            *view["diagnostics"],
            "Проверьте счёт заново. Цифры на изображении требуют проверки по оригиналу.",
        ]


def project_stock(
    u: UnitOfWork, view: Data, revision: int | None, version: UUID | None
) -> None:
    check = view["check"]
    if (
        check["mode"] != "three_way"
        or check.get("historical")
        or revision is None
        or not version
    ):
        return
    view.update(current_ledger_revision=revision, stock_warnings=[])
    decision_movements(u, view["decisions"])
    if check["decision_status"] == "accepted":
        accepted = view["decisions"][-1]
        if revision != accepted.get("ledger_revision"):
            view["stock_warnings"] = ledger.warnings(
                u, UUID(view["order"]["order_id"]), version, revision, accepted["id"]
            )
        return
    if (
        check["freshness"] == "current"
        and check["input_versions"].get("ledger_revision") != revision
    ):
        check.update(stock_changed=True, accept_allowed=False, freshness="stale")


def get_invoice(
    u: UnitOfWork, invoice_id: UUID, *, command: Command | None = None
) -> Data:
    if command:
        # Wait before the join so a contender reads the committed check, too.
        locked = u.find(
            "SELECT revision FROM invoices WHERE workspace_id=:ws AND id=:id FOR UPDATE",
            id=invoice_id,
        )
        if not locked:
            raise missing()
        command.check(locked["revision"])
    row = u.find(
        """SELECT i.*,j.status AS processing_status,j.error_code,d.original_filename,c.snapshot,
              o.current_version_id AS current_order,o.ledger_revision, """
        + DECISION_LOG
        + """
        FROM invoices i JOIN jobs j ON j.workspace_id=i.workspace_id AND j.id=i.job_id
        JOIN document_versions d ON d.workspace_id=i.workspace_id AND d.id=i.document_version_id
        LEFT JOIN checks c ON c.workspace_id=i.workspace_id AND c.id=i.current_check_id
        LEFT JOIN order_versions v ON v.workspace_id=i.workspace_id AND v.id=i.order_version_id
        LEFT JOIN orders o ON o.workspace_id=i.workspace_id AND o.id=v.order_id
        WHERE i.workspace_id=:ws AND i.id=:id""",
        id=invoice_id,
    )
    if row is None:
        raise missing()
    if command and row["closed_as"]:
        raise Problem(409, "ARCHIVED_INVOICE", "Откройте действующую версию счёта")
    if command and (row["processing_status"] != "ready" or not row["snapshot"]):
        raise Problem(409, "NOT_READY", "Дождитесь завершения обработки")
    if row["snapshot"]:
        view = dict(row["snapshot"])
        project_decisions(view, row["decision_log"])
        if row["closed_as"]:
            view.update(
                closed_as=row["closed_as"],
                canonical_id=str(row["canonical_id"]),
                revision=row["revision"],
            )
            view["check"].update(freshness="superseded", accept_allowed=False)
        elif row["order_version_id"] != row["current_order"]:
            view["check"]["freshness"] = "stale"
            view["check"]["accept_allowed"] = False
        project_stock(u, view, row["ledger_revision"], row["current_order"])
        project_raster_policy(view, explain=command is None)
        view["allowed_actions"] = actions(view)
        return view
    return {
        "invoice_id": str(invoice_id),
        "job_id": str(row["job_id"]),
        "document_version_id": str(row["document_version_id"]),
        "revision": row["revision"],
        "processing_status": row["processing_status"],
        "error_code": row["error_code"],
        "filename": row["original_filename"],
        "check": None,
        "fields": [],
        "pages": [],
        "invoice": None,
        "order": None,
        "diagnostics": [],
        "allowed_actions": [],
    }


def get_check(
    u: UnitOfWork, check_id: UUID, decision_version: int | None = None
) -> Data:
    row = u.find(
        """SELECT c.snapshot,i.current_check_id,i.id,i.closed_as,c.order_version_id,o.current_version_id,o.ledger_revision, """
        + DECISION_LOG
        + """
        FROM checks c JOIN invoices i ON i.workspace_id=c.workspace_id AND i.id=c.invoice_id
        LEFT JOIN order_versions v ON v.workspace_id=c.workspace_id AND v.id=c.order_version_id
        LEFT JOIN orders o ON o.workspace_id=c.workspace_id AND o.id=v.order_id
        WHERE c.workspace_id=:ws AND c.id=:id""",
        id=check_id,
    )
    if row is None:
        raise missing()
    view = dict(row["snapshot"])
    project_decisions(view, row["decision_log"], decision_version)
    if view["check"].get("historical"):
        view["allowed_actions"] = ["export"]
        return view
    if row["closed_as"] or row["current_check_id"] != check_id:
        view["check"].update(freshness="superseded", accept_allowed=False)
    elif row["order_version_id"] != row["current_version_id"]:
        view["check"].update(freshness="stale", accept_allowed=False)
    project_stock(u, view, row["ledger_revision"], row["current_version_id"])
    project_raster_policy(view, explain=True)
    view["allowed_actions"] = actions(view)
    return view


def history(u: UnitOfWork, invoice_id: UUID) -> Data:
    if not u.scalar(
        "SELECT true FROM invoices WHERE workspace_id=:ws AND id=:id", id=invoice_id
    ):
        raise missing()
    rows = u.rows(
        """SELECT a.id,a.command,a.before_ref,a.after_ref,a.reason,a.details,a.created_at,a.actor,
        p.login FROM audit_events a LEFT JOIN users p ON p.workspace_id=a.workspace_id AND p.id=a.actor
        WHERE a.workspace_id=:ws AND a.object_id=:id ORDER BY a.created_at DESC,a.id DESC""",
        id=invoice_id,
    )
    return {"items": rows}


def get_file(
    db: Database, ws: UUID, invoice_id: UUID, version: UUID, page: int | None = None
) -> BlobRef:
    with db.open_uow(ws) as u:
        if page is None:
            blob = u.scalar(
                """SELECT d.blob_id FROM invoices i JOIN document_versions d
                ON d.workspace_id=i.workspace_id AND d.id=i.document_version_id
                WHERE i.workspace_id=:ws AND i.id=:id AND d.id=:v""",
                id=invoice_id,
                v=version,
            )
        else:
            blob = u.scalar(
                """SELECT p.preview_blob_id FROM extraction_runs r JOIN pages p
                ON p.workspace_id=r.workspace_id AND p.run_id=r.id
                WHERE r.workspace_id=:ws AND r.invoice_id=:id AND r.document_version_id=:v
                AND p.page_no=:n ORDER BY r.created_at DESC LIMIT 1""",
                id=invoice_id,
                v=version,
                n=page,
            )
    if not blob:
        raise missing()
    ref = BlobStore(db).get(ws, blob)
    ref.verify()
    return ref


def suppliers(u: UnitOfWork) -> Data:
    return {
        "items": u.rows("""SELECT id,external_id,inn,name FROM suppliers WHERE workspace_id=:ws
          AND verified_at IS NOT NULL ORDER BY name,id""")
    }


# Only an affected, still-overdrawn lot warrants a live return alert. A separate
# reversal may have freed enough units without erasing the audit entry. The
# predicate and the displayed flag use one statement and the same cutoff.
STOCK_ATTENTION = """
CASE WHEN c.mode='three_way' AND i.closed_as IS NULL THEN
  CASE WHEN o.current_version_id<>c.order_version_id THEN 'order_changed'
       WHEN latest.decision='accepted' THEN CASE WHEN EXISTS(
         SELECT 1 FROM allocations a
         JOIN receipt_lines l ON l.workspace_id=a.workspace_id AND l.id=a.receipt_line_id
         WHERE a.workspace_id=i.workspace_id AND a.decision_id=latest.id
           AND EXISTS(SELECT FROM allocation_reviews ar
                      WHERE ar.workspace_id=a.workspace_id AND ar.allocation_id=a.id)
           AND l.qty < (SELECT coalesce(sum(r.qty),0) FROM returns r
                        WHERE r.workspace_id=l.workspace_id AND r.receipt_line_id=l.id)
                     + (SELECT coalesce(sum(used.qty),0) FROM allocations used
                        WHERE used.workspace_id=l.workspace_id AND used.receipt_line_id=l.id
                          AND NOT EXISTS (SELECT FROM reversals b WHERE b.workspace_id=used.workspace_id
                            AND b.reversed_id=used.id)))
         THEN 'return_conflict' END
       WHEN o.ledger_revision::text IS DISTINCT FROM c.snapshot->'check'->'input_versions'->>'ledger_revision'
         THEN 'stock_changed'
  END
END"""


def list_invoices(
    u: UnitOfWork,
    *,
    cursor: UUID | None,
    limit: int,
    supplier_id: UUID | None,
    status: str | None,
    since: date | None,
    until: date | None,
    question: str | None,
    q: str = "",
) -> Data:
    filters = ["i.workspace_id=:ws"]
    params: Data = {"n": limit + 1}
    if status == "stock_review":
        filters.append("(" + STOCK_ATTENTION + ") IS NOT NULL")
        status = None
    for name, value, condition in [
        ("supplier", supplier_id, "i.supplier_id=:supplier"),
        (
            "status",
            status,
            "(:status IN (j.status,c.status,coalesce(nullif(latest.decision,'reversed'),c.snapshot->'check'->>'decision_status')))",
        ),
        ("since", since, "i.invoice_date>=:since"),
        ("until", until, "i.invoice_date<=:until"),
        (
            "question",
            question,
            "EXISTS(SELECT FROM findings f WHERE f.workspace_id=i.workspace_id AND f.check_id=c.id AND f.code=:question)",
        ),
        (
            "cursor",
            cursor,
            "(i.created_at,i.id)<(SELECT created_at,id FROM invoices WHERE workspace_id=:ws AND id=:cursor)",
        ),
        (
            "q",
            q,
            "strpos(lower(concat_ws(' ',d.original_filename,i.number,c.snapshot->'invoice'->>'supplier_name')),lower(:q))>0",
        ),
    ]:
        if value:
            filters.append(condition)
            params[name] = value
    rows = u.rows(
        """SELECT i.id AS invoice_id,i.created_at,i.revision,i.closed_as,i.canonical_id,i.edition,i.number,i.invoice_date,i.supplier_id,
        i.currency,i.total::text AS total,i.job_id,j.status AS processing_status,j.error_code,j.page_count,j.page_no,
        c.snapshot->'invoice'->>'supplier_name' AS supplier_name,d.original_filename AS filename,c.id AS check_id,
        c.status AS check_status,coalesce(nullif(latest.decision,'reversed'),c.snapshot->'check'->>'decision_status') AS decision_status,
        c.snapshot->'check'->'amounts'->>'total_delta' AS total_delta,c.mode,
        """
        + STOCK_ATTENTION
        + """ AS stock_attention,
        jsonb_array_length(c.snapshot->'check'->'findings') AS finding_count
        FROM invoices i JOIN jobs j ON j.workspace_id=i.workspace_id AND j.id=i.job_id
        JOIN document_versions d ON d.workspace_id=i.workspace_id AND d.id=i.document_version_id
        LEFT JOIN checks c ON c.workspace_id=i.workspace_id AND c.id=i.current_check_id
        LEFT JOIN order_versions v ON c.mode='three_way' AND v.workspace_id=i.workspace_id AND v.id=c.order_version_id
        LEFT JOIN orders o ON o.workspace_id=i.workspace_id AND o.id=v.order_id
        LEFT JOIN LATERAL (SELECT id,decision FROM decisions WHERE workspace_id=i.workspace_id AND check_id=c.id
            ORDER BY version DESC LIMIT 1) latest ON true
        WHERE """
        + " AND ".join(filters)
        + " ORDER BY i.created_at DESC,i.id DESC LIMIT :n",
        **params,
    )
    return {
        "items": rows[:limit],
        "next_cursor": rows[limit - 1]["invoice_id"] if len(rows) > limit else None,
    }
