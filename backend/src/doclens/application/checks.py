"""Calculate business results from one revision and pin all input versions."""

from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from doclens.application import ledger, raster
from doclens.application.commands import Command, Data, change_invoice, digest
from doclens.application.duplicates import refresh
from doclens.application.errors import Problem, missing
from doclens.domain.reconcile import reconcile
from doclens.domain.types import Policy, Snapshot
from doclens.ml.risk_queue import pin_queue
from doclens.storage.checks import store_snapshot
from doclens.storage.db import Database, UnitOfWork


def select_supplier(u: UnitOfWork, view: Data, supplier: UUID | None = None) -> None:
    invoice = view["invoice"]
    if supplier:
        row = u.find(
            """SELECT id,external_id FROM suppliers WHERE workspace_id=:ws AND id=:id AND verified_at IS NOT NULL""",
            id=supplier,
        )
        if not row:
            raise missing()
    else:
        matches = u.rows(
            """SELECT id,external_id FROM suppliers WHERE workspace_id=:ws
          AND name=:name AND inn=:inn AND verified_at IS NOT NULL LIMIT 2""",
            name=invoice.get("supplier_name"),
            inn=invoice.get("supplier_inn"),
        )
        row = matches[0] if len(matches) == 1 else None
    view["supplier_id"] = str(row["id"]) if row else None
    invoice["supplier_id"] = row["external_id"] if row else None


def select_order(
    u: UnitOfWork, view: Data, version: UUID | None, *, historical: bool = False
) -> None:
    if version is None:
        view["order"] = None
        return
    row = u.find(
        """SELECT v.data,b.sha256,o.current_version_id,o.ledger_revision FROM order_versions v
        JOIN orders o ON o.workspace_id=v.workspace_id AND o.id=v.order_id
        JOIN document_versions d ON d.workspace_id=v.workspace_id AND d.id=v.source_version_id
        JOIN blobs b ON b.workspace_id=d.workspace_id AND b.id=d.blob_id WHERE v.workspace_id=:ws AND v.id=:version
        """,
        version=version,
    )
    if row is None:
        raise missing()
    if not historical and row["current_version_id"] != version:
        raise Problem(409, "STALE_ORDER", "Заказ изменился. Выберите актуальную версию")
    view["order"] = {
        **row["data"],
        "source_hash": row["sha256"],
        "ledger_revision": row["ledger_revision"],
    }


def describe_findings(check: Data, fields: list[Data]) -> None:
    indexed = {f["path"]: f for f in fields}
    pairs = {pair["line_id"]: pair for pair in check["pairs"]}
    for issue in check["findings"]:
        field = indexed.get(issue["path"], {})
        pair = pairs.get(issue["line_id"], {})
        issue.update(
            severity="blocking" if issue["blocking"] else "difference",
            field_id=field.get("id"),
            actual=issue["observed"],
            evidence_refs=field.get("evidence", []),
            related_field_ids=[
                indexed[p]["id"] for p in issue["related"] if p in indexed
            ],
            total_delta=pair.get("amounts", {}).get("total_delta"),
            allowed_actions=["show_source"] if field.get("evidence") else [],
        )


def actions(view: Data) -> list[str]:
    if not view["check"]:
        return []
    if view.get("closed_as") or view["check"]["freshness"] == "superseded":
        return ["export"]
    check = view["check"]
    if check.get("historical"):
        return ["export"]
    if check["decision_status"] == "accepted":
        return ["reverse", "export"]
    if check["freshness"] == "stale":
        allowed = ["link_order", "export"]
        if check.get("stock_changed"):
            allowed.append("recheck")
        return allowed + (["reverse"] if check["decision_status"] == "disputed" else [])
    allowed = ["link_order", "recheck", "export", "confirm_field", "correct_field"]
    if view.get("duplicates"):
        allowed.append("resolve_duplicate")
    if view["order"]:
        allowed.append("link_line")
    if check["decision_status"] == "disputed":
        allowed.append("reverse")
    else:
        if check["accept_allowed"] and not any(
            raster.needs_review(f) for f in view["fields"]
        ):
            allowed.append("accept_with_reason" if check["findings"] else "accept")
        if check["check_status"] != "not_run":
            allowed.append("dispute")
    if check["findings"] and view.get("order"):
        allowed.append("draft")
    return allowed


