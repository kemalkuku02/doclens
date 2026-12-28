"""Append commercial decisions without changing the saved reconciliation."""

from decimal import Decimal
from uuid import UUID, uuid4

from doclens.application.commands import Command, Data, lock, pack, transact
from doclens.application.duplicates import candidates, keys
from doclens.application.errors import Problem, conflict
from doclens.application.fields import reason_required
from doclens.application.queries import get_check, get_invoice
from doclens.application.raster import needs_review
from doclens.storage.db import Database, UnitOfWork


def _validate(view: Data, data: Data) -> tuple[str | None, dict[str, str]]:
    check = view["check"]
    if str(data["check_id"]) != check["id"]:
        raise conflict(view["revision"])
    if check["freshness"] != "current":
        raise Problem(
            409, "STALE_ORDER", "Заказ изменился. Проверьте актуальную версию"
        )
    if check["decision_status"] != "pending":
        raise Problem(409, "ACTIVE_DECISION", "Сначала отмените предыдущее решение")
    reasons = data.get("reason_by_finding", {})
    ids = {f["id"] for f in check["findings"]}
    if set(reasons) - ids:
        raise Problem(422, "UNKNOWN_FINDING", "Выберите вопросы текущей проверки")
    if data["decision"] == "disputed":
        reason = reason_required(data.get("reason"))
        if "dispute" not in view["allowed_actions"] or reasons:
            raise Problem(
                422,
                "INVALID_DISPUTE",
                "Для спора укажите общее основание по проверенному счёту",
            )
        return reason, {}
    if (
        data["decision"] != "accepted"
        or not check["accept_allowed"]
        or any(needs_review(f) for f in view["fields"])
        or check["check_status"] not in {"matched", "differences"}
        or not view["order"]
    ):
        raise Problem(422, "ACCEPTANCE_BLOCKED", "Сначала устраните причины блокировки")
    if check["mode"] != "two_way":
        raise Problem(
            422, "ACCEPTANCE_BLOCKED", "Сначала проверьте остатки по приёмкам"
        )
    return (
        reason_required(data["reason"]) if data.get("reason") else None,
        {key: reason_required(reasons.get(key)) for key in ids},
    )


def _lock_sources(u: UnitOfWork, view: Data, decision: str) -> dict[str, str]:
    identities = keys(view)
    for purpose, key in sorted(identities.items()):
        lock(u, "identity", purpose, key)
    order = view["order"]
    if order:
        current = u.scalar(
            "SELECT current_version_id FROM orders WHERE workspace_id=:ws AND id=:id FOR SHARE",
            id=order["order_id"],
        )
        if decision != "reversed" and str(current) != order["version_id"]:
            raise Problem(409, "STALE_ORDER", "Заказ изменился. Повторите проверку")
    if decision == "accepted" and candidates(u, view["invoice_id"]):
        raise Problem(409, "DUPLICATE_INVOICE", "Сначала разберите дубли счёта")
    return identities


