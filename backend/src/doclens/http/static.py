"""Serve only bundled assets and explicit application routes on the API origin."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "web" if (ROOT / "web").is_dir() else ROOT.parent / "frontend" / "dist"


def serve_ui(app: FastAPI, root: Path) -> None:
    if not (root / "index.html").is_file() or not (root / "assets").is_dir():
        return
    app.mount("/assets", StaticFiles(directory=root / "assets"), name="assets")

    def index() -> FileResponse:
        return FileResponse(root / "index.html", media_type="text/html")

    for route in [
        "/",
        "/inbox",
        "/orders",
        "/settings",
        "/invoices/{invoice_id}",
        "/invoices/{invoice_id}/history",
        "/checks/{check_id}",
        "/orders/{order_id}/receipts",
    ]:
        app.add_api_route(route, index, methods=["GET"], include_in_schema=False)
    if (root / "mark.svg").is_file():

        @app.get("/mark.svg", include_in_schema=False)
        def favicon() -> FileResponse:
            return FileResponse(root / "mark.svg", media_type="image/svg+xml")
