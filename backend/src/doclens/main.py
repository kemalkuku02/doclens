from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Response

from doclens import __version__
from doclens.http.access import LocalOnly
from doclens.http.contract import DocLensAPI
from doclens.http.errors import register_errors
from doclens.http.middleware import RequestLog, SafeResponse, ServerBoundary
from doclens.http.routes import (
    checks,
    decisions,
    exports,
    fields,
    imports,
    invoices,
    lesson,
    receipts,
    sessions,
)
from doclens.http.static import WEB, serve_ui
from doclens.settings import Settings
from doclens.storage.db import Database


def create_app(settings: Settings, static_dir: Path = WEB) -> FastAPI:
    db = Database(settings)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            db.dispose()

    app = DocLensAPI(
        title="DocLens",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.add_middleware(SafeResponse)
    app.add_middleware(LocalOnly)
    app.add_middleware(RequestLog)
    register_errors(app)
    app.include_router(sessions.router)
    app.include_router(imports.router)
    app.include_router(receipts.router)
    app.include_router(invoices.router)
    app.include_router(checks.router)
    app.include_router(decisions.router)
    app.include_router(fields.router)
    app.include_router(exports.router)
    app.include_router(lesson.router)
    app.state.settings = settings
    app.state.db = db

    @app.get("/api/v1/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/v1/health/ready")
    def ready(response: Response) -> dict[str, bool]:
        status = db.readiness()
        if not all(
            status[key] for key in ("database", "migrations", "worker", "volume")
        ):
            response.status_code = 503
        return status

    serve_ui(app, static_dir)
    return app


app = create_app(Settings.from_env())
asgi = ServerBoundary(app)
