"""One board, from waking up to hanging up.

The first time the board listens, a new game starts in the first adventure
Conch offers and its opening is spoken. From then on each line the player
says is played, and the reply is spoken back.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, Protocol

from conch_device.board import (
    FRAME_MS,
    abilities,
    ask_abilities,
    ask_who,
    is_abort,
    notice,
    player_said,
    sentence,
    server_hello,
    speaking,
    starts_listening,
)
from conch_device.conch import (
    ConchError,
    Effect,
    Ended,
    Guest,
    Opens,
    Part,
    Spoken,
    Starting,
    Unfinished,
)
from conch_device.effects import EffectError
from conch_device.hearing import Heard, HearingError
from conch_device.pacing import LEAD_SECONDS, STARTUP_SECONDS, Pacer
from conch_device.sound import OpusToPcm
from conch_device.voice import OUT_RATE, VoiceError, mp3_to_packets

logger = logging.getLogger(__name__)
_TRY_AGAIN_LATER = 1013
_HELLO = "Hi"
_NOTICE_SECONDS = 4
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

    async def new_game(self, guest: Guest, adventure_id: str) -> str: ...

    def opening(
        self, guest: Guest, game_id: str, voice_provider: str, resumed: bool = False
    ) -> AsyncIterator[Part]: ...

    def turn(
        self, guest: Guest, game_id: str, voice_provider: str, text: str
    ) -> AsyncIterator[Part]: ...


class Sounds(Protocol):
    async def packets(self, kind: str, count: int) -> tuple[bytes, ...] | None: ...


class Listener(Protocol):
    async def hear(self, pcm: bytes) -> None: ...

    def lines(self) -> AsyncIterator[Heard]: ...

    async def close(self) -> None: ...


OpenEars = Callable[[str], Awaitable[Listener]]
Sleep = Callable[[float], Awaitable[None]]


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
    ) -> None:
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
        self._guest: Guest | None = None
        self._ears: Listener | None = None
        self._work: asyncio.Task[None] | None = None
        self._talking = False
        self._talking_since = 0.0
        self._hushed = False
        self._opened: str | None = None

    async def start(self) -> bool:
        """Sign the player in and greet the board. False: turn the board away."""
        try:
            self._guest = await self._conch.sign_in(self._board)
        except ConchError as error:
            logger.error("Board turned away: %s", error)
            return False
        await self._link.send_json(server_hello(self._id, OUT_RATE))
        if self._curious:
            await self._link.send_json(ask_who(self._id))
            await self._link.send_json(ask_abilities(self._id))
        return True

    async def on_text(self, text: str | None) -> None:
        can_do = abilities(text)
        if can_do is not None:
            names, more = can_do
            for name in names:
                logger.info("The board can: %s", name)
            if more:
                await self._link.send_json(ask_abilities(self._id, more))
        elif is_abort(text):
            self._hushed = True
        elif self._work is None and self._guest and starts_listening(text):
            self._work = asyncio.create_task(self._play(self._guest))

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
        if self._work:
            self._work.cancel()
        if self._ears:
            await self._ears.close()

    async def _play(self, guest: Guest) -> None:
        try:
            voices = await self._conch.voice_provider(guest)
            adventure_id = await self._with_host(guest, voices)
            if adventure_id:
                await self._adventure(guest, adventure_id, voices)
            await self._hang_up()
        except ConchError as error:
            logger.error("The game stopped: %s", error)
            await self._tell_and_hang_up(_WENT_WRONG)
        except HearingError as error:
            logger.error("Listening stopped: %s", error)
            await self._tell_and_hang_up(_CANNOT_LISTEN)
        except RuntimeError:
            return  # the board is gone; nothing left to tell it

    async def _with_host(self, guest: Guest, voices: str) -> str | None:
        """Talk with the host in the lobby until she opens an adventure.
        Returns it, or None when the player went quiet first."""
        lobby = await self._conch.lobby(guest)
        await self._conch.take(guest, lobby)
        self._opened = None
        # Waking the board is a hello: she answers it, so she speaks first.
        over, _ = await self._say(self._conch.turn(guest, lobby, voices, _HELLO))
        if not over:
            await self._converse(guest, lobby, voices)
        return self._opened

    async def _adventure(self, guest: Guest, adventure_id: str, voices: str) -> None:
        """Play the adventure: the game the board left there, or a new one."""
        mine = guest.saved_adventure_id == adventure_id
        saved = guest.saved_game_id if mine else None
        if saved:
            await self._conch.take(guest, saved)
        game_id = saved or await self._conch.new_game(guest, adventure_id)
        over, _ = await self._say(
            self._conch.opening(guest, game_id, voices, resumed=bool(saved))
        )
        if not over:
            await self._converse(guest, game_id, voices)

    async def _converse(self, guest: Guest, game_id: str, voices: str) -> None:
        """Listen, play each finished line, speak the reply. Returns when the
        adventure ends, the player goes quiet, or listening cannot go on."""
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
                    said = f"{held} {line.text}".strip()
                    over, held = await self._say(
                        self._conch.turn(guest, game_id, voices, said)
                    )
                    if over:
                        return
            except TimeoutError:
                logger.info("No words for %s seconds", self._silence_seconds)
                return
            except (StopAsyncIteration, HearingError) as error:
                # The speech service closes a session that sat idle, as one
                # does through a long reply. One that heard nothing at all is
                # not reopened: that would be a loop that only spends money.
                if not heard_any:
                    if isinstance(error, HearingError):
                        raise  # turned down before a word: say so on the board
                    logger.info("Listening ended with nothing heard")
                    return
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
        try:
            async for part in parts:
                if isinstance(part, Ended):
                    over = True
                elif isinstance(part, Opens):
                    # The talk in the lobby is done: the adventure is next.
                    self._opened = part.adventure_id
                    over = True
                elif isinstance(part, Unfinished):
                    held = part.text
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
        return over, held

    async def _speak(self, spoken: Spoken) -> None:
        try:
            # Off the event loop: converting sound is slow work.
            packets = await asyncio.to_thread(mp3_to_packets, spoken.mp3)
        except VoiceError as error:
            logger.error("A line was left unspoken: %s", error)
            return
        await self._send(packets, spoken.text)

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
