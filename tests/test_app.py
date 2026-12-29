import asyncio
import json
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conch_device.app import create_app
from conch_device.background import BackgroundError
from conch_device.conch import (
    Builds,
    ConchError,
    Decides,
    Door,
    Effect,
    Ended,
    Guest,
    Opens,
    Picks,
    Place,
    Space,
    Spoken,
    Unfinished,
)
from conch_device.config import Settings
from conch_device.effects import EffectError
from conch_device.hearing import Heard, HearingError
from conch_device.identity import board_code
from conch_device.voice import mp3_to_packets, plain
from tests.sounds import board_packets, mp3_clip

HELLO = {"type": "hello", "version": 1, "transport": "websocket"}
LISTEN = {"session_id": "s", "type": "listen", "state": "start", "mode": "auto"}
CLIP = mp3_clip(seconds=0.3)


async def _no_wait(_seconds: float) -> None:
    return None


LOBBY = "lobby-1"


class FakeConch:
    def __init__(
        self,
        opening: list[Spoken] | None = None,
        adventures: tuple[str, ...] = ("adv-1", "adv-2"),
        fails: str = "",
        replies: list[list] | None = None,
        saved: str | None = None,
        host: list[list] | None = None,
        breaks: str | None = None,
        door: list[list] | None = None,
        music: str | None = None,
    ) -> None:
        self._breaks = breaks
        # What the narrator answers at an adventure's door, line by line.
        # Unless a test says otherwise he starts it at once: the game left
        # there if there is one, else a new game.
        self._door = None if door is None else list(door)
        self._music = music
        self.played_as: list[str | None] = []
        # What the host answers in the lobby, line by line. Unless a test
        # says otherwise she opens the first adventure at once.
        self._host = [[Opens("adv-1")]] if host is None else list(host)
        self.calls: list[str] = []
        self.boards: list[str | None] = []
        self._saved = saved
        self._opening = opening or []
        self._adventures = adventures
        self._fails = fails
        self._replies = list(replies or [])

    def _did(self, call: str) -> None:
        self.calls.append(call)
        if call.split(":")[0] == self._fails:
            raise ConchError(f"{call}: Conch answered 502")
        if call.split(":")[0] == self._breaks:
            raise KeyError("a mistake in this server, not a failure it planned for")

    async def sign_in(self, board: str | None = None) -> Guest:
        self._did("sign_in")
        self.boards.append(board)
        saved = self._saved if board else None
        return Guest(
            "player-token",
            self._adventures,
            saved=(("adv-1", saved),) if saved else (),
        )

    async def lobby(self, guest: Guest) -> str:
        self._did("lobby")
        return LOBBY

    async def take(self, guest: Guest, save_id: str) -> None:
        self._did(f"take:{save_id}")

    async def listening_pass(self, guest: Guest) -> str:
        self._did("listening_pass")
        return "one-time-pass"

    async def voice_provider(self, guest: Guest) -> str:
        self._did("voice_provider")
        return "some-voices"

    async def door(self, guest: Guest, adventure_id: str) -> Door:
        self._did(f"door:{adventure_id}")
        saved = guest.saved_in(adventure_id)
        if self._door is None:
            self._door = [[Decides("continue" if saved else "play")]]
        return Door(adventure_id, {"title": "One"}, saved, self._music, "hero-1")

    async def empty_space(self, guest: Guest) -> Space:
        self._did("empty_space")
        return Space("adv-new", "weaver-1")

    async def new_game(
        self, guest: Guest, adventure_id: str, character_id: str | None = None
    ) -> str:
        self._did(f"new_game:{adventure_id}")
        self.played_as.append(character_id)
        return "game-9"

    async def opening(
        self, guest: Guest, game_id: str, voice_provider: str, resumed: bool = False
    ):
        self._did(f"opening:{game_id}:{voice_provider}" + (":resumed" * resumed))
        for spoken in self._opening:
            yield spoken

    async def turn(
        self,
        guest: Guest,
        game_id: str,
        voice_provider: str,
        text: str,
        view: dict | None = None,
    ):
        if view is not None:
            assert game_id == LOBBY  # a door is a place in the lobby
            self._did(f"dm:{text}:{view['picked_id']}")
            answers = self._door or []
        elif game_id == LOBBY:
            self._did(f"host:{text}")
            answers = self._host
        else:
            self._did(f"turn:{text}")
            answers = self._replies
        for part in answers.pop(0) if answers else []:
            yield part


KNOWN_BOARD = {"Device-Id": "AA:BB:CC:00:11:22", "Client-Id": "1111-own-id"}


