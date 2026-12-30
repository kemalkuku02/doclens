"""Warehouse commands over HTTP, using actual invoices and independent PostgreSQL sessions."""

from concurrent.futures import ThreadPoolExecutor
from decimal import ROUND_HALF_UP, Decimal
from threading import Barrier

import pytest
from scripts.build_examples import invoice, register_font
from sqlalchemy.exc import DBAPIError

from doclens.application import ledger
from doclens.application.commands import Command
from doclens.storage.backup import replay
from tests.integration.test_decisions import accept
from tests.integration.test_pipeline import linked, process
from tests.integration.test_receipts import (
    balance,
    error,
    race,
    receive,
    returning,
    three_way,
)
from tests.integration.test_stock_checks import again
from tests.support.api import Client
from tests.support.assertions import assert_check
from tests.support.assets import book
from tests.support.case_loader import load_cases


def part(client, order, tmp_path, number, qty, price="5200.00"):
    def rub(n):
        return f"{n:,.2f}".replace(",", " ").replace(".", ",")

    register_font()
    target = tmp_path / f"{number}.pdf"
    total = Decimal(price) * qty
    tax = (total / 6).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    invoice(target, str(number), rub(Decimal(price)), rub(total), rub(tax), qty=qty)
    path, doc = process(client, target.name, target.read_bytes())
    response = client.post(
        path + "/link-order",
        version=doc["revision"],
        json={"order_version_id": order["version_id"]},
    )
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["invoice"]["lines"][0]["qty"] == qty and result["invoice"][
        "number"
    ] == str(number)
    return path, result


def submit(client, path, view, key=None, **updates):
    return client.post(
        path + "/decisions",
        version=view["revision"],
        key=key,
        json={
            **accept(view),
            "expected_ledger_revision": view["check"]["input_versions"][
                "ledger_revision"
            ],
            **updates,
        },
    )


def reverse(client, path, view, key=None, **updates):
    return client.post(
        path + "/reverse",
        version=view["revision"],
        key=key,
        json={
            "decision_id": view["decisions"][-1]["id"],
            "expected_ledger_revision": view["current_ledger_revision"],
            "reason": "Пересмотрено по документам склада",
            **updates,
        },
    )


def accepted(response):
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["check"]["decision_status"] == "accepted"
    assert result["allowed_actions"] == ["reverse", "export"]
    return result


def fixture_lot(client, receipt):
    (line,) = receipt["lines"]
    return receive(
        client,
        receipt["receipt_id"],
        line["qty"],
        edits={"D2": receipt["received_at"]},
    )


