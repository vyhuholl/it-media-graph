"""The revision that reads again the videos a bot check wrote off, on a database the migrations built.

A database of each test's own, brought to the revision before it and sown
by the test with readings as the pass wrote them from 2026-11-29 to
2026-12-18: YouTube's bot check, recorded as a video YouTube will not
serve, beside refusals that are one. What the revision gives back is then
read by the pass's own due list. The revision is what a deploy runs, once:
what the mended pass stores after it is not a later deploy's to touch.
"""

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from conftest import alembic, as_role, run_as, scalar_at
from sqlalchemy import select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession
from ytfakes import channel_id, video_id

from itgraph.config import settings
from itgraph.db.models import YtSubtitleRead
from itgraph.db.yt_subtitles import due_videos

BEFORE = "d3ac9bab8d62"
REVISION = "5b3fa6fcead1"
READER = "itgraph_reader"

# Small and patterned: channel 1, videos 1 to 10.
CHANNEL = channel_id(1)
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)
READ_AT = NOW - 2 * DAY

# Written for the tests, after YouTube's own words: refusals that are one.
PRIVATE = "Private video. If the owner of this video has granted you access, please sign in."
MEMBERS = (
    "Join this channel to get access to members-only content like this video."
)
AGE = "Sign in to confirm your age. This video may be inappropriate for some users."
SKIPPED = "skipped by the operator"


def _bot_check(number: int, apostrophe: str = "’") -> str:
    """What the pass stored for a bot check: the engine's message, naming
    the video — with YouTube's apostrophe, or with the keyboard's."""
    return (
        f"[youtube] {video_id(number)}: Sign in to confirm you{apostrophe}re "
        "not a bot. Use --cookies-from-browser or --cookies for the "
        "authentication."
    )


def _video(number: int, *, published: datetime) -> str:
    return f"""
INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{video_id(number)}',
        '{{"snippet": {{"channelId": "{CHANNEL}",
                      "publishedAt": "{published.isoformat()}"}},
          "contentDetails": {{"duration": "PT10M0S"}}}}',
        '{published.isoformat()}', '{published.isoformat()}', 'count');
"""


def _track(number: int, *, at: datetime) -> str:
    return f"""
INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
VALUES ('{video_id(number)}', 'en', 'en', 'asr',
        '[{{"start": 0, "duration": 1500, "text": "An invented line."}}]',
        '{at.isoformat()}');
"""


def _reading(
    number: int,
    *,
    last: datetime | None,
    reason: str | None = None,
    failures: int = 0,
    first: tuple[datetime, str] | None = None,
    second: tuple[datetime, str] | None = None,
    urgent: tuple[datetime, str] | None = None,
) -> str:
    """A video's row as the pass writes one: each reading the moment it
    was taken at and what it found, the last attempt and the reason."""

    def took(reading: tuple[datetime, str] | None) -> str:
        if reading is None:
            return "NULL, NULL"
        return f"'{reading[0].isoformat()}', '{reading[1]}'"

    said = "NULL" if reason is None else "'" + reason.replace("'", "''") + "'"
    return (
        "INSERT INTO yt_subtitle_reads (video_id, first_read_at, first_outcome, "
        "second_read_at, second_outcome, urgent_read_at, urgent_outcome, "
        f"failures, verdict_failures, last_attempt_at, reason) VALUES ("
        f"'{video_id(number)}', {took(first)}, {took(second)}, {took(urgent)}, "
        f"{failures}, 0, "
        f"{'NULL' if last is None else repr(last.isoformat())}, {said});\n"
    )


# What the pass wrote, by video: the bot check as it read it for the first
# time (1, with YouTube's apostrophe), the second (3), the queue's reading
# (4) and after two failures by the route (9); with the keyboard's
# apostrophe (2); and refusals that are one (5 to 8).
UNREADABLE = "unreadable"
SOWN = (
    f"INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)\n"
    f"VALUES ('{CHANNEL}', 'seed', 'personal', 'en', 'manual');\n"
    + _video(1, published=NOW - 4 * DAY)
    + _reading(
        1, first=(READ_AT, UNREADABLE), last=READ_AT, reason=_bot_check(1)
    )
    + _video(2, published=NOW - 4 * DAY)
    + _reading(
        2, first=(READ_AT, UNREADABLE), last=READ_AT, reason=_bot_check(2, "'")
    )
    + _video(3, published=NOW - 60 * DAY)
    + _track(3, at=NOW - 58 * DAY)
    + _reading(
        3,
        first=(NOW - 58 * DAY, "found"),
        second=(READ_AT, UNREADABLE),
        last=READ_AT,
        reason=_bot_check(3),
    )
    + _video(4, published=NOW - 3 * DAY)
    + _reading(
        4, urgent=(READ_AT, UNREADABLE), last=READ_AT, reason=_bot_check(4)
    )
    + _video(5, published=NOW - 4 * DAY)
    + _reading(5, first=(READ_AT, UNREADABLE), last=READ_AT, reason=PRIVATE)
    + _video(6, published=NOW - 60 * DAY)
    + _track(6, at=NOW - 58 * DAY)
    + _reading(
        6,
        first=(NOW - 58 * DAY, "found"),
        second=(READ_AT, UNREADABLE),
        last=READ_AT,
        reason=MEMBERS,
    )
    + _video(7, published=NOW - 4 * DAY)
    + _reading(
        7,
        first=(NOW - DAY, UNREADABLE),
        second=(NOW - DAY, UNREADABLE),
        last=None,
        reason=SKIPPED,
    )
    + _video(8, published=NOW - 4 * DAY)
    + _reading(8, first=(READ_AT, UNREADABLE), last=READ_AT, reason=AGE)
    + _video(9, published=NOW - 4 * DAY)
    + _reading(
        9,
        first=(NOW - DAY, UNREADABLE),
        last=NOW - DAY,
        failures=2,
        reason=_bot_check(9),
    )
)


