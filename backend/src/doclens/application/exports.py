"""Allow-listed view of a historical check. Serialization runs after transaction close."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from doclens.adapters.export_xlsx import workbook
from doclens.application.commands import Data, pack
from doclens.application.queries import get_check
from doclens.extraction.ingest import XLSX
from doclens.storage.db import Database


@dataclass(frozen=True)
class ExportFile:
    content: bytes
    media_type: str
    name: str


def pick(data: Data, *names: str) -> Data:
    return {k: data[k] for k in names if k in data}


def warehouse_data(view: Data) -> Data:
    check = view["check"]
    if check["mode"] != "three_way" or "inventory" not in view:
        return {}
    order = view.get("order") or {}
    inventory = view.get("inventory", {})
    return {
        "historical": bool(check.get("historical")),
        "stock_changed": bool(check.get("stock_changed")),
        "stock": check.get("stock", []),
        "stock_lines": [
            pick(line, "line_id", "sku", "name", "unit", "source_row")
            for line in order.get("lines", [])
        ],
        "allocation_plan": check.get("allocation_plan", []),
        "inventory": pick(
            inventory,
            "ledger_revision",
            "receipts",
            "returns",
            "allocations",
            "reversals",
        ),
        "current_ledger_revision": view.get("current_ledger_revision"),
        "stock_warnings": view.get("stock_warnings", []),
    }


def build_report(view: Data, workspace: str, events: list[Data]) -> Data:
    check = view["check"]
    invoice = view["invoice"]
    order = view.get("order") or {}
    pairs = {p["line_id"]: p for p in check["pairs"]}
    ordered = {line["line_id"]: line for line in order.get("lines", [])}
    fields = [
        pick(
            f,
            "id",
            "path",
            "field_type",
            "line_id",
            "raw_text",
            "normalized_value",
            "effective_value",
            "verification",
            "engine",
            "confidence",
            "evidence",
            "review",
            "reasons",
            "status",
            "extracted_evidence",
        )
        for f in view["fields"]
    ]
    decisions = view.get("decisions", [])
    page_index: dict[str, set[int]] = {}
    for field in fields:
        if field.get("line_id"):
            page_index.setdefault(field["line_id"], set()).update(
                e["page_no"] for e in field["evidence"]
            )
    lines = []
    for i, line in enumerate(invoice["lines"], 1):
        pair = pairs.get(line["line_id"], {})
        base = ordered.get(pair.get("order_line_id"), {})
        pages = sorted(page_index.get(line["line_id"], set()))
        lines.append(
            {
                **pick(
                    line,
                    "line_id",
                    "sku",
                    "name",
                    "unit",
                    "qty",
                    "price",
                    "line_total",
                    "vat_rate",
                ),
                "position": i,
                "order_row": base.get("source_row"),
                "order_price": base.get("price"),
                "order_qty": base.get("qty"),
                "order_line_id": pair.get("order_line_id"),
                "pages": pages,
                "unit_delta": pair.get("unit_delta"),
                "amounts": pair.get("amounts"),
                "covered": pair.get("covered"),
            }
        )
    findings = [
        pick(
            f,
            "id",
            "path",
            "field_id",
            "code",
            "explanation",
            "blocking",
            "line_id",
            "order_line_id",
            "expected",
            "actual",
            "related",
            "total_delta",
            "severity",
            "evidence_refs",
        )
        for f in check["findings"]
    ]
    stock = warehouse_data(view)
    return {
        "schema_version": "1.1" if stock else "1.0",
        **stock,
        "diagnostics": view.get("diagnostics", []),
        "generated_at": datetime.now(UTC).isoformat(),
        "workspace_ref": workspace,
        "check_id": check["id"],
        "invoice_id": view["invoice_id"],
        "revision": view["revision"],
        **pick(
            check,
            "input_versions",
            "input_digest",
            "source_hashes",
            "policy_version",
            "mode",
            "as_of",
            "check_status",
            "decision_status",
            "freshness",
            "performed",
            "skipped",
            "amounts",
            "positive",
            "negative",
            "is_partial",
        ),
        "invoice": pick(
            invoice,
            "number",
            "date",
            "supplier_name",
            "supplier_inn",
            "total",
            "vat_total",
            "vat_included",
            "currency",
        ),
        "order": pick(order, "number", "date", "version_no", "total", "payment_basis"),
        "currency": invoice.get("currency"),
        "lines": lines,
        "findings": findings,
        "decision_version": len(decisions),
        "decisions": decisions,
        "open_questions": [] if check["decision_status"] == "accepted" else findings,
        "fields": fields,
        "audit_refs": [str(e["id"]) for e in events],
        "history": events,
    }


def export_check(
    view: Data, workspace: str, events: list[Data], format: str
) -> ExportFile:
    report = build_report(view, workspace, events)
    name = f"DocLens-{report['check_id']}." + format
    if format == "json":
        return ExportFile(pack(report).encode("utf-8"), "application/json", name)
    if format == "xlsx":
        return ExportFile(workbook(report), XLSX, name)
    raise ValueError("Unsupported export format")


def export_saved(
    db: Database, ws: UUID, check_id: UUID, decision_version: int | None, format: str
) -> ExportFile:
    with db.open_uow(ws) as u:
        view = get_check(u, check_id, decision_version)
        events = u.rows(
            """SELECT a.id,a.command,a.reason,a.after_ref,a.created_at,p.login,
                a.details->>'path' AS path,a.details->'previous_value' AS previous_value,a.details->'value' AS value,
                CASE WHEN a.command='allocation_review' THEN a.details END AS review
            FROM audit_events a LEFT JOIN users p ON p.workspace_id=a.workspace_id AND p.id=a.actor
            WHERE a.workspace_id=:ws AND a.object_id=:invoice AND (a.after_ref=ANY(CAST(:events AS text[]))
              OR (a.command='allocation_review' AND a.details->>'decision_id'=ANY(CAST(:events AS text[]))
                  AND (a.details->>'ledger_revision')::bigint<=:revision)
              OR a.created_at<=
              coalesce((SELECT min(created_at) FROM audit_events WHERE workspace_id=:ws
                AND object_id=:invoice AND after_ref=:check),(SELECT created_at FROM checks WHERE workspace_id=:ws AND id=:id)))
            ORDER BY a.created_at,a.id""",
            events=[d["id"] for d in view["decisions"]],
            revision=view.get("current_ledger_revision"),
            invoice=view["invoice_id"],
            check=str(check_id),
            id=check_id,
        )
    history = []
    for event in events:
        item = dict(event)
        if review := item.pop("review"):
            item.update(
                pick(
                    review,
                    "decision_id",
                    "return_id",
                    "return_number",
                    "receipt_line_id",
                    "qty",
                    "ledger_revision",
                )
            )
        history.append(item)
    return export_check(view, str(ws), history, format)