def test_r13_fifo_retried_accept_and_reverse(client, tmp_path):
    case = next(c for c in load_cases() if c.id == "R13")
    order = three_way(client)
    late, early = [fixture_lot(client, r) for r in case.input["receipts"]]
    path, view = part(
        client, order, tmp_path, 571, case.input["invoice"]["lines"][0]["qty"]
    )
    assert view["check"]["accept_allowed"]
    key = case.actions[0]["key"]
    first = accepted(submit(client, path, view, key, reason=case.actions[0]["reason"]))
    assert first == accepted(
        submit(
            client, path, view, case.actions[1]["key"], reason=case.actions[1]["reason"]
        )
    )
    assert first == client.get(path).json()
    assert_check(first["check"], case.expect)
    assert first["check"]["freshness"] == "current"
    assert first["current_ledger_revision"] == 4
    (decision,) = first["decisions"]
    lots = {
        early["lines"][0]["receipt_line_id"]: "r1l1",
        late["lines"][0]["receipt_line_id"]: "r2l1",
    }
    assert {
        lots[a["receipt_line_id"]]: a["qty"] for a in decision["allocations"]
    } == case.expect["new_allocations"]
    assert decision["ledger_revision"] == 4
    assert len({a["allocation_id"] for a in decision["allocations"]}) == 2
    current = balance(client, order)
    line = current["lines"][0]
    assert (
        line["order_available"],
        line["receipt_available"],
        line["allocated_qty"],
    ) == (2, 2, 8)
    assert [lot["available"] for lot in line["lots"]] == [0, 2]
    assert current["active_obligations"][0]["decision_id"] == decision["id"]
    replay(first)
    assert client.get("/checks/" + view["check"]["id"]).json() == first
    error(reverse(client, path, first, reason="   "), 422, "REASON_REQUIRED")
    error(
        reverse(client, path, first, expected_ledger_revision=3),
        409,
        "STALE_ALLOCATION",
    )
    assert (
        client.post(
            path + "/reverse",
            version=first["revision"],
            json={"reason": "проверка", "decision_id": decision["id"]},
        ).status_code
        == 428
    )
    result = reverse(client, path, first, "undo-once")
    assert result.status_code == 200, result.text
    undone = result.json()
    assert reverse(client, path, first, "undo-once").json() == undone
    assert (
        undone["check"]["decision_status"] == "pending"
        and "recheck" in undone["allowed_actions"]
    )
    assert undone["check"]["freshness"] == "stale"
    assert {r["reversed_id"] for r in undone["decisions"][-1]["reversals"]} == {
        a["allocation_id"] for a in decision["allocations"]
    }
    after = balance(client, order)
    assert (
        after["ledger_revision"] == 5 and after["lines"][0]["receipt_available"] == 10
    )
    assert not after["active_obligations"]
    assert balance(client, order, current["as_of"])["lines"] == current["lines"]
    assert (
        submit(client, path, view, key, reason=case.actions[0]["reason"]).json()
        == first
    )
    error(submit(client, path, undone), 409, "STALE_ALLOCATION")
    refreshed = again(client, path, undone)
    assert refreshed["check"]["id"] != view["check"]["id"]
    assert refreshed["check"]["allocation_plan"] == view["check"]["allocation_plan"]
    replay(refreshed)
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM allocations") == 2
        assert u.scalar("SELECT count(*) FROM reversals") == 2
        assert u.scalar("SELECT count(*) FROM decisions") == 2
        assert not u.scalar("SELECT count(*) FROM active_acceptances")
    for table in ("allocations", "reversals"):
        with pytest.raises(DBAPIError), client.db.open_uow(client.db.workspace_id) as u:
            u.execute(f"DELETE FROM {table} WHERE workspace_id=:ws")


def test_r14_stale_even_when_caller_substitutes_fresh_revision(client, tmp_path):
    case = next(c for c in load_cases() if c.id == "R14")
    order = three_way(client)
    prior = fixture_lot(client, case.input["receipts"][0])
    path, view = linked(client, "invoice-a.pdf", order)
    previous_path, previous = part(
        client, order, tmp_path, 572, case.actions[1]["allocation"]["qty"]
    )
    accepted(submit(Client(client.db), previous_path, previous))
    for version in (2, 3):
        response = submit(
            client,
            path,
            view,
            case.actions[-1]["key"],
            reason=case.actions[-1]["reason"],
            expected_ledger_revision=version,
        )
        err = case.expect["action_error"]
        error(response, err["http"], err["code"])
    current = client.get(path).json()
    assert current["check"]["id"] == view["check"]["id"]
    assert_check(current["check"], case.expect)
    assert not current["decisions"] and not case.expect["new_allocations"]
    assert (
        current["check"]["decision_status"] == "pending"
        and not current["check"]["accept_allowed"]
    )
    assert current["check"]["stock_changed"] and current["current_ledger_revision"] == 3
    past = again(client, path, current, as_of=prior["posted_at"])
    assert (
        past["check"]["check_status"] == "matched"
        and not past["check"]["accept_allowed"]
    )
    error(
        submit(client, path, past, expected_ledger_revision=3), 409, "VERSION_CONFLICT"
    )
    assert client.get(path).json() == current
    after = again(client, path, current)
    assert (
        after["check"]["stock"][0]["receipt_available"] == 8
        and not after["check"]["allocation_plan"]
    )
    assert after["check"]["amounts"]["total_delta"] == "10400.00"
    error(submit(client, path, after), 422, "ACCEPTANCE_BLOCKED")
    assert balance(client, order)["lines"][0]["allocated_qty"] == 2
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM decisions") == 1
        assert u.scalar("SELECT sum(qty) FROM allocations") == 2


