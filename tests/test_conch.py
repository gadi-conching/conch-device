import base64
import json

import httpx
import pytest

from conch_device.conch import (
    Builds,
    Conch,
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
    Starting,
    Unfinished,
)

GUEST = Guest("player-token", ("adv-1", "adv-2"))


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url="https://conch.example", transport=httpx.MockTransport(handler)
    )


def _conch(handler) -> Conch:
    return Conch(_client(handler), "the-secret")


def _events(*events: tuple[str, dict]) -> str:
    return "".join(
        f"event: {name}\ndata: {json.dumps(data)}\n\n" for name, data in events
    )


def _sound(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


async def test_a_guest_is_signed_in_with_no_number():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "access_token": "player-token",
                "adventures": [{"id": "adv-1"}, {"id": "adv-2"}],
                "saved_game": None,
            },
        )

    assert await _conch(handler).sign_in() == GUEST
    assert seen[0].url.path == "/api/phone/session"
    assert json.loads(seen[0].content) == {"number": None}
    assert seen[0].headers["x-phone-secret"] == "the-secret"


async def test_a_listening_pass_is_asked_as_the_player():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"token": "one-time-pass"})

    assert await _conch(handler).listening_pass(GUEST) == "one-time-pass"
    assert seen[0].url.path == "/api/stt/elevenlabs-token"
    assert seen[0].headers["authorization"] == "Bearer player-token"
    assert "x-phone-secret" not in seen[0].headers


async def test_the_voice_provider_is_the_one_live_on_conch():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"tts_provider_paid": "some-voices", "tts_provider_free": "none"}
        )

    assert await _conch(handler).voice_provider(GUEST) == "some-voices"
    assert (seen[0].method, seen[0].url.path) == ("GET", "/api/settings/global")
    assert seen[0].headers["authorization"] == "Bearer player-token"


async def test_a_new_game_is_started_in_an_adventure():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "game-9"})

    assert await _conch(handler).new_game(GUEST, "adv-1") == "game-9"
    assert seen[0].url.path == "/api/adventure-states"
    assert json.loads(seen[0].content) == {"adventure_id": "adv-1"}