def _due(url: URL) -> dict[str, int]:
    """What the pass finds due, and at which reading: its own due list."""

    async def stages(session: AsyncSession) -> dict[str, int]:
        _, due = await due_videos(session, now=NOW, limit=20)
        return {video.video_id: video.stage for video in due}

    return asyncio.run(as_role(url, READER, stages))


def _readings(url: URL) -> list[str]:
    """Every row, as a line: its readings, its reason and its failures."""

    async def lines(session: AsyncSession) -> list[str]:
        rows = await session.execute(
            select(
                YtSubtitleRead.video_id,
                YtSubtitleRead.first_outcome,
                YtSubtitleRead.second_outcome,
                YtSubtitleRead.urgent_outcome,
                YtSubtitleRead.reason,
                YtSubtitleRead.failures,
            ).order_by(YtSubtitleRead.video_id)
        )
        return [
            "|".join(str(part) if part is not None else "-" for part in row)
            for row in rows
        ]

    return asyncio.run(as_role(url, READER, lines))


@pytest.fixture
def migrated(migrated_database: Callable[..., URL]) -> URL:
    """A database of the test's own, at the revision before the one under
    test, so that this one is what the upgrade runs."""
    return migrated_database("subtitles_bot_check", to=BEFORE, own=True)


@pytest.fixture
def backlog_on(monkeypatch: pytest.MonkeyPatch) -> None:
    """The backfill on: a video past the horizon is read at its second age
    only with it."""
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)


def test_the_videos_a_bot_check_wrote_off_are_due_again_and_a_refusal_stays(
    migrated: URL, backlog_on: None
) -> None:
    asyncio.run(run_as(migrated, SOWN))
    # Written off, none is due.
    assert _due(migrated) == {}

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr

    # Never read again — the first time, from the queue, after failures,
    # and with either apostrophe — and read once: due at the second reading.
    assert _due(migrated) == {
        video_id(1): 1,
        video_id(2): 1,
        video_id(3): 2,
        video_id(4): 1,
        video_id(9): 1,
    }
    # The rows of the never-read go, save where a failure is counted. A
    # track stored stays with its first reading; the last attempt stays too,
    # since YouTube was asked for the video then. A refusal that is one
    # stays as the pass wrote it.
    assert _readings(migrated) == [
        f"{video_id(3)}|found|-|-|-|0",
        f"{video_id(5)}|{UNREADABLE}|-|-|{PRIVATE}|0",
        f"{video_id(6)}|found|{UNREADABLE}|-|{MEMBERS}|0",
        f"{video_id(7)}|{UNREADABLE}|{UNREADABLE}|-|{SKIPPED}|0",
        f"{video_id(8)}|{UNREADABLE}|-|-|{AGE}|0",
        f"{video_id(9)}|-|-|-|-|2",
    ]
    assert (
        asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM yt_subtitle_reads "
                f"WHERE video_id = '{video_id(3)}' AND first_read_at = "
                f"'{(NOW - 58 * DAY).isoformat()}' AND last_attempt_at = "
                f"'{READ_AT.isoformat()}'",
            )
        )
        == 1
    )
    assert asyncio.run(
        scalar_at(migrated, "SELECT video_id FROM yt_raw_subtitles")
    ) == video_id(3)
    # The videos themselves stay: the pass reads them again.
    assert (
        asyncio.run(scalar_at(migrated, "SELECT count(*) FROM yt_raw_videos"))
        == 9
    )

    # A refusal the mended pass stores afterwards is not a later deploy's
    # to touch: the revision has run.
    asyncio.run(
        run_as(
            migrated,
            _video(10, published=NOW - 4 * DAY)
            + _reading(
                10, first=(READ_AT, UNREADABLE), last=READ_AT, reason=AGE
            ),
        )
    )
    later = alembic(migrated, "upgrade", REVISION)
    assert later.returncode == 0, later.stdout + later.stderr
    assert "Running upgrade" not in later.stdout + later.stderr
    assert (
        _readings(migrated)[-1] == f"{video_id(10)}|{UNREADABLE}|-|-|{AGE}|0"
    )
    assert _due(migrated) == {
        video_id(1): 1,
        video_id(2): 1,
        video_id(3): 2,
        video_id(4): 1,
        video_id(9): 1,
    }


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    asyncio.run(run_as(migrated, SOWN))

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    # The downgrade does nothing: the rows are as the pass wrote them.
    assert (
        _readings(migrated)[0]
        == f"{video_id(1)}|{UNREADABLE}|-|-|{_bot_check(1)}|0"
    )

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    assert (
        asyncio.run(
            scalar_at(migrated, "SELECT version_num FROM alembic_version")
        )
        == REVISION
    )
    assert _readings(migrated)[0] == f"{video_id(3)}|found|-|-|-|0"
