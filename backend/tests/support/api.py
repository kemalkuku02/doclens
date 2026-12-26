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
