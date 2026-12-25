"""A server that plays a board's own voice back to it.

It proves the board accepts this server and that its microphone and speaker
work, before any speech recognition, game or voice is involved.
"""

import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from conch_device.board import FRAME_MS, server_hello, speaking, starts_listening
from conch_device.echo import Echo
from conch_device.web import (
    POLICY_VIOLATION,
    SOCKET_PATH,
    add_settings_route,
    said_hello,
)

logger = logging.getLogger(__name__)

Sleep = Callable[[float], Awaitable[None]]


def create_echo_app(sleep: Sleep = asyncio.sleep) -> FastAPI:
    app = FastAPI(
        title="Conch Device echo", docs_url=None, redoc_url=None, openapi_url=None
    )
    add_settings_route(app)

    @app.websocket(SOCKET_PATH)
    async def device(socket: WebSocket) -> None:
        await socket.accept()
        if not await said_hello(socket):
            await socket.close(code=POLICY_VIOLATION)
            return
        session_id = uuid.uuid4().hex
        await socket.send_json(server_hello(session_id))
        echo = Echo()
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                frame = message.get("bytes")
                if frame is not None:
                    take = echo.hear(frame)
                    if take:
                        await _play(socket, session_id, take, sleep)
                elif starts_listening(message.get("text")):
                    echo.listening()
        except WebSocketDisconnect:
            logger.info("Board left")

    return app


async def _play(
    socket: WebSocket, session_id: str, take: tuple[bytes, ...], sleep: Sleep
) -> None:
    await socket.send_json(speaking(session_id, "start"))
    for frame in take:
        await socket.send_bytes(frame)
        # At the speed it was recorded, so the board's small buffer never overflows.
        await sleep(FRAME_MS / 1000)
    await socket.send_json(speaking(session_id, "stop"))
