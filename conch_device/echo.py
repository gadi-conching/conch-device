"""The echo: keeps a few seconds of the board's sound and gives it back.

The board's own packets are played back as they came, so no audio library is
involved.
"""

ECHO_FRAMES = 50  # three seconds at 60 ms a packet


class Echo:
    """Keeps the sound of one take and gives it back when the take is full."""

    def __init__(self, frames: int = ECHO_FRAMES) -> None:
        self._size = frames
        self._take: tuple[bytes, ...] | None = None

    def listening(self) -> None:
        """The board started listening: begin a fresh take."""
        self._take = ()

    def hear(self, frame: bytes) -> tuple[bytes, ...] | None:
        """Add one frame. Returns the whole take once, when it is full."""
        if self._take is None:
            return None
        take = (*self._take, frame)
        if len(take) < self._size:
            self._take = take
            return None
        self._take = None
        return take
