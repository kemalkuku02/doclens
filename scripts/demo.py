"""Non-destructive demo switching. The customer and temporary test profiles are never targeted."""

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

if __package__:
    from .dev import ROOT, stack
    from .slots import active, volumes
else:
    from dev import ROOT, stack
    from slots import active, volumes

CASES = ("A", "B", "C", "D", "E")
ORIGIN = "http://127.0.0.1:8171"
DIR = ROOT / "var/demo"
VENV = (
    ROOT / "backend/.venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
)


def examples():
    # Build only synthetic inputs in a reserved directory. No answer file is read.
    target = ROOT / "var/examples"
    names = [
        "order-42.xlsx",
        "invoice-a.pdf",
        "invoice-c.pdf",
        "receipt-8.xlsx",
        "receipt-2.xlsx",
        "receipt-time.xlsx",
        "scan-a.png",
    ]
    if not all((target / name).is_file() for name in names):
        subprocess.run(
            [str(VENV), str(ROOT / "scripts/build_examples.py")], cwd=ROOT, check=True
        )
    return target


def check_demo(client):
    res = client.get("profile")
    res.raise_for_status()
    if res.json()["profile"] != "demo":
        raise RuntimeError("Разрешён только учебный профиль")


def load_documents(case, source, post):
    """Use exactly the same order, receipt and invoice commands as the operator."""
    if case not in CASES:
        raise ValueError("Неизвестный учебный сценарий")
    warehouse = case in {"D", "E"}

    def workbook(name):
        return {"file": (name, (source / name).read_bytes())}

    preview = post("imports/orders/preview", files=workbook("order-42.xlsx"))
    order = post(
        "imports/" + preview["preview_id"] + "/commit",
        preview["revision"],
        json={
            "mode": "three_way" if warehouse else "two_way",
            "payment_basis": "on_receipt" if warehouse else "unknown",
        },
    )
    if warehouse:
        lot = post(
            "imports/receipts/preview",
            params={"order_id": order["order_id"]},
            files=workbook("receipt-8.xlsx"),
        )
        post(
            "imports/" + lot["preview_id"] + "/commit",
            lot["revision"],
            json={"kind": "receipts"},
        )
    path = source / ("invoice-c.pdf" if case in {"C", "E"} else "invoice-a.pdf")
    item = post(
        "invoices",
        files={"files[]": (path.name, path.read_bytes(), "application/pdf")},
    )["items"][0]
    return order, item


def describe(slot):
    if slot == "original":
        return "исходный набор"
    try:
        state = json.loads((DIR / (slot + ".json")).read_text(encoding="utf-8"))
        label = state.get("case") if isinstance(state, dict) else None
        if label == "empty":
            return "ручная загрузка"
        if label in CASES:
            return label
    except (OSError, ValueError):
        pass
    return "без описания"


