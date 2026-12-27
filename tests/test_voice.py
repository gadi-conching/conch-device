import struct

import av
import pytest

from conch_device.board import FRAME_MS
from conch_device.voice import (
    OUT_RATE,
    VoiceError,
    laid_over,
    mp3_to_packets,
    plain,
    repeated,
    spoken_over,
)
from tests.sounds import mp3_clip


def test_a_spoken_line_becomes_packets_the_board_can_play():
    packets = mp3_to_packets(mp3_clip(seconds=0.6))
    seconds = len(packets) * FRAME_MS / 1000
    assert 0.6 <= seconds <= 0.6 + 3 * FRAME_MS / 1000  # the codecs pad a little

    decoder = av.CodecContext.create("libopus", "r")
    decoder.sample_rate = OUT_RATE
    decoder.layout = "mono"
    decoder.open()
    loudest = 0
    for packet in packets:
        for frame in decoder.decode(av.Packet(packet)):
            samples = struct.iter_unpack(
                "<h", bytes(frame.planes[0])[: frame.samples * 2]
            )
            loudest = max(loudest, max(abs(sample) for (sample,) in samples))
    assert loudest > 4000  # the tone came through, not silence


@pytest.mark.parametrize("junk", [b"", b"this is not sound at all"])
def test_sound_that_cannot_be_read_is_an_error(junk):
    with pytest.raises(VoiceError):
        mp3_to_packets(junk)


def test_a_clip_can_be_repeated_with_silence_between():
    thrice = repeated(mp3_clip(seconds=0.3), times=3, gap_seconds=0.12)
    seconds = len(thrice) * FRAME_MS / 1000
    wanted = 3 * 0.3 + 2 * 0.12
    # MP3 pads every clip a little, and the last packet is filled up.
    assert wanted <= seconds <= wanted + 0.3


def _samples(sound: bytes) -> list[int]:
    return [sample for (sample,) in struct.iter_unpack("<h", sound)]


def _sound(*samples: int) -> bytes:
    return struct.pack(f"<{len(samples)}h", *samples)


def test_a_place_sounds_quietly_under_the_voice():
    voice, bed = _sound(100, 100, 100, 100), _sound(1000, -1000)
    mixed, at = laid_over(voice, bed, at=0, level=0.5)
    # The bed is short: it goes round again for as long as the voice lasts.
    assert _samples(mixed) == [600, -400, 600, -400]
    assert at == 0  # where the bed is taken up by the next line


def test_the_next_line_takes_the_place_up_where_the_last_left_it():
    bed = _sound(10, 20, 30)
    first, at = laid_over(_sound(0, 0), bed, at=0, level=1)
    second, _ = laid_over(_sound(0, 0), bed, at=at, level=1)
    assert _samples(first) + _samples(second) == [10, 20, 30, 10]


def test_a_loud_place_does_not_break_the_sound():
    mixed, _ = laid_over(_sound(30000, -30000), _sound(30000, -30000), 0, level=1)
    assert _samples(mixed) == [32767, -32768]


def test_a_spoken_line_over_a_place_lasts_as_long_as_the_line():
    line = mp3_clip(seconds=0.6)
    bed = plain(mp3_clip(seconds=0.2))
    packets, at = spoken_over(line, bed, at=0, level=0.15)
    assert len(packets) == len(mp3_to_packets(line))
    assert 0 <= at < len(bed) // 2