def _record(
    u: UnitOfWork,
    command: Command,
    view: Data,
    decision: str,
    reason: str | None,
    reasons: dict[str, str],
) -> Data:
    identities = _lock_sources(u, view, decision)
    check_id = view["check"]["id"]
    invoice_id = UUID(view["invoice_id"])
    previous = view["decisions"][-1]["id"] if view.get("decisions") else None
    identifier = uuid4()
    revision = view["revision"] + 1
    version = len(view.get("decisions", [])) + 1
    u.execute(
        """INSERT INTO decisions(id,workspace_id,invoice_id,check_id,version,revision,actor,
        decision,reason,reason_by_finding,previous_decision_id)
        VALUES(:id,:ws,:invoice,:check,:version,:revision,:actor,:decision,:reason,CAST(:reasons AS jsonb),:previous)""",
        id=identifier,
        invoice=invoice_id,
        check=check_id,
        version=version,
        revision=revision,
        actor=command.actor.user_id,
        decision=decision,
        reason=reason,
        reasons=pack(reasons),
        previous=previous,
    )
    if decision == "accepted":
        for purpose, key in sorted(identities.items()):
            if not u.scalar(
                """INSERT INTO active_acceptances(workspace_id,purpose,key_hash,decision_id)
                    VALUES(:ws,:purpose,:key,:id) ON CONFLICT DO NOTHING RETURNING true""",
                purpose=purpose,
                key=key,
                id=identifier,
            ):
                raise Problem(
                    409, "DUPLICATE_INVOICE", "Счёт или полный заказ уже согласован"
                )
        if reasons:
            u.execute(
                """INSERT INTO accepted_findings(workspace_id,decision_id,check_id,finding_id,reason)
                SELECT :ws,:id,:check,CAST(key AS uuid),value FROM jsonb_each_text(CAST(:data AS jsonb))""",
                id=identifier,
                check=check_id,
                data=pack(reasons),
            )
    elif decision == "reversed":
        u.execute(
            "DELETE FROM active_acceptances WHERE workspace_id=:ws AND decision_id=:id",
            id=previous,
        )
    u.execute(
        "UPDATE invoices SET revision=:revision WHERE workspace_id=:ws AND id=:invoice",
        revision=revision,
        invoice=invoice_id,
    )
    command.audit(
        u,
        "reverse_decision" if decision == "reversed" else "decide_check",
        invoice_id,
        before=previous or check_id,
        after=identifier,
        reason=reason,
        check_id=check_id,
        decision=decision,
        decision_version=version,
        reason_by_finding=reasons,
    )
    return get_invoice(u, invoice_id)


def decide_check(db: Database, command: Command, invoice_id: UUID, data: Data) -> Data:
    def execute(u: UnitOfWork) -> Data:
        view = get_invoice(u, invoice_id, command=command)
        reason, reasons = _validate(view, data)
        return _record(u, command, view, data["decision"], reason, reasons)

    return transact(db, command, "decide_check", [invoice_id, data], execute)


def reverse_decision(
    db: Database, command: Command, invoice_id: UUID, data: Data
) -> Data:
    def execute(u: UnitOfWork) -> Data:
        view = get_invoice(u, invoice_id, command=command)
        if (
            "reverse" not in view["allowed_actions"]
            or str(data["decision_id"]) != view["decisions"][-1]["id"]
        ):
            raise conflict(view["revision"])
        return _record(
            u, command, view, "reversed", reason_required(data.get("reason")), {}
        )

    return transact(db, command, "reverse_decision", [invoice_id, data], execute)


def _rubles(value: str) -> str:
    return (
        format(Decimal(value), ",.2f")
        .replace(",", "\u202f")
        .replace(".", ",")
        .removesuffix(",00")
        + " ₽"
    )


def _label(value: str | None) -> str:
    return " ".join((value or "—").split())[:80]


def draft(u: UnitOfWork, check_id: UUID) -> str:
    view = get_check(u, check_id)
    if "draft" not in view["allowed_actions"]:
        raise Problem(
            422, "DRAFT_UNAVAILABLE", "Выберите текущую проверку с открытыми вопросами"
        )
    invoice = view["invoice"]
    lines = {line["line_id"]: line for line in invoice["lines"]}
    text = [
        "Добрый день!",
        "",
        f"Просим уточнить данные счёта № {_label(invoice.get('number'))} по заказу № {_label(view['order'].get('number'))}.",
    ]
    for index, f in enumerate(view["check"]["findings"], 1):
        item = lines.get(f.get("line_id"), {})
        sku = _label(item.get("sku")) if item.get("sku") else None
        prefix = f"{index}. " + (f"По позиции {sku}. " if sku else "")
        if f["code"] == "PRICE_MISMATCH" and f["expected"] and f["actual"]:
            prefix += f"В счёте цена {_rubles(f['actual'])}, в заказе {_rubles(f['expected'])}."
            if f.get("total_delta") and item.get("qty"):
                prefix += f" Разница по строке ({item['qty']} {_label(item.get('unit'))}) составляет {_rubles(f['total_delta'])}."
            text.append(prefix)
        else:
            text.append(prefix + f["explanation"])
    text.extend(
        ["", "Пожалуйста, поясните расхождения или пришлите уточнённый счёт. Спасибо!"]
    )
    return "\n".join(text)