class FakeEffects:
    def __init__(self, intro: bool = False) -> None:
        self.asked: list[tuple[str, int]] = []
        self._intro = intro

    async def packets(self, kind: str, count: int) -> tuple[bytes, ...] | None:
        self.asked.append((kind, count))
        if kind == "broken":
            raise EffectError("broken: the website answered 404")
        if kind == "intro" and self._intro:
            return mp3_to_packets(CLIP)
        return mp3_to_packets(CLIP) if kind == "pickup" else None


RAIN = "https://sounds.example/rain.mp3"


class FakeBackground:
    def __init__(self, missing: bool = False) -> None:
        self.asked: list[str] = []
        self._missing = missing

    async def bed(self, url: str) -> bytes:
        self.asked.append(url)
        if self._missing:
            raise BackgroundError("the sound's address answered 404")
        return plain(CLIP)


class FakeEars:
    """Says each line once it has been sent that many pieces of sound.
    ``ends``: the speech service then closes the session, as it does when idle."""

    def __init__(
        self,
        lines: list[tuple[int, Heard]],
        ends: bool = False,
        refuses: str = "",
    ) -> None:
        # ``refuses``: the speech service ends the session saying why.
        self._refuses = refuses
        self.heard: list[bytes] = []
        self.closed = False
        self._lines = lines
        self._ends = ends
        self._more = asyncio.Condition()

    async def hear(self, pcm: bytes) -> None:
        if pcm:
            self.heard.append(pcm)
            async with self._more:
                self._more.notify_all()

    async def lines(self):
        for after, line in self._lines:
            async with self._more:
                await self._more.wait_for(lambda after=after: len(self.heard) >= after)
            yield line
        if self._refuses:
            raise HearingError(self._refuses)
        if not self._ends:
            await asyncio.Event().wait()  # the session stays open, saying nothing

    async def close(self) -> None:
        self.closed = True


def _app(
    conch: FakeConch,
    ears: list[FakeEars],
    lines: list[Heard],
    silence: float = 5,
    sessions: list[FakeEars] | None = None,
    allowed: frozenset[str] | None = None,
    curious: bool = False,
    background: FakeBackground | None = None,
    effects: FakeEffects | None = None,
):
    """``lines`` are said one after another, three pieces of sound apart.
    ``sessions`` instead gives the listening sessions to hand out, in order."""
    passes: list[str] = []
    ready = list(sessions or [])

    async def open_ears(token: str) -> FakeEars:
        passes.append(token)
        spaced = [(3 * (n + 1), line) for n, line in enumerate(lines)]
        ears.append(ready.pop(0) if ready else FakeEars(spaced))
        return ears[-1]

    settings = Settings(
        "https://conch.example",
        "s",
        "https://site.example",
        listen_silence_seconds=silence,
        allowed_boards=allowed,
        time_zone=ZoneInfo("Asia/Tokyo"),
    )
    app = create_app(
        settings,
        conch,
        effects or FakeEffects(),
        open_ears=open_ears,
        sleep=_no_wait,
        curious=curious,
        board_answer_seconds=0.2,
        background=background,
    )
    return TestClient(app), passes


def _spoken_until_stop(socket) -> tuple[list[dict], int]:
    """What the board is sent while it is spoken to: messages, and how many
    packets of sound."""
    messages: list[dict] = []
    packets = 0
    while not messages or messages[-1].get("state") != "stop":
        message = socket.receive()
        if message.get("bytes") is not None:
            packets += 1
        else:
            messages.append(json.loads(message["text"]))
    return messages, packets


def test_the_board_is_told_the_time_where_it_stands_not_where_the_server_is():
    client, _ = _app(FakeConch(), [], [])
    answer = client.post("/device/ota/", json={}).json()
    assert answer["server_time"]["timezone_offset"] == 9 * 60  # Tokyo, all year


def test_the_server_says_it_is_up():
    client, _ = _app(FakeConch(), [], [])
    assert client.get("/health").json() == {"status": "ok"}


def test_behind_a_secure_address_the_board_is_sent_to_a_secure_socket():
    client, _ = _app(FakeConch(), [], [])
    client.base_url = "https://bridge.example"
    answer = client.post("/device/ota/", json={}).json()
    assert answer["websocket"]["url"] == "wss://bridge.example/device/ws"


def test_the_board_is_told_where_the_socket_is():
    client, _ = _app(FakeConch(), [], [])
    response = client.post(
        "/device/ota/",
        json={"application": {"version": "2.5.4"}},
        headers={"host": "192.168.1.20:8090"},
    )
    assert response.json()["websocket"]["url"] == "ws://192.168.1.20:8090/device/ws"
    assert "activation" not in response.json()


