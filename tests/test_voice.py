import struct

import av
import pytest

from conch_device.board import FRAME_MS
from conch_device.voice import OUT_RATE, VoiceError, mp3_to_packets, repeated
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
