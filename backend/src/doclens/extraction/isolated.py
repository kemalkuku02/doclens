"""Run file parsing without inherited credentials and without a DB transaction."""

import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from doclens.application.errors import Problem


def parse_file(
    source: Path,
    operation: str,
    *,
    timeout: int = 90,
    save_preview: Callable[[Path], str] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    env = {
        k: os.environ[k]
        for k in ("SystemRoot", "WINDIR", "LANG", "LC_ALL", "DOCLENS_WEIGHTS")
        if k in os.environ
    }
    with tempfile.TemporaryDirectory(prefix="doclens-") as work:
        env.update(
            HOME=work,
            USERPROFILE=work,
            TMPDIR=work,
            TMP=work,
            TEMP=work,
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="2",
        )
        reply = Path(work) / "reply.json"
        try:
            completed = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(Path(__file__).with_name("child.py")),
                    operation,
                    str(source.resolve(strict=True)),
                ],
                input=json.dumps(options or {}).encode(),
                env=env,
                cwd=work,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise Problem(
                413,
                "PARSE_TIMEOUT",
                "Документ не удалось обработать за отведённое время",
            ) from None
        if (
            completed.returncode
            or not reply.is_file()
            or reply.stat().st_size > 32 * 1024**2
        ):
            raise Problem(503, "PARSER_FAILED", "Процесс разбора завершился с ошибкой")
        result = json.loads(reply.read_bytes())
        if "error" in result:
            error = result["error"]
            raise Problem(
                error["status"], error["code"], error["message"], **error["details"]
            )
        if not isinstance(result.get("data"), dict):
            raise Problem(
                503, "INVALID_RESULT", "Не удалось проверить результат разбора"
            )
        data = dict(result["data"])
        if save_preview:
            for index, page in enumerate(data["pages"], 1):
                preview = Path(work) / f"page-{index}.png"
                if (
                    index > 20
                    or index != page["page_no"]
                    or preview.is_symlink()
                    or not preview.is_file()
                ):
                    raise Problem(
                        503, "INVALID_RESULT", "Отсутствует страница просмотра"
                    )
                page["preview_blob_id"] = save_preview(preview)
        return data
