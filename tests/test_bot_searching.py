"""The bot's background search worker (`bot.searching`).

Pins: one job runs and one waits while a third is refused `Busy`; the
bot's event loop stays free while a job runs; the model loads once on
the first job that needs it and retries after a failed load; a job
raising leaves the next running; each job's own connection sees
`statement_timeout` of 30 s; `stop()` joins the worker thread; and
`BotStats.line()` carries the new counter names.
"""

import asyncio
import threading

import pytest
from embedfakes import FakeEmbeddingModel
from sqlalchemy import text

from itgraph.bot.app import BotStats
from itgraph.bot.searching import Busy, Searcher
from itgraph.db.session import Database


async def test_one_running_one_waiting_third_refused_and_loop_stays_free(
    database: Database,
) -> None:
    stats = BotStats()
    searcher = Searcher(
        database.engine.url.render_as_string(hide_password=False),
        model_factory=lambda: FakeEmbeddingModel(),
        stats=stats,
    )
    first_entered = threading.Event()
    release_first = threading.Event()
    order: list[int] = []

    async def first(_db: Database, _model: object) -> int:
        order.append(1)
        first_entered.set()
        release_first.wait(timeout=5)
        return 1

    async def second(_db: Database, _model: object) -> int:
        order.append(2)
        return 2

    try:
        t1 = asyncio.create_task(searcher.run(first))
        await asyncio.to_thread(first_entered.wait, 5)
        t2 = asyncio.create_task(searcher.run(second))
        # Give t2 a turn to enqueue.
        await asyncio.sleep(0.05)

        # Third is refused immediately while first runs and second waits.
        with pytest.raises(Busy):
            await searcher.run(second)
        assert stats.refused == 1

        # Event loop stays responsive while the worker blocks synchronously.
        ticked = False

        async def tick() -> None:
            nonlocal ticked
            await asyncio.sleep(0.01)
            ticked = True

        await tick()
        assert ticked

        release_first.set()
        assert await t1 == 1
        assert await t2 == 2
        assert order == [1, 2]
    finally:
        release_first.set()
        searcher.stop()
    assert not searcher.is_alive()


async def test_model_loads_once_and_retries_after_failure(
    database: Database,
) -> None:
    calls = 0

    def factory() -> FakeEmbeddingModel:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("weights missing")
        return FakeEmbeddingModel()

    stats = BotStats()
    searcher = Searcher(
        database.engine.url.render_as_string(hide_password=False),
        model_factory=factory,
        stats=stats,
    )
    try:
        with pytest.raises(RuntimeError, match="weights missing"):
            await searcher.run(lambda _db, _m: asyncio.sleep(0))
        assert stats.failed_searches == 1
        assert calls == 1

        # Next three jobs: factory succeeds once and is reused.
        for _ in range(3):
            result = await searcher.run(lambda _db, m: _return(m is not None))
            assert result is True
        assert calls == 2
    finally:
        searcher.stop()
    assert not searcher.is_alive()


async def test_raising_job_leaves_next_running_and_sets_statement_timeout(
    database: Database,
) -> None:
    searcher = Searcher(
        database.engine.url.render_as_string(hide_password=False),
        model_factory=lambda: FakeEmbeddingModel(),
    )

    async def boom(_db: Database, _m: object) -> None:
        raise ValueError("bad job")

    async def show_timeout(db: Database, _m: object) -> object:
        async with db.session() as session:
            return await session.scalar(text("SHOW statement_timeout"))

    try:
        with pytest.raises(ValueError, match="bad job"):
            await searcher.run(boom)
        assert await searcher.run(show_timeout) == "30s"
    finally:
        searcher.stop()
    assert not searcher.is_alive()


async def test_needs_model_false_skips_model_load(database: Database) -> None:
    calls = 0

    def factory() -> FakeEmbeddingModel:
        nonlocal calls
        calls += 1
        return FakeEmbeddingModel()

    searcher = Searcher(
        database.engine.url.render_as_string(hide_password=False),
        model_factory=factory,
    )
    try:
        assert await searcher.run(
            lambda _db, m: _return(m is None), needs_model=False
        )
        assert calls == 0
    finally:
        searcher.stop()


def test_bot_stats_line_carries_new_names() -> None:
    line = BotStats(
        searched=1,
        spent=2,
        refused=3,
        failed_searches=4,
        similar=5,
        applications=6,
        applications_dropped=7,
    ).line()
    for name in (
        "searched",
        "spent",
        "refused",
        "failed_searches",
        "similar",
        "applications",
        "applications_dropped",
    ):
        assert name in line


async def _return[T](value: T) -> T:
    return value
