"""Read-only synthetic exercise, mounted only in the demo Compose profile."""

from pathlib import Path
from typing import Literal

from fastapi import APIRouter
from fastapi.responses import FileResponse

from doclens.application.errors import Problem, missing
from doclens.extraction.ingest import XLSX
from doclens.http.access import DB, Current

router = APIRouter(prefix="/api/v1", tags=["demo"])


def lesson_path(profile: str, kind: str, folder: Path) -> Path:
    name = {"order": "order-42.xlsx", "invoice": "invoice-c.pdf"}.get(kind)
    if profile != "demo" or not name:
        raise missing()
    path = folder / name
    if (
        not path.is_file()
        or path.is_symlink()
        or path.resolve().parent != folder.resolve()
    ):
        raise Problem(
            404, "MISSING_EXAMPLE", "Подготовьте учебный комплект и перезапустите демо."
        )
    return path


@router.get(
    "/demo/examples/{kind}",
    response_class=FileResponse,
    responses={
        200: {
            "content": {
                k: {"schema": {"type": "string", "format": "binary"}}
                for k in (XLSX, "application/pdf")
            }
        }
    },
)
def example(db: DB, actor: Current, kind: Literal["order", "invoice"]) -> FileResponse:
    path = lesson_path(db.settings.profile, kind, Path("/lesson"))
    return FileResponse(
        path,
        media_type=XLSX if kind == "order" else "application/pdf",
        filename=path.name,
    )
