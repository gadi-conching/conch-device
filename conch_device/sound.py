"""Turns the board's sound into the plain sound speech recognition takes."""

import logging

import av

from conch_device.board import SAMPLE_RATE

logger = logging.getLogger(__name__)

# Plain sound here is always mono and 16-bit, at the rate the board records at.


class OpusToPcm:
    """Unpacks one board's Opus packets, in order, into plain sound.

    Keep one per connection: the decoder carries what it learned from earlier
    packets into the next.
    """

    def __init__(self) -> None:
        self._decoder = av.CodecContext.create("libopus", "r")
        self._decoder.sample_rate = SAMPLE_RATE
        self._decoder.layout = "mono"
        self._decoder.open()
        # The decoder always gives 48 kHz, whatever the board recorded at.
        self._resampler = av.AudioResampler("s16", "mono", SAMPLE_RATE)

    def pcm(self, packet: bytes) -> bytes:
        """The plain sound in this packet. Empty when the packet is unusable:
        one bad packet is a click, not a reason to end the talk."""
        if not packet:
            return b""
        try:
            frames = self._decoder.decode(av.Packet(packet))
        except av.FFmpegError as error:
            logger.warning("Skipped a sound packet: %s", type(error).__name__)
            return b""
        return b"".join(
            bytes(out.planes[0])[: out.samples * 2]
            for frame in frames
            for out in self._resampler.resample(frame)
        )
