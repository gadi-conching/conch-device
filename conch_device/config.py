"""Settings, read once from environment variables."""

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_ANY_BOARD = "any"
_BOARD_CODE = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class Settings:
    conch_api_url: str
    # The same secret the Conch Phone agent signs callers in with.
    conch_secret: str
    # The Conch website, where the short action sounds are kept.
    conch_web_url: str
    # Listening is paid for while it is open, so a board that hears no words
    # for this long is hung up on. No default: whoever runs this picks it.
    listen_silence_seconds: float
    # The boards that may play, by their code (conch_device/identity.py).
    # None: every board may. Play is paid for by whoever runs this server, so
    # a server that strangers can reach should keep a list.
    allowed_boards: frozenset[str] | None
    # Where the boards are, for the clock on their screens: the board takes
    # its time zone from this server, which may run on the far side of the
    # world.
    time_zone: ZoneInfo


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    return Settings(
        conch_api_url=_required(env, "CONCH_API_URL").rstrip("/"),
        conch_secret=_required(env, "CONCH_PHONE_SECRET"),
        conch_web_url=_required(env, "CONCH_WEB_URL").rstrip("/"),
        listen_silence_seconds=_seconds(env, "LISTEN_SILENCE_SECONDS"),
        allowed_boards=_boards(env, "ALLOWED_BOARDS"),
        time_zone=_zone(env, "TIME_ZONE"),
    )


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is missing")
    return value


def _boards(env: Mapping[str, str], name: str) -> frozenset[str] | None:
    raw = _required(env, name).lower()
    if raw == _ANY_BOARD:
        return None
    codes = frozenset(code.strip() for code in raw.split(",") if code.strip())
    if not codes or not all(_BOARD_CODE.fullmatch(code) for code in codes):
        raise ValueError(
            f'{name} must be "{_ANY_BOARD}" or board codes separated by commas'
        )
    return codes


def _zone(env: Mapping[str, str], name: str) -> ZoneInfo:
    raw = _required(env, name)
    try:
        return ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"{name} must be a time zone like Europe/Paris") from None


def _seconds(env: Mapping[str, str], name: str) -> float:
    raw = _required(env, name)
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number of seconds") from None
    if value <= 0:
        raise ValueError(f"{name} must be more than zero")
    return value