def test_race_last_six(client, tmp_path, monkeypatch):
    order = three_way(client)
    receive(client, qty=6)
    cases = [part(client, order, tmp_path, 580 + i, 6) for i in range(2)]
    sessions = [Client(client.db), Client(client.db)]
    lock = ledger.locked_order
    for attempt in range(20):
        if attempt:
            cases = [
                (path, again(client, path, client.get(path).json()))
                for path, _ in cases
            ]
        assert all(v["check"]["accept_allowed"] for _, v in cases)
        keys = [f"race-{attempt}-{i}" for i in range(2)]
        barrier = Barrier(2, timeout=12)
        pids = set()

        def sync(u, order_id, *, write=True, pids=pids, barrier=barrier):
            if write:
                pids.add(u.scalar("SELECT pg_backend_pid()"))
                barrier.wait()
            return lock(u, order_id, write=write)

        def run(i, cases=cases, keys=keys):
            return submit(sessions[i], *cases[i], keys[i])

        with monkeypatch.context() as patch, ThreadPoolExecutor(2) as pool:
            patch.setattr(ledger, "locked_order", sync)
            results = list(pool.map(run, [0, 1]))
        assert len(pids) == 2
        assert sorted(r.status_code for r in results) == [200, 409], [
            r.text[:150] for r in results
        ]
        winner = next(i for i, r in enumerate(results) if r.status_code == 200)
        error(results[1 - winner], 409, "STALE_ALLOCATION")
        committed = accepted(results[winner])
        assert run(winner).json() == committed
        current = balance(client, order)
        assert (
            current["lines"][0]["receipt_available"] == 0
            and current["lines"][0]["allocated_qty"] == 6
        )
        with client.db.open_uow(client.db.workspace_id) as u:
            assert u.scalar("SELECT count(*) FROM allocations") == attempt + 1
            assert (
                u.scalar("SELECT count(*) FROM decisions WHERE decision='accepted'")
                == attempt + 1
            )
        assert reverse(client, cases[winner][0], committed).status_code == 200
        assert balance(client, order)["lines"][0]["receipt_available"] == 6


def test_rollback_after_first_row_and_after_audit(client, tmp_path, monkeypatch):
    order = three_way(client)
    receive(client, "FIRST", 5)
    receive(client, "SECOND", 5)
    path, view = part(client, order, tmp_path, 590, 8, price="5700.00")
    assert (
        len(view["check"]["allocation_plan"]) == 2
        and len(view["check"]["findings"]) == 1
    )
    with client.db.open_uow(client.db.workspace_id) as u:
        # Nontransactional test-only counter proves the first insert was actually attempted.
        u.execute("""CREATE SEQUENCE allocation_fault;
          CREATE FUNCTION injected_failure() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN
            IF nextval('allocation_fault')=1 THEN RAISE EXCEPTION 'injected'; END IF;
            RETURN NEW;
          END $$;
          CREATE TRIGGER fault AFTER INSERT ON allocations FOR EACH ROW EXECUTE FUNCTION injected_failure()""")
    failed = submit(client, path, view, "interrupted")
    assert failed.status_code == 503 and "injected" not in failed.text

    def clean():
        assert client.get(path).json() == view
        assert balance(client, order)["ledger_revision"] == 3
        with client.db.open_uow(client.db.workspace_id) as u:
            for table in (
                "allocations",
                "decisions",
                "accepted_findings",
                "active_acceptances",
                "reversals",
            ):
                assert not u.scalar(f"SELECT count(*) FROM {table}")
            assert not u.scalar(
                "SELECT count(*) FROM stock_events WHERE kind='allocation'"
            )
            assert not u.scalar(
                "SELECT count(*) FROM idempotency WHERE dedup_key='interrupted'"
            )
            assert not u.scalar(
                "SELECT count(*) FROM audit_events WHERE command='decide_check'"
            )

    clean()
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.one("SELECT last_value,is_called FROM allocation_fault") == {
            "last_value": 1,
            "is_called": True,
        }
    audit = Command.audit

    def fail_after_audit(*args, **kwargs):
        audit(*args, **kwargs)
        raise RuntimeError("after audit")

    with monkeypatch.context() as m:
        m.setattr(Command, "audit", fail_after_audit)
        with pytest.raises(RuntimeError, match="after audit"):
            submit(client, path, view, "interrupted")
    clean()
    saved = accepted(submit(client, path, view, "interrupted"))
    assert balance(client, order)["lines"][0]["receipt_available"] == 2
    with monkeypatch.context() as m:
        m.setattr(Command, "audit", fail_after_audit)
        with pytest.raises(RuntimeError, match="after audit"):
            reverse(client, path, saved, "recover-reversal")
    assert client.get(path).json() == saved
    assert balance(client, order)["lines"][0]["receipt_available"] == 2
    assert reverse(client, path, saved, "recover-reversal").status_code == 200
    assert balance(client, order)["lines"][0]["receipt_available"] == 10