async def test_the_opening_comes_as_spoken_lines_in_order():
    seen: list[httpx.Request] = []
    stream = _events(
        ("sentence", {"text": "The door is shut.", "index": 0}),
        ("sentence", {"text": "Rain taps the glass.", "index": 1}),
        ("sentence", {"text": "A clock ticks.", "index": 2}),
        ("audio", {"data": _sound(b"one"), "sentence_index": 0, "final": True}),
        # One recorded clip that covers two sentences, given as a link.
        (
            "audio",
            {
                "url": "https://files.example/clip.mp3",
                "sentence_index": 1,
                "last_index": 2,
                "final": True,
            },
        ),
        ("state", {"updated_state": {}}),
        ("done", {}),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.host == "files.example":
            return httpx.Response(200, content=b"two-three")
        return httpx.Response(200, text=stream)

    lines = [
        line async for line in _conch(handler).opening(GUEST, "game-9", "some-voices")
    ]

    assert lines == [
        Starting(),  # as soon as the first words are known, before any sound
        Spoken("The door is shut.", b"one"),
        Spoken("Rain taps the glass. A clock ticks.", b"two-three"),
    ]
    body = json.loads(seen[0].content)
    assert seen[0].url.path == "/api/adventures/logic/stream"
    assert body["adventure_state_id"] == "game-9"
    assert body["request_type"] == "START_ADVENTURE"
    assert body["providers"]["tts"] == "some-voices"
    assert "voiced_by_client" not in body  # Conch does the speaking
    assert "authorization" not in seen[1].headers  # the file host gets no player token


async def test_a_turn_sends_the_spoken_words_and_streams_the_reply():
    seen: list[httpx.Request] = []
    stream = _events(
        ("sentence", {"text": "It creaks open.", "index": 0}),
        ("audio", {"data": _sound(b"creak"), "sentence_index": 0, "final": True}),
        ("state", {"updated_state": {}, "is_completed": True}),
        ("done", {}),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=stream)

    conch = _conch(handler)
    parts = [
        part
        async for part in conch.turn(GUEST, "game-9", "some-voices", "open the door")
    ]

    assert parts == [Starting(), Spoken("It creaks open.", b"creak"), Ended()]
    body = json.loads(seen[0].content)
    assert body["text"] == "open the door"
    assert body["voice_input"] is True
    assert "request_type" not in body


async def test_a_plain_action_comes_as_a_sound_in_place_of_a_line():
    stream = _events(
        ("sfx", {"kind": "pickup", "count": 2}), ("sfx", {"kind": "drop"}), ("done", {})
    )
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    parts = [part async for part in conch.turn(GUEST, "g", "v", "take both")]
    assert parts == [Effect("pickup", 2), Effect("drop", 1)]


async def test_the_sound_of_the_place_is_told_however_conch_sends_it():
    stream = _events(
        ("ambient", {"ambient_action": "play", "ambient_url": "https://s/hall.mp3"}),
        ("sentence", {"text": "On.", "index": 0, "ambient_url": "https://s/yard.mp3"}),
        ("state", {"ambient_url": "https://s/yard.mp3", "ambient_action": "play"}),
        ("done", {}),
    )
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    parts = [part async for part in conch.turn(GUEST, "g", "v", "go on")]
    assert parts == [
        Place("https://s/hall.mp3"),
        Place("https://s/yard.mp3"),
        Starting(),
        Place("https://s/yard.mp3"),
    ]


async def test_a_place_with_no_sound_is_told_as_silent():
    stream = _events(("state", {"ambient_url": None, "ambient_action": None}))
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    parts = [part async for part in conch.turn(GUEST, "g", "v", "go on")]
    assert parts == [Place(None)]


async def test_a_reply_that_says_nothing_of_the_place_leaves_it_be():
    stream = _events(("state", {"updated_state": {}}), ("done", {}))
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    assert [part async for part in conch.turn(GUEST, "g", "v", "wait")] == []


async def test_a_sentence_the_player_did_not_finish_is_handed_back():
    stream = _events(("incomplete_input", {"text": "open the"}), ("done", {}))
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    parts = [part async for part in conch.turn(GUEST, "g", "v", "open the")]
    assert parts == [Unfinished("open the")]


async def test_a_part_of_a_clip_and_a_clip_with_no_sound_are_skipped():
    stream = _events(
        ("sentence", {"text": "Hello.", "index": 0}),
        ("audio", {"data": _sound(b"part"), "sentence_index": 0, "final": False}),
        ("audio", {"sentence_index": 0, "final": True}),
    )
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    assert [line async for line in conch.opening(GUEST, "g", "v")] == [Starting()]


async def test_an_error_in_the_stream_is_raised():
    stream = _events(("error", {"message": "Not today", "code": "USAGE_LIMIT"}))
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    with pytest.raises(ConchError, match="USAGE_LIMIT"):
        [line async for line in conch.opening(GUEST, "g", "v")]


@pytest.mark.parametrize(
    "call", ["sign_in", "listening_pass", "new_game", "voice_provider", "opening"]
)
async def test_a_refusal_says_which_step_and_which_status(call):
    conch = _conch(lambda request: httpx.Response(403, json={"detail": "no"}))

    async def run() -> None:
        if call == "sign_in":
            await conch.sign_in()
        elif call == "listening_pass":
            await conch.listening_pass(GUEST)
        elif call == "new_game":
            await conch.new_game(GUEST, "adv-1")
        elif call == "voice_provider":
            await conch.voice_provider(GUEST)
        else:
            [line async for line in conch.opening(GUEST, "g", "v")]

    with pytest.raises(ConchError, match="403") as error:
        await run()
    assert "the-secret" not in str(error.value)
    assert "player-token" not in str(error.value)


async def test_an_answer_without_the_token_is_an_error():
    conch = _conch(lambda request: httpx.Response(200, json={}))
    with pytest.raises(ConchError):
        await conch.sign_in()


async def test_a_board_with_its_own_code_signs_in_as_itself_and_finds_its_game():
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"device": "c" * 64}
        return httpx.Response(
            200,
            json={
                "access_token": "tok",
                "adventures": [{"id": "adv-1"}],
                # Newest first: an adventure's latest game is the one kept.
                "saved_games": [
                    {"id": "game-7", "adventure_id": "adv-1"},
                    {"id": "game-3", "adventure_id": "adv-far"},
                    {"id": "game-1", "adventure_id": "adv-1"},
                    {"id": 5},
                ],
            },
        )

    player = await _conch(handler).sign_in("c" * 64)
    assert player == Guest(
        "tok", ("adv-1",), saved=(("adv-1", "game-7"), ("adv-far", "game-3"))
    )
    assert player.saved_in("adv-far") == "game-3"
    assert player.saved_in("adv-new") is None


