"""The two web pieces every server for the board needs."""

import asyncio
import logging
import time
from datetime import tzinfo
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect

from conch_device.board import (
    firmware_version,
    is_hello,
    settings_answer,
    utc_offset_minutes,
)

logger = logging.getLogger(__name__)
_HELLO_TIMEOUT_SECONDS = 10
POLICY_VIOLATION = 1008
SOCKET_PATH = "/device/ws"


def add_settings_route(app: FastAPI, zone: tzinfo | None = None) -> None:
    """Answers the board's "where do I connect?" with this server's socket."""

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    # Both spellings: the board posts the address exactly as it was typed, and
    # may not follow a redirect to the other one.
    @app.post("/device/ota")
    @app.post("/device/ota/")
    async def settings(request: Request) -> dict[str, Any]:
        version = firmware_version(
            await request.body(), request.headers.get("user-agent", "")
        )
        scheme = "wss" if request.url.scheme == "https" else "ws"
        socket_url = f"{scheme}://{request.headers.get('host', '')}{SOCKET_PATH}"
        logger.info(
            "Board %s asked where to connect", request.headers.get("device-id", "?")
        )
        return settings_answer(
            socket_url, version, int(time.time() * 1000), utc_offset_minutes(zone)
        )


async def said_hello(socket: WebSocket) -> bool:
    """True when the board's first message, within the time allowed, is hello."""
    try:
        first = await asyncio.wait_for(socket.receive_text(), _HELLO_TIMEOUT_SECONDS)
    except (TimeoutError, KeyError, WebSocketDisconnect):
        return False
    return is_hello(first)
