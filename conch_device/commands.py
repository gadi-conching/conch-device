"""The few things a player can say that are for the board itself, not for the
game: its volume, its screen, how it is doing.

Only a whole line of exactly these words counts. Anything longer is a line
in the adventure, where "louder" may well be part of what the player does.
"""

import re
from dataclasses import dataclass
from typing import Literal

VOLUME_STEP = 10
BRIGHTNESS_STEP = 20
_FULL = 100


@dataclass(frozen=True)
class Change:
    """Set the board's volume or brightness: ``by`` so much, or ``to`` a
    level from 0 to 100."""

    what: Literal["volume", "brightness"]
    by: int | None = None
    to: int | None = None


@dataclass(frozen=True)
class Report:
    """Say how the board is doing: battery, volume, brightness."""


Command = Change | Report

_STEPS: tuple[tuple[str, Change], ...] = (
    (r"louder|volume up|turn it up", Change("volume", by=VOLUME_STEP)),
    (r"quieter|softer|volume down|turn it down", Change("volume", by=-VOLUME_STEP)),
    (r"brighter", Change("brightness", by=BRIGHTNESS_STEP)),
    (r"dimmer|darker", Change("brightness", by=-BRIGHTNESS_STEP)),
)
_LEVEL = re.compile(r"(volume|brightness)(?: to)? (\d{1,3})")
_REPORT = re.compile(r"battery|status")


def command(said: str) -> Command | None:
    """What the player asked of the board, or None for a line of the game."""
    words = re.sub(r"[^a-z0-9 ]", "", said.lower()).strip()
    words = re.sub(r"\s+", " ", words).removesuffix(" please")
    for pattern, change in _STEPS:
        if re.fullmatch(pattern, words):
            return change
    level = _LEVEL.fullmatch(words)
    if level:
        what: Literal["volume", "brightness"] = (
            "volume" if level.group(1) == "volume" else "brightness"
        )
        return Change(what, to=min(int(level.group(2)), _FULL))
    return Report() if _REPORT.fullmatch(words) else None
