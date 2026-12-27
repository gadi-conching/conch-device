"""What the device server asks the hosted Conch backend for.

- ``POST /api/phone/session`` signs a player in. With no number it is a guest:
  a new player each time, with no saved game.
- ``POST /api/stt/elevenlabs-token`` gives that player a single-use pass for
  one live speech-to-text session, so no speech key is kept here.
- ``GET /api/settings/global`` names the voices that are live on Conch.
- ``POST /api/dm/place`` finds the player's place in the lobby, where the
  host receives them; ``GET /api/dm/door/{adventure}`` is one adventure's
  door, where the narrator answers about it.
- ``POST /api/adventures/cj/start`` opens an empty space to build a new
  adventure in.
- ``POST /api/adventure-states`` starts a game.
- ``POST /api/adventures/logic/stream`` plays one step of it and streams the
  reply: each sentence's text, then its sound as MP3. A plain action can come
  as the name of a short sound instead.
"""

import base64
import binascii
import json
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, replace
from typing import Any

import httpx

_TIMEOUT = httpx.Timeout(60, connect=10)
# How long the voice setting read from Conch is trusted before it is read
# again. A change made on Conch reaches the boards within this time.
_VOICE_SETTING_SECONDS = 300


class ConchError(RuntimeError):
    """Conch refused a request or answered without what was asked for."""


@dataclass(frozen=True)
class Place:
    """Where the game now is: the address of the place's sound, or None for a
    place that is silent."""

    sound_url: str | None


# The messages of a reply that say what the place sounds like.
_TELLS_THE_PLACE = ("ambient", "sentence", "state")


def _place(data: dict[str, Any]) -> Place:
    url = data.get("ambient_url")
    # Only "ambient" and "state" say whether to play; a sentence just does.
    playing = data.get("ambient_action", "play") == "play"
    return Place(url if isinstance(url, str) and url and playing else None)


@dataclass(frozen=True)
class Guest:
    access_token: str
    # The adventures this player is offered, in Conch's order.
    adventure_ids: tuple[str, ...]
    # The games a board that said who it is left unfinished, as pairs of
    # adventure and game, one for an adventure. A guest has none.
    saved: tuple[tuple[str, str], ...] = ()

    def saved_in(self, adventure_id: str) -> str | None:
        """The game this player left unfinished in the adventure, if any."""
        return dict(self.saved).get(adventure_id)


@dataclass(frozen=True)
class Spoken:
    """One piece of a reply: its words and the same words as MP3 sound."""

    text: str
    mp3: bytes


@dataclass(frozen=True)
class Starting:
    """A reply is on its way: its first words are known, their sound is not
    made yet. Time to tell the board it is about to be spoken to."""


@dataclass(frozen=True)
class Effect:
    """A short sound in place of a spoken line, for a plain action on
    ``count`` things. ``kind`` is Conch's name for the sound."""

    kind: str
    count: int = 1


@dataclass(frozen=True)
class Opens:
    """The host opened an adventure for the player: time to play it."""

    adventure_id: str


@dataclass(frozen=True)
class Builds:
    """The host agreed to build a new adventure with the player: time to
    open an empty space. ``idea`` is what the player said they want."""

    idea: str


@dataclass(frozen=True)
class Picks:
    """At an adventure's door the narrator picked who the player will be."""

    character_id: str


@dataclass(frozen=True)
class Decides:
    """At an adventure's door the narrator did what the player asked:
    ``play`` a new game, ``continue`` the one left there, or go ``back`` to
    the host."""

    action: str


# What can be decided at a door. Anything else Conch sends decides nothing.
_AT_A_DOOR = ("play", "continue", "back")


@dataclass(frozen=True)
class Door:
    """One adventure's door. ``view`` is what the narrator answers from
    there, as Conch gave it; ``save_id`` the game the player left in it;
    ``music`` its own opening music; ``picked`` who the player will be."""

    adventure_id: str
    view: dict[str, Any]
    save_id: str | None
    music: str | None
    picked: str | None

    def picking(self, character_id: str) -> "Door":
        return replace(self, picked=character_id)

    def shown(self) -> dict[str, Any]:
        """What goes with each line said at this door."""
        return {**self.view, "picked_id": self.picked}


