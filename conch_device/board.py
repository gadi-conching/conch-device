"""The messages a stock XiaoZhi board and its server exchange.

Nothing here touches the network or the sound itself.
"""

import json
from datetime import datetime, tzinfo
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


def notice(session_id: str, text: str) -> tuple[dict[str, Any], ...]:
    """Words for the screen alone, with no sound: the board shows text only
    while it is being spoken to, so it is told so before and after."""
    return (speaking(session_id, "start"), sentence(session_id, text))


# Asking the board what it can do (docs/mcp-protocol.md in the firmware).
# Whole numbers as ids: older firmware ignores any other kind.
_WHO, _ABILITIES = 1, 2


def ask_who(session_id: str) -> dict[str, Any]:
    """The opening question older firmware wants before any other."""
    params = {
        "protocolVersion": "2024-11-05",
        "capabilities": {},
        "clientInfo": {"name": "conch-device", "version": "0"},
    }
    return _ask(session_id, _WHO, "initialize", params)


def ask_abilities(session_id: str, cursor: str = "") -> dict[str, Any]:
    """What the board can be asked to do. ``cursor``: where a long list
    carries on from."""
    return _ask(session_id, _ABILITIES, "tools/list", {"cursor": cursor})


def abilities(text: str | bytes | None) -> tuple[tuple[str, ...], str] | None:
    """The board's answer to ``ask_abilities``: each ability as "name:
    what it does", and where the list carries on ("" at its end). None for
    any other message."""
    message = as_message(text)
    payload = message.get("payload") if message.get("type") == "mcp" else None
    result = payload.get("result") if isinstance(payload, dict) else None
    tools = result.get("tools") if isinstance(result, dict) else None
    if not isinstance(result, dict) or not isinstance(tools, list):
        return None
    named = tuple(
        f"{tool['name']}: {tool.get('description') or ''}".rstrip(": ")
        for tool in tools
        if isinstance(tool, dict) and isinstance(tool.get("name"), str)
    )
    more = result.get("nextCursor")
    return named, more if isinstance(more, str) else ""


# The abilities this server uses, by the names the firmware gives them.
STATUS = "self.get_device_status"
SET_VOLUME = "self.audio_speaker.set_volume"
SET_BRIGHTNESS = "self.screen.set_brightness"
SET_THEME = "self.screen.set_theme"
# The firmware's two screen themes are "light" and "dark".
DARK = "dark"
# Ids for things the board is asked to do start here, clear of the two above.
FIRST_DO_ID = 100


def do(session_id: str, ask_id: int, name: str, arguments: dict) -> dict[str, Any]:
    """Ask the board to use one of its abilities."""
    return _ask(
        session_id, ask_id, "tools/call", {"name": name, "arguments": arguments}
    )


def done(text: str | bytes | None) -> tuple[int, str | None] | None:
    """The board's answer to ``do``: which ask it answers, and what it said,
    or None in place of words when it refused. None for any other message."""
    message = as_message(text)
    payload = message.get("payload") if message.get("type") == "mcp" else None
    if not isinstance(payload, dict) or not isinstance(payload.get("id"), int):
        return None
    result = payload.get("result")
    if not isinstance(result, dict) or result.get("isError"):
        return (payload["id"], None) if "error" in payload or result else None
    content = result.get("content")
    if not isinstance(content, list):
        return None
    words = "".join(
        part["text"]
        for part in content
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    )
    return payload["id"], words


def _ask(session_id: str, ask_id: int, method: str, params: dict) -> dict[str, Any]:
    payload = {"jsonrpc": "2.0", "id": ask_id, "method": method, "params": params}
    return {"session_id": session_id, "type": "mcp", "payload": payload}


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


def utc_offset_minutes(zone: tzinfo | None = None) -> int:
    """How far ahead of world time the clocks are in ``zone`` right now, or
    where this server runs when no zone is given."""
    offset = datetime.now(zone).astimezone(zone).utcoffset()
    return int(offset.total_seconds() // 60) if offset else 0
