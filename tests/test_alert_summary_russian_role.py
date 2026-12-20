"""The revision behind a summary's Russian text, on a database the
migrations built.

An alert quotes the summary of its video, and in the Russian topic the
Russian text stored beside it where there is one. What is under test here
is what the revision grants for that: under its role the bot quotes the
Russian text — the code's own statements — and the reader selects the
column. Which columns of a summary the bot still cannot read is
`test_alert_summary_role`'s to say. And the revision goes down and up
again, the column and the bot's grant on it with it.

A database of its own, for the reasons `test_alert_roles` gives. Ids are
small and patterned: no real channel or video has them.
"""

import asyncio
from collections.abc import Callable, Iterator
from functools import partial

import pytest
from conftest import alembic, as_role, run_as, scalar_at
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

from itgraph.db.models import YtAlertRoute
from itgraph.db.yt_alerts import claim, summary_text

BOT = "itgraph_bot"
READER = "itgraph_reader"
# The head before the column: one step down takes it.
BEFORE = "5b3fa6fcead1"
VIDEO = "fakevideo70"
SUMMARY = "An invented summary."
RUSSIAN = "Выдуманная аннотация."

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
    (video_id, lang, track_read_at, summarizer_key, text, text_ru,
     input_tokens, output_tokens, summarized_at)
VALUES ('{VIDEO}', 'en', '2026-11-22 12:00+00', 'fake-summarizer',
        '{SUMMARY}', '{RUSSIAN}', 400, 60, '2026-12-06 10:27+00');
"""

GRANTED = (
    "SELECT has_column_privilege("
    f"'{BOT}', 'yt_video_summaries', 'text_ru', 'SELECT')"
)

# Asked where the column may not be there to ask of.
COLUMN_NAMED = (
    "SELECT count(*) FROM information_schema.columns "
    "WHERE table_name = 'yt_video_summaries' AND column_name = 'text_ru'"
)


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("alert_summary_russian", SEED)


async def _quoted(session, *, russian: bool) -> str | None:
    """The alert the bot claims and what its message quotes of the video's
    summary, both read by the queue's own statements."""
    (alert,) = await claim(session, YtAlertRoute.EN, held=False, limit=None)
    return await summary_text(
        session, video_id=alert.video_id, russian=russian
    )


def _in_russian(migrated: URL) -> str | None:
    return asyncio.run(as_role(migrated, BOT, partial(_quoted, russian=True)))


def test_the_bot_quotes_the_russian_text_of_the_alert_it_claims(
    migrated: URL,
) -> None:
    assert _in_russian(migrated) == RUSSIAN


def test_the_reader_selects_the_column(migrated: URL) -> None:
    asyncio.run(
        run_as(migrated, "SELECT text_ru FROM yt_video_summaries", role=READER)
    )


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    def granted() -> object:
        return asyncio.run(scalar_at(migrated, GRANTED))

    def column_named() -> object:
        return asyncio.run(scalar_at(migrated, COLUMN_NAMED))

    assert column_named() == 1
    assert granted() is True

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    # The column is gone, and its grant with it: the privilege cannot even
    # be asked of a column that is not there.
    assert column_named() == 0
    with pytest.raises(DBAPIError, match="does not exist"):
        asyncio.run(
            run_as(
                migrated, "SELECT text_ru FROM yt_video_summaries", role=READER
            )
        )
    # And the queue's own statements — the model at head — cannot run.
    with pytest.raises(DBAPIError, match="does not exist"):
        _in_russian(migrated)

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert column_named() == 1
    assert granted() is True
    # The column came back empty — the downgrade took what it held — so
    # the text is stored again, as the pass would store it.
    asyncio.run(
        run_as(
            migrated,
            f"UPDATE yt_video_summaries SET text_ru = '{RUSSIAN}' "
            f"WHERE video_id = '{VIDEO}'",
        )
    )
    assert _in_russian(migrated) == RUSSIAN
