"""Проверка и раскрытие примеров DocLens. Сам движок здесь не запускается."""

import argparse
import copy
import json
import re
import sys
from decimal import Decimal
from pathlib import Path


SOURCE = Path(__file__).with_name("cases.json")
MONEY = re.compile(r"-?(?:0|[1-9][0-9]*)[.][0-9]{2}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def unique_keys(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs), "Повтор ключа в JSON")
    return data


def replace(root, path, value):
    """Замена только существующего узла. Порядок замен независим."""
    cursor = root
    parts = path.split(".")
    for i, key in enumerate(parts):
        require(isinstance(cursor, (list, dict)), f"Нет контейнера для {path}")
        if isinstance(cursor, list):
            require(key.isdigit() and int(key) < len(cursor), f"Нет элемента {path}")
            key = int(key)
        else:
            require(key in cursor, f"Нет ключа {path}")
        if i == len(parts) - 1:
            cursor[key] = copy.deepcopy(value)
        else:
            cursor = cursor[key]


def expand(base, case):
    data = copy.deepcopy(base)
    patch = case["patch"]
    for path, value in patch.items():
        require(not any(p.startswith(path + ".") for p in patch), f"Перекрытие {path}")
        replace(data, path, value)
    return {k: v for k, v in case.items() if k != "patch"} | {"input": data}


def validate(row, codes):
    key, mode, data, exp = row["id"], row["mode"], row["input"], row["expect"]
    require(re.fullmatch(r"[TR][0-9]{2}", key), "Неверный ID")
    require(mode == {"T": "two_way", "R": "three_way"}[key[0]], "Неверный режим")
    require(row["title"].strip(), "Пустое название")
    for doc in (data["order"], data["invoice"]):
        if doc is None:
            continue
        require(MONEY.fullmatch(doc["total"]), "Неверный формат total")
        for line in doc["lines"]:
            require(type(line["qty"]) is int and line["qty"] > 0, "Неверное количество")
            for f in ("price", "line_total"):
                require(line[f] is None or MONEY.fullmatch(line[f]), f"Неверный формат {f}")
    receipts = [line for r in data["receipts"] for line in r["lines"]]
    ids = {line["receipt_line_id"] for line in receipts}
    require(len(ids) == len(receipts), "Повтор ID строки приёмки")
    for entry in data["returns"] + data["allocations"]:
        require(entry["receipt_line_id"] in ids, "Неизвестная приёмка")
    for path in data["evidence"]["uncertain"]:
        replace(copy.deepcopy(data), path, None)
    for action in row["actions"]:
        require(action["op"] in {"correct_field", "confirm_field", "repeat_upload",
                                 "accept", "dispute", "prepare_accept",
                                 "concurrent_accept", "commit_accept"}, "Неизвестная команда")
        if "path" in action:
            replace(copy.deepcopy(data), action["path"], None)
    require(exp["check_status"] in {"not_run", "blocked", "differences", "matched"},
            "Неверный статус проверки")
    require(exp["decision_status"] in {"pending", "accepted", "disputed"},
            "Неверный статус решения")
    yes, no = set(exp["must_have"]), set(exp["must_not_have"])
    require(not (yes & no) and (yes | no) <= codes, "Конфликт или неизвестный код")
    require((exp["check_status"] == "matched") == (not yes), "Статус и коды расходятся")
    if exp.get("amounts") is not None:
        amounts = exp["amounts"]
        require(all(MONEY.fullmatch(v) for v in amounts.values()), "Формат суммы")
        require(Decimal(amounts["price_delta"]) + Decimal(amounts["quantity_delta"])
                == Decimal(amounts["total_delta"]), "Неверное разложение разницы")
    require(set(exp.get("affected_lines", {})) <= yes, "Отсутствует обязательный код")


def load_cases(source=SOURCE):
    spec = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    require(spec["schema"] == "doclens.examples/1", "Неизвестная версия")
    codes = set(spec["codes"])
    rows = []
    seen = set()
    for case in spec["cases"]:
        try:
            row = expand(spec["base"], case)
            require(row["id"] not in seen, "Повтор ID")
            validate(row, codes)
            seen.add(row["id"])
            rows.append(row)
        except (KeyError, TypeError, ValueError, IndexError) as exc:
            raise ValueError(f"{case.get('id', '?')}: {exc}") from exc
    require(rows, "Корпус пуст")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--expand", action="store_true", help="Вывести развёрнутый JSON")
    parser.add_argument("--mode", choices=["two_way", "three_way"])
    parser.add_argument("--id", help="Один пример по ID")
    args = parser.parse_args()
    rows = [r for r in load_cases() if (not args.id or r["id"] == args.id)
            and (not args.mode or r["mode"] == args.mode)]
    if not rows:
        parser.error("Нет примеров для выбранных условий")
    if args.expand:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(f"OK: {len(rows)} examples, two_way={sum(r['mode']=='two_way' for r in rows)}, "
              f"three_way={sum(r['mode']=='three_way' for r in rows)}. "
              "Fixture structure only; application not tested.")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
