"""The subtitles schedule on real rows of a `_test` database.

Every scenario of the schedule is answered with publication times that
spell out the case: what is due at a video's first age, what at its
second, what the backfill's switch widens, in what order, and what a
reading, a failure, a refusal, a skip and a run write.
"""

from datetime import datetime, timedelta

import pytest
from yt_subtitles_seed import (
    CHANNEL,
    LINES,
    NOW,
    due_video,
    duration,
    reading,
    seed_channel,
    seed_video,
    track,
)
from ytfakes import channel_id, video_id

from itgraph.config import settings
from itgraph.db.models import (
    YtLang,
    YtSubtitleKind,
    YtSubtitleLang,
    YtSubtitleReading,
    YtSubtitleRunOutcome,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import (
    asked_in_last_day,
    bytes_in_last_month,
    due_videos,
    load_subtitles,
    open_halt,
    record_failure,
    record_reading,
    record_run,
    resume,
    skip,
    store_track,
    stored_kinds,
)

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)

# An invented broadcast that ended when it says.
ENDED = {"actualEndTime": (NOW - 3 * DAY).strftime("%Y-%m-%dT%H:%M:%SZ")}


@pytest.fixture
def schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default ages, the backfill off, and the loop's horizon."""
    monkeypatch.setattr(settings, "youtube_subtitles_first_age_hours", 48)
    monkeypatch.setattr(settings, "youtube_subtitles_second_age_days", 28)
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", False)
    monkeypatch.setattr(settings, "youtube_watch_horizon_days", 29.0)


async def _due(database: Database, *, now: datetime = NOW) -> list[str]:
    async with database.session() as session:
        _, due = await due_videos(session, now=now, limit=100)
    return [video.video_id for video in due]


async def _first(
    database: Database, video: str, outcome: YtSubtitleReading, *, at: datetime
) -> None:
    """A first reading already recorded, as the pass writes one."""
    async with database.session() as session:
        await record_reading(
            session,
            video=due_video(video, at - 3 * DAY),
            outcome=outcome,
            at=at,
        )


# --- the first age -----------------------------------------------------------


