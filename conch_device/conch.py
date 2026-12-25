"""The two things the device server asks the hosted Conch backend for.

- ``POST /api/phone/session`` signs a player in. With no number it is a guest:
  a new player each time, with no saved game.
- ``POST /api/stt/elevenlabs-token`` gives that player a single-use pass for
  one live speech-to-text session, so no speech key is kept here.
"""

from typing import Any

import httpx

_TIMEOUT = httpx.Timeout(30, connect=10)


class ConchError(RuntimeError):
    """Conch refused a request or answered without what was asked for."""


class Conch:
    def __init__(self, client: httpx.AsyncClient, secret: str) -> None:
        self._client = client
        self._secret = secret

    @classmethod
    def at(cls, url: str, secret: str) -> "Conch":
        return cls(httpx.AsyncClient(base_url=url, timeout=_TIMEOUT), secret)

    async def sign_in_guest(self) -> str:
        """An access token for a new guest player."""
        answer = await self._post(
            "sign-in",
            "/api/phone/session",
            json={"number": None},
            headers={"X-Phone-Secret": self._secret},
        )
        return _field(answer, "access_token", "sign-in")

    async def listening_pass(self, access_token: str) -> str:
        answer = await self._post(
            "listening pass",
            "/api/stt/elevenlabs-token",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        return _field(answer, "token", "listening pass")

    async def _post(self, step: str, path: str, **request: Any) -> Any:
        try:
            response = await self._client.post(path, **request)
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


def _field(answer: Any, name: str, step: str) -> str:
    value = answer.get(name) if isinstance(answer, dict) else None
    if not isinstance(value, str) or not value:
        raise ConchError(f"{step}: Conch's answer had no {name}")
    return value
