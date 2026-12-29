"""Report only aggregate synthetic measurements and issue locations, never OCR text."""

from __future__ import annotations

import json
from collections import Counter
from math import ceil, isfinite
from pathlib import Path

from evaluate import BACKEND, MEDIA, checksum, source_digest

EXPECTED = {"text": 0.98, "scan": 0.95, "photo": 0.90}
TIMES = {"text": 5000, "scan": 30000}
KEYS = ("price", "qty", "line_total", "total")
MEDIA_RU = {"text": "Текстовый PDF", "scan": "Скан 200 dpi", "photo": "Имитация фото"}


FIELD_LABELS = {
    "number": "номер",
    "date": "дата",
    "supplier_name": "поставщик",
    "supplier_inn": "ИНН поставщика",
    "currency": "валюта",
    "vat_included": "режим НДС",
    "vat_rate": "ставка НДС",
    "vat_total": "сумма НДС",
    "sku": "артикул",
    "name": "наименование",
    "qty": "количество",
    "unit": "единица",
    "price": "цена",
    "line_total": "сумма строки",
    "total": "итог",
    "fragment": "фрагмент без строки",
    "rows": "состав строк",
    "incomplete": "полнота документа",
    "missing_reference": "наличие ссылки",
    "silent_change": "обнаружение изменений",
    "unreadable": "защита нечитаемых полей",
    "hidden_finding": "видимость вопросов",
}


def validate_series(samples, files):
    """Match the worker's fixed order including the unscored preparations."""
    ordered = sorted(files)
    if len(ordered) != 30 or len(set(ordered)) != 30:
        raise ValueError("Invalid source cohort")
    planned = [
        ("cold", ordered[0]),
        *(("warmup", path) for path in ordered[1:6]),
        *(("measured", path) for path in ordered),
    ]
    if [(s["stage"], s["file"]) for s in samples] != planned:
        raise ValueError("Unexpected measurement order or coverage")


def validate_engines(pages, runtime, medium):
    """Reject accidental text-only fallbacks and stale engines on this one-page cohort."""
    if len(pages) != 1:
        raise ValueError("Missing or repeated source page")
    page = pages[0]
    meta = page.get("transforms", {}).get("ocr", {})
    if medium == "text":
        if meta or page["engine"] != "text":
            raise ValueError("Unexpected OCR in native text cohort")
        return
    if page["engine"] != "ocr" or any(
        meta.get(k) != expected
        for k, expected in {
            "detector_sha256": runtime["detector"],
            "recognizer_sha256": runtime["recognizer"],
            "rapidocr": runtime["versions"]["rapidocr"],
            "onnxruntime": runtime["versions"]["onnxruntime"],
        }.items()
    ):
        raise ValueError("No matching CPU OCR evidence on page")


def subset_times(samples, members):
    """Report a slice of the existing measurements without another warm-up."""
    answer = {}
    membership = {m["id"]: m for m in members}
    for medium in MEDIA_RU:
        values = sorted(
            r["ms"]
            for r in samples
            if membership[r["id"]]["medium"] == medium
            and membership[r["id"]]["split"] == "holdout"
        )
        if not values:
            raise ValueError(f"No holdout for {medium}")
        answer[medium] = {
            "pages": len(values),
            "p50_ms": values[ceil(0.5 * len(values)) - 1],
            "p95_ms": values[ceil(0.95 * len(values)) - 1],
        }
    return answer


def latency(samples):
    stages = Counter(s["stage"] for s in samples)
    if stages != {"cold": 1, "warmup": 5, "measured": 30}:
        raise ValueError(f"Incomplete evaluation {stages}")
    measured = [s for s in samples if s["stage"] == "measured"]
    if len({s["file"] for s in measured}) != 30:
        raise ValueError("Repeated measurements")
    if any(not isfinite(s["ms"]) or s["ms"] < 0 for s in samples):
        raise ValueError("Invalid duration")
    values = sorted(s["ms"] for s in measured)
    return {
        "documents": len(values),
        "pages": len(values),
        "bytes": sum(s["size"] for s in measured),
        "cold_ms": next(s["ms"] for s in samples if s["stage"] == "cold"),
        "warmup_ms": [s["ms"] for s in samples if s["stage"] == "warmup"],
        "p50_ms": values[ceil(0.50 * len(values)) - 1],
        "p95_ms": values[ceil(0.95 * len(values)) - 1],
        "queue_wait_ms": None,
        "max_child_kib_so_far": max(s["child_max_kib"] for s in samples),
        "errors": dict(Counter(s["error"] for s in measured if s["error"])),
        "preparation_errors": dict(
            Counter(
                s["error"] for s in samples if s["stage"] != "measured" and s["error"]
            )
        ),
    }


