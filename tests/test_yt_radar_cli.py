"""`itgraph yt radar`: the live pass's wiring and the replay's report.

The model is faked, as `test_embed_cli` fakes it; the database is the
throwaway one. The replay reads alerts, posts and stored vectors, and this
module checks what it reports and that it writes nothing.
"""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from embedfakes import FakeEmbeddingModel, vector
from sqlalchemy import text
from typer.testing import CliRunner

from itgraph.cli import app
from itgraph.db import session as db_session
from itgraph.embed import model as embed_model
from itgraph.embed.model import MODEL_KEY

runner = CliRunner()
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def use_model(
    monkeypatch: pytest.MonkeyPatch, fake: FakeEmbeddingModel
) -> None:
    def load(model_dir: object) -> FakeEmbeddingModel:
        return fake

    monkeypatch.setattr(embed_model.EmbeddingModel, "load", staticmethod(load))


def no_database(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> None:
        raise AssertionError("the database was opened")

    monkeypatch.setattr(db_session, "Database", refuse)


async def seed(
    url: str,
    *,
    raised_at: datetime = NOW - timedelta(hours=1),
    post_at: datetime | None = NOW - timedelta(hours=2),
    post_vec: bytes | None = None,
) -> None:
    database = db_session.Database(url)
    try:
        async with database.session() as session:
            await session.execute(
                text(
                    "INSERT INTO yt_channels (channel_id, status, kind, lang, "
                    "discovered_via) VALUES "
                    "('UCfake_channel_000000001', 'seed', 'personal', 'en', "
                    "'manual')"
                )
            )
            await session.execute(
                text(
                    "INSERT INTO yt_raw_videos (video_id, payload, fetched_at, "
                    "discovered_at, discovered_via) VALUES "
                    '(\'fakevid0101\', \'{"snippet": {"title": "Радар", '
                    '"description": "", "channelId": '
                    '"UCfake_channel_000000001", "publishedAt": '
                    '"2026-12-01T00:00:00Z"}, "contentDetails": '
                    '{"duration": "PT12M30S"}}\', :at, :at, \'count\')'
                ),
                {"at": raised_at},
            )
            await session.execute(
                text(
                    "INSERT INTO yt_raw_video_stats (video_id, observed_at, "
                    "views) VALUES ('fakevid0101', :at, 100)"
                ),
                {"at": raised_at},
            )
            await session.execute(
                text(
                    "INSERT INTO yt_alerts (kind, video_id, scored_at, band, "
                    "value, raised_at) VALUES ('views_spike', 'fakevid0101', "
                    ":at, 1, 4, :at)"
                ),
                {"at": raised_at},
            )
            await session.execute(
                text(
                    "INSERT INTO tg_channels (tg_id, username, status, kind, "
                    "lang, discovered_via) VALUES (11, 'fake_channel_11', "
                    "'seed', 'personal', 'ru', 'manual')"
                )
            )
            if post_at is not None:
                await session.execute(
                    text(
                        "INSERT INTO tg_raw_messages (channel_id, msg_id, "
                        "payload) VALUES (11, 1, CAST(:payload AS jsonb))"
                    ),
                    {
                        "payload": (
                            '{"id": 1, "message": "пост", "date": "'
                            + post_at.isoformat()
                            + '"}'
                        )
                    },
                )
                if post_vec is not None:
                    await session.execute(
                        text(
                            "INSERT INTO tg_post_embeddings (channel_id, "
                            "msg_id, model_key, vec) VALUES (11, 1, :model, "
                            ":vec)"
                        ),
                        {"model": MODEL_KEY, "vec": post_vec},
                    )
    finally:
        await database.dispose()


def test_the_replay_reports_each_threshold(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(seed(cli_database, post_vec=vector(0.845, 0.536)))
    use_model(
        monkeypatch,
        FakeEmbeddingModel(passages={"Радар": vector(1.0)}),
    )

    result = runner.invoke(
        app,
        [
            "yt",
            "radar",
            "--replay",
            "--now",
            "2026-12-10T12:00:00+00:00",
            "--since",
            "1",
            "--threshold",
            "0.84",
            "--threshold",
            "0.85",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "threshold 0.84:" in result.output
    assert "threshold 0.85:" in result.output


def test_the_window_ends_at_the_alert(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A post published after the alert was not there when it was raised."""
    asyncio.run(
        seed(
            cli_database,
            raised_at=NOW - timedelta(days=10),
            post_at=NOW - timedelta(days=5),
            post_vec=vector(1.0),
        )
    )
    use_model(
        monkeypatch,
        FakeEmbeddingModel(passages={"Радар": vector(1.0)}),
    )

    result = runner.invoke(
        app,
        [
            "yt",
            "radar",
            "--replay",
            "--now",
            "2026-12-10T12:00:00+00:00",
            "--since",
            "30",
            "--list",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "best 0.000" in result.output


def test_the_listing_names_the_best_match(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(seed(cli_database, post_vec=vector(1.0)))
    use_model(
        monkeypatch,
        FakeEmbeddingModel(passages={"Радар": vector(1.0)}),
    )

    result = runner.invoke(
        app,
        [
            "yt",
            "radar",
            "--replay",
            "--now",
            "2026-12-10T12:00:00+00:00",
            "--since",
            "1",
            "--list",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "best post: @fake_channel_11" in result.output
    assert "https://t.me/fake_channel_11/1" in result.output


def test_a_video_without_a_stored_vector_is_judged_writing_nothing(
    cli_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asyncio.run(seed(cli_database))
    model = FakeEmbeddingModel(passages={"Радар": vector(1.0)})
    use_model(monkeypatch, model)

    result = runner.invoke(
        app,
        [
            "yt",
            "radar",
            "--replay",
            "--now",
            "2026-12-10T12:00:00+00:00",
            "--since",
            "1",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "Радар" in model.passages_seen

    async def written() -> int:
        database = db_session.Database(cli_database)
        try:
            async with database.session() as session:
                return (
                    await session.scalar(
                        text("SELECT count(*) FROM yt_video_embeddings")
                    )
                    or 0
                )
        finally:
            await database.dispose()

    assert asyncio.run(written()) == 0


@pytest.mark.parametrize(
    "options",
    [
        ["--since", "3"],
        ["--fallback-threshold", "0.9"],
        ["--max-families", "2"],
        ["--window-days", "7"],
        ["--list"],
        ["--threshold", "0.8", "--threshold", "0.9"],
    ],
)
def test_each_option_needs_a_replay(
    monkeypatch: pytest.MonkeyPatch, options: list[str]
) -> None:
    no_database(monkeypatch)

    result = runner.invoke(app, ["yt", "radar", *options])

    assert result.exit_code != 0
    assert "--replay" in result.output
