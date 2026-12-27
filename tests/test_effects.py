import httpx
import pytest

from conch_device.board import FRAME_MS
from conch_device.effects import EffectError, Effects
from tests.sounds import mp3_clip

CLIP = mp3_clip(seconds=0.3)


def _effects(handler) -> Effects:
    client = httpx.AsyncClient(
        base_url="https://site.example", transport=httpx.MockTransport(handler)
    )
    return Effects(client)


def _seconds(packets: tuple[bytes, ...]) -> float:
    return len(packets) * FRAME_MS / 1000


async def test_a_known_sound_is_fetched_from_the_website_once():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, content=CLIP)

    effects = _effects(handler)
    first = await effects.packets("pickup", 1)
    again = await effects.packets("pickup", 1)
    assert first and first == again
    assert seen == ["/audio/sfx/pickup-1.mp3"]  # the second time came from memory


async def test_a_sound_for_several_things_repeats_with_a_gap():
    effects = _effects(lambda request: httpx.Response(200, content=CLIP))
    once = await effects.packets("drop", 1)
    twice = await effects.packets("drop", 2)
    assert once and twice
    assert _seconds(twice) == pytest.approx(2 * _seconds(once) + 0.13, abs=0.2)


async def test_a_sound_never_repeats_more_than_five_times():
    effects = _effects(lambda request: httpx.Response(200, content=CLIP))
    assert await effects.packets("use", 40) == await effects.packets("use", 5)


async def test_an_unknown_sound_plays_nothing():
    effects = _effects(lambda request: httpx.Response(200, content=CLIP))
    assert await effects.packets("fanfare", 1) is None


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(404), httpx.Response(200, content=b"not sound")],
)
async def test_a_sound_that_cannot_be_had_is_an_error(answer):
    effects = _effects(lambda request: answer)
    with pytest.raises(EffectError):
        await effects.packets("pickup", 1)


async def test_the_intro_sound_is_the_one_the_website_plays():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, content=CLIP)

    assert await _effects(handler).packets("intro", 1)
    assert seen == ["/audio/intro_sound.mp3"]