def calculate(u: UnitOfWork, view: Data, *, as_of: datetime | None = None) -> Data:
    # Take business-key locks ahead of the order lock, just as acceptance does.
    if as_of is None:
        refresh(u, view)
    order = view["order"] or {}
    mode = order.get("mode", "two_way")
    policy = Policy(version="1.1") if mode == "three_way" else Policy()
    if as_of is not None and mode != "three_way":
        raise Problem(
            422, "INVALID_AS_OF", "Срез по времени доступен для складской сверки"
        )
    if order and mode == "two_way":
        current = ledger.locked_order(u, UUID(order["order_id"]), write=False)
        if str(current["current_version_id"]) != order["version_id"]:
            raise Problem(
                409, "STALE_ORDER", "Заказ изменился. Выберите актуальную версию"
            )
    view.pop("inventory", None)
    if mode != "three_way" or as_of is not None:
        view.pop("current_ledger_revision", None)
        view.pop("stock_warnings", None)
    fields = view["fields"]
    previous = view.get("check")
    pending_raster = raster.mark_required(fields)
    uncertain = [
        f["path"]
        for f in fields
        if f["status"] == "uncertain" and f["verification"] == "unreviewed"
    ]
    # Decision events advance the ETag without changing calculation inputs.
    # Reuse the saved input revision only to test whether a recheck is a no-op.
    saved_input = int(previous["input_versions"]["invoice_revision"]) if previous else 0
    saved_revision = (
        int(view["decisions"][-1]["revision"]) if view.get("decisions") else saved_input
    )
    revision = saved_input if view["revision"] == saved_revision else view["revision"]
    versions = {
        "document": view["document_version_id"],
        "run": view["run_id"],
        "order": order.get("version_id"),
        "invoice_revision": revision,
        "extractor": view["extractor_version"],
        "policy": policy.version,
        "normalization": policy.normalization_version,
    }
    if pending_raster or (previous and "raster_review" in previous["input_versions"]):
        versions["raster_review"] = raster.VERSION
    source_hashes: Data = {
        "invoice": view["source_hash"],
        "order": order.get("source_hash"),
    }
    at = datetime.now(UTC).isoformat()
    if mode == "three_way":
        target = UUID(order["order_id"])
        event, cut = ledger.cutoff(u, target, as_of)
        if str(event["order_version_id"]) != order["version_id"]:
            raise Problem(
                409, "STALE_ORDER", "На момент среза действовала другая версия заказа"
            )
        at = cut.isoformat()
        order["ledger_revision"] = event["revision"]
        facts = ledger.facts(u, target, event["revision"], cut)
        view["inventory"] = facts
        versions["ledger_revision"] = event["revision"]
        versions["receipts"] = [r["source_version_id"] for r in facts["receipts"]]
        source_hashes["receipts"] = [r["source_hash"] for r in facts["receipts"]]
    inputs: dict[str, Any] = {
        **view.get("inventory", {}),
        "invoice": view["invoice"],
        "order": view["order"],
        "invoice_version": versions["document"],
        "order_version": versions["order"],
        "manual_links": view.get("manual_links", {}),
        "evidence": {
            "uncertain": uncertain,
            "duplicate_ids": view.get("duplicate_ids", []),
        },
    }

    def fingerprint_for_inputs() -> str:
        return digest(
            [
                inputs,
                versions,
                source_hashes,
                at if as_of is not None else None,
                asdict(policy),
                view["duplicates"],
                view["edition"],
            ]
        )

    fingerprint = fingerprint_for_inputs()
    if previous and previous["input_digest"] == fingerprint:
        return view
    if as_of is not None:
        existing = u.scalar(
            """SELECT snapshot FROM checks WHERE workspace_id=:ws AND invoice_id=:invoice AND historical AND input_digest=:digest""",
            invoice=view["invoice_id"],
            digest=fingerprint,
        )
        if existing:
            return dict(existing)
    elif previous and view["revision"] <= saved_revision:
        # External changes (policy, duplicates, stock) also invalidate old tabs.
        view["revision"] = saved_revision + 1
        versions["invoice_revision"] = view["revision"]
        fingerprint = fingerprint_for_inputs()
    view.update(decisions=[], decision_version=0)
    result = reconcile(Snapshot.from_input(mode, {**inputs, "as_of": at}), policy)
    check = result.to_dict()
    if mode == "three_way":
        check["historical"] = as_of is not None
        if as_of is not None:
            check["accept_allowed"] = False
        else:
            view.update(
                current_ledger_revision=versions["ledger_revision"], stock_warnings=[]
            )
    check["verification"] = {f["path"]: f["verification"] for f in fields}
    describe_findings(check, fields)
    check.update(
        id=str(uuid4()),
        input_versions=versions,
        source_hashes=source_hashes,
        input_digest=fingerprint,
        as_of=at,
        policy_version=policy.version,
        freshness="current",
        is_partial=check["amounts"] is None,
    )
    view["check"] = check
    view["allowed_actions"] = actions(view)
    pin_queue(view)
    store_snapshot(u, view)
    return view


