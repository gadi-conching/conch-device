"""The server a board talks to: its speech becomes text, shown on its screen.

Today it only listens. The game and its voices come next.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Protocol

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from conch_device.board import player_said, server_hello, starts_listening
from conch_device.conch import Conch, ConchError
from conch_device.config import Settings, load_settings
from conch_device.hearing import Ears, Heard, HearingError
from conch_device.sound import OpusToPcm
from conch_device.web import (
    POLICY_VIOLATION,
    SOCKET_PATH,
    add_settings_route,
    said_hello,
)

logger = logging.getLogger(__name__)
_TRY_AGAIN_LATER = 1013


class Player(Protocol):
    async def sign_in_guest(self) -> str: ...

    async def listening_pass(self, access_token: str) -> str: ...


class Listener(Protocol):
    async def hear(self, pcm: bytes) -> None: ...

    def lines(self) -> AsyncIterator[Heard]: ...

    async def close(self) -> None: ...


OpenEars = Callable[[str], Awaitable[Listener]]


def create_app(
    settings: Settings, conch: Player, open_ears: OpenEars = Ears.open
) -> FastAPI:
    app = FastAPI(title="Conch Device", docs_url=None, redoc_url=None, openapi_url=None)
    add_settings_route(app)

    @app.websocket(SOCKET_PATH)
    async def device(socket: WebSocket) -> None:
        await socket.accept()
        if not await said_hello(socket):
            await socket.close(code=POLICY_VIOLATION)
            return
        try:
            access_token = await conch.sign_in_guest()
        except ConchError as error:
            logger.error("Board turned away: %s", error)
            await socket.close(code=_TRY_AGAIN_LATER)
            return
        session_id = uuid.uuid4().hex
        await socket.send_json(server_hello(session_id))
        unpack = OpusToPcm()
        ears: Listener | None = None
        showing: asyncio.Task[None] | None = None
        try:
            while True:
                message = await socket.receive()
                if message["type"] == "websocket.disconnect":
                    return
                packet = message.get("bytes")
                if packet is not None:
                    if ears:
                        await ears.hear(unpack.pcm(packet))
                elif ears is None and starts_listening(message.get("text")):
                    ears = await open_ears(await conch.listening_pass(access_token))
                    showing = asyncio.create_task(
                        _show_lines(
                            socket, ears, session_id, settings.listen_silence_seconds
                        )
                    )
        except WebSocketDisconnect:
            logger.info("Board left")
        except (ConchError, HearingError) as error:
            logger.error("Listening failed: %s", error)
            await socket.close(code=_TRY_AGAIN_LATER)
        finally:
            if showing:
                showing.cancel()
            if ears:
                await ears.close()

    return app


async def _show_lines(
    socket: WebSocket, ears: Listener, session_id: str, silence_seconds: float
) -> None:
    """Puts each finished line on the board's screen. Hangs up when no words
    come for ``silence_seconds``, or when the speech service ends the session."""
    lines = aiter(ears.lines())
    try:
        while True:
            line = await asyncio.wait_for(anext(lines), silence_seconds)
            if line.final:
                logger.info("Heard: %s", line.text)
                await socket.send_json(player_said(session_id, line.text))
    except TimeoutError:
        logger.info("No words for %s seconds: hanging up", silence_seconds)
    except StopAsyncIteration:
        logger.info("The speech service ended the session")
    except HearingError as error:
        logger.error("Listening failed: %s", error)
    except (WebSocketDisconnect, RuntimeError):
        return  # the board is gone; the main loop cleans up
    await socket.close()


def app_from_environment() -> FastAPI:
    """Entry point for ``uvicorn --factory``."""
    logging.basicConfig(level=logging.INFO)
    settings = load_settings()
    return create_app(settings, Conch.at(settings.conch_api_url, settings.conch_secret))
