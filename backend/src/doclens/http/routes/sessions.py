from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from doclens.application.sessions import csrf, enter, revoke
from doclens.http import models
from doclens.http.access import DB, Current, cookie_name, request_id

router = APIRouter(prefix="/api/v1", tags=["session"])


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str | None = Field(default=None, max_length=128)


@router.get("/profile", response_model=models.Profile)
def profile(db: DB, request: Request) -> models.Profile:
    return models.Profile(
        profile=db.settings.profile, has_session=cookie_name(db) in request.cookies
    )


@router.post("/sessions", status_code=201, response_model=models.Session)
def login(data: Login, db: DB, request: Request, response: Response) -> dict[str, str]:
    token = enter(db, data.code)
    response.set_cookie(
        cookie_name(db),
        token,
        httponly=True,
        samesite="strict",
        secure=request.url.scheme == "https",
        max_age=28800,
        path="/api/v1",
    )
    return {"csrf": csrf(token)}


@router.get("/me", response_model=models.Me)
def me(actor: Current, db: DB, request: Request) -> dict[str, str]:
    return {
        "id": str(actor.user_id),
        "login": actor.login,
        "role": actor.role,
        "profile": db.settings.profile,
        "csrf": csrf(request.cookies[cookie_name(db)]),
    }


@router.delete("/sessions/current", status_code=204)
def logout(actor: Current, db: DB, request: Request, response: Response) -> None:
    with db.open_uow(actor.workspace_id) as u:
        revoke(u, actor, request_id(request))
    response.delete_cookie(cookie_name(db), path="/api/v1")