def read(run, key):
    return json.loads((run / key).read_bytes())


def check_files(run):
    meta = read(run, "provenance.json")
    end = read(run, "complete.json")
    for p in ("truth.json", "groups.json", "split.json"):
        if meta["manifests"].get(p) != checksum(run / p):
            raise ValueError(f"Dataset changed: {p}")
    if checksum(run / "predictions.jsonl") != end["predictions"]:
        raise ValueError("Results changed")
    return meta | end


def markers(s, medium):
    failed = []
    for name in KEYS:
        score = s.fields.get(name)
        if not score or score.rate is None or score.rate < EXPECTED[medium]:
            failed.append(name)
    if s.missing_pages or s.missing_documents:
        failed.append("incomplete")
    if s.geometry.parsed_without_source:
        failed.append("missing_reference")
    if s.changes_silent:
        failed.append("silent_change")
    if s.unreadable_unprotected or any(f.unsafe for f in s.fields.values()):
        failed.append("unreadable")
    if s.hidden_findings:
        failed.append("hidden_finding")
    if s.rows_missing or s.rows_extra:
        failed.append("rows")
    return failed


def fold(values):
    return {name: s.to_dict() for name, s in values.items()}


def build(run):
    from doclens.application.raster import VERSION
    from doclens.domain.types import Policy
    from doclens.extraction.models import DETECTORS, RECOGNIZER
    from doclens.ml.dataset import SEED, Group, split_groups
    from doclens.ml.evaluation import evaluate, with_review
    from doclens.ml.risk_queue import ReviewQueue

    meta = check_files(run)
    if meta["pipeline_hash"] != source_digest():
        raise ValueError(
            "Extractor or reconciliation version changed. Run a fresh benchmark."
        )
    groups = [Group(**g) for g in read(run, "groups.json")]
    if len(groups) != 90 or not all(g.simulated for g in groups):
        raise ValueError("Synthetic cohort required")
    truth = read(run, "truth.json")
    parts = split_groups(groups)
    if read(run, "split.json") != parts:
        raise ValueError("Group assignment changed")
    records = [
        json.loads(line)
        for line in (run / "predictions.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    runtime = records.pop(0)["runtime"]
    if (runtime["detector"], runtime["recognizer"]) != (
        DETECTORS["v6"].sha256,
        RECOGNIZER.sha256,
    ):
        raise ValueError("CPU model mismatch")
    indexed = {}
    for g in groups:
        key = truth[g.document_id]["file"]
        if (
            Path(key).name != key
            or Path(key).stem != g.source_hash
            or checksum(run / "inputs" / key) != g.source_hash
        ):
            raise ValueError("Input file mismatch")
        if MEDIA[Path(key).suffix[1:]] != g.medium or key in indexed:
            raise ValueError("Duplicate or incompatible file")
        indexed[key] = g
    if {r["file"] for r in records} != set(indexed):
        raise ValueError("Incomplete run")
    timing = {}
    for medium in EXPECTED:
        sources = [k for k, group in indexed.items() if group.medium == medium]
        samples = [r for r in records if indexed[r["file"]].medium == medium]
        validate_series(samples, sources)
        timing[medium] = latency(samples)
    predictions = {}
    prior = {}
    versions = set()
    for row in records:
        if row["stage"] != "measured":
            continue
        g = indexed[row["file"]]
        pred = row["prediction"]
        if row["error"] and pred is None:
            continue
        if row["error"] or not pred or pred["source_hash"] != g.source_hash:
            raise ValueError("Mismatched extraction")
        validate_engines(pred["pages"], runtime, g.medium)
        versions.add(pred["extractor_version"])
        prior[g.document_id] = with_review(
            pred, truth[g.document_id]["order"], require_raster=False
        )
        predictions[g.document_id] = with_review(pred, truth[g.document_id]["order"])
    metrics = evaluate(predictions, truth, groups)
    before = evaluate(prior, truth, groups)
    for k, data in timing.items():
        data["p95_target_ms"] = TIMES.get(k)
        data["p95_pass"] = data["p95_ms"] <= TIMES[k] if k in TIMES else None
    worst = sorted(
        (r for r in metrics.issues if r["kind"] == "reference"), key=lambda x: x["iou"]
    )
    index = [
        {
            "id": g.document_id,
            "group": g.original_id,
            "supplier": g.supplier_group,
            "layout": g.layout,
            "medium": g.medium,
            "split": parts[g.document_id],
            "simulated": True,
            "hash": g.source_hash,
        }
        for g in groups
    ]
    timings = [
        {
            "id": indexed[r["file"]].document_id,
            "ms": r["ms"],
            "bytes": r["size"],
            "error": r["error"],
        }
        for r in records
        if r["stage"] == "measured"
    ]
    return {
        "cohort": "synthetic-v1",
        "simulated_suppliers": True,
        "seed": SEED,
        "measurement": meta,
        "policy": Policy().version,
        "raster_policy": VERSION,
        "before_raster_policy": fold(before.by_medium),
        "queue": ReviewQueue((), (), 0, 20).policy,
        "extractors": sorted(versions),
        "runtime": runtime,
        "scorer": {
            p.name: checksum(p)
            for p in [
                BACKEND / "src/doclens/ml" / f"{k}.py"
                for k in ("dataset", "evaluation", "risk_queue")
            ]
            + [Path(__file__), BACKEND / "src/doclens/application/raster.py"]
        },
        "fonts": {g.layout: truth[g.document_id]["font"] for g in groups},
        "by_medium": fold(metrics.by_medium),
        "holdout": fold(metrics.holdout),
        "by_layout": fold(metrics.by_layout),
        "issues": metrics.issues,
        "worst_first_links": worst[:12],
        "timing": timing,
        "holdout_timing": subset_times(timings, index),
        "samples": timings,
        "membership": index,
        "critical_targets": EXPECTED,
        "limitations": {
            k: markers(metric, k) for k, metric in metrics.by_medium.items()
        },
        "holdout_limitations": {
            k: markers(metric, k) for k, metric in metrics.holdout.items()
        },
    }


def fraction(n, d):
    return f"{n}/{d} ({100 * n / d:.1f} %)" if d else "н/п"


def show(metric):
    return fraction(metric["correct"], metric["readable"])


def markdown(doc):
    output = [
        "# Базовый замер извлечения",
        "",
        "**Синтетика.** 30 комплектов, три вымышленных поставщика, три макета. Один и тот же оригинал представлен как PDF с текстом, скан и имитация фотографии. Эти варианты зависимы. Обучение и ручная корректировка не проводились.",
        "",
        "[Протокол и ограничения](dataset-card.md) · [Машиночитаемые результаты](baseline.json)",
        "",
        "## Точное совпадение",
        "",
        "Непрочитанные строки и поля входят в знаменатель. Три заранее закрытые цены учтены отдельно. Отложенный макет входит в общую оценку и дополнительно показан отдельными строками.",
        "",
        "| Срез | Цена | Количество | Сумма строки | Итог | Порог |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for part in ("by_medium", "holdout"):
        for key, label in MEDIA_RU.items():
            value = doc[part][key]
            title = label + (" · отложенный" if part == "holdout" else "")
            results = [show(value["fields"][name]) for name in KEYS]
            output.append(
                f"| {title} | "
                + " | ".join(results)
                + f" | {EXPECTED[key] * 100:.0f} % |"
            )
    output += [
        "",
        "## Полнота и подтверждение источника",
        "",
        "| Носитель | Полностью верные строки среди читаемых | Пропущено / лишних / повторов | Страница | Первая рамка | Все фрагменты | Средний IoU всех фрагментов |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key, label in MEDIA_RU.items():
        s = doc["by_medium"][key]
        g = s["geometry"]
        cells = [
            fraction(g[k], g["annotated"])
            for k in ("page_hits", "hits", "composite_hits")
        ]
        output.append(
            f"| {label} | {fraction(s['rows_correct'], s['rows_readable'])} | {s['rows_missing']} / {s['rows_extra']} / {s['rows_repeated']} | "
            + " | ".join(cells)
            + f" | {g['composite_mean']:.3f} |"
        )
    output += [
        "",
        "### Первая рамка у числовых полей",
        "",
        "Доля читаемых полей, у которых по первой ссылке видна нужная страница и IoU не ниже 0,5. Если OCR возвращает целую строку с подписью, такой фрагмент может не пройти порог, даже когда число прочитано верно. У пропущенного поля результат нулевой.",
        "",
        "| Носитель | Цена | Количество | Сумма строки | Итог |",
        "|---|---:|---:|---:|---:|",
    ]
    media = {m["id"]: m["medium"] for m in doc["membership"]}
    failed_links = Counter(
        (media[i["document"]], i["path"].split(".")[-1])
        for i in doc["issues"]
        if i["kind"] == "reference"
    )
    for key, label in MEDIA_RU.items():
        rates = []
        for field in KEYS:
            count = doc["by_medium"][key]["fields"][field]["readable"]
            rates.append(fraction(count - failed_links[key, field], count))
        output.append(f"| {label} | " + " | ".join(rates) + " |")
    output += [
        "",
        "## Отложенный макет",
        "",
        "Для каждого формата взяты шесть отложенных страниц из того же прогона. При таком объёме p95 равен максимальному наблюдению. Очередь показана с бюджетом дополнительных проверок 20 %.",
        "",
        "| Носитель | Верных строк | Пропущено строк | Попадания всех фрагментов | Критических ошибок вне очереди | p50, с | p95, с |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for key, label in MEDIA_RU.items():
        s = doc["holdout"][key]
        g = s["geometry"]
        q = s["queue"][20] if 20 in s["queue"] else s["queue"]["20"]
        t = doc["holdout_timing"][key]
        output.append(
            f"| {label} | {fraction(s['rows_correct'], s['rows_readable'])} | {s['rows_missing']} | "
            f"{fraction(g['composite_hits'], g['annotated'])} | {fraction(q['missed'], q['critical'])} | "
            f"{t['p50_ms'] / 1000:.2f} | {t['p95_ms'] / 1000:.2f} |"
        )
    output += [
        "",
        "## Сверка с заказом",
        "",
        "После замера для изображений применяется обязательная проверка числовых полей. Ниже показан результат этих правил до действий оператора. В JSON раздел `before_raster_policy` сохраняет результат на тех же ответах движка до включения ограничения. Метрики распознавания в обоих случаях относятся к неизменённому первому чтению.",
        "",
        "| Носитель | Изменений цены | Найдено | Заблокировано до проверки цены | Пропущено без блокировки | Заблокировано документов | Полей без источника среди parsed | Нечитаемых полей со статусом parsed |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, label in MEDIA_RU.items():
        s = doc["by_medium"][key]
        g = s["geometry"]
        unsafe = sum(f["unsafe"] for f in s["fields"].values())
        unreadable = sum(f["unreadable"] for f in s["fields"].values())
        output.append(
            f"| {label} | {s['changes']} | {s['changes_found']} | {s['changes_blocked']} | {s['changes_silent']} | {s['blocked']} | {fraction(g['parsed_without_source'], g['parsed'])} | {fraction(unsafe, unreadable)} |"
        )
    output += [
        "",
        "Блокировку нельзя засчитывать как найденное отклонение. Отсутствие команды согласования означает, что требуется ручное уточнение. Для нечитаемых полей отдельно измеряется попытка автоматического чтения.",
        "",
        "## Очередь по правилам",
        "",
        "| Носитель | Бюджет | Обязательных | Дополнительных | Ошибок среди показанных путей | Критических ошибок вне очереди |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for key, label in MEDIA_RU.items():
        for percent, q in doc["by_medium"][key]["queue"].items():
            output.append(
                f"| {label} | {percent} % | {q['mandatory']} | {q['additional']} | {fraction(q['flagged'], q['presented'])} | {fraction(q['missed'], q['critical'])} |"
            )
    output += [
        "",
        "При нулевом знаменателе используется «н/п». Пропущенные ячейки отсутствующей строки считаются за пределами очереди, даже если на уровне таблицы есть обязательный вопрос и согласование невозможно.",
        "",
        "## Время работы",
        "",
        "| Носитель | Страниц | МиБ | Первая, с | p50, с | p95, с | Цель p95, с | Сбоев |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, label in MEDIA_RU.items():
        s = doc["timing"][key]
        target = str(TIMES[key] // 1000) if key in TIMES else "не задана"
        output.append(
            f"| {label} | {s['pages']} | {s['bytes'] / 1048576:.2f} | {s['cold_ms'] / 1000:.2f} | {s['p50_ms'] / 1000:.2f} | {s['p95_ms'] / 1000:.2f} | {target} | {sum(s['errors'].values())} |"
        )
    rt = doc["runtime"]
    peak = max(s["max_child_kib_so_far"] for s in doc["timing"].values()) / 1024
    quota, period = rt["cpu_max"].split()
    cpu_limit = f"{int(quota) / int(period):g}" if quota.isdecimal() else quota
    memory = rt["memory_max"]
    memory_limit = f"{int(memory) / (1024**3):g} ГиБ" if memory.isdecimal() else memory
    output += [
        "",
        f"{rt['cpu']}, Linux, Python {rt['python']}, RapidOCR {rt['versions']['rapidocr']}, ONNX Runtime {rt['versions']['onnxruntime']}. Лимит контейнера {cpu_limit} CPU и {memory_limit}. Потоков OCR — {rt['ocr_threads']}. Максимальный RSS дочернего процесса за прогон {peak:.1f} МиБ. Один документ за раз, запуск обработчика напрямую, время ожидания задания в БД не измерялось.",
        "",
        f"База кода {doc['measurement']['source_commit'][:12]}, версии {', '.join(doc['extractors'])}, правила {doc['policy']}, очередь {doc['queue']}. Подробные версии, отпечатки входов и хеши весов сохранены в JSON.",
        "",
        "## Ошибки и ограничения",
        "",
    ]
    output.append(
        "| Формат | Потерянные страницы | Скрытые обязательные вопросы | Нечитаемые поля без блокировки | Блокировок до ограничения |"
    )
    output.append("|---|---:|---:|---:|---:|")
    for key, label in MEDIA_RU.items():
        s = doc["by_medium"][key]
        output.append(
            f"| {label} | {s['missing_pages']} | {s['hidden_findings']} | {s['unreadable_unprotected']} | {doc['before_raster_policy'][key]['blocked']} |"
        )
    output.append("")
    errors = []
    for key, label in MEDIA_RU.items():
        s = doc["by_medium"][key]
        cases = [
            (name, f)
            for name, f in s["fields"].items()
            if f["correct"] != f["readable"] or f["extra"]
        ]
        for n, f in cases:
            errors.append(
                f"| {label} | {FIELD_LABELS.get(n, n)} | {f['readable']} | {f['readable'] - f['correct']} | {f['extra']} |"
            )
        problems = sorted(
            set(doc["limitations"][key] + doc["holdout_limitations"][key])
        )
        state = (
            (
                "Нужна ручная проверка. Нарушенные критерии — "
                + ", ".join(FIELD_LABELS.get(k, k) for k in problems)
                + "."
            )
            if problems
            else "Выполнены пороги по цене, количеству, сумме строки и итогу. Пропущенных и лишних строк нет."
        )
        if key != "text":
            state += " До подтверждения чисел по оригиналу согласование закрыто."
        output.append(f"- **{label}.** {state}")
    if errors:
        output.extend(
            [
                "",
                "| Носитель | Поле | Читаемых | Ошибок и пропусков | Лишних |",
                "|---|---|---:|---:|---:|",
                *errors,
            ]
        )
    output += [
        "",
        "Случаи с худшей геометрией доступны в разделе `worst_first_links` файла JSON. Для расследования используйте идентификатор комплекта и путь поля. Условные показатели не характеризуют качество на реальных документах.",
    ]
    return "\n".join(output) + "\n"


def report(run):
    results = build(run)
    (run / "baseline.json").write_text(
        json.dumps(results, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (run / "baseline.md").write_text(markdown(results), encoding="utf-8", newline="\n")
    print("Синтетика. p95 в секундах, затем ограничения по каждому носителю")
    for k, v in results["timing"].items():
        print(k, round(v["p95_ms"] / 1000, 3), results["limitations"][k])
