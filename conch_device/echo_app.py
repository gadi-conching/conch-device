"""A server that plays a board's own voice back to it.

It proves the board accepts this server and that its microphone and speaker
work, before any speech recognition, game or voice is involved.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect

from conch_device.echo import FRAME_MS, Echo, server_hello, settings_answer, speaking

logger = logging.getLogger(__name__)
_HELLO_TIMEOUT_SECONDS = 10
_POLICY_VIOLATION = 1008

Sleep = Callable[[float], Awaitable[None]]


def create_echo_app(sleep: Sleep = asyncio.sleep) -> FastAPI:
    app = FastAPI(
        title="Conch Device echo", docs_url=None, redoc_url=None, openapi_url=None
    )

    # Both spellings: the board posts the address exactly as it was typed, and
    # may not follow a redirect to the other one.
    @app.post("/device/ota")
    @app.post("/device/ota/")
    async def settings(request: Request) -> dict[str, Any]:
        version = _firmware_version(
            await request.body(), request.headers.get("user-agent", "")
        )
        scheme = "wss" if request.url.scheme == "https" else "ws"
        socket_url = f"{scheme}://{request.headers.get('host', '')}/device/ws"
        logger.info(
            "Board %s asked where to connect", request.headers.get("device-id", "?")
        )
        return settings_answer(
            socket_url, version, int(time.time() * 1000), _utc_offset_minutes()
        )

    @app.websocket("/device/ws")
    async def device(socket: WebSocket) -> None:
        await socket.accept()
        if not await _said_hello(socket):
            await socket.close(code=_POLICY_VIOLATION)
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
                elif _starts_listening(message.get("text")):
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


async def _said_hello(socket: WebSocket) -> bool:
    try:
        first = await asyncio.wait_for(socket.receive_text(), _HELLO_TIMEOUT_SECONDS)
    except (TimeoutError, KeyError, WebSocketDisconnect):
        return False
    return _json(first).get("type") == "hello"


def _starts_listening(text: str | None) -> bool:
    message = _json(text)
    return message.get("type") == "listen" and message.get("state") == "start"


def _json(text: str | bytes | None) -> dict[str, Any]:
    """The message as a dictionary, empty when it is not one."""
    try:
        value = json.loads(text) if text else None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _firmware_version(body: bytes, user_agent: str) -> str:
    """From the request body, or from "board-name/version" in the User-Agent."""
    application = _json(body).get("application")
    version = application.get("version") if isinstance(application, dict) else None
    if isinstance(version, str) and version:
        return version
    return user_agent.rpartition("/")[2] if "/" in user_agent else ""


def _utc_offset_minutes() -> int:
    offset = datetime.now().astimezone().utcoffset()
    return int(offset.total_seconds() // 60) if offset else 0