def test_waking_the_board_starts_a_game_and_speaks_its_opening():
    conch = FakeConch([Spoken("The door is shut.", CLIP), Spoken("Rain taps.", CLIP)])
    ears: list[FakeEars] = []
    client, passes = _app(
        conch, ears, [Heard("open the", False), Heard("open the door", True)]
    )
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        hello = socket.receive_json()
        socket.send_json(LISTEN)
        messages, packets = _spoken_until_stop(socket)
        socket.send_json(LISTEN)  # the board listens again after the opening
        for packet in board_packets(6):
            socket.send_bytes(packet)
        shown = socket.receive_json()

    assert hello["audio_params"]["sample_rate"] == 24000
    assert [(m["type"], m["state"], m.get("text")) for m in messages] == [
        ("tts", "start", None),
        ("tts", "sentence_start", "The door is shut."),
        ("tts", "sentence_start", "Rain taps."),
        ("tts", "stop", None),
    ]
    assert packets >= 2 * 5  # two clips of 0.3 s at 60 ms a packet
    assert shown == {
        "session_id": hello["session_id"],
        "type": "stt",
        "text": "open the door",
    }
    assert conch.calls == [
        "sign_in",
        "voice_provider",
        "lobby",
        "take:lobby-1",  # this sign-in holds the save, not an earlier one
        "host:Hi",  # waking the board is a hello to the host
        "door:adv-1",  # the adventure she opened
        "dm:Hi:hero-1",  # arriving at its door is a hello to the narrator
        "new_game:adv-1",
        "opening:game-9:some-voices",
        "listening_pass",
        "turn:open the door",
    ]
    assert passes == ["one-time-pass"]
    assert len(ears) == 1 and ears[0].closed


def _talk(socket, pieces: int = 3) -> None:
    socket.send_json(LISTEN)
    for packet in board_packets(pieces):
        socket.send_bytes(packet)


def test_what_the_player_says_is_played_and_the_reply_is_spoken():
    conch = FakeConch(replies=[[Spoken("It creaks open.", CLIP)]])
    client, _ = _app(
        conch, [], [Heard("open the", False), Heard("open the door", True)]
    )
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket, pieces=6)
        shown = socket.receive_json()
        messages, packets = _spoken_until_stop(socket)
    assert (shown["type"], shown["text"]) == ("stt", "open the door")
    assert [m.get("text") for m in messages if m["state"] == "sentence_start"] == [
        "It creaks open."
    ]
    assert packets >= 5
    assert conch.calls[-1] == "turn:open the door"


def test_a_plain_action_plays_its_sound_with_no_words_on_screen():
    conch = FakeConch(
        replies=[[Effect("broken", 1), Effect("fanfare", 1), Effect("pickup", 2)]]
    )
    client, _ = _app(conch, [], [Heard("take the key", True)])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket)
        socket.receive_json()
        messages, packets = _spoken_until_stop(socket)
    # A sound that fails and one this server does not know are skipped.
    assert [m["state"] for m in messages] == ["start", "stop"]
    assert packets >= 5


def test_an_unfinished_sentence_is_joined_to_what_comes_next():
    conch = FakeConch(
        replies=[[Unfinished("open the")], [Spoken("It creaks open.", CLIP)]]
    )
    client, _ = _app(conch, [], [Heard("open the", True), Heard("door", True)])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket, pieces=3)
        assert socket.receive_json()["text"] == "open the"
        _talk(socket, pieces=3)
        assert socket.receive_json()["text"] == "door"
        _spoken_until_stop(socket)
    assert conch.calls[-2:] == ["turn:open the", "turn:open the door"]


def test_after_the_last_line_of_the_adventure_the_host_receives_the_player_again():
    conch = FakeConch(
        replies=[[Spoken("You made it out.", CLIP), Ended()]],
        host=[[Opens("adv-1")], [Spoken("Welcome back.", CLIP)]],
    )
    client, _ = _app(conch, [], [Heard("run", True)], silence=0.05)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket)
        socket.receive_json()
        _spoken_until_stop(socket)  # the last line is still spoken in full
        back, _ = _spoken_until_stop(socket)
        with pytest.raises(WebSocketDisconnect):  # then nobody says a word
            socket.receive_json()
    assert [m["text"] for m in back if m.get("text")] == ["Welcome back."]
    assert conch.calls.count("host:Hi") == 2


