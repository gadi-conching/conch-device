"""The short sounds a plain action plays in place of a spoken line: a pick-up,
a drop, a use.

Conch names the sound; the clips themselves are files on the Conch website,
where its own players load them from.
"""

import asyncio

import httpx

from conch_device.voice import VoiceError, repeated

# The same three clips, gap and limit the Conch website plays
# (its shared play/sfx rules). Kept in step with it by hand.
_PATHS = {
    "pickup": "/audio/sfx/pickup-1.mp3",
    "drop": "/audio/sfx/drop-2.mp3",
    "use": "/audio/sfx/use-2.mp3",
    # What the website plays as an adventure begins, before its prologue.
    "intro": "/audio/intro_sound.mp3",
}
_REPEAT_GAP_SECONDS = 0.13
_MAX_REPEATS = 5
_TIMEOUT = httpx.Timeout(15, connect=10)


class EffectError(RuntimeError):
    """A sound could not be fetched or read."""


class Effects:
    def __init__(self, client: httpx.AsyncClient) -> None:
        self._client = client
        self._ready: dict[tuple[str, int], tuple[bytes, ...]] = {}

    @classmethod
    def at(cls, website_url: str) -> "Effects":
        return cls(httpx.AsyncClient(base_url=website_url, timeout=_TIMEOUT))

    async def packets(self, kind: str, count: int) -> tuple[bytes, ...] | None:
        """The sound for an action on ``count`` things, ready for the board.
        None for a kind this server does not know: it plays nothing."""
        path = _PATHS.get(kind)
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
