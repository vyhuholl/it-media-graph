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
    """Global vector concurrency slots are saturated.

    ``typical_seconds`` is how long the scans let through lately have
    taken, and ``None`` before one has finished: "retry shortly" tells a
    caller nothing it can wait on, and the wait the gate already gave is a
    fraction of a scan.
    """

    def __init__(self, *, typical_seconds: float | None) -> None:
        self.typical_seconds = typical_seconds
        if typical_seconds is None:
            when = "once the running searches return"
        else:
            when = (
                f"in about {typical_seconds:.0f} s, once the running "
                "searches return (a search by meaning has taken about "
                f"{typical_seconds:.0f} s here)"
            )
        super().__init__(
            "Search service is busy processing other vector scans. "
            f"Retry {when}, or send searches one at a time; "
            "search_content with mode='keyword' needs no vector scan "
            "and no vector quota."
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
        self.total_per_minute = total_per_minute
        self.vector_per_minute = vector_per_minute
        self._window = window_seconds
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._all_hits: dict[str, deque[float]] = {}
        self._vec_hits: dict[str, deque[float]] = {}

    def _prune(self, bucket: deque[float], cutoff: float) -> None:
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def usage(self, subscriber: str) -> tuple[int, int]:
        """Calls this subscriber has in the window: all of them, the vector ones.

        What a response shows beside the day's counters, so a caller pacing
        a batch reads how much of the minute is left instead of meeting it
        as a refusal.
        """
        cutoff = self._clock() - self._window
        with self._lock:
            all_q = self._all_hits.get(subscriber, ())
            vec_q = self._vec_hits.get(subscriber, ())
            return (
                sum(1 for moment in all_q if moment > cutoff),
                sum(1 for moment in vec_q if moment > cutoff),
            )

    def check_and_record(self, subscriber: str, *, is_vector: bool) -> None:
        """Raise ``BurstError`` without recording if a limit would be exceeded."""
        now = self._clock()
        cutoff = now - self._window
        with self._lock:
            all_q = self._all_hits.setdefault(subscriber, deque())
            vec_q = self._vec_hits.setdefault(subscriber, deque())
            self._prune(all_q, cutoff)
            self._prune(vec_q, cutoff)

            if len(all_q) >= self.total_per_minute:
                retry = int(self._window - (now - all_q[0])) + 1
                raise BurstError(retry_after=retry, vector=False)
            if is_vector and len(vec_q) >= self.vector_per_minute:
                retry = int(self._window - (now - vec_q[0])) + 1
                raise BurstError(retry_after=retry, vector=True)

            all_q.append(now)
            if is_vector:
                vec_q.append(now)


class VectorGate:
    """Async semaphore bounding simultaneous brute-force vector scans.

    It also remembers how long the scans it let through took, so a refusal
    can say how long to wait.
    """

    def __init__(
        self,
        *,
        max_concurrent: int,
        wait_seconds: float,
        clock: Callable[[], float] | None = None,
        remembered: int = 20,
    ) -> None:
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._wait_seconds = wait_seconds
        self._clock = clock or time.monotonic
        self._durations: deque[float] = deque(maxlen=remembered)

    def typical_seconds(self) -> float | None:
        """The mean of the last scans' durations, or ``None`` before any."""
        if not self._durations:
            return None
        return sum(self._durations) / len(self._durations)

    @asynccontextmanager
    async def slot(self) -> AsyncIterator[None]:
        try:
            await asyncio.wait_for(
                self._semaphore.acquire(), timeout=self._wait_seconds
            )
        except TimeoutError as exc:
            raise BusyError(typical_seconds=self.typical_seconds()) from exc
        started = self._clock()
        try:
            yield
        finally:
            self._durations.append(max(self._clock() - started, 0.0))
            self._semaphore.release()
