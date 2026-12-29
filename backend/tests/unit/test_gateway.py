import asyncio
from functools import partial

from doclens.gateway import forward


def test_gateway_streams_bytes_and_preserves_end_of_request():
    async def scenario():
        body = bytes(range(256)) * 5000

        async def service(reader, writer):
            received = await reader.read()
            writer.write(received[::-1])
            await writer.drain()
            writer.close()

        async with await asyncio.start_server(service, "127.0.0.1", 0) as api:
            address = api.sockets[0].getsockname()
            handler = partial(forward, target=address)
            async with await asyncio.start_server(handler, "127.0.0.1", 0) as port:
                reader, writer = await asyncio.open_connection(
                    *port.sockets[0].getsockname()
                )
                writer.write(body)
                await writer.drain()
                writer.write_eof()
                assert await asyncio.wait_for(reader.read(), 5) == body[::-1]
                writer.close()
                await writer.wait_closed()

    asyncio.run(scenario())