async def test_a_saved_game_is_picked_up_not_started_again():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, text=_events(("done", {})))

    conch = _conch(handler)
    [part async for part in conch.opening(GUEST, "g", "v", resumed=True)]
    [part async for part in conch.opening(GUEST, "g", "v")]
    assert [body["request_type"] for body in seen] == [
        "RESUME_ADVENTURE",
        "START_ADVENTURE",
    ]


async def test_the_lobby_is_a_save_of_the_players_own():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/dm/place"
        assert request.headers["authorization"] == "Bearer player-token"
        return httpx.Response(200, json={"adventure_state_id": "lobby-1"})

    assert await _conch(handler).lobby(GUEST) == "lobby-1"


async def test_the_host_opening_an_adventure_comes_after_her_words():
    stream = _events(
        ("sentence", {"text": "Here we go.", "index": 0}),
        ("audio", {"data": _sound(b"go"), "sentence_index": 0, "final": True}),
        (
            "guide",
            {"cards": [], "open": {"id": "adv-2", "title": "Two"}, "music": None},
        ),
        ("done", {}),
    )
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    parts = [part async for part in conch.turn(GUEST, "lobby-1", "v", "the second")]
    assert parts == [Starting(), Spoken("Here we go.", b"go"), Opens("adv-2")]


async def test_a_host_answer_that_opens_nothing_is_only_words():
    stream = _events(
        ("guide", {"cards": [{"id": "adv-1"}], "open": None}), ("done", {})
    )
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    assert [p async for p in conch.turn(GUEST, "lobby-1", "v", "what is there")] == []


async def test_a_save_is_taken_for_this_sign_in():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(f"{request.method} {request.url.path}")
        assert request.headers["authorization"] == "Bearer player-token"
        return httpx.Response(200, json={"claimed": True})

    await _conch(handler).take(GUEST, "save-1")
    assert seen == ["POST /api/adventure-states/save-1/play-claim"]


async def test_a_save_that_cannot_be_taken_is_an_error():
    conch = _conch(lambda request: httpx.Response(404, json={"detail": "nope"}))
    with pytest.raises(ConchError, match="take"):
        await conch.take(GUEST, "save-1")


async def test_the_voice_setting_is_remembered_for_a_while():
    asked = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal asked
        asked += 1
        return httpx.Response(200, json={"tts_provider_paid": f"voices-{asked}"})

    now = 1000.0
    conch = Conch(_client(handler), "s", clock=lambda: now)
    assert await conch.voice_provider(GUEST) == "voices-1"
    now += 60
    assert await conch.voice_provider(GUEST) == "voices-1"  # no second request
    now += 600
    assert await conch.voice_provider(GUEST) == "voices-2"  # looked up afresh


VIEW = {
    "title": "A Quiet Harbour",
    "pitch": "Something is wrong with the tide.",
    "info": "About 25 min",
    "has_save": True,
    "characters": [
        {"id": "b1", "name": "First", "about": "Keeps the light."},
        {"id": "b2", "name": "Second", "about": ""},
    ],
}


