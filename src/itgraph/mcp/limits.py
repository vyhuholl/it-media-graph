"""In-memory burst limiter and global vector-scan concurrency guard.

Daily quotas are persisted in PostgreSQL (``db.mcp``). This module adds
the fast per-minute burst guard (preventing a looping script from burning
its daily budget or starving other callers) and a bounded global semaphore
over expensive vector scans.
"""

import asyncio
import threading
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

__all__ = [
    "BurstError",
    "BurstLimiter",
    "BusyError",
    "VectorGate",
]


class BurstError(Exception):
    """Caller exceeded per-minute request limit."""

    def __init__(self, *, retry_after: int, vector: bool) -> None:
        self.retry_after = max(retry_after, 1)
        self.vector = vector
        kind = "vector" if vector else "overall"
        super().__init__(
            f"Rate limit exceeded ({kind} calls per minute). "
            f"Retry in {self.retry_after}s."
        )


class BusyError(Exception):
    """Global vector concurrency slots are saturated."""

    def __init__(self) -> None:
        super().__init__(
            "Search service is busy processing other vector scans. "
            "Retry shortly or use search_content with mode='keyword'."
        )


class BurstLimiter:
    """Sliding 60-second per-subscriber call window."""

    def __init__(
        self,
        *,
        total_per_minute: int,
        vector_per_minute: int,
        window_seconds: float = 60.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._total = total_per_minute
        self._vector = vector_per_minute
        self._window = window_seconds
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._all_hits: dict[str, deque[float]] = {}
        self._vec_hits: dict[str, deque[float]] = {}

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def check_and_record(self, subscriber: str, *, is_vector: bool) -> None:
        """Raise ``BurstError`` without recording if a limit would be exceeded."""
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            all_q = self._all_hits.setdefault(subscriber, deque())
            vec_q = self._vec_hits.setdefault(subscriber, deque())
            self._prune(all_q, cutoff)
            self._prune(vec_q, cutoff)
            if not all_q:
                self._all_hits.pop(subscriber, None)
                all_q = deque()
                self._all_hits[subscriber] = all_q
            if not vec_q:
                self._vec_hits.pop(subscriber, None)
                vec_q = deque()
                self._vec_hits[subscriber] = vec_q

            if len(all_q) >= self._total:
                retry = int(self._window - (now - all_q[0])) + 1
                raise BurstError(retry_after=retry, vector=False)
            if is_vector and len(vec_q) >= self._vector:
                retry = int(self._window - (now - vec_q[0])) + 1
                raise BurstError(retry_after=retry, vector=True)

            all_q.append(now)
            if is_vector:
                vec_q.append(now)


class VectorGate:
    """Async semaphore bounding simultaneous brute-force vector scans."""

    def __init__(self, *, max_concurrent: int, wait_seconds: float) -> None:
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._wait_seconds = wait_seconds

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        try:
            await asyncio.wait_for(
                self._semaphore.acquire(), timeout=self._wait_seconds
            )
        except TimeoutError as exc:
            raise BusyError() from exc
        try:
            yield
        finally:
            self._semaphore.release()
