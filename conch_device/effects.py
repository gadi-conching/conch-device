"""The short sounds the board plays: a pick-up, a drop or a use in place of a
spoken line, the intro as a new game begins, and any other sound Conch names.

The Conch website keeps the list of its sounds and serves it; the clips are
files on the same website, where its own players load them from. A sound added
to that list plays here with no change to this server.
"""

import asyncio
import json
import time
from collections.abc import Callable

import httpx

from conch_device.voice import VoiceError, repeated

# Where the website serves its sound list: kind to path on the site.
SOUND_LIST = "/api/sounds"
# A sound not in the list asks for it again, but not more often than this.
_LIST_FRESH_SECONDS = 600
# The same gap and limit the website plays repeats with (its shared play/sfx
# rules). Kept in step with it by hand.
_REPEAT_GAP_SECONDS = 0.13
_MAX_REPEATS = 5
_TIMEOUT = httpx.Timeout(15, connect=10)


class EffectError(RuntimeError):
    """A sound could not be fetched or read."""


class Effects:
    def __init__(
        self,
        client: httpx.AsyncClient,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._clock = clock
        self._ready: dict[tuple[str, int], tuple[bytes, ...]] = {}
        self._paths: dict[str, str] | None = None
        self._listed_at = 0.0

    @classmethod
    def at(cls, website_url: str) -> "Effects":
        return cls(httpx.AsyncClient(base_url=website_url, timeout=_TIMEOUT))

    async def packets(self, kind: str, count: int) -> tuple[bytes, ...] | None:
        """The sound for an action on ``count`` things, ready for the board.
        None for a kind the website does not list: it plays nothing."""
        paths = self._paths if self._paths is not None else await self._list()
        path = paths.get(kind)
        if path is None and self._clock() - self._listed_at >= _LIST_FRESH_SECONDS:
            # The website may have added it since the list was read.
            path = (await self._list()).get(kind)
        if path is None:
            return None
        times = max(1, min(count, _MAX_REPEATS))
        key = (kind, times)
        if key not in self._ready:
            mp3 = await self._fetch(kind, path)
            try:
                made = await asyncio.to_thread(
                    repeated, mp3, times, _REPEAT_GAP_SECONDS
                )
            except VoiceError as error:
                raise EffectError(f"{kind}: {error}") from error
            self._ready = {**self._ready, key: made}
        return self._ready[key]

    async def _list(self) -> dict[str, str]:
        """The website's sounds, kind to path, read now and kept."""
        answer = await self._fetch("the sound list", SOUND_LIST)
        try:
            paths = json.loads(answer)
        except ValueError as error:
            raise EffectError("the sound list is not a list") from error
        if not isinstance(paths, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in paths.items()
        ):
            raise EffectError("the sound list is not a list")
        self._paths, self._listed_at = paths, self._clock()
        return paths

    async def _fetch(self, kind: str, path: str) -> bytes:
        try:
            response = await self._client.get(path)
        except httpx.HTTPError as error:
            raise EffectError(
                f"{kind}: could not reach the website ({type(error).__name__})"
            ) from error
        if response.status_code != 200:
            raise EffectError(f"{kind}: the website answered {response.status_code}")
        return response.content