async def test_a_video_is_due_at_its_first_age_and_not_before(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    await seed_video(database, 1, published=NOW - 47 * HOUR)

    assert await _due(database) == []


async def test_a_video_is_due_once_its_first_age_passes(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    await seed_video(database, 1, published=NOW - 49 * HOUR)

    assert await _due(database) == [video_id(1)]


async def test_a_video_once_read_is_not_due_again_before_its_second_age(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    await seed_video(database, 1, published=NOW - 10 * DAY)
    await _first(
        database, video_id(1), YtSubtitleReading.FOUND, at=NOW - 8 * DAY
    )

    assert await _due(database) == []


# --- the second age ----------------------------------------------------------


async def test_a_video_is_checked_at_its_second_age(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    too_young = await seed_video(
        database, 1, published=NOW - 27 * DAY - 12 * HOUR
    )
    due = await seed_video(database, 2, published=NOW - 28 * DAY - HOUR)
    for video, then in ((too_young, NOW - 20 * DAY), (due, NOW - 20 * DAY)):
        await _first(database, video, YtSubtitleReading.FOUND, at=then)

    assert await _due(database) == [due]


async def test_a_video_unreadable_at_its_first_reading_is_never_due_again(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 40 * DAY)
    async with database.session() as session:
        await record_reading(
            session,
            video=due_video(video, NOW - 40 * DAY),
            outcome=YtSubtitleReading.UNREADABLE,
            at=NOW - 30 * DAY,
            reason="Private video",
        )

    assert await _due(database) == []


async def test_a_video_read_twice_is_never_due_again(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 60 * DAY)
    async with database.session() as session:
        await record_reading(
            session,
            video=due_video(video, NOW - 60 * DAY),
            outcome=YtSubtitleReading.FOUND,
            at=NOW - 50 * DAY,
        )

    assert await _due(database) == []


# --- the backfill's switch ---------------------------------------------------


async def test_while_the_backfill_is_off_an_old_video_is_not_due(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    old = await seed_video(database, 1, published=NOW - 60 * DAY)
    young = await seed_video(database, 2, published=NOW - 10 * DAY)

    assert old not in await _due(database)
    assert young in await _due(database)


async def test_switched_on_an_old_video_is_due(
    database: Database, schedule: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed_channel(database)
    old = await seed_video(database, 1, published=NOW - 60 * DAY)
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)

    assert await _due(database) == [old]


async def test_a_video_of_a_channel_that_is_no_longer_a_seed_is_not_due(
    database: Database, schedule: None
) -> None:
    from itgraph.db.models import ChannelStatus

    await seed_channel(database, status=ChannelStatus.CANDIDATE)
    await seed_video(database, 1, published=NOW - 10 * DAY)

    assert await _due(database) == []


# --- the order ---------------------------------------------------------------


async def test_longest_first_and_the_newest_among_one_length(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    await seed_video(database, 1, published=NOW - 10 * DAY, minutes=5)
    await seed_video(database, 2, published=NOW - 10 * DAY, minutes=50)
    await seed_video(database, 3, published=NOW - 2 * DAY, minutes=20)
    await seed_video(database, 4, published=NOW - 6 * DAY, minutes=20)

    assert await _due(database) == [
        video_id(2),
        video_id(3),
        video_id(4),
        video_id(1),
    ]


async def test_one_that_failed_is_read_after_those_that_have_not(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    failed = await seed_video(
        database, 1, published=NOW - 10 * DAY, minutes=50
    )
    await seed_video(database, 2, published=NOW - 10 * DAY, minutes=5)
    await seed_video(database, 3, published=NOW - 10 * DAY, minutes=20)
    async with database.session() as session:
        await record_failure(session, video_id=failed, at=NOW - HOUR)

    assert await _due(database) == [video_id(3), video_id(2), video_id(1)]


async def test_inside_the_horizon_before_the_backfill_s(
    database: Database, schedule: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new video, however short, is read before the stock's longest while
    the backfill runs: the horizon comes before the length."""
    await seed_channel(database)
    new = await seed_video(database, 1, published=NOW - 10 * DAY, minutes=10)
    old = await seed_video(
        database, 2, published=NOW - 2 * 365 * DAY, minutes=5 * 60
    )
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)

    assert await _due(database) == [new, old]


async def test_inside_the_horizon_one_that_failed_still_comes_first(
    database: Database, schedule: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The horizon is the first key: a video of the loop's own that has
    failed is read before the backfill's that has not."""
    await seed_channel(database)
    failed = await seed_video(
        database, 1, published=NOW - 10 * DAY, minutes=10
    )
    old = await seed_video(
        database, 2, published=NOW - 400 * DAY, minutes=5 * 60
    )
    async with database.session() as session:
        await record_failure(session, video_id=failed, at=NOW - HOUR)
        await session.commit()
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)

    assert await _due(database) == [failed, old]


async def test_a_shelved_video_is_due_again_at_its_second_age_and_comes_last(
    database: Database, schedule: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A shelved video waits the second age from its last attempt, and
    then comes after everything else due: after one that failed once,
    though that be shorter, and after the backfill's."""
    await seed_channel(database)
    shelved = await seed_video(
        database, 1, published=NOW - 10 * DAY, minutes=50
    )
    failed = await seed_video(database, 2, published=NOW - 10 * DAY, minutes=5)
    await seed_video(database, 3, published=NOW - 400 * DAY)
    async with database.session() as session:
        for _ in range(2):
            await record_failure(
                session,
                video_id=shelved,
                at=NOW - 27 * DAY,
                verdict=True,
            )
        await record_failure(session, video_id=failed, at=NOW - HOUR)
        await session.commit()
    monkeypatch.setattr(settings, "youtube_subtitles_backfill_enabled", True)

    # 27 days after its last attempt: not due.
    assert await _due(database) == [video_id(2), video_id(3)]

    # 29 days after: due again, after everything else.
    assert await _due(database, now=NOW + 2 * DAY) == [
        video_id(2),
        video_id(3),
        video_id(1),
    ]


async def test_a_due_video_carries_its_channel_and_its_language(
    database: Database, schedule: None
) -> None:
    await seed_channel(database, number=2, lang=YtLang.RU)
    video = await seed_video(database, 1, published=NOW - 10 * DAY, channel=2)

    async with database.session() as session:
        _, due = await due_videos(session, now=NOW, limit=10)

    assert due[0].video_id == video
    assert due[0].channel_id == channel_id(2)
    assert due[0].channel_language is YtLang.RU


async def test_how_many_are_due_and_the_first_of_them(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    for number in range(1, 6):
        await seed_video(
            database,
            number,
            published=NOW - 10 * DAY + number * timedelta(minutes=1),
        )

    async with database.session() as session:
        total, due = await due_videos(session, now=NOW, limit=2)

    assert total == 5
    assert [video.video_id for video in due] == [video_id(5), video_id(4)]
    assert all(video.stage == 1 for video in due)


# --- broadcasts --------------------------------------------------------------


async def test_a_broadcast_that_has_not_ended_is_not_due(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    await seed_video(
        database,
        1,
        published=NOW - 5 * DAY,
        broadcast={
            "scheduledStartTime": (NOW - 3 * HOUR).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            "actualStartTime": (NOW - 3 * HOUR).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )
    await seed_video(
        database,
        2,
        published=NOW - 5 * DAY,
        broadcast={
            "scheduledStartTime": (NOW + DAY).strftime("%Y-%m-%dT%H:%M:%SZ")
        },
    )

    assert await _due(database) == []


async def test_a_broadcast_is_due_from_when_it_ended(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    await seed_video(
        database,
        1,
        published=NOW - 10 * DAY,
        broadcast={
            "actualStartTime": (NOW - 9 * DAY).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "actualEndTime": (NOW - 3 * DAY).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )
    await seed_video(
        database,
        2,
        published=NOW - 10 * DAY,
        broadcast={
            "actualStartTime": (NOW - 2 * DAY).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "actualEndTime": (NOW - 20 * HOUR).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )

    assert await _due(database) == [video_id(1)]


# --- what a reading writes ---------------------------------------------------


async def test_a_reading_at_or_past_the_second_age_counts_for_both(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 40 * DAY)
    async with database.session() as session:
        await record_reading(
            session,
            video=due_video(video, NOW - 40 * DAY),
            outcome=YtSubtitleReading.FOUND,
            at=NOW - HOUR,
        )

    row = await reading(database, video)
    assert row is not None
    assert row.first_read_at == row.second_read_at == NOW - HOUR
    assert row.first_outcome == row.second_outcome == YtSubtitleReading.FOUND
    assert row.last_attempt_at == NOW - HOUR
    assert await _due(database) == []


async def test_a_refusal_writes_its_reason_and_the_moment_asked(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)
    async with database.session() as session:
        await record_reading(
            session,
            video=due_video(video, NOW - 10 * DAY),
            outcome=YtSubtitleReading.UNREADABLE,
            at=NOW - HOUR,
            reason="Private video",
        )

    row = await reading(database, video)
    assert row is not None
    assert row.reason == "Private video"
    assert row.last_attempt_at == NOW - HOUR


async def test_two_tracks_are_stored_and_only_a_better_kind_replaces_one(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)

    async with database.session() as session:
        assert await stored_kinds(session, video) == {}
        # The dub's captions as the English track, the original as the Russian.
        await store_track(
            session,
            video_id=video,
            lang=YtSubtitleLang.EN,
            language="en",
            kind=YtSubtitleKind.DUB,
            lines=LINES,
            at=NOW,
        )
        await store_track(
            session,
            video_id=video,
            lang=YtSubtitleLang.RU,
            language="ru",
            kind=YtSubtitleKind.ASR,
            lines=LINES,
            at=NOW,
        )
        await session.commit()

    async with database.session() as session:
        assert await stored_kinds(session, video) == {
            YtSubtitleLang.EN: YtSubtitleKind.DUB,
            YtSubtitleLang.RU: YtSubtitleKind.ASR,
        }
        # A track written by hand in English is the better English track,
        # and is written. The same Russian track again is not: it stays,
        # with its time.
        written = await store_track(
            session,
            video_id=video,
            lang=YtSubtitleLang.EN,
            language="en",
            kind=YtSubtitleKind.MANUAL,
            lines=LINES[:1],
            at=NOW + HOUR,
        )
        same = await store_track(
            session,
            video_id=video,
            lang=YtSubtitleLang.RU,
            language="ru",
            kind=YtSubtitleKind.ASR,
            lines=LINES,
            at=NOW + HOUR,
        )
        await session.commit()
    assert (written, same) == (True, False)
    english = await track(database, video)
    russian = await track(database, video, lang=YtSubtitleLang.RU)
    assert english is not None and russian is not None
    assert (english.kind, english.fetched_at, english.lines) == (
        YtSubtitleKind.MANUAL,
        NOW + HOUR,
        LINES[:1],
    )
    assert (russian.kind, russian.fetched_at, russian.lines) == (
        YtSubtitleKind.ASR,
        NOW,
        LINES,
    )


# --- failures and skips ------------------------------------------------------


async def test_a_failure_counts_and_leaves_the_video_due(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)
    async with database.session() as session:
        await record_failure(session, video_id=video, at=NOW - 2 * HOUR)
        await record_failure(session, video_id=video, at=NOW - HOUR)
        await session.commit()

    row = await reading(database, video)
    assert row is not None
    assert row.failures == 2
    assert row.first_read_at is None
    assert row.last_attempt_at == NOW - HOUR
    assert await _due(database) == [video]


async def test_a_verdict_failure_is_counted_as_one_and_shelves_at_the_second(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)
    async with database.session() as session:
        # A failure of the route's, then one verdict: nothing is shelved.
        assert not await record_failure(
            session, video_id=video, at=NOW - 4 * HOUR
        )
        assert not await record_failure(
            session, video_id=video, at=NOW - 3 * HOUR, verdict=True
        )
        # The second verdict shelves the video.
        assert await record_failure(
            session, video_id=video, at=NOW - 2 * HOUR, verdict=True
        )
        await session.commit()

    row = await reading(database, video)
    assert row is not None
    assert (row.failures, row.verdict_failures) == (3, 2)
    # Nothing is marked by it, and it is not asked for before the second
    # age from its last attempt.
    assert row.first_read_at is None
    assert await _due(database) == []
    assert await _due(database, now=NOW + 27 * DAY) == []


async def test_a_video_is_skipped_by_hand(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)
    async with database.session() as session:
        assert not await skip(
            session, video_id=video_id(9), at=NOW, reason="skipped"
        )
        assert await skip(
            session, video_id=video, at=NOW, reason="skipped by the operator"
        )
        await session.commit()

    row = await reading(database, video)
    assert row is not None
    assert (
        row.first_outcome == row.second_outcome == YtSubtitleReading.UNREADABLE
    )
    assert row.reason == "skipped by the operator"
    assert await _due(database) == []


# --- the ceilings' sources ---------------------------------------------------


async def test_what_the_day_and_the_month_have_spent(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)
    async with database.session() as session:
        await record_failure(session, video_id=video, at=NOW - 2 * HOUR)
        await record_run(
            session,
            started_at=NOW - 40 * DAY,
            finished_at=NOW - 40 * DAY,
            outcome=YtSubtitleRunOutcome.COMPLETE,
            videos_due=1,
            videos_read=1,
            found=1,
            none=0,
            unreadable=0,
            requests=4,
            bytes=10**9,
            error=None,
        )
        await record_run(
            session,
            started_at=NOW - DAY,
            finished_at=NOW - DAY,
            outcome=YtSubtitleRunOutcome.COMPLETE,
            videos_due=1,
            videos_read=1,
            found=1,
            none=0,
            unreadable=0,
            requests=4,
            bytes=2 * 10**9,
            error=None,
        )
        await session.commit()

    async with database.session() as session:
        assert await asked_in_last_day(session, now=NOW) == 1
        assert await asked_in_last_day(session, now=NOW + 23 * HOUR) == 0
        assert await bytes_in_last_month(session, now=NOW) == 2 * 10**9
        assert await bytes_in_last_month(session, now=NOW + 30 * DAY) == 0


# --- runs and the halt -------------------------------------------------------


async def test_a_run_halted_keeps_the_next_one_from_starting_until_resumed(
    database: Database, schedule: None
) -> None:
    async with database.session() as session:
        await record_run(
            session,
            started_at=NOW - 2 * HOUR,
            finished_at=NOW - 2 * HOUR,
            outcome=YtSubtitleRunOutcome.COMPLETE,
            videos_due=0,
            videos_read=0,
            found=0,
            none=0,
            unreadable=0,
            requests=0,
            bytes=0,
            error=None,
        )
        await record_run(
            session,
            started_at=NOW - HOUR,
            finished_at=NOW - HOUR,
            outcome=YtSubtitleRunOutcome.HALTED,
            videos_due=5,
            videos_read=2,
            found=2,
            none=0,
            unreadable=0,
            requests=8,
            bytes=10**7,
            error="Sign in to confirm you're not a bot",
        )
        await session.commit()

    async with database.session() as session:
        halt = await open_halt(session)
    assert halt is not None and halt.finished_at == NOW - HOUR

    async with database.session() as session:
        assert await resume(session, at=NOW) == 1
        await session.commit()
    async with database.session() as session:
        assert await open_halt(session) is None
        assert await resume(session, at=NOW) == 0


async def test_a_video_s_stored_tracks_are_read_back_the_english_one_first(
    database: Database, schedule: None
) -> None:
    await seed_channel(database)
    video = await seed_video(database, 1, published=NOW - 10 * DAY)
    async with database.session() as session:
        # The Russian one stored first, to show the order is not the store's.
        await store_track(
            session,
            video_id=video,
            lang=YtSubtitleLang.RU,
            language="ru",
            kind=YtSubtitleKind.ASR,
            lines=LINES,
            at=NOW,
        )
        await store_track(
            session,
            video_id=video,
            lang=YtSubtitleLang.EN,
            language="en",
            kind=YtSubtitleKind.DUB,
            lines=LINES[:1],
            at=NOW + HOUR,
        )
        await session.commit()

    async with database.session() as session:
        stored = await load_subtitles(session, video_id=video)
        assert await load_subtitles(session, video_id=video_id(9)) == []

    assert [(track.lang, track.language, track.kind) for track in stored] == [
        (YtSubtitleLang.EN, "en", YtSubtitleKind.DUB),
        (YtSubtitleLang.RU, "ru", YtSubtitleKind.ASR),
    ]
    assert [track.fetched_at for track in stored] == [NOW + HOUR, NOW]
    assert stored[0].lines == LINES[:1] and stored[1].lines == LINES


def test_the_fixture_s_lengths_are_youtube_s() -> None:
    assert duration(50) == "PT0H50M0S"
    assert duration(12.5) == "PT0H12M30S"
    assert CHANNEL == 1
