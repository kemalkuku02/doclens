"""Private child entry point. Receives a single trusted local staging path."""

import json
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any


def limit_resources() -> None:
    if sys.platform == "linux":
        import resource

        for key, limit in (
            (resource.RLIMIT_AS, 2048 * 1024**2),
            (resource.RLIMIT_FSIZE, 80 * 1024**2),
            (resource.RLIMIT_CPU, 900),
            (resource.RLIMIT_NOFILE, 128),
            (resource.RLIMIT_CORE, 0),
        ):
            resource.setrlimit(key, (limit, limit))

    def audit(event: str, args: tuple[Any, ...]) -> None:
        if event.startswith(
            (
                "socket.connect",
                "socket.bind",
                "socket.getaddrinfo",
                "subprocess.Popen",
                "os.system",
            )
        ):
            raise PermissionError("External operation disabled")

    sys.addaudithook(audit)


def report(page: int) -> None:
    marker = Path(f"page-{page}.done")
    marker.touch(exist_ok=False)
    while marker.exists():
        time.sleep(0.02)


def perform(action: str, source: Path, options: dict[str, Any]) -> dict[str, Any]:
    from doclens.extraction.ingest import inspect_document

    if action == "inspect":
        return asdict(inspect_document(source, options["kind"]))
    if action == "extract":
        from doclens.extraction import ExtractionConfig, extract_document

        return extract_document(
            source, ExtractionConfig(**options, preview_dir=Path.cwd(), progress=report)
        ).to_dict()
    if action == "receipt":
        from doclens.adapters.receipts_xlsx import read_receipt

        return read_receipt(source)
    if action == "order":
        from doclens.adapters.orders_xlsx import read_order

        return read_order(source, **options)
    raise ValueError("Invalid operation")


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    limit_resources()
    from doclens.application.errors import Problem

    try:
        result = {"data": perform(sys.argv[1], Path(sys.argv[2]), json.load(sys.stdin))}
    except MemoryError:
        result = {
            "error": {
                "status": 413,
                "code": "LIMIT_EXCEEDED",
                "message": "Превышен лимит памяти разбора",
                "details": {},
            }
        }
    except Problem as exc:
        result = {
            "error": {
                "status": exc.status,
                "code": exc.code,
                "message": exc.message,
                "details": exc.details,
            }
        }
    Path("reply.json").write_text(
        json.dumps(result, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
