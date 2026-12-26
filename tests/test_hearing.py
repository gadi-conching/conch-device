import base64
import json
from urllib.parse import parse_qs, urlsplit

import pytest
from websockets.exceptions import ConnectionClosedError

from conch_device.hearing import (
    Ears,
    Heard,
    HearingError,
    audio_message,
    heard,
    listen_url,
)


def test_the_address_asks_for_what_the_website_asks_for():
    url = listen_url("tok", names=["Mira", "the old lighthouse keeper's ledger"])
    parts = urlsplit(url)
    query = parse_qs(parts.query)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == (
        "wss://api.elevenlabs.io/v1/speech-to-text/realtime"
    )
    assert query["model_id"] == ["scribe_v2_realtime"]
    assert query["token"] == ["tok"]
    assert query["language_code"] == ["en"]
    assert query["audio_format"] == ["pcm_16000"]
    assert query["commit_strategy"] == ["vad"]
    assert query["vad_silence_threshold_secs"] == ["0.4"]
    assert query["keyterms"] == ["Mira"]  # the long name is over the limit


def test_no_more_names_are_sent_than_the_service_takes():
    query = parse_qs(
        urlsplit(listen_url("tok", names=[f"n{i}" for i in range(80)])).query
    )
    assert len(query["keyterms"]) == 50


def test_sound_is_sent_as_one_uncommitted_chunk():
    message = json.loads(audio_message(b"\x01\x02\x03\x04"))
    assert message["message_type"] == "input_audio_chunk"
    assert base64.b64decode(message["audio_base_64"]) == b"\x01\x02\x03\x04"
    assert message["commit"] is False
    assert message["sample_rate"] == 16000


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            '{"message_type": "partial_transcript", "text": "open the"}',
            Heard("open the", False),
        ),
        (
            '{"message_type": "committed_transcript", "text": "open the door"}',
            Heard("open the door", True),
        ),
        ('{"message_type": "committed_transcript", "text": ""}', None),
        ('{"message_type": "partial_transcript", "text": ""}', None),
        ('{"message_type": "session_started"}', None),
        ("not json", None),
        ("[1, 2]", None),
    ],
)
def test_what_comes_back_is_read_as_words_or_nothing(raw, expected):
    assert heard(raw) == expected


def test_an_error_from_the_service_is_not_swallowed():
    with pytest.raises(HearingError, match="quota"):
        heard('{"message_type": "quota_exceeded_error", "error": "quota used up"}')


class FakeSocket:
    def __init__(self, incoming: list[str]) -> None:
        self.sent: list[str] = []
        self.closed = False
        self._incoming = incoming

    async def send(self, message: str) -> None:
        self.sent.append(message)

    async def close(self) -> None:
        self.closed = True

    def __aiter__(self):
        return self._messages()

    async def _messages(self):
        for message in self._incoming:
            yield message


async def test_ears_send_sound_and_give_back_the_lines():
    socket = FakeSocket(
        [
            '{"message_type": "session_started"}',
            '{"message_type": "partial_transcript", "text": "hel"}',
            '{"message_type": "committed_transcript", "text": "hello"}',
        ]
    )
    opened: list[str] = []

    async def connect(url: str) -> FakeSocket:
        opened.append(url)
        return socket

    ears = await Ears.open("tok", names=["Mira"], connect=connect)
    await ears.hear(b"\x00\x00")
    await ears.hear(b"")  # nothing to send
    lines = [line async for line in ears.lines()]
    await ears.close()

    assert "token=tok" in opened[0]
    assert len(socket.sent) == 1
    assert lines == [Heard("hel", False), Heard("hello", True)]
    assert socket.closed


class DroppedSocket(FakeSocket):
    async def send(self, message: str) -> None:
        raise ConnectionClosedError(None, None)

    async def _messages(self):
        raise ConnectionClosedError(None, None)
        yield  # pragma: no cover


async def test_a_dropped_session_is_reported_not_hidden():
    async def connect(url: str) -> DroppedSocket:
        return DroppedSocket([])

    ears = await Ears.open("tok", connect=connect)
    with pytest.raises(HearingError, match="hung up"):
        await ears.hear(b"\x00\x00")
    with pytest.raises(HearingError, match="hung up"):
        [line async for line in ears.lines()]


async def test_a_session_the_service_ends_with_a_reason_is_an_error():
    class Refusing:
        close_reason = "insufficient_funds_initial_check"

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

    with pytest.raises(HearingError, match="insufficient_funds_initial_check"):
        [line async for line in Ears(Refusing()).lines()]