def test_two_sessions_retry_one_key_for_both_effects(client, tmp_path):
    order = three_way(client)
    receive(client)
    path, view = part(client, order, tmp_path, 591, 6)
    one, two = race(client, lambda c, i: submit(c, path, view, "same-key"))
    saved = accepted(one)
    assert accepted(two) == saved
    assert balance(client, order)["lines"][0]["receipt_available"] == 2
    error(
        submit(client, path, view, "same-key", reason="другие условия"),
        409,
        "IDEMPOTENCY_CONFLICT",
    )
    error(submit(client, path, view), 409, "VERSION_CONFLICT")
    one, two = race(client, lambda c, i: reverse(c, path, saved, "same-reverse"))
    assert one.status_code == two.status_code == 200 and one.json() == two.json()
    assert balance(client, order)["lines"][0]["receipt_available"] == 8
    with client.db.open_uow(client.db.workspace_id) as u:
        for table in ("allocations", "reversals"):
            assert u.scalar(f"SELECT count(*) FROM {table}") == 1
        assert u.scalar("SELECT count(*) FROM stock_events") == 4
        assert (
            u.scalar(
                "SELECT count(*) FROM audit_events WHERE command IN ('decide_check','reverse_decision')"
            )
            == 2
        )


def test_return_conflict_only_marks_affected_decisions(client, tmp_path):
    order = three_way(client)
    first = receive(client, "A", 6)
    receive(client, "B", 4, edits={"D2": "2026-03-12"})
    p1, v1 = part(client, order, tmp_path, 592, 6)
    saved = accepted(submit(client, p1, v1))
    p2, v2 = part(client, order, tmp_path, 593, 1)
    other = accepted(submit(client, p2, v2))
    before = balance(client, order)
    receipt = client.post(
        "/returns",
        version=before["ledger_revision"],
        json=returning(first["lines"][0], 2),
    )
    assert receipt.status_code == 201
    assert receipt.json()["affected_decision_ids"] == [saved["decisions"][-1]["id"]]

    def reviews(path):
        return [
            r
            for r in client.get(path + "/history").json()["items"]
            if r["command"] == "allocation_review"
        ]

    (review,) = reviews(p1)
    assert review["details"]["decision_id"] == saved["decisions"][-1]["id"]
    assert review["details"]["return_id"] == receipt.json()["return_id"]
    assert (
        review["reason"] == receipt.json()["reason"] and review["details"]["qty"] == 2
    )
    assert not reviews(p2)
    warned = client.get(p1).json()
    assert warned["check"]["decision_status"] == "accepted"
    assert warned["decisions"] == saved["decisions"]
    (warning,) = warned["stock_warnings"]
    assert warning["code"] == "RETURN_CONFLICT" and warning["available"] == -2
    assert client.get("/checks/" + saved["check"]["id"]).json() == warned
    assert client.get(p2).json()["stock_warnings"] == []
    assert client.get(p2).json()["decisions"] == other["decisions"]
    after = balance(client, order)
    line = after["lines"][0]
    assert (line["receipt_available"], line["order_available"]) == (1, 3)
    assert [l["available"] for l in line["lots"]] == [-2, 3]
    assert [
        l["available"]
        for l in balance(client, order, before["as_of"])["lines"][0]["lots"]
    ] == [0, 3]
    path, blocked = part(client, order, tmp_path, 594, 1)
    assert blocked["check"]["check_status"] == "blocked"
    assert {f["code"] for f in blocked["check"]["findings"]} == {"RETURN_CONFLICT"}
    error(submit(client, path, blocked), 422, "ACCEPTANCE_BLOCKED")
    error(reverse(client, p1, saved), 409, "STALE_ALLOCATION")
    assert reverse(client, p1, warned).status_code == 200
    assert client.get(p1).json()["stock_warnings"] == []
    assert reviews(p1) == [review]
    ok = again(client, path, blocked)
    assert ok["check"]["stock"][0]["receipt_available"] == 7
    accepted(submit(client, path, ok))
    assert balance(client, order)["lines"][0]["receipt_available"] == 6
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM allocation_reviews") == 1
    replay(warned)
    replay(blocked)


