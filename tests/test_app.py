import asyncio

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conch_device.app import create_app
from conch_device.conch import ConchError
from conch_device.config import Settings
from conch_device.hearing import Heard
from tests.test_sound import board_packets

HELLO = {"type": "hello", "version": 1, "transport": "websocket"}
LISTEN = {"session_id": "s", "type": "listen", "state": "start", "mode": "auto"}


class FakeConch:
    def __init__(self, fails: bool = False) -> None:
        self.calls: list[str] = []
        self._fails = fails

    async def sign_in_guest(self) -> str:
        self.calls.append("sign_in_guest")
        if self._fails:
            raise ConchError("sign-in: Conch answered 502")
        return "player-token"

    async def listening_pass(self, access_token: str) -> str:
        self.calls.append(f"listening_pass:{access_token}")
        return "one-time-pass"


class FakeEars:
    """Says its lines once it has been sent ``after`` pieces of sound."""

    def __init__(self, lines: list[Heard], after: int) -> None:
        self.heard: list[bytes] = []
        self.closed = False
        self._lines = lines
        self._after = after
        self._enough = asyncio.Event()

    async def hear(self, pcm: bytes) -> None:
        if pcm:
            self.heard.append(pcm)
        if len(self.heard) >= self._after:
            self._enough.set()

    async def lines(self):
        await self._enough.wait()
        for line in self._lines:
            yield line
        await asyncio.Event().wait()  # the session stays open, saying nothing

    async def close(self) -> None:
        self.closed = True


def _app(
    conch: FakeConch, ears: list[FakeEars], lines: list[Heard], silence: float = 5
):
    passes: list[str] = []

    async def open_ears(token: str) -> FakeEars:
        passes.append(token)
        ears.append(FakeEars(lines, after=3))
        return ears[-1]

    settings = Settings("https://conch.example", "s", listen_silence_seconds=silence)
    return TestClient(create_app(settings, conch, open_ears=open_ears)), passes


def test_the_board_is_told_where_the_socket_is():
    client, _ = _app(FakeConch(), [], [])
    response = client.post(
        "/device/ota/",
        json={"application": {"version": "2.5.4"}},
        headers={"host": "192.168.1.20:8090"},
    )
    assert response.json()["websocket"]["url"] == "ws://192.168.1.20:8090/device/ws"
    assert "activation" not in response.json()


def test_what_the_player_says_is_shown_on_the_board():
    conch, ears = FakeConch(), []
    lines = [Heard("open the", False), Heard("open the door", True)]
    client, passes = _app(conch, ears, lines)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        session_id = socket.receive_json()["session_id"]
        socket.send_json(LISTEN)
        for packet in board_packets(4):
            socket.send_bytes(packet)
        shown = socket.receive_json()
        socket.send_json(LISTEN)  # listening again must not open a second session
        socket.send_bytes(board_packets(1)[0])
    assert shown == {"session_id": session_id, "type": "stt", "text": "open the door"}
    assert conch.calls == ["sign_in_guest", "listening_pass:player-token"]
    assert passes == ["one-time-pass"]
    assert len(ears) == 1
    assert all(len(pcm) % 2 == 0 for pcm in ears[0].heard)
    assert ears[0].closed


def test_sound_before_listening_starts_is_not_sent_anywhere():
    conch, ears = FakeConch(), []
    client, passes = _app(conch, ears, [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_bytes(board_packets(1)[0])
        socket.send_text("not json")
    assert passes == []
    assert ears == []


def test_a_long_silence_ends_the_session():
    conch, ears = FakeConch(), []
    client, _ = _app(conch, ears, [], silence=0.05)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    assert ears[0].closed


def test_a_board_is_turned_away_when_conch_cannot_sign_it_in():
    client, _ = _app(FakeConch(fails=True), [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


def test_a_socket_that_does_not_say_hello_is_closed():
    client, _ = _app(FakeConch(), [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(LISTEN)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