@dataclass(frozen=True)
class Space:
    """A new adventure that is only an empty space, and the character its
    maker is in it."""

    adventure_id: str
    character_id: str


@dataclass(frozen=True)
class Unfinished:
    """The player stopped mid-sentence. Conch did nothing with the words:
    say them again in front of whatever the player says next."""

    text: str


@dataclass(frozen=True)
class Ended:
    """The adventure is over."""


Part = (
    Starting
    | Spoken
    | Effect
    | Opens
    | Builds
    | Picks
    | Decides
    | Unfinished
    | Ended
    | Place
)


def _guided(data: dict[str, Any]) -> list[Part]:
    """What a guide's answer asks for besides its words: the host opens an
    adventure or agrees to build one; at a door the narrator picks a
    character, then starts, carries on or goes back."""
    asked: list[Part] = []
    opened = data.get("open")
    if isinstance(opened, dict) and isinstance(opened.get("id"), str):
        asked.append(Opens(opened["id"]))
    if data.get("start") is True:
        idea = data.get("idea")
        asked.append(Builds(idea.strip() if isinstance(idea, str) else ""))
    if isinstance(data.get("character"), str) and data["character"]:
        asked.append(Picks(data["character"]))
    if data.get("action") in _AT_A_DOOR:
        asked.append(Decides(data["action"]))
    return asked


