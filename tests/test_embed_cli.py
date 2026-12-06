"""The two commands over the throwaway database, with the model faked.

The commands own only their wiring — load the model from its settings
path, one ``Database``, one call, print — so that is all these tests
check: the loop runs against the real schema, the summary is the
command's line, and a database with nothing embedded is answered with a
sentence rather than an error.

Sync tests on purpose: the command runs its own ``asyncio.run``, and a
loop still running in a fixture would refuse the start. Seeding uses
``asyncio.run`` too, so every loop is closed before the next begins.
"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path

import pytest
from embedfakes import FakeEmbeddingModel, vector
from typer.testing import CliRunner

from itgraph.cli import app
from itgraph.db import session as db_session
from itgraph.db.models import (
    Channel,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    TgPostEmbedding,
    YtDiscoveryPath,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleChunkEmbedding,
    YtSubtitleEmbedding,
    YtSubtitleKind,
    YtSubtitleLang,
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
                            model_key="multilingual-e5-small-o4",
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
        "0 subtitle tracks into 0 chunks (multilingual-e5-small-o4)"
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
    assert "nothing to search yet" in result.output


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
                        model_key="multilingual-e5-small-o4",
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
                        model_key="multilingual-e5-small-o4",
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


def test_the_help_says_a_video_is_found_by_its_title_its_summary_or_its_chunks() -> (
    None
):
    search_help = runner.invoke(app, ["search", "--help"])
    embed_help = runner.invoke(app, ["embed", "--help"])

    # The terminal wraps the help: read it as one line.
    said = " ".join(search_help.output.split())
    assert search_help.exit_code == 0
    assert "by their summary" in said
    assert "the best of its three vectors" in said
    assert embed_help.exit_code == 0
    assert "A video's summary is embedded as one text" in " ".join(
        embed_help.output.split()
    )
