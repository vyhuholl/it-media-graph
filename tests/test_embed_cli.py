"""The two commands over the throwaway database, with the model faked.

``embed`` owns only its wiring — load the model from its settings path,
one ``Database``, one call, print — while ``search`` also owns the
reading of days (``--days``, ``--start``, ``--end``, and the hidden
``--now`` into UTC instants, refusing impossible ranges before touching
the model or database, and naming empty days) and of the language
(``--lang``, naming a language with nothing embedded in it). Everything
else in the tests checks the wiring against the real schema and that a
database with nothing embedded is answered with a sentence rather than
an error.

Sync tests on purpose: the command runs its own ``asyncio.run``, and a
loop still running in a fixture would refuse the start. Seeding uses
``asyncio.run`` too, so every loop is closed before the next begins.
"""

import asyncio
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from embedfakes import FakeEmbeddingModel, vector
from typer.testing import CliRunner
from ytfakes import channel_id

from itgraph.cli import app
from itgraph.db import session as db_session
from itgraph.db.models import (
    Channel,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    TgChannelLang,
    TgPostEmbedding,
    YtChannel,
    YtChannelKind,
    YtDiscoveryPath,
    YtDiscoverySource,
    YtLang,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleChunkEmbedding,
    YtSubtitleEmbedding,
    YtSubtitleKind,
    YtSubtitleLang,
    YtVideoEmbedding,
    YtVideoSummary,
)
from itgraph.embed import model as embed_model

runner = CliRunner()
NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)


def use_model(
    monkeypatch: pytest.MonkeyPatch, fake: FakeEmbeddingModel
) -> None:
    """Load always answers with the fake, whatever the directory says."""

    def load(model_dir: object) -> FakeEmbeddingModel:
        return fake

    monkeypatch.setattr(embed_model.EmbeddingModel, "load", staticmethod(load))


def _seed(url: str, *, with_embedding: bool) -> None:
    async def run() -> None:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                session.add(
                    Channel(
                        tg_id=3,
                        username="fake_named",
                        status=ChannelStatus.SEED,
                        discovered_via=DiscoverySource.MANUAL,
                    )
                )
                await session.flush()
                session.add(
                    RawMessage(
                        channel_id=3,
                        msg_id=10,
                        payload={
                            "id": 10,
                            "message": "the matching post",
                            "date": "2026-11-20T09:00:00+00:00",
                        },
                    )
                )
                session.add(
                    RawMessage(channel_id=3, msg_id=11, payload={"id": 11})
                )
                await session.flush()
                if with_embedding:
                    session.add(
                        TgPostEmbedding(
                            channel_id=3,
                            msg_id=10,
                            model_key="snowflake-arctic-embed-m-v2.0-int8",
                            vec=vector(1.0),
                        )
                    )
        finally:
            await database.dispose()

    asyncio.run(run())


def test_embed_runs_the_loop_and_prints_its_line(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel())
    _seed(cli_database, with_embedding=False)

    result = runner.invoke(app, ["embed"])

    assert result.exit_code == 0
    # One texted post embedded; the media-only message is not a text.
    assert result.output.strip() == (
        "embedded 1 Telegram and 0 YouTube texts, 0 summaries, and chunked "
        "0 subtitle tracks into 0 chunks (snowflake-arctic-embed-m-v2.0-int8)"
    )


