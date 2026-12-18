"""Identifiers and the injectable clock."""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime

_ALPHABET = "0123456789abcdefghjkmnpqrstvwxyz"  # Crockford base32 (lowercase)


def new_id(prefix: str) -> str:
    """Sortable, unguessable id: prefix_<10 chars time><16 chars random>."""
    ms = int(time.time() * 1000)
    t = ""
    for _ in range(10):
        t = _ALPHABET[ms & 31] + t
        ms >>= 5
    r = "".join(secrets.choice(_ALPHABET) for _ in range(16))
    return f"{prefix}_{t}{r}"


class Clock:
    """Injectable clock. Tests and simulations replace ``now``."""

    def __init__(self, fn: Callable[[], datetime] | None = None):
        self._fn = fn or (lambda: datetime.now(UTC))

    def now(self) -> datetime:
        return self._fn()

    def set(self, fn: Callable[[], datetime]) -> None:
        self._fn = fn


clock = Clock()
