import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conch_device.board import server_hello, settings_answer
from conch_device.echo import ECHO_FRAMES, Echo
from conch_device.echo_app import create_echo_app

HELLO = {
    "type": "hello",
    "version": 1,
    "transport": "websocket",
    "audio_params": {
        "format": "opus",
        "sample_rate": 16000,
        "channels": 1,
        "frame_duration": 60,
    },
}
LISTEN = {"session_id": "s", "type": "listen", "state": "start", "mode": "auto"}


async def _no_wait(_seconds: float) -> None:
    return None


@pytest.fixture
def client():
    return TestClient(create_echo_app(sleep=_no_wait))


def _frames(count: int = ECHO_FRAMES) -> list[bytes]:
    return [bytes([n % 256, 7]) for n in range(count)]


def test_the_settings_answer_sends_the_board_to_the_socket_with_no_code():
    answer = settings_answer("ws://host/device/ws", "2.5.4", 1000, 120)
    assert answer["websocket"]["url"] == "ws://host/device/ws"
    assert "mqtt" not in answer  # its presence alone would select MQTT
    assert "activation" not in answer  # its presence shows the code screen
    assert answer["firmware"] == {"version": "2.5.4", "url": ""}
    assert answer["server_time"] == {"timestamp": 1000, "timezone_offset": 120}


def test_the_hello_answer_matches_the_sound_the_board_sends():
    hello = server_hello("abc")
    assert hello["type"] == "hello"
    assert hello["transport"] == "websocket"
    assert hello["session_id"] == "abc"
    assert hello["audio_params"]["sample_rate"] == 16000
    assert hello["audio_params"]["frame_duration"] == 60


def test_sound_is_kept_only_while_listening_and_given_back_when_full():
    echo = Echo(frames=3)
    assert echo.hear(b"early") is None
    echo.listening()
    assert echo.hear(b"a") is None
    assert echo.hear(b"b") is None
    assert echo.hear(b"c") == (b"a", b"b", b"c")
    assert echo.hear(b"late") is None


def test_a_new_listen_starts_a_fresh_take():
    echo = Echo(frames=2)
    echo.listening()
    echo.hear(b"old")
    echo.listening()
    assert echo.hear(b"a") is None
    assert echo.hear(b"b") == (b"a", b"b")


@pytest.mark.parametrize("path", ["/device/ota/", "/device/ota"])
def test_the_board_is_told_where_the_socket_is(client, path):
    response = client.post(
        path,
        json={"application": {"version": "2.5.4"}},
        headers={"host": "192.168.1.20:8090"},
    )
    answer = response.json()
    assert response.status_code == 200
    assert answer["websocket"]["url"] == "ws://192.168.1.20:8090/device/ws"
    assert answer["firmware"] == {"version": "2.5.4", "url": ""}


def test_a_settings_request_with_no_readable_body_still_gets_an_answer(client):
    response = client.post(
        "/device/ota/",
        content=b"not json",
        headers={"user-agent": "some-board/1.2.3"},
    )
    assert response.status_code == 200
    assert response.json()["firmware"] == {"version": "1.2.3", "url": ""}


def test_three_seconds_of_sound_come_back_in_order(client):
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        assert socket.receive_json()["type"] == "hello"
        socket.send_text("not json")
        socket.send_json({"type": "something new"})
        socket.send_json(LISTEN)
        for frame in _frames():
            socket.send_bytes(frame)
        assert socket.receive_json()["state"] == "start"
        assert [socket.receive_bytes() for _ in range(ECHO_FRAMES)] == _frames()
        stop = socket.receive_json()
        assert (stop["type"], stop["state"]) == ("tts", "stop")


def test_a_socket_that_does_not_say_hello_is_closed(client):
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(LISTEN)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
