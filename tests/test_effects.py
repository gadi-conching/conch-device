import httpx
import pytest

from conch_device.board import FRAME_MS
from conch_device.effects import SOUND_LIST, EffectError, Effects
from tests.sounds import mp3_clip

CLIP = mp3_clip(seconds=0.3)
LIST = {
    "pickup": "/audio/sfx/pickup-1.mp3",
    "drop": "/audio/sfx/drop-2.mp3",
    "use": "/audio/sfx/use-2.mp3",
    "intro": "/audio/intro_sound.mp3",
}


def _site(sounds: dict[str, str] = LIST, clip: httpx.Response | None = None):
    """A website that serves ``sounds`` as its list and a clip for every path."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        if request.url.path == SOUND_LIST:
            return httpx.Response(200, json=sounds)
        return clip or httpx.Response(200, content=CLIP)

    return handler, seen


def _effects(handler, clock=lambda: 0.0) -> Effects:
    client = httpx.AsyncClient(
        base_url="https://site.example", transport=httpx.MockTransport(handler)
    )
    return Effects(client, clock=clock)


def _seconds(packets: tuple[bytes, ...]) -> float:
    return len(packets) * FRAME_MS / 1000


async def test_a_known_sound_is_fetched_from_the_website_once():
    handler, seen = _site()
    effects = _effects(handler)
    first = await effects.packets("pickup", 1)
    again = await effects.packets("pickup", 1)
    assert first and first == again
    # The list, then the clip; the second time came from memory.
    assert seen == [SOUND_LIST, "/audio/sfx/pickup-1.mp3"]


async def test_a_sound_added_to_the_website_list_plays_with_no_change_here():
    handler, seen = _site({**LIST, "built": "/audio/sfx/built-1.mp3"})
    assert await _effects(handler).packets("built", 1)
    assert seen[-1] == "/audio/sfx/built-1.mp3"


async def test_a_sound_for_several_things_repeats_with_a_gap():
    handler, _ = _site()
    effects = _effects(handler)
    once = await effects.packets("drop", 1)
    twice = await effects.packets("drop", 2)
    assert once and twice
    assert _seconds(twice) == pytest.approx(2 * _seconds(once) + 0.13, abs=0.2)


async def test_a_sound_never_repeats_more_than_five_times():
    handler, _ = _site()
    effects = _effects(handler)
    assert await effects.packets("use", 40) == await effects.packets("use", 5)


async def test_an_unknown_sound_plays_nothing():
    handler, _ = _site()
    assert await _effects(handler).packets("fanfare", 1) is None


async def test_an_unknown_sound_asks_for_the_list_again_only_after_a_while():
    handler, seen = _site()
    now = [0.0]
    effects = _effects(handler, clock=lambda: now[0])
    await effects.packets("fanfare", 1)
    await effects.packets("fanfare", 1)
    assert seen.count(SOUND_LIST) == 1
    now[0] = 601.0
    await effects.packets("fanfare", 1)
    assert seen.count(SOUND_LIST) == 2


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(404), httpx.Response(200, content=b"not sound")],
)
async def test_a_sound_that_cannot_be_had_is_an_error(answer):
    handler, _ = _site(clip=answer)
    with pytest.raises(EffectError):
        await _effects(handler).packets("pickup", 1)


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(500), httpx.Response(200, content=b"not a list")],
)
async def test_a_list_that_cannot_be_had_is_an_error(answer):
    effects = _effects(lambda request: answer)
    with pytest.raises(EffectError):
        await effects.packets("pickup", 1)
