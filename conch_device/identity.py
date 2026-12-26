"""Who a board is, so the same board finds its saved game again.

A board says two things about itself when it connects: its hardware address,
and an id of its own that its firmware made up once and keeps. The address is
not secret (anyone nearby can read it, and makers hand them out in order), so
on its own it could be claimed by someone else. The two together cannot be
guessed. They are blended into one code here, so neither leaves this server.
"""

import hashlib
from collections.abc import Mapping


def board_code(headers: Mapping[str, str]) -> str | None:
    """One lasting code for the board, or None when it did not say both
    things about itself: such a board plays as a guest."""
    address = headers.get("device-id", "").strip().lower()
    own_id = headers.get("client-id", "").strip().lower()
    if not address or not own_id:
        return None
    return hashlib.sha256(f"{address}|{own_id}".encode()).hexdigest()
