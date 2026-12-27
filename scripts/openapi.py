"""Regenerate the public API artifact without opening DB or reading any invoices."""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "src"))


def main():
    from doclens.main import app

    schema = ROOT / "docs" / "api" / "openapi.json"
    schema.parent.mkdir(exist_ok=True, parents=True)
    schema.write_text(
        json.dumps(app.openapi(), indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    main()