def link_order(
    db: Database,
    command: Command,
    invoice_id: UUID,
    order_version_id: UUID | None,
    supplier_id: UUID | None = None,
    mode: str | None = None,
    as_of: datetime | None = None,
) -> Data:
    def apply(u: UnitOfWork, view: Data) -> Data:
        old = view["check"]["id"]
        previous = (view["order"] or {}).get("version_id")
        before_supplier = view.get("supplier_id")
        select_order(u, view, order_version_id, historical=as_of is not None)
        if mode and mode != (view["order"] or {}).get("mode", "two_way"):
            raise Problem(
                422, "MODE_MISMATCH", "Режим определяет выбранная версия заказа"
            )
        if supplier_id or not before_supplier:
            select_supplier(u, view, supplier_id)
        if (
            previous != (view["order"] or {}).get("version_id")
            or before_supplier != view["supplier_id"]
        ):
            if as_of is None:
                view["revision"] += 1
            view["manual_links"] = {}
        result = calculate(u, view, as_of=as_of)
        command.audit(
            u,
            "link_order" if as_of is None else "historical_check",
            invoice_id,
            before=old,
            after=result["check"]["id"],
            order_version_id=order_version_id,
            supplier_id=view["supplier_id"],
        )
        return result

    return change_invoice(
        db,
        command,
        invoice_id,
        "link_order",
        {
            "order": order_version_id,
            "supplier": supplier_id,
            "mode": mode,
            **({"as_of": as_of} if as_of is not None else {}),
        },
        apply,
    )


def recheck(
    db: Database,
    command: Command,
    invoice_id: UUID,
    mode: str | None = None,
    as_of: datetime | None = None,
) -> Data:
    def apply(u: UnitOfWork, view: Data) -> Data:
        if mode and mode != view["check"]["mode"]:
            raise Problem(422, "MODE_MISMATCH", "Режим определяет заказ")
        if view["check"]["freshness"] != "current" and not view["check"].get(
            "stock_changed"
        ):
            raise Problem(
                409, "STALE_ORDER", "Заказ изменился. Выберите актуальную версию"
            )
        old = view["check"]["id"]
        result = calculate(u, view, as_of=as_of)
        command.audit(
            u,
            "recheck" if as_of is None else "historical_check",
            invoice_id,
            before=old,
            after=result["check"]["id"],
        )
        return result

    return change_invoice(
        db, command, invoice_id, "recheck", {"mode": mode, "as_of": as_of}, apply
    )
