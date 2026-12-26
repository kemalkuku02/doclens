import asyncio

import httpx


def request(app, method, url, **kwargs):
    async def perform():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://127.0.0.1:8171"
        ) as client:
            return await client.request(method, url, **kwargs)

    return asyncio.run(perform())


class Client:
    def __init__(self, db):
        from doclens.application.sessions import issue_code
        from doclens.main import create_app

        self.db = db
        self.app = create_app(db.settings)
        self.headers = {"Origin": "http://127.0.0.1:8171"}
        response = request(
            self.app,
            "POST",
            "/api/v1/sessions",
            json={"code": issue_code(db)},
            headers=self.headers,
        )
        assert response.status_code == 201
        self.headers.update(
            {
                "Cookie": response.headers["set-cookie"].split(";")[0],
                "X-CSRF-Token": response.json()["csrf"],
            }
        )

    def call(self, method, path, *, key=None, version=None, **kwargs):
        from uuid import uuid4

        headers = {**self.headers, "Idempotency-Key": key or str(uuid4())}
        if version is not None:
            headers["If-Match"] = f'"{version}"'
        return request(self.app, method, "/api/v1" + path, headers=headers, **kwargs)

    def post(self, path, **kwargs):
        return self.call("POST", path, **kwargs)

    def get(self, path, **kwargs):
        return self.call("GET", path, **kwargs)