def test_order_amendment_does_not_forget_old_allocations(client, tmp_path):
    order = three_way(client)
    receive(client)
    path, v = part(client, order, tmp_path, 595, 6)
    saved = accepted(submit(client, path, v))
    newer = three_way(client, book({"K2": 5, "N2": "26000.00"}))
    assert balance(client, newer)["lines"][0]["order_available"] == -1
    current = client.get(path).json()
    assert current["check"]["freshness"] == "stale"
    assert current["stock_warnings"][0]["code"] == "ALLOCATION_CONFLICT"
    assert current["decisions"] == saved["decisions"]
    p2, bad = part(client, newer, tmp_path, 596, 1)
    assert bad["check"]["check_status"] == "blocked"
    assert reverse(client, path, current).status_code == 200
    good = again(client, p2, bad)
    assert good["check"]["stock"][0]["order_available"] == 5
    assert good["check"]["stock"][0]["receipt_available"] == 8
    assert good["check"]["accept_allowed"]


def test_cannot_choose_plan_or_replace_revision(client, tmp_path, monkeypatch):
    order = three_way(client)
    receive(client)
    p, v = part(client, order, tmp_path, 599, 6)
    error(
        client.post(p + "/decisions", version=v["revision"], json=accept(v)),
        428,
        "REVISION_REQUIRED",
    )
    assert submit(client, p, v, expected_ledger_revision=True).status_code == 422
    assert submit(client, p, v, allocation_plan=[]).status_code == 422
    assert submit(client, p, v, as_of=v["check"]["as_of"]).status_code == 422
    assert submit(client, p, v, mode="two_way").status_code == 422
    error(submit(client, p, v, expected_ledger_revision=1), 409, "STALE_ALLOCATION")
    # Simulate an unexpected change in the storage inputs after the comparison.
    facts = ledger.facts

    def changed(*args):
        data = facts(*args)
        data["receipts"][0]["lines"][0]["qty"] = 7
        return data

    with monkeypatch.context() as patch:
        patch.setattr(ledger, "facts", changed)
        error(submit(client, p, v), 409, "STALE_ALLOCATION")
    assert client.get(p).json() == v
    assert balance(client, order)["ledger_revision"] == 2
    accepted(submit(client, p, v))


def test_two_way_has_no_stock_argument(client):
    p, v = linked(client, "invoice-a.pdf")
    error(
        client.post(
            p + "/decisions",
            version=v["revision"],
            json={**accept(v), "expected_ledger_revision": 1},
        ),
        422,
        "UNEXPECTED_LEDGER",
    )
    assert client.get(p).json() == v


def test_dispute_never_reserves_stock(client, tmp_path):
    order = three_way(client)
    receive(client)
    p, v = part(client, order, tmp_path, 600, 6)
    response = client.post(
        p + "/decisions",
        version=v["revision"],
        json={
            "decision": "disputed",
            "check_id": v["check"]["id"],
            "reason": "Требуется уточнение",
        },
    )
    assert response.status_code == 200
    assert balance(client, order)["ledger_revision"] == 2
    result = reverse(client, p, response.json())
    assert result.status_code == 200
    assert result.json()["check"]["decision_status"] == "pending"
    assert balance(client, order)["ledger_revision"] == 2
    accepted(submit(client, p, result.json()))


def test_return_races_acceptance(client, tmp_path):
    order = three_way(client)
    batch = receive(client)
    path, view = part(client, order, tmp_path, 601, 8)
    version = view["current_ledger_revision"]

    def compete(c, i):
        if i:
            return submit(c, path, view)
        return c.post("/returns", version=version, json=returning(batch["lines"][0], 4))

    winner, loser = race(client, compete)
    error(loser, 409, "STALE_ALLOCATION")
    after = balance(client, order)
    assert after["ledger_revision"] == version + 1
    current = client.get(path).json()
    if winner.status_code == 200:
        assert current == accepted(winner)
        assert after["lines"][0]["receipt_available"] == 0
    else:
        assert winner.status_code == 201 and not current["decisions"]
        assert after["lines"][0]["receipt_available"] == 4
        assert not again(client, path, current)["check"]["accept_allowed"]