def test_listening_is_opened_again_when_the_speech_service_ends_it():
    conch = FakeConch(replies=[[Spoken("One.", CLIP)], [Spoken("Two.", CLIP)]])
    first = FakeEars([(3, Heard("look", True))], ends=True)
    second = FakeEars([(3, Heard("listen", True))])
    client, passes = _app(conch, [], [], sessions=[first, second])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket)
        socket.receive_json()
        _spoken_until_stop(socket)
        _talk(socket)
        assert socket.receive_json()["text"] == "listen"
        _spoken_until_stop(socket)
    assert len(passes) == 2  # a fresh single-use pass for the second session
    assert first.closed


def test_a_listening_session_that_ends_with_nothing_heard_is_not_reopened():
    client, passes = _app(FakeConch(), [], [], sessions=[FakeEars([], ends=True)])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    assert len(passes) == 1


def test_a_line_whose_sound_cannot_be_read_is_skipped_not_fatal():
    conch = FakeConch([Spoken("Broken.", b"not sound"), Spoken("Fine.", CLIP)])
    client, _ = _app(conch, [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        messages, _ = _spoken_until_stop(socket)
    assert [m.get("text") for m in messages if m["state"] == "sentence_start"] == [
        "Fine."
    ]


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
    # Getting ready may have begun; no word was said or listened for.
    assert not [c for c in conch.calls if c.startswith(("host", "listening"))]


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


@pytest.mark.parametrize(
    "step", ["voice_provider", "lobby", "take", "new_game", "opening", "listening_pass"]
)
def test_the_board_is_told_and_hung_up_on_when_conch_fails_mid_game(step):
    client, _ = _app(FakeConch(fails=step), [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        shown = _shown_until_hung_up(socket)
    assert shown == ["Something went wrong. Please try again later."]


def test_the_board_is_told_when_this_server_itself_slips():
    """A mistake nobody planned for once left the board hanging, with no
    word and no hang-up (seen in a test run, 2026-12-26)."""
    client, _ = _app(FakeConch(breaks="new_game"), [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        shown = _shown_until_hung_up(socket)
    assert shown == ["Something went wrong. Please try again later."]


def test_the_board_is_told_when_listening_is_refused():
    """The speech service once ended every session at once (no credit left)
    and the board dropped to standby with no word of why (2026-12-26)."""
    refused = FakeEars([], refuses="the speech service ended the session: no funds")
    client, _ = _app(FakeConch(), [], [], sessions=[refused])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        shown = _shown_until_hung_up(socket)
    assert shown == ["I can't listen right now. Please try again later."]


def _shown_until_hung_up(socket) -> list[str]:
    """The words put on the board's screen before it is hung up on."""
    shown: list[str] = []
    with pytest.raises(WebSocketDisconnect):
        while True:
            message = socket.receive()
            if message.get("text"):
                body = json.loads(message["text"])
                if body.get("state") == "sentence_start":
                    shown.append(body["text"])
            elif message["type"] == "websocket.close":
                raise WebSocketDisconnect(message.get("code", 1000))
    return shown


def test_the_board_is_asked_what_it_can_do_and_its_answer_is_noted(caplog):
    caplog.set_level("INFO")
    client, _ = _app(FakeConch(), [], [], curious=True)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        hello = socket.receive_json()
        first, second = socket.receive_json(), socket.receive_json()
        assert [m["type"] for m in (first, second)] == ["mcp", "mcp"]
        assert first["payload"]["method"] == "initialize"
        assert second["payload"]["method"] == "tools/list"
        socket.send_json(
            {
                "session_id": hello["session_id"],
                "type": "mcp",
                "payload": {
                    "jsonrpc": "2.0",
                    "id": second["payload"]["id"],
                    "result": {
                        "tools": [
                            {"name": "speaker.set_volume", "description": "Set it."},
                            {"name": "screen.set_theme"},
                        ],
                        "nextCursor": "page-2",
                    },
                },
            }
        )
        more = socket.receive_json()  # the rest of the list is asked for
    assert more["payload"]["params"] == {"cursor": "page-2"}
    assert "speaker.set_volume: Set it." in caplog.text
    assert "screen.set_theme" in caplog.text


def test_the_host_speaks_first_and_opens_what_the_player_asks_for():
    conch = FakeConch(
        opening=[Spoken("A ship at dawn.", CLIP)],
        host=[
            [Spoken("Hello! What would you like to play?", CLIP)],
            [Spoken("Good choice.", CLIP), Opens("adv-2")],
        ],
    )
    client, _ = _app(conch, [], [Heard("something at sea", True)])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        greeting, _ = _spoken_until_stop(socket)
        _talk(socket)
        assert socket.receive_json()["text"] == "something at sea"
        answer, _ = _spoken_until_stop(socket)
        opening, _ = _spoken_until_stop(socket)
    said = [m["text"] for m in greeting + answer + opening if m.get("text")]
    assert said == [
        "Hello! What would you like to play?",
        "Good choice.",
        "A ship at dawn.",
    ]
    assert conch.calls[2:10] == [
        "lobby",
        "take:lobby-1",
        "host:Hi",
        "listening_pass",
        "host:something at sea",
        "door:adv-2",
        "dm:Hi:hero-1",
        "new_game:adv-2",
    ]


def test_a_saved_game_is_carried_on_only_in_its_own_adventure():
    conch = FakeConch(
        opening=[Spoken("New ground.", CLIP)], saved="game-7", host=[[Opens("adv-2")]]
    )
    client, _ = _app(conch, [], [])
    with client.websocket_connect("/device/ws", headers=KNOWN_BOARD) as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        _spoken_until_stop(socket)
    assert "new_game:adv-2" in conch.calls
    assert "opening:game-9:some-voices" in conch.calls


def test_a_board_that_goes_quiet_in_the_lobby_is_hung_up_on_with_no_game():
    conch = FakeConch(host=[[Spoken("Hello!", CLIP)]])
    client, _ = _app(conch, [], [], silence=0.05)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        _spoken_until_stop(socket)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    assert not [c for c in conch.calls if c.startswith(("new_game", "opening"))]


def test_a_board_conch_cannot_sign_in_is_told_so():
    client, _ = _app(FakeConch(fails="sign_in"), [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        # The board is answered before the sign-in is known to have failed.
        assert socket.receive_json()["type"] == "hello"
        socket.send_json(LISTEN)
        shown = _shown_until_hung_up(socket)
    assert shown == ["Something went wrong. Please try again later."]


def test_a_board_that_says_who_it_is_carries_on_its_saved_game():
    conch = FakeConch(opening=[Spoken("Where were we.", CLIP)], saved="game-7")
    client, _ = _app(conch, [], [])
    with client.websocket_connect("/device/ws", headers=KNOWN_BOARD) as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket)
        _spoken_until_stop(socket)
    assert conch.boards == [board_code({k.lower(): v for k, v in KNOWN_BOARD.items()})]
    assert "opening:game-7:some-voices:resumed" in conch.calls
    # A game left by an earlier sign-in is taken before it is played.
    took = conch.calls.index("take:game-7")
    assert took < conch.calls.index("opening:game-7:some-voices:resumed")
    assert not [call for call in conch.calls if call.startswith("new_game")]


def test_a_known_board_with_nothing_saved_starts_a_new_game():
    conch = FakeConch(opening=[Spoken("Once.", CLIP)])
    client, _ = _app(conch, [], [])
    with client.websocket_connect("/device/ws", headers=KNOWN_BOARD) as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket)
        _spoken_until_stop(socket)
    assert conch.boards[0] and "opening:game-9:some-voices" in conch.calls


def test_a_board_that_does_not_say_who_it_is_plays_as_a_guest():
    conch = FakeConch(opening=[Spoken("Once.", CLIP)], saved="game-7")
    client, _ = _app(conch, [], [])
    with client.websocket_connect(
        "/device/ws", headers={"Device-Id": "AA:BB:CC:00:11:22"}
    ) as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket)
        _spoken_until_stop(socket)
    assert conch.boards == [None]
    assert "new_game:adv-1" in conch.calls


def test_only_listed_boards_get_in_when_a_list_is_kept(caplog):
    listed = board_code({k.lower(): v for k, v in KNOWN_BOARD.items()})
    conch = FakeConch(opening=[Spoken("Once.", CLIP)])
    client, _ = _app(conch, [], [], allowed=frozenset({listed}))
    with client.websocket_connect("/device/ws", headers=KNOWN_BOARD) as socket:
        socket.send_json(HELLO)
        assert socket.receive_json()["type"] == "hello"

    stranger = {**KNOWN_BOARD, "Client-Id": "another-own-id"}
    for headers in (stranger, {"Device-Id": KNOWN_BOARD["Device-Id"]}, {}):
        with client.websocket_connect("/device/ws", headers=headers) as socket:
            socket.send_json(HELLO)
            with pytest.raises(WebSocketDisconnect):
                socket.receive_json()
    assert conch.calls.count("sign_in") == 1  # the others never reached Conch
    # The code of a board that was turned away is shown, so it can be listed.
    unlisted = board_code({k.lower(): v for k, v in stranger.items()})
    assert unlisted in caplog.text


def test_a_socket_that_does_not_say_hello_is_closed():
    client, _ = _app(FakeConch(), [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(LISTEN)
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


STATUS = json.dumps(
    {
        "audio_speaker": {"volume": 60},
        "screen": {"brightness": 90, "theme": "dark"},
        "battery": {"level": 45, "charging": True},
    }
)


def _board_does(socket, answer: str) -> dict:
    """The board is asked to do something and answers. Returns what it was
    asked."""
    ask = socket.receive_json()
    assert ask["type"] == "mcp" and ask["payload"]["method"] == "tools/call"
    result = {"content": [{"type": "text", "text": answer}], "isError": False}
    payload = {"jsonrpc": "2.0", "id": ask["payload"]["id"], "result": result}
    socket.send_json({"type": "mcp", "payload": payload})
    return ask["payload"]["params"]


def _in_the_lobby(said: str):
    conch = FakeConch(host=[[Spoken("Hello!", CLIP)]])
    client, _ = _app(conch, [], [Heard(said, True)])
    return conch, client


def _wake_and_say(socket) -> None:
    socket.send_json(HELLO)
    socket.receive_json()
    socket.send_json(LISTEN)
    _spoken_until_stop(socket)  # the host's hello
    _talk(socket)
    assert socket.receive_json()["type"] == "stt"


def test_louder_turns_the_board_up_and_is_not_a_line_for_the_host():
    conch, client = _in_the_lobby("Louder.")
    with client.websocket_connect("/device/ws") as socket:
        _wake_and_say(socket)
        asked = _board_does(socket, STATUS)
        set_to = _board_does(socket, "true")
        shown, packets = _spoken_until_stop(socket)
    assert asked == {"name": "self.get_device_status", "arguments": {}}
    assert set_to == {
        "name": "self.audio_speaker.set_volume",
        "arguments": {"volume": 70},
    }
    assert [m.get("text") for m in shown if m.get("text")] == ["Volume 70"]
    assert packets == 0  # words on the screen, no sound
    assert "host:Louder." not in conch.calls


def test_a_level_is_set_without_asking_the_board_first():
    _, client = _in_the_lobby("brightness 30")
    with client.websocket_connect("/device/ws") as socket:
        _wake_and_say(socket)
        set_to = _board_does(socket, "true")
        shown, _ = _spoken_until_stop(socket)
    assert set_to["arguments"] == {"brightness": 30}
    assert [m.get("text") for m in shown if m.get("text")] == ["Brightness 30"]


def test_the_board_reports_how_it_is_doing():
    _, client = _in_the_lobby("status")
    with client.websocket_connect("/device/ws") as socket:
        _wake_and_say(socket)
        _board_does(socket, STATUS)
        shown, _ = _spoken_until_stop(socket)
    assert [m.get("text") for m in shown if m.get("text")] == [
        "Battery 45%, charging. Volume 60. Brightness 90."
    ]


def test_a_board_that_does_not_answer_is_not_waited_for():
    _, client = _in_the_lobby("quieter")
    with client.websocket_connect("/device/ws") as socket:
        _wake_and_say(socket)
        socket.receive_json()  # asked, and it says nothing
        shown, _ = _spoken_until_stop(socket)
    assert [m.get("text") for m in shown if m.get("text")] == [
        "The board did not answer."
    ]


def test_a_board_that_refuses_says_so():
    _, client = _in_the_lobby("volume 20")
    with client.websocket_connect("/device/ws") as socket:
        _wake_and_say(socket)
        ask = socket.receive_json()
        error = {"code": -32603, "message": "no speaker"}
        payload = {"jsonrpc": "2.0", "id": ask["payload"]["id"], "error": error}
        socket.send_json({"type": "mcp", "payload": payload})
        shown, _ = _spoken_until_stop(socket)
    assert [m.get("text") for m in shown if m.get("text")] == [
        "The board did not answer."
    ]


def _hear_the_opening(conch: FakeConch, background: FakeBackground) -> int:
    client, _ = _app(conch, [], [], silence=0.05, background=background)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        _, packets = _spoken_until_stop(socket)
    return packets


def test_the_place_sounds_under_the_lines_spoken_in_it():
    opening = [Place(RAIN), Spoken("Rain.", CLIP), Place(RAIN), Spoken("More.", CLIP)]
    background = FakeBackground()
    packets = _hear_the_opening(FakeConch(opening=opening), background)
    assert background.asked == [RAIN, RAIN]  # asked for each line: it remembers
    assert packets == 2 * len(mp3_to_packets(CLIP))


def test_a_silent_place_and_a_host_with_no_place_ask_for_no_sound():
    opening = [Place(RAIN), Place(None), Spoken("Quiet here.", CLIP)]
    background = FakeBackground()
    conch = FakeConch(opening=opening, host=[[Spoken("Hi!", CLIP), Opens("adv-1")]])
    _hear_the_opening(conch, background)
    assert background.asked == []


def test_a_line_is_still_spoken_when_the_place_s_sound_cannot_be_had():
    opening = [Place(RAIN), Spoken("Rain.", CLIP), Spoken("More.", CLIP)]
    background = FakeBackground(missing=True)
    packets = _hear_the_opening(FakeConch(opening=opening), background)
    assert packets == 2 * len(mp3_to_packets(CLIP))
    assert background.asked == [RAIN]  # not asked again for every line


def _hear_a_game_begin(conch: FakeConch, effects: FakeEffects) -> int:
    client, _ = _app(conch, [], [], silence=0.05, effects=effects)
    with client.websocket_connect("/device/ws", headers=KNOWN_BOARD) as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        _, packets = _spoken_until_stop(socket)
    return packets


def test_a_new_game_begins_with_the_intro_sound_then_its_opening():
    effects = FakeEffects(intro=True)
    packets = _hear_a_game_begin(FakeConch(opening=[Spoken("Dawn.", CLIP)]), effects)
    assert effects.asked == [("intro", 1)]
    assert packets == 2 * len(mp3_to_packets(CLIP))  # the sound, then the line


def test_a_game_carried_on_has_no_intro_sound():
    effects = FakeEffects(intro=True)
    conch = FakeConch(opening=[Spoken("Where were we.", CLIP)], saved="game-7")
    packets = _hear_a_game_begin(conch, effects)
    assert effects.asked == []
    assert packets == len(mp3_to_packets(CLIP))


def test_a_game_still_begins_when_the_intro_sound_cannot_be_had():
    class NoIntro(FakeEffects):
        async def packets(self, kind: str, count: int):
            self.asked.append((kind, count))
            raise EffectError("intro: the website answered 404")

    effects = NoIntro()
    packets = _hear_a_game_begin(FakeConch(opening=[Spoken("Dawn.", CLIP)]), effects)
    assert effects.asked == [("intro", 1)]
    assert packets == len(mp3_to_packets(CLIP))


def _board_lists(socket, hello: dict, names: list[str]) -> None:
    """The board is asked who it is and what it can do, and lists ``names``."""
    asks = socket.receive_json(), socket.receive_json()
    assert [a["payload"]["method"] for a in asks] == ["initialize", "tools/list"]
    result = {"tools": [{"name": name} for name in names]}
    payload = {"jsonrpc": "2.0", "id": asks[1]["payload"]["id"], "result": result}
    socket.send_json(
        {"session_id": hello["session_id"], "type": "mcp", "payload": payload}
    )


def test_a_board_that_can_change_its_screen_is_asked_to_go_dark():
    """Its own screen for listening and speaking is white, next to a black
    standby picture (2026-12-27)."""
    client, _ = _app(FakeConch(), [], [], curious=True)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        hello = socket.receive_json()
        _board_lists(socket, hello, ["self.screen.set_theme"])
        asked = _board_does(socket, "true")
    assert asked == {"name": "self.screen.set_theme", "arguments": {"theme": "dark"}}


def test_a_board_that_will_not_go_dark_is_noted_and_played_with_anyway(caplog):
    conch = FakeConch(host=[[Spoken("Hello!", CLIP)]])
    client, _ = _app(conch, [], [], curious=True, silence=0.05)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        hello = socket.receive_json()
        _board_lists(socket, hello, ["self.screen.set_theme"])
        ask = socket.receive_json()
        refusal = {"jsonrpc": "2.0", "id": ask["payload"]["id"], "error": {"code": 1}}
        socket.send_json({"type": "mcp", "payload": refusal})
        socket.send_json(LISTEN)
        _, packets = _spoken_until_stop(socket)
    assert packets == len(mp3_to_packets(CLIP))
    assert "The board would not go dark" in caplog.text


def test_a_board_with_no_such_ability_is_not_asked_to_go_dark():
    conch = FakeConch(host=[[Spoken("Hello!", CLIP)]])
    client, _ = _app(conch, [], [], curious=True, silence=0.05)
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        hello = socket.receive_json()
        _board_lists(socket, hello, ["self.audio_speaker.set_volume"])
        socket.send_json(LISTEN)
        shown, _ = _spoken_until_stop(socket)  # the next thing sent is speech
    assert all(m.get("type") != "mcp" for m in shown)


def _a_visit(conch: FakeConch, talks: list[list[str]], background=None) -> list[str]:
    """Wake the board and return every line it was spoken until it was hung
    up on for saying nothing more. ``talks``: what the player says each time
    the board listens to them, in order; after the last, nothing."""
    said: list[str] = []
    sessions = [FakeEars([(0, Heard(line, True)) for line in talk]) for talk in talks]
    client, _ = _app(
        conch, [], [], silence=0.2, sessions=sessions, background=background
    )
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        while True:
            message = socket.receive()
            if message["type"] == "websocket.close":
                break
            if message.get("text"):
                told = json.loads(message["text"])
                if told.get("type") == "tts" and told.get("text"):
                    said.append(told["text"])
    return said


def test_at_the_door_the_narrator_answers_picks_a_character_and_starts():
    conch = FakeConch(
        opening=[Spoken("Dawn.", CLIP)],
        door=[
            [Spoken("This is One. Who will you be?", CLIP)],
            [Spoken("The second, then.", CLIP), Picks("hero-2")],
            [Spoken("Here we go.", CLIP), Decides("play")],
        ],
    )
    said = _a_visit(conch, [["the second one", "play"]])
    assert said == [
        "This is One. Who will you be?",
        "The second, then.",
        "Here we go.",
        "Dawn.",
    ]
    at_the_door = [call for call in conch.calls if call.startswith("dm:")]
    # The pick is sent back with the next line, as the website does.
    assert at_the_door == ["dm:Hi:hero-1", "dm:the second one:hero-1", "dm:play:hero-2"]
    assert conch.played_as == ["hero-2"]


def test_going_back_from_the_door_returns_to_the_host():
    conch = FakeConch(
        host=[[Opens("adv-1")], [Spoken("What else, then?", CLIP)]],
        door=[[Spoken("Back you go.", CLIP), Decides("back")]],
    )
    assert _a_visit(conch, []) == ["Back you go.", "What else, then?"]
    assert not [c for c in conch.calls if c.startswith(("new_game", "opening"))]


def test_a_board_that_goes_quiet_at_the_door_is_hung_up_on_with_no_game():
    conch = FakeConch(door=[[Spoken("Ready when you are.", CLIP)]])
    assert _a_visit(conch, []) == ["Ready when you are."]
    assert not [c for c in conch.calls if c.startswith(("new_game", "opening"))]
    assert conch.calls.count("host:Hi") == 1


def test_a_new_game_is_started_over_a_saved_one_when_the_player_asks():
    conch = FakeConch(
        opening=[Spoken("Once.", CLIP)], saved="game-7", door=[[Decides("play")]]
    )
    client, _ = _app(conch, [], [])
    with client.websocket_connect("/device/ws", headers=KNOWN_BOARD) as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        _talk(socket)
        _spoken_until_stop(socket)
    assert "new_game:adv-1" in conch.calls
    assert "opening:game-9:some-voices" in conch.calls


def test_the_door_sounds_of_the_adventures_own_music_not_the_lobbys():
    conch = FakeConch(
        music=RAIN,
        host=[[Place("https://sounds.example/lobby.mp3"), Opens("adv-1")]],
        door=[[Place("https://sounds.example/lobby.mp3"), Spoken("Ready?", CLIP)]],
    )
    background = FakeBackground()
    assert _a_visit(conch, [], background) == ["Ready?"]
    assert background.asked == [RAIN]


def test_the_host_agreeing_to_build_opens_an_empty_space_and_says_the_idea_there():
    conch = FakeConch(
        opening=[Spoken("Nothing is here yet.", CLIP)],
        host=[[Spoken("Let us make it.", CLIP), Builds("a lighthouse")]],
        replies=[[Spoken("A lighthouse. Who lives there?", CLIP)]],
    )
    said = _a_visit(conch, [])
    assert said == [
        "Let us make it.",
        "Nothing is here yet.",
        "A lighthouse. Who lives there?",
    ]
    assert conch.calls[4:] == [
        "host:Hi",
        "empty_space",
        "new_game:adv-new",
        "opening:game-9:some-voices",
        "turn:a lighthouse",
        "listening_pass",
    ]
    assert conch.played_as == ["weaver-1"]


def test_a_reply_logs_how_long_it_took_to_sound_and_to_end(caplog):
    caplog.set_level("INFO")
    conch = FakeConch([Spoken("The door is shut.", CLIP), Spoken("Rain taps.", CLIP)])
    client, _ = _app(conch, [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
        socket.send_json(LISTEN)
        _spoken_until_stop(socket)
    assert "Reply: first sound after" in caplog.text
    assert "2 lines" in caplog.text


def test_the_board_leaving_is_logged_with_how_long_it_stayed(caplog):
    caplog.set_level("INFO")
    client, _ = _app(FakeConch(), [], [])
    with client.websocket_connect("/device/ws") as socket:
        socket.send_json(HELLO)
        socket.receive_json()
    assert "Board left after" in caplog.text
