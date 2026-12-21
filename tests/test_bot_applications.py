"""Tests for the rate-limited early-access queue (`bot.applications`)."""

import asyncio
import itertools
import logging
from datetime import UTC, datetime

import pytest
from test_bot_handlers import ALL

from itgraph.bot.app import BotStats, Sender, TooFast, run_bot, supervise
from itgraph.bot.applications import (
    APPLICATION_QUEUE_SIZE,
    Application,
    Applications,
    format_application_text,
    open_access_keyboard,
)
from itgraph.bot.destinations import Destination
from itgraph.db.bot_trials import was_requested
from itgraph.db.session import Database

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def now(self) -> float:
        return self.t

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.t += seconds


class ScriptedSender(Sender):
    def __init__(
        self, failures: dict[int, list[Exception]] | None = None
    ) -> None:
        self.calls: list[tuple[float, str, Destination]] = []
        self.failures = failures or {}
        self.operator_sends = 0
        self.clock: FakeClock | None = None

    async def send(
        self, text: str, *, destination: Destination, **_: object
    ) -> int:
        now = self.clock.t if self.clock is not None else 0.0
        if destination == ALL[0]:
            self.operator_sends += 1
            queue = self.failures.get(self.operator_sends)
            if queue:
                exc = queue.pop(0)
                raise exc
        self.calls.append((now, text, destination))
        return len(self.calls)


def _app(index: int) -> Application:
    return Application(
        chat_id=1000 + index,
        account=f"test-app-key-{index:03d}",
        full_name=f"User {index}",
        username=f"user{index}",
    )


async def test_thirty_applications_spaced_five_seconds_and_marked(
    database: Database,
) -> None:
    clock = FakeClock()
    sender = ScriptedSender()
    sender.clock = clock
    stats = BotStats()
    apps = Applications(
        database,
        sender,
        ALL[0],
        stats=stats,
        sleep=clock.sleep,
        clock=clock.now,
        now=lambda: NOW,
    )
    for i in range(30):
        assert apps.enqueue(_app(i)) is True
    for i in range(30):
        assert await apps.process_one(apps._queue.get_nowait()) is True

    op_times = [t for t, _, dest in sender.calls if dest == ALL[0]]
    assert len(op_times) == 30
    for earlier, later in itertools.pairwise(op_times):
        assert later - earlier >= 5.0
    assert stats.applications == 30
    async with database.session() as session:
        assert await was_requested(session, _app(0).account)
        assert await was_requested(session, _app(29).account)


async def test_toofast_retries_then_succeeds_and_three_failures_drop(
    database: Database, caplog: pytest.LogCaptureFixture
) -> None:
    clock = FakeClock()
    sender = ScriptedSender(
        failures={
            1: [TooFast(7)],
            3: [TooFast(3)],
            4: [TooFast(3)],
            5: [TooFast(3)],
        }
    )
    sender.clock = clock
    stats = BotStats()
    apps = Applications(
        database,
        sender,
        ALL[0],
        stats=stats,
        sleep=clock.sleep,
        clock=clock.now,
        now=lambda: NOW,
    )
    # First application hits TooFast(7) then succeeds on try 2.
    assert await apps.process_one(_app(1)) is True
    assert 7.0 in clock.sleeps
    assert stats.applications == 1

    # Second application hits three TooFast(3) refusals and is dropped, unmarked.
    with caplog.at_level(logging.WARNING):
        assert await apps.process_one(_app(2)) is False
    assert stats.applications_dropped == 1
    assert _app(2).account in caplog.text
    assert str(_app(2).chat_id) not in caplog.text
    async with database.session() as session:
        assert not await was_requested(session, _app(2).account)


async def test_duplicate_account_dropped_and_escaping_and_queue_limit(
    database: Database,
) -> None:
    clock = FakeClock()
    sender = ScriptedSender()
    sender.clock = clock
    apps = Applications(
        database,
        sender,
        ALL[0],
        sleep=clock.sleep,
        clock=clock.now,
        now=lambda: NOW,
    )
    # Two queued presses for same account send only once.
    assert await apps.process_one(_app(1)) is True
    assert await apps.process_one(_app(1)) is False
    assert sum(1 for _, _, d in sender.calls if d == ALL[0]) == 1

    # Escaping and callback data length.
    rendered = format_application_text(123456, "Alice <Dev>", "user_1")
    assert "Alice &lt;Dev&gt;" in rendered
    kb = open_access_keyboard(123456)
    assert len(kb[0][0][1].encode()) <= 64

    # Queue holds 100 and rejects the 101st.
    for i in range(APPLICATION_QUEUE_SIZE):
        assert apps.enqueue(_app(i)) is True
    assert apps.enqueue(_app(APPLICATION_QUEUE_SIZE)) is False


async def test_worker_stops_cleanly_under_supervise(
    database: Database,
) -> None:
    apps = Applications(database, ScriptedSender(), ALL[0])
    stop = asyncio.Event()
    delivery = asyncio.create_task(
        run_bot(database, ScriptedSender(), stop=stop)
    )
    worker = asyncio.create_task(apps.run(stop=stop))
    stop.set()
    await supervise([delivery, worker], stop=stop)
    await delivery
    await worker
    assert worker.done()
