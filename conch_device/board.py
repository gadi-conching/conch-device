"""The messages a stock XiaoZhi board and its server exchange.

Nothing here touches the network or the sound itself.
"""

import json
from datetime import datetime
from typing import Any

# The board records Opus at 16 kHz in 60 ms packets.
SAMPLE_RATE = 16000
FRAME_MS = 60


def settings_answer(
    socket_url: str, firmware_version: str, now_ms: int, utc_offset_minutes: int
) -> dict[str, Any]:
    """The reply to the board's "where do I connect?" question.

    Two things are left out on purpose. An "mqtt" part, even an empty one,
    makes the firmware pick MQTT over the socket. An "activation" part makes
    it show a sign-up code and wait.
    """
    return {
        "websocket": {"url": socket_url, "token": "device"},
        "server_time": {"timestamp": now_ms, "timezone_offset": utc_offset_minutes},
        # The board's own version with no address: there is no update to fetch.
        "firmware": {"version": firmware_version, "url": ""},
    }


def server_hello(session_id: str, sample_rate: int = SAMPLE_RATE) -> dict[str, Any]:
    """``sample_rate`` is the rate of the sound this server will send."""
    return {
        "type": "hello",
        "transport": "websocket",
        "session_id": session_id,
        "audio_params": {
            "format": "opus",
            "sample_rate": sample_rate,
            "channels": 1,
            "frame_duration": FRAME_MS,
        },
    }


def speaking(session_id: str, state: str) -> dict[str, Any]:
    """The board plays sound only between "start" and "stop"."""
    return {"session_id": session_id, "type": "tts", "state": state}


def sentence(session_id: str, text: str) -> dict[str, Any]:
    """Shows the words being spoken on the board's screen."""
    return {
        "session_id": session_id,
        "type": "tts",
        "state": "sentence_start",
        "text": text,
    }


def player_said(session_id: str, text: str) -> dict[str, Any]:
    """Shows the player's own words on the board's screen."""
    return {"session_id": session_id, "type": "stt", "text": text}


def as_message(text: str | bytes | None) -> dict[str, Any]:
    """The message as a dictionary, empty when it is not one."""
    try:
        value = json.loads(text) if text else None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def is_hello(text: str | bytes | None) -> bool:
    return as_message(text).get("type") == "hello"


def starts_listening(text: str | bytes | None) -> bool:
    message = as_message(text)
    return message.get("type") == "listen" and message.get("state") == "start"


def is_abort(text: str | bytes | None) -> bool:
    """The player woke the board while it was speaking: stop talking."""
    return as_message(text).get("type") == "abort"


def firmware_version(body: bytes, user_agent: str) -> str:
    """From the request body, or from "board-name/version" in the User-Agent."""
    application = as_message(body).get("application")
    version = application.get("version") if isinstance(application, dict) else None
    if isinstance(version, str) and version:
        return version
    return user_agent.rpartition("/")[2] if "/" in user_agent else ""


def utc_offset_minutes() -> int:
    offset = datetime.now().astimezone().utcoffset()
    return int(offset.total_seconds() // 60) if offset else 0
