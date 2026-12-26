import asyncio
import json

from conch_device.conch import Guest, Spoken, Starting
from conch_device.pacing import STARTUP_SECONDS
from conch_device.session import BoardSession
from tests.sounds import board_packets, mp3_clip
from tests.test_app import FakeConch, FakeEars, FakeEffects

LISTEN = json.dumps({"type": "listen", "state": "start"})
ABORT = json.dumps({"type": "abort", "reason": "wake_word_detected"})


class FakeLink:
    def __init__(self) -> None:
        self.messages: list[dict] = []
        self.packets = 0
        self.closed_with: int | None = None

    async def send_json(self, data) -> None:
        self.messages.append(data)

    async def send_bytes(self, data: bytes) -> None:
        self.packets += 1

    async def close(self, code: int = 1000) -> None:
        self.closed_with = code


async def _never_listen(token: str):
    raise AssertionError("not reached in this test")


async def test_waking_the_board_mid_speech_stops_the_speech():
    link = FakeLink()
    conch = FakeConch(
        [Spoken("A long line.", mp3_clip(2.0)), Spoken("More.", mp3_clip(0.3))]
    )
    session: BoardSession

    waits = 0

    async def cut_in(_seconds: float) -> None:
        # The first wait is for the board to get ready; the second comes once
        # the head start of sound has been sent.
        nonlocal waits
        waits += 1
        if waits == 2:
            await session.on_text(ABORT)

    session = BoardSession(link, conch, FakeEffects(), _never_listen, 5, sleep=cut_in)
    await session.start()
    await session._say(conch.opening(None, "game-9", "some-voices"))

    assert 0 < link.packets < 2.0 / 0.06  # cut off part-way through the first line
    states = [m["state"] for m in link.messages if m["type"] == "tts"]
    assert states == [
        "start",
        "sentence_start",
        "stop",
    ]  # the second line is never shown


async def test_the_boards_own_voice_is_not_listened_to():
    link = FakeLink()
    conch = FakeConch([Spoken("A long line.", mp3_clip(2.0))])
    ears = FakeEars([])
    session: BoardSession
    microphone = board_packets(4)

    async def board_hears_itself(_seconds: float) -> None:
        await session.on_sound(microphone[0])

    session = BoardSession(
        link, conch, FakeEffects(), _never_listen, 5, sleep=board_hears_itself
    )
    await session.start()
    session._ears = ears
    await session._say(conch.opening(None, "game-9", "some-voices"))
    assert ears.heard == []  # dropped while the board was talking

    for packet in microphone:
        await session.on_sound(packet)
    assert len(ears.heard) > 0  # heard again once it stopped


async def _parts(*parts):
    for part in parts:
        yield part


async def test_no_sound_is_sent_until_the_board_has_switched_to_speaking():
    link = FakeLink()
    waits: list[tuple[float, int, list[str]]] = []

    async def note(seconds: float) -> None:
        states = [m["state"] for m in link.messages if m["type"] == "tts"]
        waits.append((seconds, link.packets, states))

    session = BoardSession(
        link, FakeConch(), FakeEffects(), _never_listen, 5, sleep=note
    )
    await session.start()
    await session._say(_parts(Starting(), Spoken("Hello.", mp3_clip(0.3))))

    first_wait, packets_before, states_before = waits[0]
    assert states_before == ["start"]  # the board was told before the wait
    assert packets_before == 0  # and nothing was sent during it
    assert 0 < first_wait <= STARTUP_SECONDS
    assert link.packets > 0


async def test_the_board_is_told_once_however_the_reply_begins():
    link = FakeLink()
    session = BoardSession(
        link, FakeConch(), FakeEffects(), _never_listen, 5, sleep=_no_wait
    )
    await session.start()
    await session._say(_parts(Spoken("No warning first.", mp3_clip(0.3))))
    await session._say(
        _parts(Starting(), Starting(), Spoken("Warned twice.", mp3_clip(0.3)))
    )
    states = [m["state"] for m in link.messages if m["type"] == "tts"]
    assert states == ["start", "sentence_start", "stop"] * 2


async def _no_wait(_seconds: float) -> None:
    return None


class SlowConch(FakeConch):
    """Conch whose answers wait until the test lets them through."""

    def __init__(self) -> None:
        super().__init__()
        self.signed_in = asyncio.Event()
        self.lobby_asked = asyncio.Event()

    async def sign_in(self, board: str | None = None) -> Guest:
        await self.signed_in.wait()
        return await super().sign_in(board)

    async def voice_provider(self, guest: Guest) -> str:
        # Answers only once the lobby has been asked for too: getting ready
        # one step after another would wait here for ever.
        await self.lobby_asked.wait()
        return await super().voice_provider(guest)

    async def lobby(self, guest: Guest) -> str:
        self.lobby_asked.set()
        return await super().lobby(guest)


async def test_the_board_is_answered_at_once_while_it_is_signed_in():
    link, conch = FakeLink(), SlowConch()
    session = BoardSession(
        link, conch, FakeEffects(), _never_listen, 5, sleep=_no_wait, curious=False
    )
    await session.start()
    assert [m["type"] for m in link.messages] == ["hello"]
    assert conch.calls == []  # Conch has not answered yet
    await session.close()


async def test_getting_ready_is_done_side_by_side():
    link, conch = FakeLink(), SlowConch()
    session = BoardSession(
        link, conch, FakeEffects(), _never_listen, 5, sleep=_no_wait, curious=False
    )
    await session.start()
    conch.signed_in.set()
    await asyncio.wait_for(session.ready(), timeout=2)
    assert sorted(conch.calls) == ["lobby", "sign_in", "take:lobby-1", "voice_provider"]
    await session.close()
