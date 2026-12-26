"""When to send the next packet of speech to the board.

Sent faster than it plays, sound piles up in the board and the overflow is
thrown away. Sent exactly as it plays, any small delay on the way is heard as
a stutter. So a little is sent ahead and then held steady.
"""

# The stock firmware queues at most 1.2 seconds of incoming sound
# (MAX_DECODE_PACKETS_IN_QUEUE in its audio_service.h). Half of that ahead
# leaves the same again as room before anything would be dropped.
BOARD_BUFFER_SECONDS = 1.2
LEAD_SECONDS = BOARD_BUFFER_SECONDS / 2

# A board switching from listening to speaking is not ready at once. Firmware
# from before 2026-12-17 throws away sound that arrives during the switch;
# newer firmware keeps up to eight packets of it (kTtsStartupFrames in its
# application.h). So that much time is left between telling the board it is
# about to be spoken to and the first sound.
STARTUP_SECONDS = 8 * 0.06


class Pacer:
    """Keeps the board ``lead_seconds`` of sound ahead, never more."""

    def __init__(self, lead_seconds: float, frame_seconds: float) -> None:
        self._lead = lead_seconds
        self._frame = frame_seconds
        # When the board will have played everything sent so far.
        self._played_until = 0.0

    def sent(self, now: float) -> float:
        """A packet went out at ``now``. Seconds to wait before the next."""
        self._played_until = max(self._played_until, now) + self._frame
        return max(0.0, self._played_until - now - self._lead)

    def left_to_play(self, now: float) -> float:
        """Seconds of sent sound the board has not played yet."""
        return max(0.0, self._played_until - now)
