"""A per-client limit on searches, so visitors cannot use up the providers' monthly quota.

The counts live in memory: the app runs as one process on Render, and a restart only
gives everyone a fresh hour. Several processes would each keep their own counts (see
docs/decisions.md).
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable

from fastapi import Request

# Cloudflare, in front of Render, sets this header to the visitor's address and replaces
# any value the visitor sent. X-Forwarded-For is not used: Render only appends to it, so its
# first entry is whatever the visitor wrote.
CLIENT_IP_HEADER = "cf-connecting-ip"

# Forget clients that have not searched for an hour once this many are remembered.
_SWEEP_AT = 10_000


def client_ip(request: Request) -> str:
    """The visitor's address: Cloudflare's header on Render, else the connection's address."""
    forwarded = request.headers.get(CLIENT_IP_HEADER, "").strip()
    if forwarded:
        return forwarded
    return request.client.host if request.client else "unknown"


class RateLimiter:
    """Allows `limit` hits per key in any window of `window` seconds (a sliding window)."""

    def __init__(
        self, limit: int, window: float = 3600, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> float | None:
        """Counts one hit for `key`. Returns None if allowed, else the seconds to wait."""
        now = self._clock()
        with self._lock:
            if len(self._hits) >= _SWEEP_AT:
                self._sweep(now)
            hits = self._hits.setdefault(key, deque())
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                # The oldest hit in the window leaves it first and frees a place.
                return hits[0] + self.window - now
            hits.append(now)
            return None

    def _sweep(self, now: float) -> None:
        for key in [k for k, hits in self._hits.items() if not hits or hits[-1] <= now - self.window]:
            del self._hits[key]


def wait_text(seconds: float) -> str:
    """'1 minute', '25 minutes': always rounded up, so trying again then works."""
    minutes = max(1, math.ceil(seconds / 60))
    return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"
