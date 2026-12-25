"""What a stock XiaoZhi board needs to hear from a server, and the echo itself.

Nothing here touches the network, so it can be tested on its own.
"""

from typing import Any

# The board sends Opus at 16 kHz in 60 ms frames. Playing its own frames back
# needs no audio library, as long as the server says it speaks the same way.
SAMPLE_RATE = 16000
FRAME_MS = 60
ECHO_FRAMES = 50  # three seconds


def settings_answer(
    socket_url: str, firmware_version: str, now_ms: int, utc_offset_minutes: int
) -> dict[str, Any]:
    """The reply to the board's "where do I connect?" question.

    Two things are left out on purpose. An "mqtt" part, even an empty one,
    makes the firmware pick MQTT over the socket. An "activation" part makes
    it show a sign-up code and wait.
    """
    return {
        "websocket": {"url": socket_url, "token": "echo"},
        "server_time": {"timestamp": now_ms, "timezone_offset": utc_offset_minutes},
        # The board's own version with no address: there is no update to fetch.
        "firmware": {"version": firmware_version, "url": ""},
    }


def server_hello(session_id: str) -> dict[str, Any]:
    return {
        "type": "hello",
        "transport": "websocket",
        "session_id": session_id,
        "audio_params": {
            "format": "opus",
            "sample_rate": SAMPLE_RATE,
            "channels": 1,
            "frame_duration": FRAME_MS,
        },
    }


def speaking(session_id: str, state: str) -> dict[str, Any]:
    """The board plays sound only between "start" and "stop"."""
    return {"session_id": session_id, "type": "tts", "state": state}


class Echo:
    """Keeps the sound of one take and gives it back when the take is full."""

    def __init__(self, frames: int = ECHO_FRAMES) -> None:
        self._size = frames
        self._take: tuple[bytes, ...] | None = None

    def listening(self) -> None:
        """The board started listening: begin a fresh take."""
        self._take = ()

    def hear(self, frame: bytes) -> tuple[bytes, ...] | None:
        """Add one frame. Returns the whole take once, when it is full."""
        if self._take is None:
            return None
        take = (*self._take, frame)
        if len(take) < self._size:
            self._take = take
            return None
        self._take = None
        return take
