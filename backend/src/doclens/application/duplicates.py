"""Index potential duplicates separately from the registry of active decisions."""

from hashlib import sha256
from unicodedata import normalize
from uuid import UUID

from doclens.application.commands import Command, Data, lock, transact
from doclens.application.errors import Problem
from doclens.storage.db import Database, UnitOfWork


def keys(view: Data) -> dict[str, str]:
    doc = view["invoice"]
    order = view.get("order") or {}
    values = {}
    if doc.get("number") and doc.get("date"):
        suffix = "/" + doc["date"] + "/" + normalize("NFC", doc["number"].strip())
        if view.get("supplier_id"):
            values["supplier"] = str(view["supplier_id"]) + suffix
        if doc.get("supplier_inn"):
            values["inn"] = doc["supplier_inn"] + suffix
    if order.get("mode") == "two_way":
        values["order"] = order["order_id"]
    return {k: sha256(v.encode()).hexdigest() for k, v in values.items()}


def register_keys(u: UnitOfWork, view: Data) -> None:
    identities = keys(view)
    current = view["invoice_id"]
    for purpose, key in sorted(identities.items()):
        lock(u, "identity", purpose, key)
        u.execute(
            """INSERT INTO invoice_claims(workspace_id,invoice_id,purpose,key_hash)
             VALUES (:ws,:invoice,:purpose,:key)
             ON CONFLICT(workspace_id,invoice_id,purpose) DO UPDATE
             SET key_hash=excluded.key_hash,priority=excluded.priority
             WHERE invoice_claims.key_hash<>excluded.key_hash""",
            invoice=current,
            purpose=purpose,
            key=key,
        )
    # This is a rebuildable search index. Retain all original snapshots and field events.
    u.execute(
        """DELETE FROM invoice_claims WHERE workspace_id=:ws AND invoice_id=:id
        AND NOT (purpose=ANY(CAST(:keys AS text[])))""",
        id=current,
        keys=list(identities),
    )


def candidates(u: UnitOfWork, invoice_id: UUID | str) -> list[Data]:
    rows = u.rows(
        """
        SELECT o.id AS invoice_id,o.revision,o.edition,o.document_version_id,o.number,
          o.invoice_date AS date,o.currency,o.total::text AS total,d.original_filename AS filename,
          c.snapshot->'invoice'->>'supplier_name' AS supplier_name,
          c.snapshot->'invoice'->>'supplier_inn' AS supplier_inn,
          coalesce(nullif(latest.decision,'reversed'),'pending') AS decision_status,
          a.purpose
        FROM invoice_claims a
        JOIN invoice_claims b ON b.workspace_id=a.workspace_id AND b.purpose=a.purpose
                AND b.key_hash=a.key_hash AND b.priority<a.priority
        JOIN invoices o ON o.workspace_id=b.workspace_id AND o.id=b.invoice_id AND o.closed_as IS NULL
        JOIN checks c ON c.workspace_id=o.workspace_id AND c.id=o.current_check_id
        LEFT JOIN LATERAL (SELECT decision FROM decisions WHERE workspace_id=o.workspace_id AND check_id=c.id
            ORDER BY version DESC LIMIT 1) latest ON true
        JOIN document_versions d ON d.workspace_id=o.workspace_id AND d.id=o.document_version_id
        WHERE a.workspace_id=:ws AND a.invoice_id=:id
        ORDER BY b.priority,o.id,a.purpose""",
        id=invoice_id,
    )
    matches: dict[str, Data] = {}
    for row in rows:
        other = str(row["invoice_id"])
        if other not in matches:
            matches[other] = {
                k: str(v)
                if k in {"date", "invoice_id", "document_version_id"} and v
                else v
                for k, v in row.items()
                if k != "purpose"
            }
            matches[other]["reasons"] = []
        matches[other]["reasons"].append(row["purpose"])
    return list(matches.values())


def refresh(u: UnitOfWork, view: Data) -> None:
    register_keys(u, view)
    found = candidates(u, view["invoice_id"])
    if view.get("check") and found != view.get("duplicates", []):
        view["revision"] = max(
            view["revision"],
            1 + int(view["check"]["input_versions"]["invoice_revision"]),
        )
    view["duplicates"] = found
    view["duplicate_ids"] = [d["invoice_id"] for d in found]
    view.setdefault("edition", 1)


