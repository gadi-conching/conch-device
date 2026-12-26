"""Turns sound from Conch (MP3) into sound the board can play."""

import io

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
    return _packets(_plain(mp3))


def repeated(mp3: bytes, times: int, gap_seconds: float) -> tuple[bytes, ...]:
    """The clip ``times`` over, with silence between, as one run of packets."""
    clip = _plain(mp3)
    silence = bytes(2 * round(gap_seconds * OUT_RATE))
    return _packets(silence.join([clip] * max(1, times)))


def _plain(mp3: bytes) -> bytes:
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
    plain = b"".join(bytes(frame.planes[0])[: frame.samples * 2] for frame in frames)
    if not plain:
        raise VoiceError("the sound was empty")
    return plain


def _packets(plain: bytes) -> tuple[bytes, ...]:
    encoder = av.CodecContext.create("libopus", "w")
    encoder.sample_rate = OUT_RATE
    encoder.layout = "mono"
    encoder.format = "s16"
    encoder.options = {"frame_duration": str(FRAME_MS), "application": "voip"}
    encoder.open()
    size = encoder.frame_size * 2
    packets: list[bytes] = []
    for start in range(0, len(plain), size):
        # The last piece is padded with silence to a whole packet.
        piece = plain[start : start + size].ljust(size, b"\x00")
        frame = av.AudioFrame(format="s16", layout="mono", samples=encoder.frame_size)
        frame.planes[0].update(piece)
        frame.sample_rate = OUT_RATE
        frame.pts = start // 2
        packets.extend(bytes(packet) for packet in encoder.encode(frame))
    packets.extend(bytes(packet) for packet in encoder.encode(None))
    return tuple(packets)
