import httpx
import pytest

from conch_device.background import Background, BackgroundError
from conch_device.voice import OUT_RATE
from tests.sounds import mp3_clip

RAIN = "https://sounds.example/rain.mp3"


def _background(handler, longest_seconds: float = 60) -> Background:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Background(client, longest_seconds)


async def test_a_place_s_sound_is_fetched_once_and_made_plain():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=mp3_clip(seconds=0.5))

    background = _background(handler)
    bed = await background.bed(RAIN)
    assert 0.5 <= len(bed) / 2 / OUT_RATE <= 0.6
    assert await background.bed(RAIN) == bed
    assert seen == [RAIN]  # the second time came from memory


async def test_a_long_sound_is_cut_to_what_is_kept():
    background = _background(
        lambda request: httpx.Response(200, content=mp3_clip(seconds=1.0)),
        longest_seconds=0.25,
    )
    assert len(await background.bed(RAIN)) == round(0.25 * OUT_RATE) * 2


async def test_only_a_few_places_are_remembered():
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        return httpx.Response(200, content=mp3_clip(seconds=0.2))

    background = _background(handler)
    for name in ("a", "b", "c", "d", "a"):
        await background.bed(f"https://sounds.example/{name}")
    assert seen == ["/a", "/b", "/c", "/d", "/a"]  # "a" had made room for "d"


@pytest.mark.parametrize(
    "url", ["http://sounds.example/rain.mp3", "file:///etc/hosts", "rain.mp3"]
)
async def test_a_sound_that_is_not_on_a_secure_address_is_refused(url):
    background = _background(lambda request: httpx.Response(200, content=b"x"))
    with pytest.raises(BackgroundError, match="secure"):
        await background.bed(url)


async def test_a_sound_that_cannot_be_had_is_an_error():
    missing = _background(lambda request: httpx.Response(404))
    with pytest.raises(BackgroundError, match="404"):
        await missing.bed(RAIN)
    junk = _background(lambda request: httpx.Response(200, content=b"not sound"))
    with pytest.raises(BackgroundError, match="could not read"):
        await junk.bed(RAIN)
