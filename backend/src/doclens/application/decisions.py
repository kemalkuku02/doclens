"""Append commercial decisions without changing the saved reconciliation."""

from decimal import Decimal
from uuid import UUID, uuid4

from doclens.application import ledger
from doclens.application.commands import Command, Data, digest, lock, pack, transact
from doclens.application.duplicates import candidates, keys
from doclens.application.errors import Problem, conflict
from doclens.application.fields import reason_required
from doclens.application.queries import get_check, get_invoice
from doclens.application.raster import needs_review
from doclens.domain.allocations import Assignment
from doclens.domain.reconcile import reconcile
from doclens.domain.types import Policy, Snapshot
from doclens.storage.db import Database, UnitOfWork
from doclens.storage.transactions import (
    Allocate,
    Reverse,
    commit_allocation,
    reverse_allocation,
)


def _expected(view: Data, data: Data, decision: str) -> int | None:
    check = view["check"]
    if check["mode"] == "two_way":
        if "expected_ledger_revision" in data:
            raise Problem(
                422,
                "UNEXPECTED_LEDGER",
                "Для сверки с заказом версия остатков не нужна",
            )
        return None
    expected: int | None = data.get("expected_ledger_revision")
    if decision != "disputed" or "expected_ledger_revision" in data:
        ledger.check_revision(expected, view["current_ledger_revision"])
    if decision != "reversed" and (
        check.get("stock_changed")
        or expected is not None
        and check["input_versions"].get("ledger_revision") != expected
    ):
        raise Problem(
            409,
            "STALE_ALLOCATION",
            "План устарел. Повторите сверку по текущим остаткам",
        )
    return expected


def _validate(view: Data, data: Data) -> tuple[str | None, dict[str, str]]:
    check = view["check"]
    if str(data["check_id"]) != check["id"]:
        raise conflict(view["revision"])
    _expected(view, data, data["decision"])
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
    return (
        reason_required(data["reason"]) if data.get("reason") else None,
        {key: reason_required(reasons.get(key)) for key in ids},
    )


def _verified_plan(
    u: UnitOfWork, view: Data, order_id: UUID, version: UUID, revision: int
) -> tuple[Assignment, ...]:
    """Rebuild from the locked order and all current movements. Never substitute a different plan."""
    check = view["check"]
    policy = Policy(version="1.1")
    at = ledger.now(u)
    facts = ledger.facts(u, order_id, revision, at)
    order = ledger.order_data(u, version)
    order["ledger_revision"] = revision
    inputs = {
        **facts,
        "invoice": view["invoice"],
        "order": order,
        "manual_links": view.get("manual_links", {}),
        "as_of": at.isoformat(),
        "evidence": {
            "duplicate_ids": view.get("duplicate_ids", []),
            "uncertain": [
                f["path"]
                for f in view["fields"]
                if f["status"] == "uncertain" and f["verification"] == "unreviewed"
            ],
        },
    }
    computed = reconcile(Snapshot.from_input("three_way", inputs), policy)
    actual = computed.to_dict()
    if (
        check.get("historical")
        or not computed.accept_allowed
        or order["mode"] != "three_way"
        or check["input_versions"].get("ledger_revision") != revision
        or digest(view.get("inventory")) != digest(facts)
        or any(
            pack(actual[k]) != pack(check[k])
            for k in (
                "policy",
                "stock",
                "allocation_plan",
                "amounts",
                "pairs",
                "check_status",
            )
        )
        or [f["id"] for f in actual["findings"]] != [f["id"] for f in check["findings"]]
    ):
        raise Problem(
            409,
            "STALE_ALLOCATION",
            "Исходные данные или план изменились. Повторите сверку",
        )
    return computed.allocation_plan


def _lock_sources(
    u: UnitOfWork, view: Data, decision: str, expected: int | None
) -> tuple[dict[str, str], tuple[Assignment, ...]]:
    identities = keys(view)
    for purpose, key in sorted(identities.items()):
        lock(u, "identity", purpose, key)
    order = view["order"]
    plan: tuple[Assignment, ...] = ()
    if order:
        stock = order["mode"] == "three_way"
        order_id = UUID(order["order_id"])
        row = ledger.locked_order(u, order_id, write=stock)
        current = row["current_version_id"]
        if decision != "reversed" and str(current) != order["version_id"]:
            raise Problem(409, "STALE_ORDER", "Заказ изменился. Повторите проверку")
        if stock:
            ledger.lock_lines(u, order_id, current)
            if decision != "disputed" or expected is not None:
                ledger.check_revision(expected, row["ledger_revision"])
            elif (
                view["check"]["input_versions"].get("ledger_revision")
                != row["ledger_revision"]
            ):
                raise Problem(
                    409, "STALE_ALLOCATION", "Остатки изменились. Повторите сверку"
                )
            if decision == "accepted":
                plan = _verified_plan(
                    u, view, order_id, current, row["ledger_revision"]
                )
    if decision == "accepted" and candidates(u, view["invoice_id"]):
        raise Problem(409, "DUPLICATE_INVOICE", "Сначала разберите дубли счёта")
    return identities, plan