async def test_the_door_of_an_adventure_is_asked_as_the_player():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"view": VIEW, "save_id": "save-7", "music": "https://x/sea.mp3"}
        )

    door = await _conch(handler).door(GUEST, "adv-1")
    assert seen[0].method == "GET" and seen[0].url.path == "/api/dm/door/adv-1"
    assert seen[0].headers["authorization"] == "Bearer player-token"
    assert door == Door("adv-1", VIEW, "save-7", "https://x/sea.mp3", "b1")
    # What is sent with each line said there: the door, and who is picked.
    assert door.shown() == {**VIEW, "picked_id": "b1"}
    assert door.picking("b2").shown()["picked_id"] == "b2"
    assert door.picked == "b1"  # the first door is not changed


async def test_a_door_with_no_characters_picks_nobody():
    answer = {"view": {**VIEW, "characters": []}, "save_id": None, "music": None}
    door = await _conch(lambda request: httpx.Response(200, json=answer)).door(
        GUEST, "adv-1"
    )
    assert door.picked is None and door.save_id is None and door.music is None


async def test_a_door_that_does_not_open_is_an_error():
    conch = _conch(lambda request: httpx.Response(404, json={"detail": "nope"}))
    with pytest.raises(ConchError, match="door"):
        await conch.door(GUEST, "adv-1")


async def test_a_line_said_at_a_door_carries_the_door():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, text=_events(("done", {})))

    conch = _conch(handler)
    view = {**VIEW, "picked_id": "b1"}
    [p async for p in conch.turn(GUEST, "lobby-1", "v", "who is she", view)]
    [p async for p in conch.turn(GUEST, "lobby-1", "v", "hello")]
    assert seen[0]["guide_view"] == view
    assert "guide_view" not in seen[1]


async def test_what_is_decided_at_the_door_comes_after_the_words():
    stream = _events(
        ("sentence", {"text": "Second it is.", "index": 0}),
        ("audio", {"data": _sound(b"ok"), "sentence_index": 0, "final": True}),
        ("guide", {"cards": [], "open": None, "character": "b2", "action": "play"}),
        ("done", {}),
    )
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    parts = [part async for part in conch.turn(GUEST, "lobby-1", "v", "second, go")]
    assert parts == [
        Starting(),
        Spoken("Second it is.", b"ok"),
        Picks("b2"),
        Decides("play"),
    ]


async def test_an_action_conch_does_not_have_at_a_door_decides_nothing():
    stream = _events(("guide", {"action": "dance", "character": None}), ("done", {}))
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    assert [p async for p in conch.turn(GUEST, "lobby-1", "v", "dance")] == []


async def test_the_host_agreeing_to_build_comes_with_the_idea():
    stream = _events(
        ("guide", {"cards": [], "open": None, "start": True, "idea": "a lighthouse"}),
        ("done", {}),
    )
    conch = _conch(lambda request: httpx.Response(200, text=stream))
    parts = [part async for part in conch.turn(GUEST, "lobby-1", "v", "let us build")]
    assert parts == [Builds("a lighthouse")]


async def test_an_empty_space_is_opened_for_a_new_adventure():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200, json={"adventure_id": "adv-new", "slug": "x", "character_id": "me"}
        )

    assert await _conch(handler).empty_space(GUEST) == Space("adv-new", "me")
    assert seen[0].method == "POST" and seen[0].url.path == "/api/adventures/cj/start"
    assert seen[0].headers["authorization"] == "Bearer player-token"


async def test_a_new_game_can_be_started_as_a_chosen_character():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "game-1"})

    conch = _conch(handler)
    await conch.new_game(GUEST, "adv-1", "b2")
    await conch.new_game(GUEST, "adv-1")
    assert seen == [
        {"adventure_id": "adv-1", "character_id": "b2"},
        {"adventure_id": "adv-1"},
    ]
