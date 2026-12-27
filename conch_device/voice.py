"""Turns sound from Conch (MP3) into sound the board can play."""

import io
import sys
from array import array

import av

from conch_device.board import FRAME_MS

# The rate the board is told to expect. Speech sounds clearer than at the
# 16 kHz the board records at, and the board converts to its speaker itself.
OUT_RATE = 24000
_BYTES_A_SECOND = OUT_RATE * 2  # mono, 16-bit


class VoiceError(RuntimeError):
    """A clip could not be read as sound."""


def mp3_to_packets(mp3: bytes) -> tuple[bytes, ...]:
    """The clip as Opus packets of ``FRAME_MS`` each, in playing order."""
    return _packets(plain(mp3))


def spoken_over(
    mp3: bytes, bed: bytes, at: int, level: float
) -> tuple[tuple[bytes, ...], int]:
    """A spoken clip with the sound of a place under it, as packets, and
    where in the place's sound the next clip takes it up."""
    mixed, then = laid_over(plain(mp3), bed, at, level)
    return _packets(mixed), then


def laid_over(voice: bytes, bed: bytes, at: int, level: float) -> tuple[bytes, int]:
    """Plain sound with ``bed`` under it at ``level`` of its own loudness.

    The bed starts ``at`` that many samples in and goes round again for as
    long as the voice lasts. Returns the mix and where the bed got to.
    """
    spoken, under = _samples(voice), _samples(bed)
    if not under:
        return voice, at
    size = len(under)
    mixed = array(
        "h",
        (
            max(
                _QUIETEST, min(_LOUDEST, sample + round(under[(at + n) % size] * level))
            )
            for n, sample in enumerate(spoken)
        ),
    )
    return _bytes(mixed), (at + len(spoken)) % size


_LOUDEST, _QUIETEST = 32767, -32768


def _samples(sound: bytes) -> array:
    """Plain sound as numbers. Plain sound is little-endian."""
    samples = array("h", sound[: len(sound) // 2 * 2])
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def _bytes(samples: array) -> bytes:
    if sys.byteorder == "big":
        samples = array("h", samples)
        samples.byteswap()
    return samples.tobytes()


def repeated(mp3: bytes, times: int, gap_seconds: float) -> tuple[bytes, ...]:
    """The clip ``times`` over, with silence between, as one run of packets."""
    clip = plain(mp3)
    silence = bytes(2 * round(gap_seconds * OUT_RATE))
    return _packets(silence.join([clip] * max(1, times)))


def plain(mp3: bytes) -> bytes:
    """The clip as plain sound: mono, 16-bit, at ``OUT_RATE``."""
    resampler = av.AudioResampler("s16", "mono", OUT_RATE)
    try:
        with av.open(io.BytesIO(mp3)) as source:
            frames = [
                piece
                for frame in source.decode(audio=0)
                for piece in resampler.resample(frame)
            ]
        frames.extend(resampler.resample(None))
    except (av.FFmpegError, IndexError) as error:
        raise VoiceError(
            f"could not read the sound ({type(error).__name__})"
        ) from error
    sound = b"".join(bytes(frame.planes[0])[: frame.samples * 2] for frame in frames)
    if not sound:
        raise VoiceError("the sound was empty")
    return sound


def _packets(sound: bytes) -> tuple[bytes, ...]:
    encoder = av.CodecContext.create("libopus", "w")
    encoder.sample_rate = OUT_RATE
    encoder.layout = "mono"
    encoder.format = "s16"
    encoder.options = {"frame_duration": str(FRAME_MS), "application": "voip"}
    encoder.open()
    size = encoder.frame_size * 2
    packets: list[bytes] = []
    for start in range(0, len(sound), size):
        # The last piece is padded with silence to a whole packet.
        piece = sound[start : start + size].ljust(size, b"\x00")
        frame = av.AudioFrame(format="s16", layout="mono", samples=encoder.frame_size)
        frame.planes[0].update(piece)
        frame.sample_rate = OUT_RATE
        frame.pts = start // 2
        packets.extend(bytes(packet) for packet in encoder.encode(frame))
    packets.extend(bytes(packet) for packet in encoder.encode(None))
    return tuple(packets)
