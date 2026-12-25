import json

import httpx
import pytest

from conch_device.conch import Conch, ConchError


def _conch(handler) -> Conch:
    client = httpx.AsyncClient(
        base_url="https://conch.example", transport=httpx.MockTransport(handler)
    )
    return Conch(client, "the-secret")


async def test_a_guest_is_signed_in_with_no_number():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"access_token": "player-token"})

    assert await _conch(handler).sign_in_guest() == "player-token"
    assert seen[0].url.path == "/api/phone/session"
    assert json.loads(seen[0].content) == {"number": None}
    assert seen[0].headers["x-phone-secret"] == "the-secret"


async def test_a_listening_pass_is_asked_as_the_player():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"token": "one-time-pass"})

    assert await _conch(handler).listening_pass("player-token") == "one-time-pass"
    assert seen[0].url.path == "/api/stt/elevenlabs-token"
    assert seen[0].headers["authorization"] == "Bearer player-token"
    assert "x-phone-secret" not in seen[0].headers


@pytest.mark.parametrize("call", ["sign_in_guest", "listening_pass"])
async def test_a_refusal_says_which_step_and_which_status(call):
    conch = _conch(
        lambda request: httpx.Response(403, json={"detail": "Voice is on paid plans"})
    )
    action = (
        conch.sign_in_guest() if call == "sign_in_guest" else conch.listening_pass("t")
    )
    with pytest.raises(ConchError, match="403") as error:
        await action
    assert "the-secret" not in str(error.value)


async def test_an_answer_without_the_token_is_an_error():
    conch = _conch(lambda request: httpx.Response(200, json={}))
    with pytest.raises(ConchError):
        await conch.sign_in_guest()
