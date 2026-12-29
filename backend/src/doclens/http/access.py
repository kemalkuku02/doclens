import re
import secrets
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import Depends, Request
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from doclens.application.commands import Command
from doclens.application.errors import Problem
from doclens.application.sessions import Actor, authenticate, csrf
from doclens.storage.db import Database

MAX_REQUEST = 201 * 1024 * 1024


def database(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def cookie_name(db: Database) -> str:
    return "doclens_" + db.settings.profile


def check_actor(request: Request) -> Actor:
    db = database(request)
    token = request.cookies.get(cookie_name(db), "")
    actor = authenticate(db, token)
    if request.method not in {"GET", "HEAD"}:
        if not secrets.compare_digest(
            request.headers.get("x-csrf-token", "").encode(), csrf(token).encode()
        ):
            raise Problem(
                403, "CSRF_REQUIRED", "Перезагрузите страницу для подтверждения запроса"
            )
        key = request.headers.get("idempotency-key", "")
        if not re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", key):
            raise Problem(
                422, "IDEMPOTENCY_KEY_REQUIRED", "Нужен уникальный ключ команды"
            )
    return actor


Current = Annotated[Actor, Depends(check_actor)]
DB = Annotated[Database, Depends(database)]


def request_id(request: Request) -> UUID:
    return UUID(request.state.request_id)


def validate_request(scope: Scope) -> None:
    headers = Headers(scope=scope)
    host = headers.get("host", "")
    if len(headers.getlist("host")) != 1 or not re.fullmatch(
        r"(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?", host
    ):
        raise Problem(403, "HOST_REJECTED", "Используйте локальный адрес приложения")
    origins = headers.getlist("origin")
    origin = f"{scope['scheme']}://{host}"
    if origins and origins != [origin]:
        raise Problem(403, "ORIGIN_REJECTED", "Недопустимый источник запроса")
    if scope["method"] not in {"GET", "HEAD"} and not origins:
        raise Problem(403, "ORIGIN_REQUIRED", "Требуется исходная страница приложения")
    lengths = headers.getlist("content-length")
    if len(lengths) > 1 or (lengths and not re.fullmatch(r"[0-9]{1,12}", lengths[0])):
        raise Problem(400, "BAD_LENGTH", "Некорректный размер запроса")
    if headers.get("transfer-encoding") or (
        scope["method"] in {"POST", "PUT", "PATCH"} and not lengths
    ):
        raise Problem(411, "LENGTH_REQUIRED", "Укажите размер запроса")
    content_type = headers.get("content-type", "").split(";")[0].lower()
    limit = MAX_REQUEST if content_type == "multipart/form-data" else 1024**2
    if lengths and int(lengths[0]) > limit:
        raise Problem(413, "REQUEST_TOO_LARGE", "Превышен размер запроса")


class LocalOnly:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        identifier = str(uuid4())
        scope.setdefault("state", {})["request_id"] = identifier

        async def secured(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Content-Security-Policy"] = (
                    "default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'self'"
                )
                headers["X-Request-ID"] = identifier
            await send(message)

        try:
            validate_request(scope)
        except Problem as exc:
            scope["state"]["error_code"] = exc.code
            await JSONResponse(exc.payload(identifier), status_code=exc.status)(
                scope, receive, secured
            )
            return
        await self.app(scope, receive, secured)


def from_request(request: Request, actor: Current) -> Command:
    tag = request.headers.get("if-match")
    if tag is not None and not re.fullmatch(r'"[0-9]{1,18}"', tag):
        raise Problem(422, "INVALID_ETAG", "Передайте версию в двойных кавычках")
    return Command(
        actor,
        request.headers["idempotency-key"],
        request_id(request),
        int(tag[1:-1]) if tag else None,
    )


Mutation = Annotated[Command, Depends(from_request)]
