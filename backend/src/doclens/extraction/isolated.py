"""Run file parsing without inherited credentials and without a DB transaction."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from doclens.application.errors import Problem


def parse_file(
    source: Path,
    operation: str,
    *,
    timeout: int = 90,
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
        return dict(result["data"])
