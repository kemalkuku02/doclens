"""Run file parsing without inherited credentials and without a DB transaction."""

import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from doclens.application.errors import Problem


def parse_file(
    source: Path,
    operation: str,
    *,
    timeout: float = 90,
    page_timeout: float = 90,
    progress: Callable[[int], bool] | None = None,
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
        with tempfile.TemporaryFile(dir=work) as config:
            config.write(json.dumps(options or {}).encode())
            config.seek(0)
            with subprocess.Popen(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    str(Path(__file__).with_name("child.py")),
                    operation,
                    str(source.resolve(strict=True)),
                ],
                stdin=config,
                env=env,
                cwd=work,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as child:
                try:
                    wait_for_result(child, Path(work), timeout, page_timeout, progress)
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
        if (
            child.returncode
            or reply.is_symlink()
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


def wait_for_result(
    child: subprocess.Popen[bytes],
    work: Path,
    timeout: float,
    page_timeout: float,
    progress: Callable[[int], bool] | None,
) -> None:
    start = time.monotonic()
    document_end = start + min(900, timeout)
    page_end = start + min(90, page_timeout)
    next_page = 1
    while True:
        remaining = min(document_end, page_end) - time.monotonic()
        if remaining <= 0:
            raise Problem(
                413,
                "PARSE_TIMEOUT",
                "Документ не удалось обработать за отведённое время",
            )
        try:
            child.wait(timeout=min(remaining, 0.075))
            return
        except subprocess.TimeoutExpired:
            pass
        marker = work / f"page-{next_page}.done"
        if marker.is_file():
            if next_page > 20 or marker.is_symlink():
                raise Problem(503, "INVALID_RESULT", "Неверная страница")
            if progress is not None and not progress(next_page):
                raise Problem(409, "CANCELLED", "Обработка остановлена")
            # The child waits for this acknowledgement before reading another page.
            marker.unlink()
            next_page += 1
            page_end = time.monotonic() + min(90, page_timeout)