class Conch:
    def __init__(
        self,
        client: httpx.AsyncClient,
        secret: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._secret = secret
        self._clock = clock
        # The voice setting and when it was read: it is the same for every
        # player and changes rarely, so it is not asked for on every wake.
        self._voices: tuple[str, float] | None = None

    @classmethod
    def at(cls, url: str, secret: str) -> "Conch":
        return cls(httpx.AsyncClient(base_url=url, timeout=_TIMEOUT), secret)

    async def sign_in(self, board: str | None = None) -> Guest:
        """Sign a player in. With a board's code it is the same player every
        time, with a game to come back to; without one, a new guest."""
        answer = await self._ask(
            "sign-in",
            "POST",
            "/api/phone/session",
            json={"device": board} if board else {"number": None},
            headers={"X-Phone-Secret": self._secret},
        )
        adventures = answer.get("adventures") if isinstance(answer, dict) else None
        ids = tuple(
            adventure["id"]
            for adventure in adventures or []
            if isinstance(adventure, dict) and isinstance(adventure.get("id"), str)
        )
        games = answer.get("saved_games") if isinstance(answer, dict) else None
        latest: dict[str, str] = {}
        for game in games or []:  # newest first: an adventure's first is kept
            if not isinstance(game, dict):
                continue
            adventure, save = game.get("adventure_id"), game.get("id")
            if isinstance(adventure, str) and isinstance(save, str):
                latest.setdefault(adventure, save)
        return Guest(
            _field(answer, "access_token", "sign-in"), ids, tuple(latest.items())
        )

    async def lobby(self, guest: Guest) -> str:
        """The player's own save in the lobby, where the host receives them.
        A line said there is answered by her, on the same stream as a game."""
        answer = await self._ask("lobby", "POST", "/api/dm/place", headers=_as(guest))
        return _field(answer, "adventure_state_id", "lobby")

    async def take(self, guest: Guest, save_id: str) -> None:
        """Make this sign-in the one playing a save. Conch lets one sign-in
        at a time play a save, and every time a board connects it signs in
        anew: without this, a save an earlier connection played is refused."""
        await self._ask(
            "take the save",
            "POST",
            f"/api/adventure-states/{save_id}/play-claim",
            headers=_as(guest),
        )

    async def listening_pass(self, guest: Guest) -> str:
        answer = await self._ask(
            "listening pass", "POST", "/api/stt/elevenlabs-token", headers=_as(guest)
        )
        return _field(answer, "token", "listening pass")

    async def voice_provider(self, guest: Guest) -> str:
        """The voices Conch speaks with today. A player signed in this way is
        on a plan with voice, so it is the plan-with-voice setting."""
        now = self._clock()
        if self._voices and now - self._voices[1] < _VOICE_SETTING_SECONDS:
            return self._voices[0]
        answer = await self._ask(
            "voice settings", "GET", "/api/settings/global", headers=_as(guest)
        )
        voices = _field(answer, "tts_provider_paid", "voice settings")
        self._voices = (voices, now)
        return voices

    async def door(self, guest: Guest, adventure_id: str) -> Door:
        """An adventure's door: what the narrator answers from there. The
        first character is the one picked until the player asks for another,
        as on the website."""
        answer = await self._ask(
            "door", "GET", f"/api/dm/door/{adventure_id}", headers=_as(guest)
        )
        view = answer.get("view") if isinstance(answer, dict) else None
        if not isinstance(view, dict):
            raise ConchError("door: Conch's answer had no view")
        characters = view.get("characters")
        first = characters[0] if isinstance(characters, list) and characters else None
        picked = first.get("id") if isinstance(first, dict) else None
        save, music = answer.get("save_id"), answer.get("music")
        return Door(
            adventure_id,
            view,
            save if isinstance(save, str) and save else None,
            music if isinstance(music, str) and music else None,
            picked if isinstance(picked, str) else None,
        )

    async def empty_space(self, guest: Guest) -> Space:
        """A new adventure of the player's own with nothing in it yet, to
        build by talking with the host."""
        answer = await self._ask(
            "empty space",
            "POST",
            "/api/adventures/cj/start",
            json={},
            headers=_as(guest),
        )
        return Space(
            _field(answer, "adventure_id", "empty space"),
            _field(answer, "character_id", "empty space"),
        )

    async def new_game(
        self, guest: Guest, adventure_id: str, character_id: str | None = None
    ) -> str:
        """Start a game, as ``character_id`` when one was picked. Conch keeps
        one game for a player in an adventure: a new one replaces the old."""
        asked = {"adventure_id": adventure_id}
        if character_id:
            asked = {**asked, "character_id": character_id}
        answer = await self._ask(
            "new game", "POST", "/api/adventure-states", json=asked, headers=_as(guest)
        )
        return _field(answer, "id", "new game")

    def opening(
        self, guest: Guest, game_id: str, voice_provider: str, resumed: bool = False
    ) -> AsyncIterator[Part]:
        """The first lines of a game: its opening, or for a saved game a
        short reminder of where the player stopped."""
        kind = "RESUME_ADVENTURE" if resumed else "START_ADVENTURE"
        return self._reply(
            "opening",
            guest,
            game_id,
            voice_provider,
            {"request_type": kind, "engine_prologue": True},
        )

    def turn(
        self,
        guest: Guest,
        game_id: str,
        voice_provider: str,
        text: str,
        view: dict[str, Any] | None = None,
    ) -> AsyncIterator[Part]:
        """Play what the player said out loud. ``view``: the line is said at
        an adventure's door (``Door.shown``), so the narrator answers it."""
        body: dict[str, Any] = {"text": text, "voice_input": True}
        if view is not None:
            body = {**body, "guide_view": view}
        return self._reply("turn", guest, game_id, voice_provider, body)

    async def _reply(
        self,
        step: str,
        guest: Guest,
        game_id: str,
        voice_provider: str,
        body: dict[str, Any],
    ) -> AsyncIterator[Part]:
        request = {
            "adventure_state_id": game_id,
            "message_id": uuid.uuid4().hex,
            "client": "device",
            "providers": {"tts": voice_provider, "stt": "elevenlabs"},
            "server_handoff": True,
            **body,
        }
        texts: dict[int, str] = {}
        try:
            async with self._client.stream(
                "POST",
                "/api/adventures/logic/stream",
                json=request,
                headers=_as(guest),
            ) as response:
                if response.status_code != 200:
                    raise ConchError(f"{step}: Conch answered {response.status_code}")
                async for name, data in _events(response.aiter_lines()):
                    if name in _TELLS_THE_PLACE and "ambient_url" in data:
                        yield _place(data)
                    if name == "sentence" and isinstance(data.get("index"), int):
                        if not texts:
                            yield Starting()
                        texts[data["index"]] = str(data.get("text") or "").strip()
                    elif name == "audio":
                        spoken = await self._spoken(step, data, texts)
                        if spoken:
                            yield spoken
                    elif name == "sfx" and isinstance(data.get("kind"), str):
                        count = data.get("count")
                        yield Effect(
                            data["kind"], count if isinstance(count, int) else 1
                        )
                    elif name == "guide":
                        for asked in _guided(data):
                            yield asked
                    elif name == "incomplete_input":
                        yield Unfinished(str(data.get("text") or "").strip())
                    elif name == "state" and data.get("is_completed"):
                        yield Ended()
                    elif name == "error":
                        reason = data.get("code") or data.get("message") or "no details"
                        raise ConchError(f"{step}: Conch refused it ({reason})")
        except httpx.HTTPError as error:
            raise ConchError(
                f"{step}: lost Conch mid-reply ({type(error).__name__})"
            ) from error

    async def _spoken(
        self, step: str, data: dict[str, Any], texts: dict[int, str]
    ) -> Spoken | None:
        """The clip an ``audio`` event carries, with the words it speaks.

        None for a piece of a clip still arriving (never asked for here) and
        for a sentence Conch could not voice.
        """
        first = data.get("sentence_index")
        if not data.get("final") or not isinstance(first, int):
            return None
        if isinstance(data.get("data"), str):
            try:
                mp3 = base64.b64decode(data["data"], validate=True)
            except binascii.Error as error:
                raise ConchError(f"{step}: a clip was not readable") from error
        elif isinstance(data.get("url"), str):
            mp3 = await self._fetch(step, data["url"])
        else:
            return None
        last = (
            data.get("last_index") if isinstance(data.get("last_index"), int) else first
        )
        words = " ".join(texts[n] for n in range(first, last + 1) if texts.get(n))
        return Spoken(words, mp3)

    async def _fetch(self, step: str, url: str) -> bytes:
        """A recorded clip, kept as a file. Asked without the player's token."""
        try:
            response = await self._client.get(url)
        except httpx.HTTPError as error:
            raise ConchError(
                f"{step}: could not fetch a clip ({type(error).__name__})"
            ) from error
        if response.status_code != 200:
            raise ConchError(f"{step}: a clip answered {response.status_code}")
        return response.content

    async def _ask(self, step: str, method: str, path: str, **request: Any) -> Any:
        try:
            response = await self._client.request(method, path, **request)
        except httpx.HTTPError as error:
            raise ConchError(
                f"{step}: could not reach Conch ({type(error).__name__})"
            ) from error
        if response.status_code != 200:
            raise ConchError(f"{step}: Conch answered {response.status_code}")
        try:
            return response.json()
        except ValueError as error:
            raise ConchError(f"{step}: Conch's answer was not JSON") from error


async def _events(
    lines: AsyncIterator[str],
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """Server-sent events as (name, data). Data that is not an object is skipped."""
    name = ""
    async for line in lines:
        if line.startswith("event:"):
            name = line.removeprefix("event:").strip()
        elif line.startswith("data:") and name:
            try:
                data = json.loads(line.removeprefix("data:"))
            except json.JSONDecodeError:
                data = None
            if isinstance(data, dict):
                yield name, data
            name = ""


def _as(guest: Guest) -> dict[str, str]:
    return {"Authorization": f"Bearer {guest.access_token}"}


def _field(answer: Any, name: str, step: str) -> str:
    value = answer.get(name) if isinstance(answer, dict) else None
    if not isinstance(value, str) or not value:
        raise ConchError(f"{step}: Conch's answer had no {name}")
    return value
