"""The bot's search on a worker thread of its own.

A search is seconds of synchronous work — reading vectors by block,
decoding, matrix products. On the bot's event loop it would hold back
webhook answers and alert delivery for that long. ``Searcher`` runs one
job at a time on a single worker thread, lets at most one more wait,
and refuses a third at once with ``Busy`` so a burst cannot pile up
behind it.

The embedding model loads lazily on the first job that needs it and
stays loaded. A failed load is logged, counted, and retried on the next
search; ``similar`` ranks a stored vector and never loads the model.

Each job runs under its own event loop with a ``Database`` built for
that loop and disposed when the job finishes, under a 30-second
``statement_timeout`` so a stalled read ends as an error rather than
wedging the thread. Handlers wait at most 60 seconds for a job.

A job translates the query first, where the searcher holds a translator
(``bot.translation``): one request, bounded by the translator, and a
search is never lost to the model — without a translation in time the
lists are those of a search without one. What became of it is counted.
"""

import asyncio
import concurrent.futures
import logging
import queue
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from numpy.typing import NDArray

from itgraph.bot.app import BotStats
from itgraph.bot.translation import Missing, Translator
from itgraph.config import settings
from itgraph.db.session import Database
from itgraph.embed.model import MODEL_KEY, EmbeddingModel
from itgraph.embed.rank import Lists, rank, rank_against
from itgraph.embed.search import BLOCK

__all__ = ["Busy", "Searcher"]

logger = logging.getLogger(__name__)

# At most one job running and one waiting in the queue.
MAX_IN_FLIGHT = 2
STATEMENT_TIMEOUT_MS = 30_000
WAIT_SECONDS = 60.0

_STOP = object()


class Busy(Exception):
    """A job is already running and another is already waiting."""


@dataclass(frozen=True, slots=True)
class _Job[T]:
    work: Callable[[Database, EmbeddingModel | None], Awaitable[T]]
    future: concurrent.futures.Future[T]
    needs_model: bool


def _default_model_factory() -> EmbeddingModel:
    return EmbeddingModel.load(settings.embed_model_dir)


