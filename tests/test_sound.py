import math
import struct
from fractions import Fraction

import av

from conch_device.board import SAMPLE_RATE
from conch_device.sound import OpusToPcm

FRAME_MS = 60
SAMPLES = SAMPLE_RATE * FRAME_MS // 1000


def board_packets(count: int, loudness: int = 8000) -> list[bytes]:
    """Opus the way the board sends it: 16 kHz, mono, 60 ms a packet."""
    encoder = av.CodecContext.create("libopus", "w")
    encoder.sample_rate = SAMPLE_RATE
    encoder.layout = "mono"
    encoder.format = "s16"
    encoder.options = {"frame_duration": str(FRAME_MS), "application": "voip"}
    encoder.open()
    packets: list[bytes] = []
    for index in range(count):
        tone = [
            int(
                loudness
                * math.sin(2 * math.pi * 440 * (index * SAMPLES + n) / SAMPLE_RATE)
            )
            for n in range(SAMPLES)
        ]
        frame = av.AudioFrame(format="s16", layout="mono", samples=SAMPLES)
        frame.planes[0].update(struct.pack(f"<{SAMPLES}h", *tone))
        frame.sample_rate = SAMPLE_RATE
        frame.pts = index * SAMPLES
        frame.time_base = Fraction(1, SAMPLE_RATE)
        packets.extend(bytes(packet) for packet in encoder.encode(frame))
    return packets


def _loudest(pcm: bytes) -> int:
    return max(abs(sample) for (sample,) in struct.iter_unpack("<h", pcm))


def test_board_sound_becomes_the_same_length_of_plain_sound():
    packets = board_packets(20)
    unpack = OpusToPcm()
    pcm = b"".join(unpack.pcm(packet) for packet in packets)
    expected = len(packets) * SAMPLES * 2  # two bytes a sample
    assert len(pcm) % 2 == 0
    assert abs(len(pcm) - expected) <= SAMPLES * 2  # the decoder holds a little back
    assert _loudest(pcm) > 4000  # the tone came through, not silence


def test_a_broken_packet_is_skipped_and_the_next_one_still_plays():
    packets = board_packets(6)
    unpack = OpusToPcm()
    for packet in packets[:3]:
        unpack.pcm(packet)
    assert unpack.pcm(b"") == b""
    assert unpack.pcm(b"\xff" * 5) == b""  # the decoder refuses this one
    assert len(unpack.pcm(packets[3])) > 0
