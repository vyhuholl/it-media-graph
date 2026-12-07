"""The revision that lets the bot read a summary, on a database the
migrations built.

A database of its own, for the reasons `test_alert_roles` gives. An alert
quotes the summary of its video where one is stored, and what is under
test here is what the revision grants for that: under its role the bot
reads from the alert it claims to the summary it quotes — the code's own
statements — and of the summary's row nothing but its video and its text
at this revision. (`c7d38e697506` made the moment it was stored the
bot's too; `test_alert_summary_added_role.py` puts that under test.) It
writes nothing in it. The reader reads the whole row.

Ids are small and patterned: no real channel or video has them.
"""

import asyncio
from collections.abc import Callable, Iterator

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from itgraph.db.models import YtAlertRoute
from itgraph.db.yt_alerts import claim, summary_text

BOT = "itgraph_bot"
READER = "itgraph_reader"
BEFORE = "94747add27b8"
VIDEO = "fakevideo70"
SUMMARY = "An invented summary."

SEED = f"""
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('UCfakeSummary00000000000', 'seed', 'personal', 'en', 'manual');
INSERT INTO yt_raw_videos
    (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{VIDEO}',
        '{{"snippet": {{"channelId": "UCfakeSummary00000000000",
                      "publishedAt": "2026-11-20T12:00:00Z"}},
          "contentDetails": {{"duration": "PT10M0S"}}}}',
        '2026-11-20 12:00+00', '2026-11-20 12:00+00', 'count');
INSERT INTO yt_raw_video_stats (video_id, observed_at, views)
VALUES ('{VIDEO}', '2026-11-20 12:00+00', 100);
INSERT INTO yt_alerts (kind, video_id, scored_at, band, value)
VALUES ('views_spike', '{VIDEO}', '2026-11-20 12:00+00', 1, 4.2);
INSERT INTO yt_raw_subtitles
    (video_id, lang, language, kind, lines, fetched_at)
VALUES ('{VIDEO}', 'en', 'en', 'asr',
        '[{{"start": 0, "duration": 1500, "text": "An invented line."}}]',
        '2026-11-22 12:00+00');
INSERT INTO yt_video_summaries
    (video_id, lang, track_read_at, summarizer_key, text, input_tokens,
     output_tokens, summarized_at)
VALUES ('{VIDEO}', 'en', '2026-11-22 12:00+00', 'fake-summarizer',
        '{SUMMARY}', 400, 60, '2026-12-06 10:27+00');
"""

# Columns the list has never named: what the summary was made from, what
# it cost and the vector made of. Not `summarized_at`, which was one of
# them until `c7d38e697506` named it.
COLUMNS = (
    "lang",
    "track_read_at",
    "summarizer_key",
    "input_tokens",
    "output_tokens",
    "vec",
    "model_key",
    "embedded_at",
)


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("alert_summary", SEED)


async def _quoted_as_bot(url: URL) -> str | None:
    """The alert the bot claims and the summary of its video, both read
    by the queue's own statements, under the bot's role."""
    engine = create_async_engine(url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(f"SET LOCAL ROLE {BOT}"))
            async with AsyncSession(connection) as session:
                (alert,) = await claim(
                    session, YtAlertRoute.EN, held=False, limit=None
                )
                return await summary_text(session, video_id=alert.video_id)
    finally:
        await engine.dispose()


def test_the_bot_reads_the_summary_of_the_alert_it_claims(
    migrated: URL,
) -> None:
    assert asyncio.run(_quoted_as_bot(migrated)) == SUMMARY


@pytest.mark.parametrize("column", COLUMNS)
def test_the_bot_reads_no_other_column_of_a_summary(
    migrated: URL, column: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(
                migrated, f"SELECT {column} FROM yt_video_summaries", role=BOT
            )
        )


@pytest.mark.parametrize(
    "statement",
    (
        "INSERT INTO yt_video_summaries (video_id) VALUES ('fakevideo71')",
        "UPDATE yt_video_summaries SET text = 'rewritten'",
        "DELETE FROM yt_video_summaries",
    ),
)
def test_the_bot_writes_no_summary(migrated: URL, statement: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=BOT))


def test_the_reader_selects_the_whole_row(migrated: URL) -> None:
    asyncio.run(
        run_as(migrated, "SELECT * FROM yt_video_summaries", role=READER)
    )


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    def granted() -> object:
        return asyncio.run(
            scalar_at(
                migrated,
                "SELECT has_column_privilege("
                f"'{BOT}', 'yt_video_summaries', 'text', 'SELECT')",
            )
        )

    assert granted() is True

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert granted() is False
    # Shown by the statement the code makes, not by the code: at this
    # revision the queue's own statements cannot run, the model at head
    # naming a column (`c2c9dd443363`'s rename) that this schema has not.
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(
                migrated,
                f"SELECT text FROM yt_video_summaries WHERE video_id = '{VIDEO}'",
                role=BOT,
            )
        )

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert granted() is True
    assert asyncio.run(_quoted_as_bot(migrated)) == SUMMARY
