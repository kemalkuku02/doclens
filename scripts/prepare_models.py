"""Explicit preparation only. Never called by extraction or on server startup."""

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from urllib.request import urlopen

# Keep preparation usable before installing any application dependencies.
sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "backend/src/doclens/extraction")
)
from models import DETECTORS, RECOGNIZER, directory


def prepare(compare=False, offline=False):
    root = directory()
    root.mkdir(exist_ok=True, parents=True)
    records = []
    for model in (RECOGNIZER, DETECTORS["v6"], *([DETECTORS["v5"]] if compare else [])):
        target = root / model.name
        if not model.valid(target):
            if offline:
                raise SystemExit(
                    f"MODEL_UNAVAILABLE: {model.name}. Запустите python scripts/prepare_models.py"
                )
            if target.exists() or target.is_symlink():
                raise SystemExit(
                    f"Не совпала контрольная сумма. Переместите повреждённый файл {target} и повторите."
                )
            print("Загрузка", model.name, flush=True)
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                stage = Path(tmp) / model.name
                with (
                    urlopen(model.url, timeout=60) as response,
                    stage.open("xb") as out,
                ):
                    if not response.url.startswith("https://"):
                        raise SystemExit("Требуется HTTPS")
                    while chunk := response.read(1024**2):
                        if out.tell() + len(chunk) > 64 * 1024**2:
                            raise SystemExit("Превышен размер модели")
                        out.write(chunk)
                if not model.valid(stage):
                    raise SystemExit("Не совпала контрольная сумма " + model.name)
                os.replace(stage, target)
        records.append(
            {
                "name": model.name,
                "source": model.url,
                "sha256": model.sha256,
                "bytes": target.stat().st_size,
                "license": "Apache-2.0",
                "origin": "PaddleOCR / RapidAI RapidOCR 3.10.0",
            }
        )
        print("OK", model.name, target.stat().st_size)
    if not offline:
        (root / "manifest.json").write_text(
            json.dumps(records, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--offline", action="store_true")
    prepare(**vars(parser.parse_args()))