def _record(
    u: UnitOfWork,
    command: Command,
    view: Data,
    decision: str,
    reason: str | None,
    reasons: dict[str, str],
    expected: int | None,
) -> Data:
    identities, plan = _lock_sources(u, view, decision, expected)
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
    stock_details: Data = {}
    if view["check"]["mode"] == "three_way" and (
        decision == "accepted"
        or decision == "reversed"
        and view["decisions"][-1]["decision"] == "accepted"
    ):
        target = UUID(view["order"]["order_id"])
        event = ledger.advance(
            u,
            target,
            "allocation" if decision == "accepted" else "reversal",
            identifier,
        )
        if decision == "accepted":
            posted = commit_allocation(
                Allocate(u, target, identifier, event["revision"], UUID(check_id), plan)
            )
            stock_details["movement_ids"] = posted.movement_ids
        else:
            allocations = view["decisions"][-1].get("allocations", [])
            cancelled = reverse_allocation(
                Reverse(
                    u,
                    target,
                    identifier,
                    event["revision"],
                    UUID(previous),
                    frozenset(UUID(a["allocation_id"]) for a in allocations),
                )
            )
            stock_details["movement_ids"] = cancelled.movement_ids
            stock_details["reversed_ids"] = sorted(cancelled.reversed_ids)
        stock_details.update(ledger_revision=event["revision"], order_id=target)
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
        **stock_details,
    )
    return get_invoice(u, invoice_id)


def decide_check(db: Database, command: Command, invoice_id: UUID, data: Data) -> Data:
    def execute(u: UnitOfWork) -> Data:
        view = get_invoice(u, invoice_id, command=command)
        reason, reasons = _validate(view, data)
        return _record(
            u,
            command,
            view,
            data["decision"],
            reason,
            reasons,
            data.get("expected_ledger_revision"),
        )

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
            u,
            command,
            view,
            "reversed",
            reason_required(data.get("reason")),
            {},
            _expected(view, data, "reversed"),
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
    check = view["check"]
    warehouse = check["mode"] == "three_way"
    pairs = {p["line_id"]: p for p in check["pairs"]} if warehouse else {}
    described: set[str] = set()
    for index, f in enumerate(check["findings"], 1):
        item = lines.get(f.get("line_id"), {})
        sku = _label(item.get("sku")) if item.get("sku") else None
        prefix = f"{index}. " + (f"По позиции {sku}. " if sku else "")
        pair = pairs.get(f.get("line_id"))
        if f["code"] == "PRICE_MISMATCH" and f["expected"] and f["actual"]:
            prefix += f"В счёте цена {_rubles(f['actual'])}, в заказе {_rubles(f['expected'])}."
            if pair and pair["covered"]:
                prefix += f" Разница в цене за {pair['covered']} {_label(item.get('unit'))} составляет {_rubles(pair['amounts']['price_delta'])}."
            elif not warehouse and f.get("total_delta") and item.get("qty"):
                prefix += f" Разница по строке ({item['qty']} {_label(item.get('unit'))}) составляет {_rubles(f['total_delta'])}."
            text.append(prefix)
        else:
            detail = f["explanation"]
            if (
                pair
                and f["code"] in {"ORDER_QTY_EXCEEDED", "RECEIPT_QTY_SHORT"}
                and pair["line_id"] not in described
            ):
                described.add(pair["line_id"])
                detail += f" Без подтверждения {item['qty'] - pair['covered']} {_label(item.get('unit'))} на сумму {_rubles(pair['amounts']['quantity_delta'])}."
            text.append(prefix + detail)
    if warehouse and check["amounts"] and not check["is_partial"]:
        text.append(
            f"Общее отклонение по счёту составляет {_rubles(check['amounts']['total_delta'])}."
        )
    text.extend(
        ["", "Пожалуйста, поясните расхождения или пришлите уточнённый счёт. Спасибо!"]
    )
    return "\n".join(text)
