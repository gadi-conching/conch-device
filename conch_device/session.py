"""One board, from waking up to hanging up.

The same visit as on the website. The first time the board listens, the
host receives the player in the lobby. She opens an adventure, or agrees to
build a new one with them. At an adventure's door the narrator answers about
it, picks who the player will be, and starts it. When the adventure ends the
host receives the player again. Each line the player says is played, and the
reply is spoken back.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from conch_device.background import BackgroundError
from conch_device.board import (
    DARK,
    FIRST_DO_ID,
    FRAME_MS,
    SET_BRIGHTNESS,
    SET_THEME,
    SET_VOLUME,
    STATUS,
    abilities,
    ask_abilities,
    ask_who,
    do,
    done,
    is_abort,
    notice,
    player_said,
    sentence,
    server_hello,
    speaking,
    starts_listening,
)
from conch_device.commands import Command, Report, command
from conch_device.conch import (
    Builds,
    ConchError,
    Decides,
    Door,
    Effect,
    Ended,
    Guest,
    Opens,
    Part,
    Picks,
    Place,
    Space,
    Spoken,
    Starting,
    Unfinished,
)
from conch_device.effects import EffectError
from conch_device.hearing import Heard, HearingError
from conch_device.pacing import LEAD_SECONDS, STARTUP_SECONDS, Pacer
from conch_device.sound import OpusToPcm
from conch_device.voice import OUT_RATE, VoiceError, mp3_to_packets, spoken_over

_INTRO = Effect("intro", 1)

logger = logging.getLogger(__name__)
_TRY_AGAIN_LATER = 1013
_HELLO = "Hi"
_NOTICE_SECONDS = 4
# How loud a place sounds under a voice, as a share of its own loudness.
# Conch's own players play it at a quarter between lines and a twentieth
# under a voice. The board only ever plays it under a voice, so it sits
# between the two here. Chosen without hearing it: to be set by ear.
PLACE_UNDER_VOICE = 0.15
_SHOWN_SECONDS = 2
# How long the board gets to answer when asked to do something.
BOARD_ANSWER_SECONDS = 3.0
_NO_ANSWER = "The board did not answer."
_FULL = 100
# Where each level sits in the board's own report, and what sets it.
_PART = {"volume": "audio_speaker", "brightness": "screen"}
_KEY = {"volume": "volume", "brightness": "brightness"}
_SETTER = {"volume": SET_VOLUME, "brightness": SET_BRIGHTNESS}


class BoardSilent(RuntimeError):
    """The board did not do what it was asked: no answer, a refusal, or an
    answer that could not be read."""


def _report(status: dict[str, Any]) -> str:
    """The board's own report as a line for its screen."""
    parts: list[str] = []
    battery = status.get("battery")
    if isinstance(battery, dict) and isinstance(battery.get("level"), int):
        charging = ", charging" if battery.get("charging") else ""
        parts.append(f"Battery {battery['level']}%{charging}.")
    for what in ("volume", "brightness"):
        level = (status.get(_PART[what]) or {}).get(_KEY[what])
        if isinstance(level, int):
            parts.append(f"{what.capitalize()} {level}.")
    return " ".join(parts) or _NO_ANSWER


_WENT_WRONG = "Something went wrong. Please try again later."
_CANNOT_LISTEN = "I can't listen right now. Please try again later."


class Link(Protocol):
    """The open socket to the board."""

    async def send_json(self, data: Any) -> None: ...

    async def send_bytes(self, data: bytes) -> None: ...

    async def close(self, code: int = 1000) -> None: ...


class Game(Protocol):
    """What the session needs from Conch."""

    async def sign_in(self, board: str | None = None) -> Guest: ...

    async def listening_pass(self, guest: Guest) -> str: ...

    async def voice_provider(self, guest: Guest) -> str: ...

    async def lobby(self, guest: Guest) -> str: ...

    async def take(self, guest: Guest, save_id: str) -> None: ...

    async def door(self, guest: Guest, adventure_id: str) -> Door: ...

    async def empty_space(self, guest: Guest) -> Space: ...

    async def new_game(
        self, guest: Guest, adventure_id: str, character_id: str | None = None
    ) -> str: ...

    def opening(
        self, guest: Guest, game_id: str, voice_provider: str, resumed: bool = False
    ) -> AsyncIterator[Part]: ...

    def turn(
        self,
        guest: Guest,
        game_id: str,
        voice_provider: str,
        text: str,
        view: dict[str, Any] | None = None,
    ) -> AsyncIterator[Part]: ...


