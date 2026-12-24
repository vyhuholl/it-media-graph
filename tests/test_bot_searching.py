"""The bot's background search worker (`bot.searching`).

Pins: one job runs and one waits while a third is refused `Busy`; the
bot's event loop stays free while a job runs; the model loads once on
the first job that needs it and retries after a failed load; a job
raising leaves the next running; each job's own connection sees
`statement_timeout` of 30 s; `stop()` joins the worker thread; and
`BotStats.line()` carries the new counter names.

And the translation at the job, where the searcher runs the real ranker
against the database: a search is answered with the translation and
writes nothing; «No translation in time» — the model refusing, the
translator raising, the model slower than the wait — and «No key, no
translation» each still answer a search whose lists are those of a
search that translates nothing. How the lists are made of the two
phrasings is `test_embed_rank`'s; what the model is asked and what it
answers, `test_bot_translation`'s.
"""

import asyncio
import threading
from collections.abc import Callable

import pytest
from embedfakes import FakeEmbeddingModel
from sqlalchemy import event, text
from test_bot_translation import Provider, answered, silent, stand_in
from test_embed_rank import (
    ASIDE,
    ENGLISH,
    NEAR,
    NOW,
    OTHER,
    OWN,
    RUSSIAN,
    ByText,
    _channel,
    _links,
    _post,
    _sown,
)

from itgraph.bot import searching, translation
from itgraph.bot.app import BotStats
from itgraph.bot.searching import Busy, Searcher
from itgraph.bot.translation import Missing, Translator, search_translator
from itgraph.config import settings
from itgraph.db.models import TgChannelLang
from itgraph.db.session import Database
from itgraph.embed.rank import Period
from itgraph.embed.search import Lang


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
    counted: dict[str, int] = {
        "searched": 1,
        "spent": 2,
        "refused": 3,
        "failed_searches": 4,
        "translated": 5,
        "translation_refused": 6,
        "translation_skipped": 7,
        "similar": 8,
        "applications": 9,
        "applications_dropped": 10,
    }
    line = BotStats(**counted).line()
    for name, count in counted.items():
        assert f" {count} {name}" in line


# --- the translation, at the job ----------------------------------------------------


class Refusing:
    """A translator the model refused: asked, it answers nothing."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def translate(self, query: str) -> Missing:
        self.asked.append(query)
        return Missing.REFUSED


class Broken:
    """A translator that raises."""

    async def translate(self, query: str) -> str:
        raise RuntimeError("the translator broke")


def _counted(stats: BotStats) -> tuple[int, int, int]:
    return (
        stats.translated,
        stats.translation_refused,
        stats.translation_skipped,
    )


def _by_text() -> ByText:
    return ByText({RUSSIAN: OWN, ENGLISH: OTHER})


async def _searched(
    database: Database,
    query: str,
    *,
    translator: object | None = None,
    model: Callable[[], FakeEmbeddingModel] | None = None,
    stats: BotStats | None = None,
) -> list[str]:
    """One search through a searcher of its own, as the bot builds one:
    the links of its first page under `Все языки`."""
    searcher = Searcher(
        database.engine.url.render_as_string(hide_password=False),
        model_factory=model or (lambda: FakeEmbeddingModel()),
        stats=stats,
        translator=translator,
    )
    try:
        lists = await searcher.search(query, top=6, now=NOW)
    finally:
        searcher.stop()
    return _links(lists.merged(Period.ALL, Lang.ALL))


async def _both_languages(database: Database, tg_ru: int, tg_en: int) -> None:
    """Russian posts near the Russian phrasing, and one English post on
    the topic — near its translation, and scoring nothing against the
    query as written."""
    async with database.session() as session:
        await _channel(session, tg_ru, lang=TgChannelLang.RU)
        await _sown(
            session, tg_ru, [(n, "просто заметка", OWN) for n in range(1, 4)]
        )
        await _channel(session, tg_en, lang=TgChannelLang.EN)
        await _sown(session, tg_en, [(1, "AI agents for Ansible", ASIDE)])


async def test_a_search_is_answered_with_a_translation_and_writes_nothing(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The job translates, then ranks with the translation: the English
    post is in the page, second to a Russian one, where a search that
    translates nothing has it last. «The translation is kept in memory
    alone»: the search that was translated wrote nothing — neither the
    query nor its translation reaches a table."""
    provider = stand_in(
        monkeypatch, Provider(lambda _request: answered(ENGLISH))
    )
    statements: list[str] = []
    real = Database

    class Recorded(real):
        """The job's database, with every statement it makes kept."""

        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)
            event.listen(
                self.engine.sync_engine,
                "before_cursor_execute",
                lambda _conn, _cursor, statement, *_: statements.append(
                    statement
                ),
            )

    monkeypatch.setattr(searching, "Database", Recorded)
    await _both_languages(database, 50, 51)
    stats = BotStats()

    page = await _searched(
        database,
        RUSSIAN,
        translator=Translator(
            key="fake-translation-key",
            base_url="https://model.invalid/v1",
            model="fake-translator",
        ),
        model=_by_text,
        stats=stats,
    )

    assert page == [_post(50, 1), _post(51, 1), _post(50, 2), _post(50, 3)]
    assert _counted(stats) == (1, 0, 0)
    assert len(provider.requests) == 1

    plain = await _searched(database, RUSSIAN, model=_by_text)
    assert plain == [_post(50, 1), _post(50, 2), _post(50, 3), _post(51, 1)]

    assert statements, "the searches read the database"
    assert all(
        statement.lstrip().upper().startswith(("SELECT", "SHOW"))
        for statement in statements
    )


