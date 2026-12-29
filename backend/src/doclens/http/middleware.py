"""Capture the outcome without inspecting bodies, query strings or credentials."""

import errno
import time
from uuid import UUID

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from doclens.application.errors import Problem
from doclens.events import event


class SafeResponse:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def watch(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, watch)
            return
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                error = Problem(
                    503,
                    "STORAGE_FULL",
                    "Закончилось место. Проверьте том документов и повторите запись",
                )
            else:
                error = Problem(
                    503,
                    "VOLUME_UNAVAILABLE",
                    "Не удалось прочитать или записать файл. Проверьте том документов",
                )
        except Exception:
            error = Problem(
                500,
                "INTERNAL_ERROR",
                "Не удалось завершить операцию. Проверьте локальную диагностику",
            )
            scope["state"]["error_code"] = error.code
            if not started:
                await JSONResponse(
                    error.payload(scope["state"]["request_id"]),
                    status_code=error.status,
                )(scope, receive, send)
            # ASGI clients must still be able to observe broken application invariants.
            raise
        state = scope["state"]
        state["error_code"] = error.code
        if started:
            raise RuntimeError("RESPONSE_INTERRUPTED") from None
        await JSONResponse(
            error.payload(state["request_id"]), status_code=error.status
        )(scope, receive, send)


class RequestLog:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.monotonic()
        status = 500

        async def measure(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, measure)
        except Exception:
            status = 500
            raise
        finally:
            state = scope["state"]
            if status >= 400 or scope["path"] != "/api/v1/health/live":
                event(
                    "request",
                    "failed"
                    if status >= 500
                    else "rejected"
                    if status >= 400
                    else "ok",
                    start=start,
                    request_id=UUID(state["request_id"]),
                    error_code=state.get("error_code")
                    or ("REQUEST_FAILED" if status >= 400 else None),
                )


class ServerBoundary:
    """Keep exceptions in process, away from uvicorn's traceback logger."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        complete = False

        async def watch(message: Message) -> None:
            nonlocal complete
            await send(message)
            if message["type"] == "http.response.body" and not message.get(
                "more_body", False
            ):
                complete = True

        try:
            await self.app(scope, receive, watch)
        except Exception:  # noqa: BLE001 - only a sanitized transport failure may reach the server logger
            if not complete:
                raise RuntimeError("HTTP response interrupted") from None