class Sounds(Protocol):
    async def packets(self, kind: str, count: int) -> tuple[bytes, ...] | None: ...


class Beds(Protocol):
    """The sounds of places, ready to go under a voice."""

    async def bed(self, url: str) -> bytes: ...


class Listener(Protocol):
    async def hear(self, pcm: bytes) -> None: ...

    def lines(self) -> AsyncIterator[Heard]: ...

    async def close(self) -> None: ...


OpenEars = Callable[[str], Awaitable[Listener]]
Sleep = Callable[[float], Awaitable[None]]


@dataclass(frozen=True)
class Ready:
    """What a talk needs before the first word: who plays, in which voices,
    and their place in the lobby."""

    guest: Guest
    voices: str
    lobby: str


class BoardSession:
    def __init__(
        self,
        link: Link,
        conch: Game,
        effects: Sounds,
        open_ears: OpenEars,
        silence_seconds: float,
        sleep: Sleep = asyncio.sleep,
        *,
        board: str | None = None,
        curious: bool = True,
        board_answer_seconds: float = BOARD_ANSWER_SECONDS,
        background: Beds | None = None,
    ) -> None:
        # The sound of the place the game is in, and how far into it the
        # last spoken line got: the next line takes it up from there.
        self._background = background
        self._place_sound: str | None = None
        self._bed_at = 0
        self._board_answer_seconds = board_answer_seconds
        # What the board was asked to do and has not answered yet.
        self._asked: dict[int, asyncio.Future[str | None]] = {}
        self._next_ask = FIRST_DO_ID
        self._dark_ask: int | None = None
        # Whether to ask the board what it can do, for the log.
        self._curious = curious
        self._board = board
        self._link = link
        self._conch = conch
        self._effects = effects
        self._open_ears = open_ears
        self._silence_seconds = silence_seconds
        self._sleep = sleep
        self._id = uuid.uuid4().hex
        self._unpack = OpusToPcm()
        self._pacer = Pacer(LEAD_SECONDS, FRAME_MS / 1000)
        self._getting_ready: asyncio.Task[Ready] | None = None
        self._ears: Listener | None = None
        self._work: asyncio.Task[None] | None = None
        self._talking = False
        self._talking_since = 0.0
        self._hushed = False
        # What the host asked for in her last answer: an adventure to open,
        # or one to build.
        self._next: Opens | Builds | None = None
        # The door the player stands at, and what was decided there.
        self._door: Door | None = None
        self._decided: str | None = None

    async def start(self) -> None:
        """Answer the board at once, and get ready for the talk meanwhile:
        the board shows nothing until it is answered, and signing in takes
        longer than a player should have to wait for a sign of life."""
        await self._link.send_json(server_hello(self._id, OUT_RATE))
        self._getting_ready = asyncio.create_task(self._get_ready())
        if self._curious:
            await self._link.send_json(ask_who(self._id))
            await self._link.send_json(ask_abilities(self._id))

    async def ready(self) -> Ready:
        """What was got ready since the board connected. Raises what went
        wrong doing it."""
        assert self._getting_ready is not None, "start() comes first"
        return await self._getting_ready

    async def _get_ready(self) -> Ready:
        guest = await self._conch.sign_in(self._board)
        # Side by side: neither needs the other, and each is a trip to Conch.
        voices, lobby = await asyncio.gather(
            self._conch.voice_provider(guest), self._taken_lobby(guest)
        )
        return Ready(guest, voices, lobby)

    async def _taken_lobby(self, guest: Guest) -> str:
        lobby = await self._conch.lobby(guest)
        await self._conch.take(guest, lobby)
        return lobby

    async def on_text(self, text: str | None) -> None:
        can_do = abilities(text)
        if can_do is not None:
            names, more = can_do
            for name in names:
                logger.info("The board can: %s", name)
            if any(name.split(":")[0] == SET_THEME for name in names):
                await self._go_dark()
            if more:
                await self._link.send_json(ask_abilities(self._id, more))
            return
        answered = done(text)
        if answered is not None and answered[0] == self._dark_ask:
            if answered[1] is None:
                logger.warning("The board would not go dark")
        elif answered is not None:
            waiting = self._asked.pop(answered[0], None)
            if waiting and not waiting.done():
                waiting.set_result(answered[1])
        elif is_abort(text):
            self._hushed = True
        elif self._work is None and starts_listening(text):
            self._work = asyncio.create_task(self._play())

    async def _go_dark(self) -> None:
        """Ask for the dark screen. The board's own screen for listening and
        speaking is white by default; nothing waits for its answer."""
        self._dark_ask, self._next_ask = self._next_ask, self._next_ask + 1
        await self._link.send_json(
            do(self._id, self._dark_ask, SET_THEME, {"theme": DARK})
        )

    async def on_sound(self, packet: bytes) -> None:
        """Sound from the board's microphone. Dropped until someone listens,
        and while the board itself is talking: its own voice is not a line."""
        if not self._ears or self._talking:
            return
        try:
            await self._ears.hear(self._unpack.pcm(packet))
        except HearingError as error:
            logger.warning("Listening dropped while sending sound: %s", error)

    async def close(self) -> None:
        for task in (self._getting_ready, self._work):
            if task:
                task.cancel()
        if self._getting_ready:
            # Whatever getting ready came to is of no use now, a failure
            # included: nobody is left to tell.
            await asyncio.gather(self._getting_ready, return_exceptions=True)
        if self._ears:
            await self._ears.close()

    async def _play(self) -> None:
        try:
            await self._visit(await self.ready())
            await self._hang_up()
        except ConchError as error:
            logger.error("The game stopped: %s", error)
            await self._tell_and_hang_up(_WENT_WRONG)
        except HearingError as error:
            logger.error("Listening stopped: %s", error)
            await self._tell_and_hang_up(_CANNOT_LISTEN)
        except RuntimeError:
            return  # the board is gone; nothing left to tell it
        except Exception:
            # A mistake of this server's own. Nobody awaits this task, so
            # without this the board would be left hanging with no word.
            logger.exception("The game stopped on a mistake in this server")
            await self._tell_and_hang_up(_WENT_WRONG)

    async def _visit(self, ready: Ready) -> None:
        """From the host to an adventure and back to her, for as long as the
        player keeps talking."""
        while True:
            asked = await self._with_host(ready)
            if isinstance(asked, Opens):
                still_here = await self._at_door(ready, asked.adventure_id)
            elif isinstance(asked, Builds):
                still_here = await self._build(ready, asked.idea)
            else:
                return
            if not still_here:
                return

    async def _with_host(self, ready: Ready) -> Opens | Builds | None:
        """Talk with the host in the lobby until she opens an adventure or
        agrees to build one. Returns which, or None when the player went
        quiet first."""
        guest, voices, lobby = ready.guest, ready.voices, ready.lobby
        self._next = None
        self._in_place(None)
        # Waking the board is a hello: she answers it, so she speaks first.
        over, _ = await self._say(self._conch.turn(guest, lobby, voices, _HELLO))
        if not over:
            await self._converse(guest, lobby, voices)
        return self._next

    async def _at_door(self, ready: Ready, adventure_id: str) -> bool:
        """Talk with the narrator at the adventure's door until he starts
        it or sends the player back, then play it. Returns whether the
        player is still there for the host: False once they went quiet."""
        guest, voices, lobby = ready.guest, ready.voices, ready.lobby
        door = self._door = await self._conch.door(guest, adventure_id)
        self._decided = None
        # The lobby's sound gives way to the adventure's own music here.
        self._in_place(door.music)
        try:
            # Arriving is a hello: he answers it, so he speaks first.
            over, _ = await self._say(
                self._conch.turn(guest, lobby, voices, _HELLO, door.shown())
            )
            if not over:
                await self._converse(guest, lobby, voices)
            door = self._door
        finally:
            self._door = None
        if self._decided is None:
            return False
        if self._decided == "back":
            return True
        saved = door.save_id if self._decided == "continue" else None
        return await self._adventure(guest, adventure_id, voices, saved, door.picked)

    async def _adventure(
        self,
        guest: Guest,
        adventure_id: str,
        voices: str,
        saved: str | None,
        character_id: str | None,
    ) -> bool:
        """Play the adventure: the game left there (``saved``), or a new one
        as the character picked. Returns whether it was played to its end."""
        self._in_place(None)  # the door's sound does not follow the player in
        if saved:
            await self._conch.take(guest, saved)
        game_id = saved or await self._conch.new_game(guest, adventure_id, character_id)
        if not saved:
            # The website sets a new game apart from the talk before it with
            # this sound. It lets the prologue come in over the sound's tail;
            # here the sound plays whole first.
            await self._sound(_INTRO)
        over, _ = await self._say(
            self._conch.opening(guest, game_id, voices, resumed=bool(saved))
        )
        return over or await self._converse(guest, game_id, voices)

    async def _build(self, ready: Ready, idea: str) -> bool:
        """Open an empty space of the player's own and build in it with the
        host: she greets them there, then hears what they asked her for in
        the lobby. Returns whether that game came to an end."""
        guest, voices = ready.guest, ready.voices
        space = await self._conch.empty_space(guest)
        game_id = await self._conch.new_game(
            guest, space.adventure_id, space.character_id
        )
        self._in_place(None)
        over, _ = await self._say(self._conch.opening(guest, game_id, voices))
        if not over and idea:
            over, _ = await self._say(self._conch.turn(guest, game_id, voices, idea))
        return over or await self._converse(guest, game_id, voices)

    async def _converse(self, guest: Guest, game_id: str, voices: str) -> bool:
        """Listen, play each finished line, speak the reply. Returns True
        when a reply ended the talk (the adventure is over, the host opened
        something, the narrator decided at the door), False when the player
        went quiet or listening cannot go on."""
        held = ""
        while True:
            ears = self._ears = await self._open_ears(
                await self._conch.listening_pass(guest)
            )
            heard_any = False
            lines = aiter(ears.lines())
            try:
                while True:
                    line = await asyncio.wait_for(anext(lines), self._silence_seconds)
                    heard_any = True
                    if not line.final:
                        continue
                    logger.info("Heard: %s", line.text)
                    await self._link.send_json(player_said(self._id, line.text))
                    asked_of_board = command(line.text)
                    if asked_of_board:
                        # For the board itself: not a line of the game.
                        await self._show(await self._obey(asked_of_board))
                        continue
                    said = f"{held} {line.text}".strip()
                    # At a door the line goes with the door, as it now is.
                    view = self._door.shown() if self._door else None
                    over, held = await self._say(
                        self._conch.turn(guest, game_id, voices, said, view)
                    )
                    if over:
                        return True
            except TimeoutError:
                logger.info("No words for %s seconds", self._silence_seconds)
                return False
            except (StopAsyncIteration, HearingError) as error:
                # The speech service closes a session that sat idle, as one
                # does through a long reply. One that heard nothing at all is
                # not reopened: that would be a loop that only spends money.
                if not heard_any:
                    if isinstance(error, HearingError):
                        raise  # turned down before a word: say so on the board
                    logger.info("Listening ended with nothing heard")
                    return False
                logger.info("Listening ended (%r): opening it again", error)
            finally:
                self._ears = None
                await ears.close()

    async def _say(self, parts: AsyncIterator[Part]) -> tuple[bool, str]:
        """Speak a reply on the board, showing each piece's words as it plays.

        Returns whether the adventure is over, and any words the player left
        unfinished. A hushed reply is still read to its end, so the game's
        turn finishes; it is just not spoken.
        """
        self._hushed = False
        over, held = False, ""
        # When the reply sounded and ended, so a stuck or slow turn shows in
        # the log where it waited.
        asked_at, first_sound, lines = time.monotonic(), None, 0
        try:
            async for part in parts:
                if first_sound is None and isinstance(part, (Spoken, Effect)):
                    first_sound = time.monotonic() - asked_at
                lines += isinstance(part, Spoken)
                if isinstance(part, Ended):
                    over = True
                elif isinstance(part, (Opens, Builds)):
                    # The talk in the lobby is done: the adventure is next.
                    self._next = part
                    over = True
                elif isinstance(part, Picks) and self._door:
                    self._door = self._door.picking(part.character_id)
                elif isinstance(part, Decides) and self._door:
                    self._decided = part.action
                    over = True
                elif isinstance(part, Unfinished):
                    held = part.text
                elif isinstance(part, Place) and not self._door:
                    # At a door the place is the lobby still, but what
                    # sounds there is the adventure's own music.
                    self._in_place(part.sound_url)
                elif isinstance(part, Starting):
                    await self._begin_talking()
                elif isinstance(part, Spoken) and not self._hushed:
                    await self._speak(part)
                elif isinstance(part, Effect) and not self._hushed:
                    await self._sound(part)
        finally:
            if self._talking:
                # Told to stop only once the board has played what it holds.
                if not self._hushed:
                    await self._sleep(self._pacer.left_to_play(time.monotonic()))
                await self._link.send_json(speaking(self._id, "stop"))
                self._talking = False
            logger.info(
                "Reply: first sound after %s, done after %.1f s, %d lines",
                "none" if first_sound is None else f"{first_sound:.1f} s",
                time.monotonic() - asked_at,
                lines,
            )
        return over, held

    async def _speak(self, spoken: Spoken) -> None:
        bed = await self._bed()
        try:
            # Off the event loop: converting sound is slow work.
            if bed:
                packets, self._bed_at = await asyncio.to_thread(
                    spoken_over, spoken.mp3, bed, self._bed_at, PLACE_UNDER_VOICE
                )
            else:
                packets = await asyncio.to_thread(mp3_to_packets, spoken.mp3)
        except VoiceError as error:
            logger.error("A line was left unspoken: %s", error)
            return
        await self._send(packets, spoken.text)

    def _in_place(self, sound_url: str | None) -> None:
        if sound_url != self._place_sound:
            self._place_sound, self._bed_at = sound_url, 0

    async def _bed(self) -> bytes | None:
        """The sound of the place the game is in, if it has one."""
        if not self._background or not self._place_sound:
            return None
        try:
            return await self._background.bed(self._place_sound)
        except BackgroundError as error:
            logger.error("A place is left without its sound: %s", error)
            # The lines are spoken plain; it is not asked again for each one.
            self._in_place(None)
            return None

    async def _sound(self, effect: Effect) -> None:
        try:
            packets = await self._effects.packets(effect.kind, effect.count)
        except EffectError as error:
            logger.error("A sound was left unplayed: %s", error)
            return
        if packets:
            await self._send(packets)

    async def _send(self, packets: tuple[bytes, ...], words: str = "") -> None:
        """Play sound on the board, once it has had time to switch to speaking."""
        await self._begin_talking()
        ready_in = self._talking_since + STARTUP_SECONDS - time.monotonic()
        if ready_in > 0:
            await self._sleep(ready_in)
        if self._hushed:
            return
        if words:
            await self._link.send_json(sentence(self._id, words))
        for packet in packets:
            if self._hushed:
                return
            await self._link.send_bytes(packet)
            wait = self._pacer.sent(time.monotonic())
            if wait > 0:
                await self._sleep(wait)

    async def _begin_talking(self) -> None:
        """Tell the board it is about to be spoken to, once per reply."""
        if self._talking:
            return
        await self._link.send_json(speaking(self._id, "start"))
        self._talking = True
        self._talking_since = time.monotonic()

    async def _obey(self, asked: Command) -> str:
        """Do what the player asked of the board. Returns the words to show."""
        try:
            if isinstance(asked, Report):
                return _report(await self._status())
            level = asked.to
            if level is None:
                now = (
                    (await self._status())
                    .get(_PART[asked.what], {})
                    .get(_KEY[asked.what])
                )
                if not isinstance(now, int):
                    return _NO_ANSWER
                level = max(0, min(_FULL, now + (asked.by or 0)))
            await self._do(_SETTER[asked.what], {asked.what: level})
            return f"{asked.what.capitalize()} {level}"
        except BoardSilent as error:
            logger.warning("The board was asked %s and %s", asked, error)
            return _NO_ANSWER

    async def _status(self) -> dict[str, Any]:
        try:
            status = json.loads(await self._do(STATUS, {}))
        except ValueError as error:
            raise BoardSilent("answered something unreadable") from error
        if not isinstance(status, dict):
            raise BoardSilent("answered something unreadable")
        return status

    async def _do(self, name: str, arguments: dict[str, Any]) -> str:
        """Ask the board to use an ability and wait a short while for it."""
        ask_id, self._next_ask = self._next_ask, self._next_ask + 1
        waiting = self._asked[ask_id] = asyncio.get_running_loop().create_future()
        await self._link.send_json(do(self._id, ask_id, name, arguments))
        try:
            said = await asyncio.wait_for(waiting, self._board_answer_seconds)
        except TimeoutError:
            raise BoardSilent("did not answer in time") from None
        finally:
            self._asked.pop(ask_id, None)
        if said is None:
            raise BoardSilent("refused")
        return said

    async def _show(self, words: str) -> None:
        """Put a line on the screen for a moment, with no sound."""
        for message in notice(self._id, words):
            await self._link.send_json(message)
        await self._sleep(_SHOWN_SECONDS)
        await self._link.send_json(speaking(self._id, "stop"))

    async def _tell_and_hang_up(self, words: str) -> None:
        """Put a line on the board's screen, leave it up long enough to
        read, then hang up. Without it the board just drops to standby."""
        try:
            for message in notice(self._id, words):
                await self._link.send_json(message)
            await self._sleep(_NOTICE_SECONDS)
            await self._link.send_json(speaking(self._id, "stop"))
        except RuntimeError:
            return  # the board is gone; nothing left to tell it
        await self._hang_up(_TRY_AGAIN_LATER)

    async def _hang_up(self, code: int = 1000) -> None:
        try:
            await self._link.close(code)
        except RuntimeError:
            logger.debug("The board had already left")