def test_reversal_requires_all_original_movements(client, tmp_path):
    order = three_way(client)
    receive(client, "A", 5)
    receive(client, "B", 5)
    path, view = part(client, order, tmp_path, 602, 8)
    saved = accepted(submit(client, path, view))
    with client.db.open_uow(client.db.workspace_id) as u:
        u.execute("""CREATE SEQUENCE reverse_fault;
          CREATE FUNCTION skip_once() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN
            IF nextval('reverse_fault')=1 THEN RETURN NULL; END IF;
            RETURN NEW;
          END $$;
          CREATE TRIGGER fault BEFORE INSERT ON reversals FOR EACH ROW EXECUTE FUNCTION skip_once()""")
    error(reverse(client, path, saved, "retry-all"), 503, "INCOMPLETE_REVERSAL")
    assert client.get(path).json() == saved
    assert balance(client, order)["lines"][0]["receipt_available"] == 2
    assert reverse(client, path, saved, "retry-all").status_code == 200
    assert balance(client, order)["lines"][0]["receipt_available"] == 10


def test_guard_against_partial_quantity_written_by_storage(client, tmp_path):
    order = three_way(client)
    receive(client)
    path, view = part(client, order, tmp_path, 604, 6)
    with client.db.open_uow(client.db.workspace_id) as u:
        u.execute("""CREATE SEQUENCE quantity_fault;
          CREATE FUNCTION alter_once() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN
            IF nextval('quantity_fault')=1 THEN NEW.qty=NEW.qty-1; END IF;
            RETURN NEW;
          END $$;
          CREATE TRIGGER fault BEFORE INSERT ON allocations FOR EACH ROW EXECUTE FUNCTION alter_once()""")
    error(submit(client, path, view, "retry-plan"), 503, "INCOMPLETE_ALLOCATION")
    assert client.get(path).json() == view
    assert balance(client, order)["lines"][0]["receipt_available"] == 8
    accepted(submit(client, path, view, "retry-plan"))
    assert balance(client, order)["lines"][0]["receipt_available"] == 2


def test_one_lot_shared_by_two_invoices_after_a_return(client, tmp_path):
    order = three_way(client)
    batch = receive(client, qty=10)
    path1, v1 = part(client, order, tmp_path, 605, 6)
    saved1 = accepted(submit(client, path1, v1))
    path2, v2 = part(client, order, tmp_path, 606, 4)
    line = v2["check"]["stock"][0]
    assert (line["order_available"], line["receipt_available"]) == (4, 4)
    saved2 = accepted(submit(client, path2, v2))
    empty = balance(client, order)
    assert empty["lines"][0]["receipt_available"] == 0
    assert len(empty["active_obligations"]) == 2

    def send():
        return client.post(
            "/returns",
            version=empty["ledger_revision"],
            key="return-shared",
            json=returning(batch["lines"][0], 3),
        )

    response = send()
    assert response.status_code == 201 and response.json() == send().json()
    assert sorted(response.json()["affected_decision_ids"]) == sorted(
        s["decisions"][-1]["id"] for s in (saved1, saved2)
    )
    reviews = {}
    for path in (path1, path2):
        reviews[path] = client.get(path).json()
        assert reviews[path]["stock_warnings"][0]["available"] == -3
        assert [
            e["command"] for e in client.get(path + "/history").json()["items"]
        ].count("allocation_review") == 1
    assert reverse(client, path2, reviews[path2]).status_code == 200
    first = client.get(path1).json()
    assert first["decisions"] == saved1["decisions"] and first["stock_warnings"] == []
    after = balance(client, order)
    assert len(after["active_obligations"]) == 1
    assert after["lines"][0]["receipt_available"] == 1
    assert after["lines"][0]["order_available"] == 4
    error(reverse(client, path1, reviews[path1]), 409, "STALE_ALLOCATION")
    assert reverse(client, path1, first).status_code == 200
    final = balance(client, order)
    assert not final["active_obligations"]
    assert (
        final["lines"][0]["receipt_available"],
        final["lines"][0]["order_available"],
    ) == (7, 10)
    with client.db.open_uow(client.db.workspace_id) as u:
        assert u.scalar("SELECT count(*) FROM allocation_reviews") == 2
        assert u.scalar("SELECT count(*) FROM returns") == 1


