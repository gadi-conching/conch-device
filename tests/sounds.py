"""Small made-up sounds for tests."""

import io
import math
import struct
from fractions import Fraction

import av

from conch_device.board import SAMPLE_RATE

FRAME_MS = 60
SAMPLES = SAMPLE_RATE * FRAME_MS // 1000


def _tone(start: int, count: int, rate: int, loudness: int = 8000) -> bytes:
    wave = [
        int(loudness * math.sin(2 * math.pi * 440 * (start + n) / rate))
        for n in range(count)
    ]
    return struct.pack(f"<{count}h", *wave)


def _frame(start: int, count: int, rate: int) -> av.AudioFrame:
    frame = av.AudioFrame(format="s16", layout="mono", samples=count)
    frame.planes[0].update(_tone(start, count, rate))
    frame.sample_rate = rate
    frame.pts = start
    frame.time_base = Fraction(1, rate)
    return frame


def board_packets(count: int) -> list[bytes]:
    """Opus the way the board sends it: 16 kHz, mono, 60 ms a packet."""
    encoder = av.CodecContext.create("libopus", "w")
    encoder.sample_rate = SAMPLE_RATE
    encoder.layout = "mono"
    encoder.format = "s16"
    encoder.options = {"frame_duration": str(FRAME_MS), "application": "voip"}
    encoder.open()
    packets: list[bytes] = []
    for index in range(count):
        frame = _frame(index * SAMPLES, SAMPLES, SAMPLE_RATE)
        packets.extend(bytes(packet) for packet in encoder.encode(frame))
    return packets


def mp3_clip(seconds: float = 0.6, rate: int = 44100) -> bytes:
    """An MP3 the way Conch sends a spoken line."""
    buffer = io.BytesIO()
    with av.open(buffer, "w", format="mp3") as output:
        stream = output.add_stream("libmp3lame", rate=rate)
        stream.codec_context.layout = "mono"
        for start in range(0, int(seconds * rate), 1152):
            for packet in stream.encode(_frame(start, 1152, rate)):
                output.mux(packet)
        for packet in stream.encode(None):
            output.mux(packet)
    return buffer.getvalue()
