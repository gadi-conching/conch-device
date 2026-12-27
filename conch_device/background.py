"""The sound of a place: rain, a crowd, a humming engine.

Conch gives each place the address of a sound file, and its own players loop
it on a second channel under the talk. The board plays one stream, so here
the sound is fetched, made plain, and kept ready to be mixed under a voice.
"""

import asyncio

import httpx

from conch_device.voice import OUT_RATE, VoiceError, plain

# How much of one place's sound is kept. It goes round again under the
# voice, so more than this only costs memory.
LONGEST_SECONDS = 60.0
# How many places are remembered: a player goes back and forth between a few.
_KEPT = 3
_TIMEOUT = httpx.Timeout(20, connect=10)


class BackgroundError(RuntimeError):
    """A place's sound could not be fetched or read."""


class Background:
    def __init__(
        self, client: httpx.AsyncClient, longest_seconds: float = LONGEST_SECONDS
    ) -> None:
        self._client = client
        self._longest = round(longest_seconds * OUT_RATE) * 2
        self._beds: dict[str, bytes] = {}

    @classmethod
    def open(cls) -> "Background":
        return cls(httpx.AsyncClient(timeout=_TIMEOUT))

    async def bed(self, url: str) -> bytes:
        """The place's sound as plain sound, fetched once and remembered."""
        if url not in self._beds:
            sound = await self._fetch(url)
            try:
                made = await asyncio.to_thread(plain, sound)
            except VoiceError as error:
                raise BackgroundError(str(error)) from error
            recent = list(self._beds.items())[-(_KEPT - 1) :]
            self._beds = {**dict(recent), url: made[: self._longest]}
        return self._beds[url]

    async def _fetch(self, url: str) -> bytes:
        if not url.startswith("https://"):
            raise BackgroundError("the sound is not on a secure address")
        try:
            response = await self._client.get(url)
        except httpx.HTTPError as error:
            raise BackgroundError(
                f"could not reach the sound ({type(error).__name__})"
            ) from error
        if response.status_code != 200:
            raise BackgroundError(
                f"the sound's address answered {response.status_code}"
            )
        return response.content
