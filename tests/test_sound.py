import struct

from conch_device.sound import OpusToPcm
from tests.sounds import SAMPLES, board_packets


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
