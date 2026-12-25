import os

from fastapi import FastAPI

from doclens import __version__
from doclens.settings import Settings


def create_app(settings: Settings) -> FastAPI:
    app = FastAPI(title="DocLens", version=__version__, docs_url=None, redoc_url=None)
    app.state.settings = settings

    @app.get("/api/v1/health/live")
    def live() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    return app


app = create_app(
    Settings.model_validate({"profile": os.getenv("DOCLENS_PROFILE", "local")})
)