def resolve_duplicate(
    db: Database, command: Command, invoice_id: UUID, payload: Data
) -> Data:
    from doclens.application.checks import calculate
    from doclens.application.links import confirm_source
    from doclens.application.queries import get_invoice

    def execute(u: UnitOfWork) -> Data:
        other = payload["other_invoice_id"]
        action = payload["action"]
        reason = confirm_source(payload)
        # Both pointers must remain current even when two users choose opposite resolutions.
        u.rows(
            """SELECT id FROM invoices WHERE workspace_id=:ws AND id IN (:id,:other)
            ORDER BY id FOR UPDATE""",
            id=invoice_id,
            other=other,
        )
        view = get_invoice(u, invoice_id, command=command)
        matching = candidates(u, invoice_id)
        prior = next((x for x in matching if x["invoice_id"] == str(other)), None)
        if (
            not prior
            or prior not in view.get("duplicates", [])
            or payload["other_revision"] != prior["revision"]
            or "resolve_duplicate" not in view["allowed_actions"]
        ):
            raise Problem(
                409,
                "VERSION_CONFLICT",
                "Данные изменились. Повторите сверку и сравните версии",
            )
        if action not in {"link", "replace"}:
            raise Problem(422, "INVALID_ACTION", "Выберите способ разбора")
        if action == "replace" and (
            prior["decision_status"] == "accepted" or len(matching) > 1
        ):
            raise Problem(
                409,
                "ACTIVE_DOCUMENT",
                "Сначала проверьте действующее решение и остальные дубли",
            )
        target = get_invoice(u, other)
        if target.get("duplicates") and action == "link":
            raise Problem(
                409, "UNRESOLVED_DUPLICATE", "Сначала укажите исходный документ"
            )
        if action == "replace":
            if target.get("duplicates"):
                raise Problem(
                    409, "UNRESOLVED_DUPLICATE", "Сначала разберите предыдущий счёт"
                )
            # Transfer precedence only for identities actually shared by both records.
            u.execute(
                """UPDATE invoice_claims a SET priority=b.priority FROM invoice_claims b
                WHERE a.workspace_id=:ws AND b.workspace_id=:ws AND a.invoice_id=:invoice AND b.invoice_id=:other
                AND a.purpose=b.purpose AND a.key_hash=b.key_hash""",
                invoice=invoice_id,
                other=other,
            )
            u.execute(
                """UPDATE invoices SET edition=:number,previous_invoice_id=:other
                WHERE workspace_id=:ws AND id=:id""",
                id=invoice_id,
                other=other,
                number=prior["edition"] + 1,
            )
            view.update(edition=prior["edition"] + 1, previous_invoice_id=str(other))
        retired, active = (
            (other, invoice_id) if action == "replace" else (invoice_id, other)
        )
        u.execute(
            """UPDATE invoices SET closed_as=:kind,canonical_id=:active,revision=revision+1
             WHERE workspace_id=:ws AND id=:retired""",
            kind="replaced" if action == "replace" else "duplicate",
            retired=retired,
            active=active,
        )
        old = view["check"]["id"]
        if action == "replace":
            view["revision"] += 1
            result = calculate(u, view)
        else:
            result = get_invoice(u, invoice_id)
        command.audit(
            u,
            "resolve_duplicate",
            invoice_id,
            before=old,
            after=result["check"]["id"],
            reason=reason,
            action=action,
            other_invoice_id=other,
            other_revision=prior["revision"],
            other_check_id=target["check"]["id"],
            original_version_id=prior["document_version_id"],
            candidate_version_id=view["document_version_id"],
        )
        command.audit(
            u,
            "invoice_replaced" if action == "replace" else "duplicate_linked",
            other,
            before=target["check"]["id"],
            after=target["check"]["id"],
            reason=reason,
            other_invoice_id=invoice_id,
        )
        return result

    return transact(db, command, "resolve_duplicate", [invoice_id, payload], execute)
