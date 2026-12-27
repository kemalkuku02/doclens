from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Response

from doclens.application.exports import export_saved
from doclens.extraction.ingest import XLSX
from doclens.http.access import DB, Current

router = APIRouter(prefix="/api/v1", tags=["reports"])


@router.get(
    "/checks/{check_id}/export",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/json": {
                    "schema": {"type": "object", "title": "CheckReport"}
                },
                XLSX: {"schema": {"type": "string", "format": "binary"}},
            }
        }
    },
)
def export(
    db: DB,
    actor: Current,
    check_id: UUID,
    format: Literal["json", "xlsx"],
    decision_version: Annotated[int | None, Query(ge=0)] = None,
) -> Response:
    file = export_saved(db, actor.workspace_id, check_id, decision_version, format)
    return Response(
        file.content,
        media_type=file.media_type,
        headers={"Content-Disposition": f'attachment; filename="{file.name}"'},
    )
