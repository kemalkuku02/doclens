import asyncio

import httpx
import pytest
from pydantic import ValidationError

from doclens.main import create_app
from doclens.settings import Settings


def test_live_returns_ok(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost:1/unreachable")
    app = create_app(Settings(profile="demo"))

    async def request():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://localhost"
        ) as client:
            return await client.get("/api/v1/health/live")

    response = asyncio.run(request())
    assert response.status_code == 200
    assert response.json()["version"]
    assert response.json()["status"] == "ok"


def test_invalid_profile():
    with pytest.raises(ValidationError):
        Settings.model_validate({"profile": "production"})
