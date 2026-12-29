"""The server a board talks to."""

import asyncio
import logging
import time

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from conch_device.conch import Conch
from conch_device.config import Settings, load_settings
from conch_device.effects import Effects
from conch_device.hearing import Ears
from conch_device.identity import board_code
from conch_device.session import (
    BOARD_ANSWER_SECONDS,
    Beds,
    BoardSession,
    Game,
    OpenEars,
    Sleep,
    Sounds,
)
from conch_device.web import (
    POLICY_VIOLATION,
    SOCKET_PATH,
    add_settings_route,
    said_hello,
)

logger = logging.getLogger(__name__)
_TRY_AGAIN_LATER = 1013


def create_app(
    settings: Settings,
    conch: Game,
    effects: Sounds,
    open_ears: OpenEars = Ears.open,
    sleep: Sleep = asyncio.sleep,
    curious: bool = True,
    board_answer_seconds: float = BOARD_ANSWER_SECONDS,
    background: Beds | None = None,
) -> FastAPI:
    app = FastAPI(title="Conch Device", docs_url=None, redoc_url=None, openapi_url=None)
    add_settings_route(app, settings.time_zone)

    @app.websocket(SOCKET_PATH)
    async def device(socket: WebSocket) -> None:
        await socket.accept()
        if not await said_hello(socket):
            await socket.close(code=POLICY_VIOLATION)
            return
        board = board_code(socket.headers)
        allowed = settings.allowed_boards
        if allowed is not None and board not in allowed:
            logger.warning("Turned away a board that is not listed: %s", board or "?")
            await socket.close(code=POLICY_VIOLATION)
            return
        if board is None:
            logger.warning("A board did not say who it is: it plays as a guest")
        session = BoardSession(
            socket,
            conch,
            effects,
            open_ears,
            settings.listen_silence_seconds,
            sleep,
            board=board,
            curious=curious,
            board_answer_seconds=board_answer_seconds,
            background=background,
        )
        await session.start()
        joined = time.monotonic()
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    break
                packet = message.get("bytes")
                if packet is not None:
                    await session.on_sound(packet)
                else:
                    await session.on_text(message.get("text"))
        except WebSocketDisconnect:
            pass
        finally:
            logger.info("Board left after %.0f s", time.monotonic() - joined)
            await session.close()

    return app


def app_from_environment() -> FastAPI:
    """Entry point for ``uvicorn --factory``."""
    logging.basicConfig(level=logging.INFO)
    settings = load_settings()
    return create_app(
        settings,
        Conch.at(settings.conch_api_url, settings.conch_secret),
        Effects.at(settings.conch_web_url),
        # No place sound or door music on a board: it plays one stream and
        # goes quiet while it listens, so a sound under the voice stopped and
        # started with every line (user, 2026-12-29). Only the short action
        # sounds play.
        background=None,
    )