def seed(case, source):
    import httpx

    with httpx.Client(
        base_url=ORIGIN + "/api/v1/",
        headers={"Origin": ORIGIN},
        trust_env=False,
        follow_redirects=False,
        timeout=90,
    ) as client:
        check_demo(client)
        token = client.post("sessions", json={}).raise_for_status().json()["csrf"]

        def post(path, revision=None, **kwargs):
            headers = {"Idempotency-Key": str(uuid4()), "X-CSRF-Token": token}
            if revision:
                headers["If-Match"] = f'"{revision}"'
            response = client.post(path, headers=headers, **kwargs)
            response.raise_for_status()
            return response.json()

        if (
            client.get("orders").raise_for_status().json()["items"]
            or client.get("invoices").raise_for_status().json()["items"]
        ):
            raise RuntimeError("Демобаза уже заполнена")
        order, item = load_documents(case, source, post)
        if not item.get("invoice_id"):
            raise RuntimeError("Ошибка загрузки учебного счёта")
        url = "invoices/" + item["invoice_id"]
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            view = client.get(url).raise_for_status().json()
            if view["processing_status"] == "ready":
                break
            if view["processing_status"] not in ("queued", "processing"):
                raise RuntimeError("Ошибка чтения учебного счёта")
            time.sleep(0.35)
        else:
            raise TimeoutError("Не дождались обработки счёта")
        linked = post(
            url + "/link-order",
            view["revision"],
            json={"order_version_id": order["version_id"]},
        )
        simulated = "Симуляция ошибки OCR" in linked["diagnostics"]
        if simulated != (case == "B"):
            raise RuntimeError("Проверьте режим демостенда")
        check = linked["check"]
        if (check["mode"] == "three_way") != (case in {"D", "E"}):
            raise RuntimeError("Режим сверки не соответствует учебному сценарию")
        amount = check.get("amounts")
        result = {
            "matched": "совпало",
            "blocked": "требуется проверка",
            "differences": "есть расхождения",
        }.get(check["check_status"], check["check_status"])
        if amount is not None:
            result += " · разница " + amount["total_delta"].replace(".", ",") + " ₽"
        print("Сценарий", case, "·", result, "·", ORIGIN + "/" + url)
        client.delete(
            "sessions/current",
            headers={"Idempotency-Key": str(uuid4()), "X-CSRF-Token": token},
        ).raise_for_status()


def select(slot):
    volumes("doclens_demo", slot)
    tmp = DIR / ("active-" + secrets.token_hex(6))
    tmp.write_text(slot, encoding="utf-8")
    tmp.replace(DIR / "active")


def switch(command, case, slot):
    import httpx

    if not (DIR / "password").exists():
        raise SystemExit("Выполните python scripts/dev.py prepare --profile demo")
    previous, _ = active(ROOT)
    if command == "list":
        for name in [
            "original",
            *sorted(
                p.stem
                for p in DIR.glob("*.json")
                if re.fullmatch("[a-f0-9]{12}", p.stem)
            ),
        ]:
            print("*" if name == previous else " ", name, "·", describe(name))
        return
    if command == "use":
        volumes("doclens_demo", slot)
        if slot != "original" and not (DIR / (slot + ".json")).is_file():
            raise SystemExit("Учебный набор не найден")
    else:
        slot = secrets.token_hex(6)
    with httpx.Client(
        base_url=ORIGIN + "/api/v1/",
        trust_env=False,
        follow_redirects=False,
        timeout=10,
    ) as client:
        check_demo(client)
    source = examples() if command == "seed" else None
    if command != "use":
        state = {"case": case if source else "empty"}
        if source and case == "B":
            state["replay"] = (
                hashlib.sha256((source / "invoice-a.pdf").read_bytes()).hexdigest()
                + ":5700.00"
            )
        with (DIR / (slot + ".json")).open("x", encoding="utf-8") as f:
            json.dump(state, f)
    print("Текущий набор", previous, "→", slot, "· тома сохраняются", flush=True)
    stack("down", "demo", "")
    try:
        select(slot)
        stack("up", "demo", "")
        if source is not None:
            seed(case, source)
    except BaseException:
        print("Восстановление предыдущего набора", previous, file=sys.stderr)
        try:
            stack("down", "demo", "")
        finally:
            select(previous)
            stack("up", "demo", "")
        raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["seed", "reset", "use", "list"])
    parser.add_argument("--profile", choices=["demo"], required=True)
    parser.add_argument("--case", choices=CASES, default="A")
    parser.add_argument("--slot", default="original")
    args = parser.parse_args()
    if not VENV.exists():
        parser.error(
            "Нужно окружение backend/.venv с полученными при подготовке зависимостями"
        )
    if Path(sys.prefix).resolve() != (ROOT / "backend/.venv").resolve():
        return subprocess.call([str(VENV), __file__, *sys.argv[1:]], cwd=ROOT)
    switch(args.command, args.case, args.slot)
    return 0


if __name__ == "__main__":
    sys.exit(main())
