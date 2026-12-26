"""Live speech to text: plain sound goes in, the player's lines come out.

This is the same ElevenLabs Scribe realtime session the Conch website opens
from the browser, with the same settings, so the board is heard the same way.
The service decides when the player stopped talking.
"""

import base64
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

from websockets.asyncio.client import connect as open_socket
from websockets.exceptions import ConnectionClosed

from conch_device.board import SAMPLE_RATE

_URL = "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
_MODEL = "scribe_v2_realtime"
# Silence that ends a line. The website's value, tuned there on real recordings.
_SILENCE_SECONDS = "0.4"
# Limits of the service: longer names are refused, as are more than fifty.
_MAX_NAME_CHARS = 20
_MAX_NAMES = 50

Connect = Callable[[str], Awaitable[Any]]


class HearingError(RuntimeError):
    """The speech service reported an error."""


@dataclass(frozen=True)
class Heard:
    text: str
    # False: the words so far, still changing. True: the finished line.
    final: bool


def listen_url(token: str, *, language: str = "en", names: Sequence[str] = ()) -> str:
    """``names`` are people, things and places the player may say, so an
    invented name is not mistaken for an everyday word."""
    usable = [name for name in names if len(name) <= _MAX_NAME_CHARS][:_MAX_NAMES]
    query = [
        ("model_id", _MODEL),
        ("token", token),
        ("language_code", language),
        ("audio_format", f"pcm_{SAMPLE_RATE}"),
        ("commit_strategy", "vad"),
        ("vad_silence_threshold_secs", _SILENCE_SECONDS),
        *(("keyterms", name) for name in usable),
    ]
    return f"{_URL}?{urlencode(query)}"


def audio_message(pcm: bytes) -> str:
    return json.dumps(
        {
            "message_type": "input_audio_chunk",
            "audio_base_64": base64.b64encode(pcm).decode("ascii"),
            "commit": False,
            "sample_rate": SAMPLE_RATE,
        }
    )


def heard(raw: str | bytes) -> Heard | None:
    """What one message from the service says. None when it carries no words."""
    try:
        message = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(message, dict):
        return None
    kind = str(message.get("message_type") or "")
    if "error" in kind:
        raise HearingError(f"{kind}: {message.get('error') or 'no details'}")
    text = str(message.get("text") or "").strip()
    if not text or kind not in ("partial_transcript", "committed_transcript"):
        return None
    return Heard(text, final=kind == "committed_transcript")


class Ears:
    """One listening session. Send sound with ``hear``, read ``lines``."""

    def __init__(self, socket: Any) -> None:
        self._socket = socket

    @classmethod
    async def open(
        cls,
        token: str,
        *,
        language: str = "en",
        names: Sequence[str] = (),
        connect: Connect = open_socket,
    ) -> "Ears":
        """``token`` is a single-use pass: a new session needs a new one."""
        return cls(await connect(listen_url(token, language=language, names=names)))

    async def hear(self, pcm: bytes) -> None:
        if not pcm:
            return
        try:
            await self._socket.send(audio_message(pcm))
        except ConnectionClosed as error:
            raise HearingError(f"the speech service hung up: {error}") from error

    async def lines(self) -> AsyncIterator[Heard]:
        """Ends when the service closes the session cleanly and says nothing
        about why."""
        try:
            async for raw in self._socket:
                line = heard(raw)
                if line:
                    yield line
        except ConnectionClosed as error:
            raise HearingError(f"the speech service hung up: {error}") from error
        # A clean close that gives a reason is the service turning us down
        # (no credit left, for one), not a session that simply ran its course.
        reason = getattr(self._socket, "close_reason", "")
        if reason:
            raise HearingError(f"the speech service ended the session: {reason}")

    async def close(self) -> None:
        await self._socket.close()