def test_search_prints_its_hits(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed(cli_database, with_embedding=True)

    result = runner.invoke(app, ["search", "what it is about"])

    assert result.exit_code == 0
    assert "1.000" in result.output
    assert "telegram" in result.output
    assert "fake_named" in result.output
    assert "https://t.me/fake_named/10" in result.output


def test_search_with_nothing_embedded_says_so_cleanly(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed(cli_database, with_embedding=False)

    result = runner.invoke(app, ["search", "anything"])

    assert result.exit_code == 0
    assert (
        result.output.strip()
        == "nothing to search yet: no text has been embedded by the configured "
        "model"
    )


def _seed_fragment(url: str) -> None:
    """A second video of the same channel, found by a chunk of its
    subtitles: one track, one chunk, whose first line starts at 12:34."""

    async def run() -> None:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                session.add(_video())
                await session.flush()
                session.add(
                    YtRawSubtitle(
                        video_id="fakevideo01",
                        lang=YtSubtitleLang.EN,
                        language="en",
                        kind=YtSubtitleKind.ASR,
                        lines=[
                            {
                                "start": 754_000,
                                "duration": 900,
                                "text": "the line that matches",
                            }
                        ],
                        fetched_at=NOW,
                    )
                )
                await session.flush()
                session.add(
                    YtSubtitleEmbedding(
                        video_id="fakevideo01",
                        lang=YtSubtitleLang.EN,
                        track_read_at=NOW,
                        model_key="snowflake-arctic-embed-m-v2.0-int8",
                    )
                )
                await session.flush()
                session.add(
                    YtSubtitleChunkEmbedding(
                        video_id="fakevideo01",
                        chunk_no=1,
                        first_line=0,
                        last_line=0,
                        vec=vector(1.0),
                    )
                )
        finally:
            await database.dispose()

    asyncio.run(run())


def _video() -> YtRawVideo:
    return YtRawVideo(
        video_id="fakevideo01",
        payload={"snippet": {"title": "A Title That Says Nothing"}},
        fetched_at=NOW,
        discovered_at=NOW,
        discovered_via=YtDiscoveryPath.FIRST,
        due_at=None,
    )


def test_search_prints_a_fragment_with_its_time(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    """Found by a chunk of its subtitles: the line says where in the
    video, and its link opens the video there. Both sources by default,
    so the post is listed too."""
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed(cli_database, with_embedding=True)
    _seed_fragment(cli_database)

    result = runner.invoke(app, ["search", "anything"])

    assert result.exit_code == 0
    assert "telegram" in result.output
    assert " youtube 12:34  " in result.output
    assert "the line that matches" in result.output
    assert (
        "https://www.youtube.com/watch?v=fakevideo01&t=754s" in result.output
    )


def test_search_source_telegram_leaves_youtube_out(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed(cli_database, with_embedding=True)
    _seed_fragment(cli_database)

    result = runner.invoke(app, ["search", "anything", "--source", "tg"])

    assert result.exit_code == 0
    assert "telegram" in result.output
    assert "youtube" not in result.output


def test_search_source_youtube_leaves_telegram_out(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed(cli_database, with_embedding=True)
    _seed_fragment(cli_database)

    result = runner.invoke(app, ["search", "anything", "--source", "yt"])

    assert result.exit_code == 0
    assert "youtube 12:34" in result.output
    assert "telegram" not in result.output


def test_a_missing_model_fails_with_the_loaders_sentence(
    monkeypatch: pytest.MonkeyPatch, cli_database: str, tmp_path: Path
) -> None:
    """The command reaches the model through `EmbeddingModel.load` only.

    A missing directory is that method's error to raise, with the path
    in the message — the command adds nothing of its own.
    """
    # No fake: the real load runs, against an empty directory.
    monkeypatch.setattr("itgraph.config.settings.embed_model_dir", tmp_path)

    result = runner.invoke(app, ["embed"])

    assert result.exit_code != 0
    assert isinstance(result.exception, FileNotFoundError)
    assert str(tmp_path) in str(result.exception)


def _seed_summary(url: str) -> None:
    """A video found by its summary alone: no embedding of its title and
    description, no track, a summary aligned with the query."""

    async def run() -> None:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                session.add(_video())
                await session.flush()
                session.add(
                    YtRawSubtitle(
                        video_id="fakevideo01",
                        lang=YtSubtitleLang.EN,
                        language="en",
                        kind=YtSubtitleKind.ASR,
                        lines=[],
                        fetched_at=NOW,
                    )
                )
                await session.flush()
                session.add(
                    YtVideoSummary(
                        video_id="fakevideo01",
                        lang=YtSubtitleLang.EN,
                        track_read_at=NOW,
                        summarizer_key="fake-summarizer",
                        text="An invented summary.",
                        input_tokens=1,
                        output_tokens=1,
                        summarized_at=NOW,
                        vec=vector(1.0),
                        model_key="snowflake-arctic-embed-m-v2.0-int8",
                    )
                )
        finally:
            await database.dispose()

    asyncio.run(run())


def test_search_prints_a_video_found_by_its_summary_with_its_title(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    """Found by its summary: listed with its title, and a link without a
    time — as a video found by its title and description is."""
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_summary(cli_database)

    result = runner.invoke(app, ["search", "anything"])

    assert result.exit_code == 0, result.output
    assert " youtube  " in result.output
    assert "A Title That Says Nothing" in result.output
    assert "https://www.youtube.com/watch?v=fakevideo01\n" in result.output
    assert "&t=" not in result.output


def test_the_help_says_a_video_is_found_by_its_title_its_summary_its_russian_text_or_its_chunks() -> (
    None
):
    search_help = runner.invoke(app, ["search", "--help"])
    embed_help = runner.invoke(app, ["embed", "--help"])

    # The terminal wraps the help: read it as one line.
    said = " ".join(search_help.output.split())
    assert search_help.exit_code == 0
    assert "by their title and description" in said
    assert "by its summary" in said
    assert "by the Russian text beside it" in said
    assert "a chunk of its subtitles" in said
    assert "the best of its four vectors" in said
    assert "-d" in said
    assert "--days" in said
    assert "--start" in said
    assert "--end" in said
    assert "--now" not in said
    assert embed_help.exit_code == 0
    assert "A video's summary is embedded whole" in " ".join(
        embed_help.output.split()
    )


def _post_link(msg_id: int) -> str:
    return f"https://t.me/fake_named/{msg_id}"


def _video_link(number: int) -> str:
    return f"https://www.youtube.com/watch?v=fakevideo{number:02d}"


def _seed_dated(
    url: str,
    *,
    posts: Sequence[tuple[int, str]] = (),
    videos: Sequence[tuple[int, str]] = (),
) -> None:
    """Seed embedded posts and videos with the given publication instants."""

    async def run() -> None:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                if posts:
                    session.add(
                        Channel(
                            tg_id=3,
                            username="fake_named",
                            status=ChannelStatus.SEED,
                            discovered_via=DiscoverySource.MANUAL,
                        )
                    )
                    await session.flush()
                    for msg_id, published_at in posts:
                        session.add(
                            RawMessage(
                                channel_id=3,
                                msg_id=msg_id,
                                payload={
                                    "id": msg_id,
                                    "message": f"post {msg_id}",
                                    "date": published_at,
                                },
                            )
                        )
                    await session.flush()
                    for msg_id, _ in posts:
                        session.add(
                            TgPostEmbedding(
                                channel_id=3,
                                msg_id=msg_id,
                                model_key="snowflake-arctic-embed-m-v2.0-int8",
                                vec=vector(1.0),
                            )
                        )
                for number, published_at in videos:
                    video_id = f"fakevideo{number:02d}"
                    session.add(
                        YtRawVideo(
                            video_id=video_id,
                            payload={
                                "snippet": {
                                    "title": f"Fake Video {number}",
                                    "channelId": channel_id(1),
                                    "publishedAt": published_at,
                                }
                            },
                            fetched_at=NOW,
                            discovered_at=NOW,
                            discovered_via=YtDiscoveryPath.FIRST,
                            due_at=None,
                        )
                    )
                await session.flush()
                for number, _ in videos:
                    session.add(
                        YtVideoEmbedding(
                            video_id=f"fakevideo{number:02d}",
                            model_key="snowflake-arctic-embed-m-v2.0-int8",
                            content_hash=f"{number:064d}",
                            vec=vector(1.0),
                        )
                    )
        finally:
            await database.dispose()

    asyncio.run(run())


def _seed_video_all_vectors(
    url: str,
    *,
    inside_number: int,
    inside_published: str,
    outside_number: int,
    outside_published: str,
) -> None:
    """Seed one video inside the range (leaning) and one outside it whose
    title and description, summary, the Russian text beside it, and chunk
    are each aligned with the query.
    """

    async def run() -> None:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                for number, published_at in (
                    (inside_number, inside_published),
                    (outside_number, outside_published),
                ):
                    session.add(
                        YtRawVideo(
                            video_id=f"fakevideo{number:02d}",
                            payload={
                                "snippet": {
                                    "title": f"Fake Video {number}",
                                    "channelId": channel_id(1),
                                    "publishedAt": published_at,
                                }
                            },
                            fetched_at=NOW,
                            discovered_at=NOW,
                            discovered_via=YtDiscoveryPath.FIRST,
                            due_at=None,
                        )
                    )
                await session.flush()
                outside_id = f"fakevideo{outside_number:02d}"
                session.add_all(
                    [
                        YtVideoEmbedding(
                            video_id=f"fakevideo{inside_number:02d}",
                            model_key="snowflake-arctic-embed-m-v2.0-int8",
                            content_hash="1" * 64,
                            vec=vector(0.6, 0.8),
                        ),
                        YtVideoEmbedding(
                            video_id=outside_id,
                            model_key="snowflake-arctic-embed-m-v2.0-int8",
                            content_hash="2" * 64,
                            vec=vector(1.0),
                        ),
                        YtRawSubtitle(
                            video_id=outside_id,
                            lang=YtSubtitleLang.EN,
                            language="en",
                            kind=YtSubtitleKind.ASR,
                            lines=[
                                {
                                    "start": 754_000,
                                    "duration": 900,
                                    "text": "outside matching chunk",
                                }
                            ],
                            fetched_at=NOW,
                        ),
                    ]
                )
                await session.flush()
                session.add_all(
                    [
                        YtSubtitleEmbedding(
                            video_id=outside_id,
                            lang=YtSubtitleLang.EN,
                            track_read_at=NOW,
                            model_key="snowflake-arctic-embed-m-v2.0-int8",
                        ),
                        YtVideoSummary(
                            video_id=outside_id,
                            lang=YtSubtitleLang.EN,
                            track_read_at=NOW,
                            summarizer_key="fake-summarizer",
                            text="An invented summary outside the days.",
                            text_ru="Выдуманная аннотация вне дней.",
                            input_tokens=1,
                            output_tokens=1,
                            summarized_at=NOW,
                            vec=vector(1.0),
                            vec_ru=vector(1.0),
                            model_key="snowflake-arctic-embed-m-v2.0-int8",
                        ),
                    ]
                )
                await session.flush()
                session.add(
                    YtSubtitleChunkEmbedding(
                        video_id=outside_id,
                        chunk_no=1,
                        first_line=0,
                        last_line=0,
                        vec=vector(1.0),
                    )
                )
        finally:
            await database.dispose()

    asyncio.run(run())


def _refuse_ranking(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> object:
        raise AssertionError("refused range reached the model or database")

    monkeypatch.setattr(
        embed_model.EmbeddingModel, "load", staticmethod(refuse)
    )
    monkeypatch.setattr(db_session, "Database", refuse)


def _error_text(output: str) -> str:
    """Plain text of a Typer error box, unwrapped across its Rich borders."""
    return " ".join(output.replace("│", " ").split())


@pytest.mark.parametrize("flag", ["--days", "-d"])
def test_search_the_last_few_days(
    monkeypatch: pytest.MonkeyPatch, cli_database: str, flag: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-21T08:00:00+00:00"),
            (102, "2026-11-20T08:00:00+00:00"),
            (103, "2026-11-19T08:00:00+00:00"),
        ],
    )

    result = runner.invoke(
        app,
        [
            "search",
            "anything",
            flag,
            "1",
            "--now",
            "2026-11-21T12:00:00+00:00",
        ],
    )

    assert result.exit_code == 0, result.output
    assert _post_link(101) in result.output
    assert _post_link(102) in result.output
    assert _post_link(103) not in result.output


def test_search_today_alone(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-21T08:00:00+00:00"),
            (102, "2026-11-20T08:00:00+00:00"),
        ],
    )

    result = runner.invoke(
        app,
        [
            "search",
            "anything",
            "--days",
            "0",
            "--now",
            "2026-11-21T12:00:00+00:00",
        ],
    )

    assert result.exit_code == 0, result.output
    assert _post_link(101) in result.output
    assert _post_link(102) not in result.output


def test_search_a_first_day(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-12T23:59:59+00:00"),
            (102, "2026-11-13T09:00:00+00:00"),
        ],
        videos=[(1, "2026-11-15T10:00:00Z")],
    )

    result = runner.invoke(
        app, ["search", "anything", "--start", "2026-11-13"]
    )

    assert result.exit_code == 0, result.output
    assert _post_link(102) in result.output
    assert _video_link(1) in result.output
    assert _post_link(101) not in result.output


def test_search_a_last_day(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-10T12:00:00+00:00"),
            (102, "2026-11-14T00:00:00+00:00"),
        ],
        videos=[(1, "2026-11-13T23:59:59Z")],
    )

    result = runner.invoke(app, ["search", "anything", "--end", "2026-11-13"])

    assert result.exit_code == 0, result.output
    assert _post_link(101) in result.output
    assert _video_link(1) in result.output
    assert _post_link(102) not in result.output


def test_search_a_first_and_a_last_day(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-12T23:00:00+00:00"),
            (102, "2026-11-13T09:00:00+00:00"),
            (103, "2026-11-15T01:00:00+00:00"),
        ],
        videos=[(1, "2026-11-14T18:00:00Z")],
    )

    result = runner.invoke(
        app,
        ["search", "anything", "--start", "2026-11-13", "--end", "2026-11-14"],
    )

    assert result.exit_code == 0, result.output
    assert _post_link(102) in result.output
    assert _video_link(1) in result.output
    assert _post_link(101) not in result.output
    assert _post_link(103) not in result.output


def test_search_a_video_outside_the_days(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_video_all_vectors(
        cli_database,
        inside_number=1,
        inside_published="2026-11-13T12:00:00Z",
        outside_number=2,
        outside_published="2026-11-10T12:00:00Z",
    )

    result = runner.invoke(
        app,
        [
            "search",
            "anything",
            "--source",
            "yt",
            "--top",
            "1",
            "--start",
            "2026-11-13",
            "--end",
            "2026-11-13",
        ],
    )

    assert result.exit_code == 0, result.output
    assert _video_link(1) in result.output
    assert "fakevideo02" not in result.output


def test_search_today_by_the_utc_date(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-20T23:30:00+00:00"),
            (102, "2026-11-21T00:30:00+00:00"),
        ],
    )

    # 2026-11-20T22:00:00-03:00 is 01:00 UTC on 2026-11-21: today is
    # 2026-11-21 in UTC while still 2026-11-20 in the caller's zone.
    result = runner.invoke(
        app,
        [
            "search",
            "anything",
            "--days",
            "0",
            "--now",
            "2026-11-20T22:00:00-03:00",
        ],
    )

    assert result.exit_code == 0, result.output
    assert _post_link(102) in result.output
    assert _post_link(101) not in result.output


def test_search_a_day_s_edges(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-12T23:59:59+00:00"),
            (102, "2026-11-13T00:00:00+00:00"),
            (103, "2026-11-13T23:59:59+00:00"),
            (104, "2026-11-14T00:00:00+00:00"),
        ],
    )

    result = runner.invoke(
        app,
        ["search", "anything", "--start", "2026-11-13", "--end", "2026-11-13"],
    )

    assert result.exit_code == 0, result.output
    assert _post_link(102) in result.output
    assert _post_link(103) in result.output
    assert _post_link(101) not in result.output
    assert _post_link(104) not in result.output


def test_search_a_moment_near_midnight_in_another_zone(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            (101, "2026-11-12T12:00:00+00:00"),
            (102, "2026-11-13T00:30:00+00:00"),
        ],
    )

    result = runner.invoke(
        app, ["search", "anything", "--end", "2026-11-13T01:00:00+03:00"]
    )

    assert result.exit_code == 0, result.output
    assert _post_link(101) in result.output
    assert _post_link(102) not in result.output