def test_post_and_reverse_thousand_line_invoice(client, tmp_path):
    from io import BytesIO

    from openpyxl import Workbook, load_workbook

    from tests.integration.test_receipts import post_receipt, stage
    from tests.support.assets import ORDER_HEADER, RECEIPT_HEADER
    from tests.support.page_cases import large_invoice

    count = 1000

    def workbook(title, labels, rows):
        wb = Workbook()
        wb.active.title = title
        wb.active.append(labels)
        for row in rows:
            wb.active.append(row)
        output = BytesIO()
        wb.save(output)
        return output.getvalue()

    lines = []
    received = []
    for i in range(1, count + 1):
        sku = f"R-{i:04}"
        price = f"{1000 + i}.00"
        lines.append(
            [
                "S8",
                "ООО Весна",
                "0123456789",
                "42",
                "2026-10-09",
                "RUB",
                "no",
                None,
                sku,
                "Кабель монтажный",
                1,
                "шт",
                price,
                price,
            ]
        )
        received.append(["S8", "42", "LARGE", "2026-10-10", sku, 1, "шт"])
    order = three_way(client, workbook("Order", ORDER_HEADER, lines))
    preview = stage(
        client, workbook("Receipt", RECEIPT_HEADER, reversed(received)), order
    )
    assert preview.status_code == 201, preview.text[:250]
    receipt = post_receipt(client, preview.json())
    assert receipt.status_code == 201, receipt.text[:250]
    path, doc = process(
        client, "positions.pdf", large_invoice(tmp_path, count=count).read_bytes()
    )
    response = client.post(
        path + "/link-order",
        version=doc["revision"],
        json={"order_version_id": order["version_id"]},
    )
    assert response.status_code == 200, response.text[:250]
    view = response.json()
    assert len(view["check"]["allocation_plan"]) == count
    assert view["check"]["amounts"]["total_delta"] == "0.00"
    result = accepted(submit(client, path, view))
    allocations = result["decisions"][-1]["allocations"]
    assert len({a["invoice_line_id"] for a in allocations}) == count
    assert len({a["receipt_line_id"] for a in allocations}) == count
    assert len({a["order_line_id"] for a in allocations}) == count
    invoice_skus = {line["line_id"]: line["sku"] for line in view["invoice"]["lines"]}
    order_skus = {line["line_id"]: line["sku"] for line in order["lines"]}
    lot_skus = {
        line["receipt_line_id"]: line["sku"] for line in receipt.json()["lines"]
    }
    for item in allocations:
        assert (
            invoice_skus[item["invoice_line_id"]]
            == order_skus[item["order_line_id"]]
            == lot_skus[item["receipt_line_id"]]
        )
        assert item["qty"] == 1
    consumed = balance(client, order)["lines"]
    assert len(consumed) == count
    assert all(
        line["order_available"] == line["receipt_available"] == 0 for line in consumed
    )
    undone = reverse(client, path, result)
    assert undone.status_code == 200, undone.text[:250]
    assert {a["allocation_id"] for a in allocations} == {
        r["reversed_id"] for r in undone.json()["decisions"][-1]["reversals"]
    }
    released = balance(client, order)["lines"]
    assert len(released) == count
    assert all(
        line["order_available"] == line["receipt_available"] == 1 for line in released
    )

    response = client.get("/checks/" + view["check"]["id"] + "/export?format=xlsx")
    assert response.status_code == 200
    wb = load_workbook(BytesIO(response.content), read_only=True)
    try:
        assert (
            wb["Строки"].max_row
            == wb["Партии"].max_row
            == wb["Остатки"].max_row
            == count + 2
        )
        expected = {sku for sku in invoice_skus.values()}
        groups = {"План": set(), "Согласовано": set(), "Сторно": set()}
        assert wb["Движения"].max_row == 3 * count + 2
        for row in wb["Движения"].iter_rows(min_row=3, values_only=True):
            groups[row[0]].add(row[2])
            assert row[5] == 1 and lot_skus[row[8]] == row[2]
            assert row[4] == count - int(row[2][2:]) + 2
        assert all(skus == expected for skus in groups.values())
    finally:
        wb.close()
