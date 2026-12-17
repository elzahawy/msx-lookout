"""In-process sliding-window rate limiter.

Fits the single-process local deployment. A multi-instance deployment would need a
shared store (e.g. Redis); the interface stays the same.
"""

from __future__ import annotations

import threading
import time
from collections import deque


class RateLimiter:
    def __init__(self, clock=time.monotonic) -> None:
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()
        self._clock = clock

    def hit(self, key: str, limit: int, window_seconds: float = 60.0) -> tuple[bool, float]:
        """Record one request. Returns (allowed, retry_after_seconds)."""
        now = self._clock()
        with self._lock:
            q = self._hits.setdefault(key, deque())
            while q and q[0] <= now - window_seconds:
                q.popleft()
            if len(q) >= limit:
                return False, max(0.0, q[0] + window_seconds - now)
            q.append(now)
            if len(self._hits) > 50_000:  # bound memory under abuse
                self._prune(now, window_seconds)
            return True, 0.0

    def _prune(self, now: float, window_seconds: float) -> None:
        for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - window_seconds]:
            del self._hits[k]

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()
