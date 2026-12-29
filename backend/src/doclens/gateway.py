"""Fixed TCP relay for Docker hosts that cannot publish internal-only ports.

The public side is bound to host loopback in Compose. There is no request
interpretation, destination selection, volume, credential or access log here.
"""

import asyncio
from asyncio import StreamReader, StreamWriter


async def _pump(reader: StreamReader, writer: StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()


async def forward(
    reader: StreamReader,
    writer: StreamWriter,
    *,
    target: tuple[str, int] = ("api", 8000),
) -> None:
    upstream = None
    try:
        try:
            response, upstream = await asyncio.wait_for(
                asyncio.open_connection(*target), 5
            )
        except OSError:
            return
        try:
            async with asyncio.timeout(1200), asyncio.TaskGroup() as group:
                group.create_task(_pump(reader, upstream))
                group.create_task(_pump(response, writer))
        except* OSError:
            pass
    finally:
        if upstream:
            upstream.close()
        writer.close()


async def serve() -> None:
    async with await asyncio.start_server(forward, "0.0.0.0", 8000) as server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(serve())