class Searcher:
    """Single-worker search runner isolated from the bot's event loop."""

    def __init__(
        self,
        database_url: str,
        *,
        model_factory: Callable[[], EmbeddingModel] | None = None,
        statement_timeout_ms: int = STATEMENT_TIMEOUT_MS,
        wait_seconds: float = WAIT_SECONDS,
        stats: BotStats | None = None,
        model_key: str = MODEL_KEY,
        block: int = BLOCK,
        translator: Translator | None = None,
    ) -> None:
        self._database_url = database_url
        self._model_factory = model_factory or _default_model_factory
        self._statement_timeout_ms = statement_timeout_ms
        self._wait_seconds = wait_seconds
        self._stats = stats
        self._model_key = model_key
        self._block = block
        self._translator = translator

        self._lock = threading.Lock()
        self._in_flight = 0
        self._stopped = False
        self._model: EmbeddingModel | None = None
        self._queue: queue.Queue[_Job[Any] | object] = queue.Queue()
        self._thread: threading.Thread | None = None

    def _ensure_started(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(
                target=self._loop, name="itgraph-search", daemon=True
            )
            self._thread.start()

    def _loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is _STOP:
                return
            assert isinstance(item, _Job)
            try:
                self._run_job(item)
            finally:
                with self._lock:
                    self._in_flight -= 1

    def _run_job(self, job: _Job[Any]) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            result = loop.run_until_complete(self._execute(job))
        except Exception as exc:
            logger.debug("bot search worker job failed", exc_info=True)
            if not job.future.done():
                job.future.set_exception(exc)
        else:
            if not job.future.done():
                job.future.set_result(result)
        finally:
            asyncio.set_event_loop(None)
            loop.close()

    async def _execute(self, job: _Job[Any]) -> Any:
        model: EmbeddingModel | None = None
        if job.needs_model:
            if self._model is None:
                try:
                    self._model = self._model_factory()
                except Exception:
                    logger.warning(
                        "failed to load embedding model for bot search",
                        exc_info=True,
                    )
                    if self._stats is not None:
                        self._stats.failed_searches += 1
                    raise
            model = self._model
        database = Database(
            self._database_url,
            statement_timeout_ms=self._statement_timeout_ms,
        )
        try:
            return await job.work(database, model)
        finally:
            await database.dispose()

    async def run[T](
        self,
        work: Callable[[Database, EmbeddingModel | None], Awaitable[T]],
        *,
        needs_model: bool = True,
    ) -> T:
        """Schedule ``work`` on the worker thread and wait up to
        ``wait_seconds`` for its result."""
        with self._lock:
            if self._stopped:
                raise RuntimeError("searcher is stopped")
            if self._in_flight >= MAX_IN_FLIGHT:
                if self._stats is not None:
                    self._stats.refused += 1
                raise Busy("search worker is busy")
            self._in_flight += 1
            self._ensure_started()
            future: concurrent.futures.Future[T] = concurrent.futures.Future()
            self._queue.put(
                _Job(work=work, future=future, needs_model=needs_model)
            )

        return await asyncio.wait_for(
            asyncio.wrap_future(future), timeout=self._wait_seconds
        )

    async def search(
        self,
        query: str,
        *,
        top: int = 20,
        now: datetime | None = None,
    ) -> Lists:
        """Rank the corpus against ``query`` using the lazily loaded model
        — by the query, and by its translation too where the translator
        gave one in time."""
        started = time.monotonic()

        async def work(
            database: Database, model: EmbeddingModel | None
        ) -> Lists:
            assert model is not None
            return await rank(
                database,
                model,
                query,
                translated=await self._translated(query),
                top=top,
                model_key=self._model_key,
                block=self._block,
                now=now,
            )

        lists = await self.run(work, needs_model=True)
        logger.info("bot search finished in %.2fs", time.monotonic() - started)
        return lists

    async def _translated(self, query: str) -> str | None:
        """The query in the other language, or ``None``: where no
        translator is held, where the model was left alone, or where it
        was asked and gave none — refused, too slow, or broken. Each is
        counted, so the first weeks show how often the model failed the
        search."""
        stats = self._stats
        if self._translator is None:
            if stats is not None:
                stats.translation_skipped += 1
            return None
        try:
            answer = await self._translator.translate(query)
        except Exception:
            # As one that returned nothing: a search is never lost to the
            # model.
            logger.warning("bot search translation failed", exc_info=True)
            answer = Missing.REFUSED
        if isinstance(answer, str):
            if stats is not None:
                stats.translated += 1
            return answer
        if stats is not None:
            if answer is Missing.REFUSED:
                stats.translation_refused += 1
            else:
                stats.translation_skipped += 1
        return None

    async def similar(
        self,
        vector: NDArray[np.float32],
        *,
        without: str,
        top: int = 5,
        now: datetime | None = None,
    ) -> Lists:
        """Rank the corpus against a stored vector without loading the model."""
        started = time.monotonic()

        async def work(
            database: Database, _model: EmbeddingModel | None
        ) -> Lists:
            return await rank_against(
                database,
                vector,
                without=without,
                top=top,
                model_key=self._model_key,
                block=self._block,
                now=now,
            )

        lists = await self.run(work, needs_model=False)
        logger.info(
            "bot similar search finished in %.2fs", time.monotonic() - started
        )
        return lists

    def is_alive(self) -> bool:
        """Whether the worker thread is currently running."""
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def stop(self, timeout: float = 10.0) -> None:
        """Ask the worker thread to stop and wait for it to join."""
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            thread = self._thread
            if thread is None:
                return
            self._queue.put(_STOP)
        thread.join(timeout=timeout)