async def test_no_translation_in_time_still_answers_a_search(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """«No translation in time»: the model refusing, the translator
    raising, and the model slower than the wait — each still answers a
    search whose lists are those of a search that translates nothing,
    and each is counted as the model's refusal. The wait is the
    translator's own, shortened for the test; a second one bounds the
    test."""
    async with database.session() as session:
        await _channel(session, 52)
        await _sown(
            session, 52, [(n, "просто заметка", NEAR) for n in range(1, 6)]
        )
    plain = await _searched(database, RUSSIAN)
    assert len(plain) == 5

    stats = BotStats()
    refusing = Refusing()
    page = await _searched(database, RUSSIAN, translator=refusing, stats=stats)
    assert page == plain
    assert refusing.asked == [RUSSIAN]
    assert _counted(stats) == (0, 1, 0)

    stats = BotStats()
    page = await _searched(database, RUSSIAN, translator=Broken(), stats=stats)
    assert page == plain
    assert _counted(stats) == (0, 1, 0)

    monkeypatch.setattr(translation, "SECONDS", 0.05)
    provider = stand_in(monkeypatch, Provider(silent))
    stats = BotStats()
    async with asyncio.timeout(2):
        page = await _searched(
            database,
            RUSSIAN,
            translator=Translator(
                key="fake-translation-key",
                base_url="https://model.invalid/v1",
                model="fake-translator",
            ),
            stats=stats,
        )
    assert page == plain
    assert _counted(stats) == (0, 1, 0)
    assert len(provider.requests) == 1


async def test_no_key_no_translation(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """«No key, no translation»: with no key configured no translator is
    built, no client is, and no request is made; the search is answered
    with the lists of one that translates nothing."""
    provider = stand_in(monkeypatch, Provider())
    monkeypatch.setattr(settings, "bot_translation_api_key", None)
    async with database.session() as session:
        await _channel(session, 53)
        await _sown(
            session, 53, [(n, "просто заметка", NEAR) for n in range(1, 6)]
        )
    plain = await _searched(database, RUSSIAN)
    stats = BotStats()

    page = await _searched(
        database, RUSSIAN, translator=search_translator(), stats=stats
    )

    assert page == plain
    assert _counted(stats) == (0, 0, 1)
    assert provider.built == [] and provider.requests == []


async def _return[T](value: T) -> T:
    return value
