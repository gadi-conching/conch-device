"""Settings, read once from environment variables."""

import os
from collections.abc import Mapping
from dataclasses import dataclass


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


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    return Settings(
        conch_api_url=_required(env, "CONCH_API_URL").rstrip("/"),
        conch_secret=_required(env, "CONCH_PHONE_SECRET"),
        conch_web_url=_required(env, "CONCH_WEB_URL").rstrip("/"),
        listen_silence_seconds=_seconds(env, "LISTEN_SILENCE_SECONDS"),
    )


def _required(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is missing")
    return value


def _seconds(env: Mapping[str, str], name: str) -> float:
    raw = _required(env, name)
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number of seconds") from None
    if value <= 0:
        raise ValueError(f"{name} must be more than zero")
    return value