def test_search_a_moment_naming_no_zone(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(
        cli_database,
        posts=[
            # 01:30 in +03:00, still 2026-11-12 in UTC.
            (101, "2026-11-12T22:30:00+00:00"),
            # Before 01:00 UTC on 2026-11-13, so only ranked when rounded
            # to the start of the UTC day.
            (102, "2026-11-13T00:30:00+00:00"),
        ],
    )

    with monkeypatch.context() as context:
        context.setenv("TZ", "Europe/Moscow")
        if hasattr(time, "tzset"):
            time.tzset()
        result = runner.invoke(
            app, ["search", "anything", "--start", "2026-11-13T01:00:00"]
        )
    if hasattr(time, "tzset"):
        time.tzset()

    assert result.exit_code == 0, result.output
    assert _post_link(102) in result.output
    assert _post_link(101) not in result.output


@pytest.mark.parametrize(
    ("args", "post_date", "expected"),
    [
        (
            ["--start", "2026-11-13", "--end", "2026-11-13"],
            "2026-11-20T09:00:00+00:00",
            "nothing embedded on 2026-11-13",
        ),
        (
            ["--days", "0", "--now", "2026-11-13T12:00:00+00:00"],
            "2026-11-20T09:00:00+00:00",
            "nothing embedded on 2026-11-13",
        ),
        (
            ["--start", "2026-11-07", "--end", "2026-11-13"],
            "2026-11-20T09:00:00+00:00",
            "nothing embedded between 2026-11-07 and 2026-11-13",
        ),
        (
            ["--days", "6", "--now", "2026-11-13T12:00:00+00:00"],
            "2026-11-20T09:00:00+00:00",
            "nothing embedded between 2026-11-07 and 2026-11-13",
        ),
        (
            ["--start", "2026-11-01"],
            "2026-10-31T09:00:00+00:00",
            "nothing embedded from 2026-11-01",
        ),
        (
            ["--end", "2026-11-01"],
            "2026-11-20T09:00:00+00:00",
            "nothing embedded up to 2026-11-01",
        ),
    ],
)
def test_search_nothing_published_in_the_days(
    monkeypatch: pytest.MonkeyPatch,
    cli_database: str,
    args: list[str],
    post_date: str,
    expected: str,
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_dated(cli_database, posts=[(101, post_date)])

    result = runner.invoke(app, ["search", "anything", *args])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == expected


def test_search_a_first_day_later_than_today_is_an_empty_range(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed(cli_database, with_embedding=True)

    result = runner.invoke(
        app, ["search", "anything", "--start", "2099-01-01"]
    )

    assert result.exit_code == 0, result.output
    assert result.output.strip() == "nothing embedded from 2099-01-01"


@pytest.mark.parametrize(
    "args",
    [
        ["--days", "1", "--start", "2026-11-01"],
        ["--days", "1", "--end", "2026-11-01"],
        # Checked before `--start`'s value is parsed.
        ["--days", "1", "--start", "13.11.2026"],
    ],
)
def test_search_refuses_both_forms(
    monkeypatch: pytest.MonkeyPatch, args: list[str]
) -> None:
    _refuse_ranking(monkeypatch)

    result = runner.invoke(app, ["search", "anything", *args])

    assert result.exit_code == 2
    assert (
        "--days goes without --start and --end: it already names the "
        "first and the last day"
    ) in _error_text(result.output)


@pytest.mark.parametrize("flag", ["--days", "-d"])
def test_search_refuses_a_negative_count(
    monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    _refuse_ranking(monkeypatch)

    result = runner.invoke(app, ["search", "anything", flag, "-1"])

    assert result.exit_code == 2
    assert (
        "Invalid value for '-d' / '--days': -1 is not in the range x>=0."
    ) in _error_text(result.output)


def test_search_refuses_a_last_day_before_the_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _refuse_ranking(monkeypatch)

    result = runner.invoke(
        app,
        ["search", "anything", "--start", "2026-11-05", "--end", "2026-11-01"],
    )

    assert result.exit_code == 2
    assert "--end 2026-11-01 is before --start 2026-11-05" in _error_text(
        result.output
    )


@pytest.mark.parametrize(
    ("args", "option", "value"),
    [
        (["--start", "13.11.2026"], "--start", "13.11.2026"),
        (["--end", "13.11.2026"], "--end", "13.11.2026"),
        # Checked before `--end` is compared with `--start`.
        (
            ["--start", "2026-11-05", "--end", "13.11.2026"],
            "--end",
            "13.11.2026",
        ),
    ],
)
def test_search_refuses_neither_a_date_nor_a_moment(
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
    option: str,
    value: str,
) -> None:
    _refuse_ranking(monkeypatch)

    result = runner.invoke(app, ["search", "anything", *args])

    assert result.exit_code == 2
    assert (
        f"{option} is not a date or a moment, ISO 8601: {value}"
    ) in _error_text(result.output)


# --- embed --fetch --------------------------------------------------------


def _seed_videos(url: str, numbers: Sequence[int]) -> None:
    """Stored videos with a title and no embedding at all."""

    async def run() -> None:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                for number in numbers:
                    session.add(
                        YtRawVideo(
                            video_id=f"fakevideo{number:02d}",
                            payload={
                                "snippet": {
                                    "title": f"Fake Video {number}",
                                    "channelId": channel_id(1),
                                    "publishedAt": "2026-11-21T08:00:00Z",
                                }
                            },
                            fetched_at=NOW,
                            discovered_at=NOW,
                            discovered_via=YtDiscoveryPath.FIRST,
                            due_at=None,
                        )
                    )
        finally:
            await database.dispose()

    asyncio.run(run())


def _embedded_videos(url: str) -> list[str]:
    async def run() -> list[str]:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                rows = (
                    await session.execute(
                        YtVideoEmbedding.__table__.select().order_by(
                            YtVideoEmbedding.video_id
                        )
                    )
                ).all()
                return [row.video_id for row in rows]
        finally:
            await database.dispose()

    return asyncio.run(run())


def test_embed_fetch_embeds_one_video_and_leaves_the_others(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    model = FakeEmbeddingModel()
    use_model(monkeypatch, model)
    _seed_videos(cli_database, [1, 2])

    result = runner.invoke(app, ["embed", "--fetch", "fakevideo01"])

    assert result.exit_code == 0, result.output
    assert model.passages_seen == ["Fake Video 1"]
    assert _embedded_videos(cli_database) == ["fakevideo01"]
    assert "embedded 0 Telegram and 1 YouTube texts" in result.output


def test_embed_fetch_of_an_up_to_date_video_reports_nothing(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel())
    _seed_videos(cli_database, [1])
    runner.invoke(app, ["embed", "--fetch", "fakevideo01"])

    again = FakeEmbeddingModel()
    use_model(monkeypatch, again)
    result = runner.invoke(app, ["embed", "--fetch", "fakevideo01"])

    assert result.exit_code == 0, result.output
    assert again.passages_seen == []
    assert "0 subtitle tracks into 0 chunks" in result.output


def test_embed_fetch_refuses_an_unknown_video(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    model = FakeEmbeddingModel()
    use_model(monkeypatch, model)

    result = runner.invoke(app, ["embed", "--fetch", "fakevideo99"])

    assert result.exit_code == 1
    assert "no video fakevideo99 is stored" in result.output
    assert model.passages_seen == []


def test_embed_fetch_names_a_youtube_video(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _refuse_ranking(monkeypatch)

    result = runner.invoke(
        app, ["embed", "--fetch", "https://t.me/fake_named/10"]
    )

    assert result.exit_code == 2
    assert "--fetch names a video" in _error_text(result.output)


# --- the channels' language --------------------------------------------------

RECENT = "2026-11-20T08:00:00+00:00"
NINE_DAYS_BEFORE = "2026-11-12T08:00:00+00:00"
THE_MODEL = "snowflake-arctic-embed-m-v2.0-int8"
ENGLISH = {
    "https://t.me/fake_named/10",
    "https://www.youtube.com/watch?v=fakevideo01",
}
# The `en` channel's second post, nine days before NOW: ranked where no
# days are given, and out within the last eight.
ENGLISH_OLDER_POST = "https://t.me/fake_named/11"
RUSSIAN = {
    "https://t.me/fake_russian/20",
    "https://www.youtube.com/watch?v=fakevideo02",
}
OUTSIDE_EVERY_LANGUAGE = {
    "https://t.me/fake_unlabelled/30",
    "https://www.youtube.com/watch?v=fakevideo03",
    "https://www.youtube.com/watch?v=fakevideo04",
}


def _links(output: str) -> set[str]:
    """The links a search printed, one a result."""
    return {line.strip() for line in output.splitlines() if "http" in line}


def _seed_by_language(url: str, *, english: bool = True) -> None:
    """A Telegram channel labelled `en`, one `ru` and one with no language,
    an embedded post each, and one more post of the `en` channel nine days
    before NOW; a YouTube channel labelled `en`, one `ru`, one `other` and
    one with none, an embedded video each — the `other` channel's by all
    four of its vectors. Every vector leans towards the query. With
    ``english`` false the `en` channels are there and hold nothing
    embedded."""

    async def run() -> None:
        database = db_session.Database(url)
        try:
            async with database.session() as session:
                session.add_all(
                    Channel(
                        tg_id=tg_id,
                        username=username,
                        status=ChannelStatus.SEED,
                        discovered_via=DiscoverySource.MANUAL,
                        lang=lang,
                    )
                    for tg_id, username, lang in (
                        (3, "fake_named", TgChannelLang.EN),
                        (4, "fake_russian", TgChannelLang.RU),
                        (5, "fake_unlabelled", None),
                    )
                )
                # A YouTube channel with no language is no seed: the
                # inventory's check holds a seed to a label.
                session.add_all(
                    YtChannel(
                        channel_id=channel_id(number),
                        status=status,
                        kind=YtChannelKind.PERSONAL if lang else None,
                        lang=lang,
                        discovered_via=YtDiscoverySource.MANUAL,
                    )
                    for number, status, lang in (
                        (1, ChannelStatus.SEED, YtLang.EN),
                        (2, ChannelStatus.SEED, YtLang.RU),
                        (3, ChannelStatus.SEED, YtLang.OTHER),
                        (4, ChannelStatus.CANDIDATE, None),
                    )
                )
                await session.flush()
                posts = [
                    (3, 10, RECENT),
                    (3, 11, NINE_DAYS_BEFORE),
                    (4, 20, RECENT),
                    (5, 30, RECENT),
                ]
                videos = [1, 2, 3, 4]
                if not english:
                    posts = [post for post in posts if post[0] != 3]
                    videos.remove(1)
                for tg_id, msg_id, published_at in posts:
                    session.add(
                        RawMessage(
                            channel_id=tg_id,
                            msg_id=msg_id,
                            payload={
                                "id": msg_id,
                                "message": f"post {msg_id}",
                                "date": published_at,
                            },
                        )
                    )
                    session.add(
                        TgPostEmbedding(
                            channel_id=tg_id,
                            msg_id=msg_id,
                            model_key=THE_MODEL,
                            vec=vector(1.0),
                        )
                    )
                for number in videos:
                    session.add(
                        YtRawVideo(
                            video_id=f"fakevideo{number:02d}",
                            payload={
                                "snippet": {
                                    "title": f"Fake Video {number}",
                                    "channelId": channel_id(number),
                                    "publishedAt": RECENT,
                                }
                            },
                            fetched_at=NOW,
                            discovered_at=NOW,
                            discovered_via=YtDiscoveryPath.FIRST,
                            due_at=None,
                        )
                    )
                    session.add(
                        YtVideoEmbedding(
                            video_id=f"fakevideo{number:02d}",
                            model_key=THE_MODEL,
                            content_hash=f"{number:064d}",
                            vec=vector(1.0),
                        )
                    )
                await session.flush()
                outside = "fakevideo03"
                session.add_all(
                    [
                        YtRawSubtitle(
                            video_id=outside,
                            lang=YtSubtitleLang.EN,
                            language="en",
                            kind=YtSubtitleKind.ASR,
                            lines=[
                                {
                                    "start": 754_000,
                                    "duration": 900,
                                    "text": "a chunk of it",
                                }
                            ],
                            fetched_at=NOW,
                        ),
                        YtSubtitleEmbedding(
                            video_id=outside,
                            lang=YtSubtitleLang.EN,
                            track_read_at=NOW,
                            model_key=THE_MODEL,
                        ),
                        YtVideoSummary(
                            video_id=outside,
                            lang=YtSubtitleLang.EN,
                            track_read_at=NOW,
                            summarizer_key="fake-summarizer",
                            text="An invented summary.",
                            text_ru="Выдуманная аннотация.",
                            input_tokens=1,
                            output_tokens=1,
                            summarized_at=NOW,
                            vec=vector(1.0),
                            vec_ru=vector(1.0),
                            model_key=THE_MODEL,
                        ),
                    ]
                )
                await session.flush()
                session.add(
                    YtSubtitleChunkEmbedding(
                        video_id=outside,
                        chunk_no=1,
                        first_line=0,
                        last_line=0,
                        vec=vector(1.0),
                    )
                )
        finally:
            await database.dispose()

    asyncio.run(run())


@pytest.mark.parametrize(
    ("lang", "ranked"),
    [("en", ENGLISH), ("ru", RUSSIAN)],
    ids=["English channels alone", "Russian channels alone"],
)
def test_search_within_a_language_ranks_only_the_channels_of_it(
    monkeypatch: pytest.MonkeyPatch,
    cli_database: str,
    lang: str,
    ranked: set[str],
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_by_language(cli_database)

    result = runner.invoke(app, ["search", "anything", "--lang", lang])

    assert result.exit_code == 0, result.output
    # The other language's post and video are not ranked, and neither is
    # a channel of no language nor one labelled `other`.
    expected = ranked | {ENGLISH_OLDER_POST} if lang == "en" else ranked
    assert _links(result.output) == expected


def test_search_a_video_outside_the_language_is_not_listed(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    """A channel labelled `other`: its video would rank by its title and
    description, by its summary, by the Russian text beside it and by a
    chunk, and is outside both languages all the same."""
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_by_language(cli_database)

    for lang, video in (("en", "fakevideo01"), ("ru", "fakevideo02")):
        result = runner.invoke(
            app,
            [
                "search",
                "anything",
                "--source",
                "yt",
                "--lang",
                lang,
                "--top",
                "1",
            ],
        )

        assert result.exit_code == 0, result.output
        assert "fakevideo03" not in result.output, lang
        assert video in result.output, lang


def test_search_a_channel_of_no_language_is_outside_every_language(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_by_language(cli_database)

    for lang in ("en", "ru"):
        result = runner.invoke(app, ["search", "anything", "--lang", lang])

        assert result.exit_code == 0, result.output
        assert not OUTSIDE_EVERY_LANGUAGE & _links(result.output), lang


def test_search_a_language_with_one_source(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_by_language(cli_database)

    result = runner.invoke(
        app, ["search", "anything", "--lang", "en", "--source", "tg"]
    )

    assert result.exit_code == 0, result.output
    assert _links(result.output) == {
        "https://t.me/fake_named/10",
        "https://t.me/fake_named/11",
    }


def test_search_a_language_with_the_days(
    monkeypatch: pytest.MonkeyPatch, cli_database: str
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_by_language(cli_database)

    result = runner.invoke(
        app,
        [
            "search",
            "anything",
            "--lang",
            "en",
            "--days",
            "7",
            "--now",
            "2026-11-21T12:00:00+00:00",
        ],
    )

    assert result.exit_code == 0, result.output
    # The `en` channel's post of nine days ago is out with the `ru`
    # channel's: the days and the language narrow one after the other.
    assert _links(result.output) == ENGLISH


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ([], "nothing embedded in English"),
        (
            ["--days", "7", "--now", "2026-11-21T12:00:00+00:00"],
            "nothing embedded in English between 2026-11-14 and 2026-11-21",
        ),
    ],
    ids=["Nothing in the language", "Nothing in the language within the days"],
)
def test_search_nothing_embedded_in_the_language(
    monkeypatch: pytest.MonkeyPatch,
    cli_database: str,
    args: list[str],
    expected: str,
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_by_language(cli_database, english=False)

    result = runner.invoke(app, ["search", "anything", "--lang", "en", *args])

    assert result.exit_code == 0, result.output
    assert result.output.strip() == expected


@pytest.mark.parametrize(
    "args", [["--lang", "all"], []], ids=["--lang all", "no --lang"]
)
def test_search_every_channel_s_language_ranks_every_text(
    monkeypatch: pytest.MonkeyPatch, cli_database: str, args: list[str]
) -> None:
    use_model(monkeypatch, FakeEmbeddingModel(query=vector(1.0)))
    _seed_by_language(cli_database)

    result = runner.invoke(app, ["search", "anything", *args])

    assert result.exit_code == 0, result.output
    assert _links(result.output) == (
        ENGLISH | RUSSIAN | OUTSIDE_EVERY_LANGUAGE | {ENGLISH_OLDER_POST}
    )


def test_search_refuses_a_language_it_does_not_know(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _refuse_ranking(monkeypatch)

    result = runner.invoke(app, ["search", "anything", "--lang", "fr"])

    assert result.exit_code == 2
    assert "Invalid value for '--lang'" in _error_text(result.output)
