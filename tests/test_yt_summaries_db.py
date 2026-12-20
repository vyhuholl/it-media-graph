"""What the summaries' database module selects, stores and records, on
real rows of a `_test` database.

Due is worked out in SQL over a video's payload, its tracks, its summary
and its record; each rule of the `youtube-summaries` spec's requirements
on what is due is read off rows: which track, under which track and
model, in what order, with the backfill off and on. What a write leaves
on the record — a summary, a refusal, a failure, an attempt, a resume —
is read off the row too.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from yt_subtitles_seed import seed_channel
from yt_summaries_fakes import MODEL, NOW, configure
from yt_summaries_seed import (
    DAY,
    HOUR,
    LATER,
    READ_AT,
    SILENCE,
    ask_for,
    record,
    remove_track,
    reread,
    runs,
    seed,
    seed_video,
    store_track,
    summary,
    written,
)
from ytfakes import video_id

from itgraph.config import settings
from itgraph.db.models import (
    ChannelStatus,
    YtSubtitleKind,
    YtSubtitleLang,
    YtSubtitleRead,
    YtSubtitleReading,
    YtSummaryRunOutcome,
    YtUrgentVideo,
    YtVideoSummary,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import enqueue_urgent
from itgraph.db.yt_summaries import (
    DueVideo,
    Track,
    asked_in_last_day,
    dequeue_settled,
    due_videos,
    load_track,
    one_video,
    open_halt,
    record_attempt,
    record_failure,
    record_refusal,
    record_run,
    resume,
    retry,
    settled,
    store_summary,
    stored,
    tokens_in_last_month,
    waiting_until,
)
from itgraph.db.yt_videos import YtVideoLookupError

EN = YtSubtitleLang.EN
RU = YtSubtitleLang.RU
MANUAL = YtSubtitleKind.MANUAL

MINUTE = timedelta(minutes=1)


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    """The summarizer the tests record under, the backfill off."""
    configure(monkeypatch)


def _video(video: str, lang: YtSubtitleLang = EN) -> DueVideo:
    return DueVideo(video_id=video, lang=lang, track_read_at=READ_AT)


async def _due(database: Database, *, now: datetime = NOW) -> list[DueVideo]:
    async with database.session() as session:
        _, due = await due_videos(session, now=now, limit=100)
    return list(due)


def _keys(due: list[DueVideo]) -> list[tuple[str, YtSubtitleLang]]:
    return [(video.video_id, video.lang) for video in due]


async def _track(
    database: Database, video: str, lang: YtSubtitleLang = EN
) -> Track:
    async with database.session() as session:
        track = await load_track(session, _video(video, lang))
    assert track is not None
    return track


async def _run(
    database: Database,
    outcome: YtSummaryRunOutcome,
    *,
    started_at: datetime = NOW,
    input_tokens: int = 0,
    output_tokens: int = 0,
    wait_until: datetime | None = None,
) -> None:
    async with database.session() as session:
        await record_run(
            session,
            started_at=started_at,
            finished_at=started_at + HOUR,
            outcome=outcome,
            videos_due=0,
            videos_summarized=0,
            videos_refused=0,
            requests=0,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            error=None,
            wait_until=wait_until,
        )


# --- which track, and when again -------------------------------------------


async def test_a_video_with_both_tracks_is_due_from_its_english_one(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    await store_track(database, video, lang=RU)

    due = await _due(database)

    assert _keys(due) == [(video, EN)]
    # And what is sent is that track alone.
    track = await _track(database, video)
    assert track.lang is EN and track.track_read_at == READ_AT
    assert [line["text"] for line in track.lines] == [
        "An invented line.",
        "Another, to have two.",
    ]


async def test_a_video_with_russian_alone_is_due_from_it(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1, lang=RU)

    assert _keys(await _due(database)) == [(video, RU)]


async def test_a_video_with_no_track_is_not_due(
    database: Database, configured: None
) -> None:
    await seed_video(database, 1)

    assert await _due(database) == []


async def test_a_video_of_a_channel_that_is_not_a_seed_is_not_due(
    database: Database, configured: None
) -> None:
    await seed_channel(database, number=2, status=ChannelStatus.CANDIDATE)
    await seed(database, 1, channel=2)

    assert await _due(database) == []


async def test_a_video_summarized_once_is_not_due_again(
    database: Database, configured: None
) -> None:
    """While its track and the model stay: a reading that replaced
    nothing leaves the track as it was, and the video summarized."""
    video = await seed(database, 1)
    await written(database, video, lang=EN, read_at=READ_AT)

    assert await _due(database) == []


async def test_a_better_track_makes_the_video_due_again(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    await written(database, video, lang=EN, read_at=READ_AT)
    await reread(
        database, video, at=LATER, kind=MANUAL, lines=SILENCE + SILENCE
    )

    due = await _due(database)

    assert [(one.video_id, one.lang, one.track_read_at) for one in due] == [
        (video, EN, LATER)
    ]


async def test_the_english_track_s_arrival_makes_the_video_due_again(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1, lang=RU)
    await written(database, video, lang=RU, read_at=READ_AT)
    await store_track(database, video, lang=EN, at=LATER)

    due = await _due(database)

    assert [(one.video_id, one.lang) for one in due] == [(video, EN)]
    assert due[0].track_read_at == LATER


async def test_another_summarizer_makes_every_video_due_again(
    database: Database, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed(database, 1)
    await written(database, video, lang=EN, read_at=READ_AT, summarizer=MODEL)
    assert await _due(database) == []

    monkeypatch.setattr(
        settings, "youtube_summaries_model", "another-summarizer"
    )

    assert _keys(await _due(database)) == [(video, EN)]


async def test_a_removed_track_makes_the_video_due_from_its_other(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    await store_track(database, video, lang=RU)
    await written(database, video, lang=EN, read_at=READ_AT)

    await remove_track(database, video, EN)

    # The old summary is gone with its track.
    assert await summary(database, video) is None
    assert _keys(await _due(database)) == [(video, RU)]


async def test_a_refusal_holds_under_its_track_and_model_only(
    database: Database, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed(database, 1)
    async with database.session() as session:
        await record_refusal(
            session,
            video=_video(video),
            at=NOW,
            reason="An invented reason.",
            asked=True,
        )
    assert await _due(database) == []

    # Another model's chances are its own.
    monkeypatch.setattr(
        settings, "youtube_summaries_model", "another-summarizer"
    )
    assert _keys(await _due(database)) == [(video, EN)]

    # And so is the next track's.
    monkeypatch.setattr(settings, "youtube_summaries_model", MODEL)
    await reread(database, video, at=LATER, kind=MANUAL)
    due = await _due(database)
    assert [(one.video_id, one.track_read_at) for one in due] == [
        (video, LATER)
    ]


# --- the stock, and the order ----------------------------------------------


async def test_while_the_backfill_is_off_only_what_the_loop_still_tracks_is_due(
    database: Database, configured: None
) -> None:
    old = await seed(database, 1, age=60 * DAY, minutes=300.0)
    young = await seed(database, 2, age=10 * DAY)

    assert [one.video_id for one in await _due(database)] == [young]
    assert old


async def test_switched_on_a_video_of_any_age_is_due(
    database: Database,
    configured: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", True)
    old = await seed(database, 1, age=60 * DAY)
    young = await seed(database, 2, age=10 * DAY)

    assert sorted(one.video_id for one in await _due(database)) == sorted(
        [old, young]
    )


async def test_inside_the_horizon_before_past_it_whatever_their_lengths(
    database: Database,
    configured: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", True)
    ten_minutes = await seed(database, 1, age=10 * DAY, minutes=10.0)
    five_hours = await seed(database, 2, age=730 * DAY, minutes=300.0)

    due = await _due(database)

    assert [one.video_id for one in due] == [ten_minutes, five_hours]


async def test_longest_first_and_among_one_length_the_newest(
    database: Database,
    configured: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", True)
    fifty_a_week_old = await seed(database, 1, age=7 * DAY, minutes=50.0)
    five_a_day_old = await seed(database, 2, age=DAY, minutes=5.0)
    twenty_a_day_old = await seed(database, 3, age=DAY, minutes=20.0)
    twenty_a_week_old = await seed(database, 4, age=7 * DAY, minutes=20.0)

    due = await _due(database)

    assert [one.video_id for one in due] == [
        fifty_a_week_old,
        twenty_a_day_old,
        twenty_a_week_old,
        five_a_day_old,
    ]


async def test_one_that_has_failed_comes_after_those_that_have_not(
    database: Database, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", True)
    fifty = await seed(database, 1, age=7 * DAY, minutes=50.0)
    five = await seed(database, 2, age=DAY, minutes=5.0)
    twenty = await seed(database, 3, age=DAY, minutes=20.0)
    async with database.session() as session:
        await record_failure(session, video=_video(fifty), at=NOW)

    due = await _due(database)

    assert [one.video_id for one in due] == [twenty, five, fifty]
    assert [one.failures for one in due] == [0, 0, 1]


async def test_a_limit_bounds_the_list_and_the_count_names_all(
    database: Database, configured: None
) -> None:
    for number in (1, 2, 3):
        await seed(database, number)

    async with database.session() as session:
        total, due = await due_videos(session, now=NOW, limit=2)

    assert (total, len(due)) == (3, 2)


# --- the urgent queue --------------------------------------------------------


async def _queue(database: Database, *videos: str, at: datetime = NOW) -> None:
    async with database.session() as session:
        for video in videos:
            await enqueue_urgent(session, video_id=video, at=at)


async def queued(database: Database) -> list[str]:
    """The videos in the urgent queue."""
    async with database.session() as session:
        rows = await session.scalars(select(YtUrgentVideo))
    return sorted(row.video_id for row in rows)


async def test_a_queued_video_is_summarized_first_whatever_its_length(
    database: Database, configured: None
) -> None:
    """Ten minutes and queued, before two hours inside the horizon that
    the order would take first."""
    queued_ = await seed(database, 1, minutes=10.0)
    inside = await seed(database, 2, minutes=120.0)
    assert _keys(await _due(database)) == [(inside, EN), (queued_, EN)]

    await _queue(database, queued_)

    due = await _due(database)
    assert _keys(due) == [(queued_, EN), (inside, EN)]
    assert [one.urgent for one in due] == [True, False]


async def test_the_queue_comes_before_the_horizon_s_and_the_stock_s(
    database: Database, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_backfill_enabled", True)
    stock_queued = await seed(database, 1, age=730 * DAY, minutes=5.0)
    inside = await seed(database, 2, age=10 * DAY, minutes=10.0)
    stock = await seed(database, 3, age=730 * DAY, minutes=300.0)
    await _queue(database, stock_queued)

    assert [one.video_id for one in await _due(database)] == [
        stock_queued,
        inside,
        stock,
    ]


async def test_while_the_backfill_is_off_a_queued_video_past_the_horizon_is_due(
    database: Database, configured: None
) -> None:
    old = await seed(database, 1, age=60 * DAY)
    young = await seed(database, 2, age=10 * DAY)
    assert [one.video_id for one in await _due(database)] == [young]

    await _queue(database, old)

    assert [one.video_id for one in await _due(database)] == [old, young]


async def test_the_queue_is_taken_oldest_queued_first(
    database: Database, configured: None
) -> None:
    later = await seed(database, 1, minutes=10.0)
    earlier = await seed(database, 2, minutes=50.0)
    await _queue(database, later, at=NOW)
    await _queue(database, earlier, at=NOW - HOUR)

    due = await _due(database)

    assert [one.video_id for one in due] == [earlier, later]


# --- one video, for a summary by hand ----------------------------------------


async def test_one_video_is_handed_over_with_its_searchable_track(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1, age=6 * HOUR)
    await written(database, video, lang=EN, read_at=READ_AT)

    async with database.session() as session:
        one = await one_video(session, video_id=video)

    # Summarized already, and six hours old: handed over all the same.
    assert (one.video_id, one.lang, one.track_read_at, one.urgent) == (
        video,
        EN,
        READ_AT,
        False,
    )


async def test_a_video_nobody_stored_is_not_handed_over(
    database: Database, configured: None
) -> None:
    async with database.session() as session:
        with pytest.raises(
            YtVideoLookupError, match=f"no video {video_id(99)}"
        ):
            await one_video(session, video_id=video_id(99))


async def test_a_video_with_no_track_is_not_handed_over(
    database: Database, configured: None
) -> None:
    video = await seed_video(database, 1)

    async with database.session() as session:
        with pytest.raises(YtVideoLookupError, match="no searchable track"):
            await one_video(session, video_id=video)


async def test_what_needs_no_summary_says_why(
    database: Database, configured: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = await seed(database, 1)
    async with database.session() as session:
        one = await one_video(session, video_id=video)
        assert await settled(session, one) is None

    await written(database, video, lang=EN, read_at=READ_AT)
    async with database.session() as session:
        assert await settled(session, one) == (
            "already summarized under its current track and model"
        )

    # Another model's chances are its own: under one, the video is to be asked.
    monkeypatch.setattr(
        settings, "youtube_summaries_model", "another-summarizer"
    )
    async with database.session() as session:
        assert await settled(session, one) is None
        other = await one_video(session, video_id=video)
        await record_refusal(
            session,
            video=other,
            at=NOW,
            reason="An invented reason.",
            asked=True,
        )
        assert await settled(session, other) == (
            "refused already under its current track and model"
        )


async def test_a_run_clears_the_queue_of_what_is_settled(
    database: Database, configured: None
) -> None:
    """Out of the queue: a video summarized, one refused, and one the
    subtitles pass read and YouTube gave no track. In it: one never read,
    one with a track and no summary yet, and one summarized under another
    model."""
    summarized = await seed(database, 1)
    refused = await seed(database, 2)
    trackless = await seed_video(database, 3)
    never_read = await seed_video(database, 4)
    waiting = await seed(database, 5)
    other_model = await seed(database, 6)
    await written(database, summarized, lang=EN, read_at=READ_AT)
    await written(
        database,
        other_model,
        lang=EN,
        read_at=READ_AT,
        summarizer="another-summarizer",
    )
    async with database.session() as session:
        await record_refusal(
            session,
            video=_video(refused),
            at=NOW,
            reason="An invented reason.",
            asked=True,
        )
        session.add(
            YtSubtitleRead(
                video_id=trackless,
                urgent_read_at=NOW,
                urgent_outcome=YtSubtitleReading.NONE,
                failures=0,
            )
        )
    await _queue(
        database,
        summarized,
        refused,
        trackless,
        never_read,
        waiting,
        other_model,
    )

    async with database.session() as session:
        left = await dequeue_settled(session)

    assert left == 3
    assert await queued(database) == sorted([never_read, waiting, other_model])
    # Nothing left to clear.
    async with database.session() as session:
        assert await dequeue_settled(session) == 0


# --- the ceilings' counts ---------------------------------------------------


async def test_the_day_counts_what_was_asked_in_the_last_24_hours(
    database: Database, configured: None
) -> None:
    for number in (1, 2, 3, 4):
        await seed_video(database, number)
    videos = [video_id(number) for number in (1, 2, 3, 4)]
    async with database.session() as session:
        await ask_for(session, videos[:3], at=NOW)
        await ask_for(session, videos[3:], at=NOW - 25 * HOUR)
        asked = [
            await asked_in_last_day(session, now=NOW + gone)
            for gone in (0 * HOUR, 1 * HOUR, 2 * HOUR, 25 * HOUR)
        ]

    assert asked == [3, 3, 3, 0]


async def test_the_month_counts_the_tokens_of_its_runs(
    database: Database, configured: None
) -> None:
    complete = YtSummaryRunOutcome.COMPLETE
    await _run(database, complete, started_at=NOW - 29 * DAY, input_tokens=100)
    await _run(
        database, complete, started_at=NOW - 31 * DAY, input_tokens=1000
    )
    await _run(
        database, complete, started_at=NOW, input_tokens=7, output_tokens=3
    )

    async with database.session() as session:
        spent = await tokens_in_last_month(session, now=NOW)

    assert spent == 110


# --- what a write leaves ----------------------------------------------------


async def test_a_summary_replaces_the_row_and_clears_its_vector(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    await written(
        database, video, lang=EN, read_at=READ_AT, text="The old one."
    )
    async with database.session() as session:
        row = await session.get(YtVideoSummary, video)
        assert row is not None
        row.vec, row.model_key, row.embedded_at = (
            b"\x00" * 768,
            "fake-embedder",
            NOW,
        )
        await record_failure(session, video=_video(video), at=NOW)
        await record_refusal(
            session,
            video=_video(video),
            at=NOW,
            reason="An invented reason.",
            asked=True,
        )
    at = NOW + HOUR

    track = await _track(database, video)
    async with database.session() as session:
        await store_summary(
            session,
            track=track,
            text="The new one.",
            input_tokens=11,
            output_tokens=2,
            at=at,
        )

    row = await summary(database, video)
    assert row is not None
    assert row.text == "The new one."
    assert (row.lang, row.track_read_at, row.summarizer_key) == (
        EN,
        READ_AT,
        MODEL,
    )
    assert (row.input_tokens, row.output_tokens) == (11, 2)
    assert row.summarized_at == at
    # The vector was the old summary's: it is gone with it.
    assert (row.vec, row.model_key, row.embedded_at) == (None, None, None)
    read = await record(database, video)
    assert read is not None
    assert (read.failures, read.refused_at, read.reason) == (0, None, None)
    assert read.last_attempt_at == at


async def test_a_russian_text_is_stored_beside_the_summary_and_goes_with_it(
    database: Database, configured: None
) -> None:
    """Written with the summary, and replaced with it: none stays beside
    a summary it does not say."""
    video = await seed(database, 1)
    track = await _track(database, video)
    async with database.session() as session:
        await store_summary(
            session,
            track=track,
            text="An invented summary.",
            input_tokens=400,
            output_tokens=60,
            at=NOW,
            text_ru="Выдуманная аннотация.",
        )

    row = await summary(database, video)
    assert row is not None
    assert (row.text, row.text_ru) == (
        "An invented summary.",
        "Выдуманная аннотация.",
    )

    # The track replaced, and the video summarized again from an answer
    # that gave no Russian text.
    await reread(database, video, at=LATER, kind=MANUAL)
    track = await _track(database, video)
    async with database.session() as session:
        await store_summary(
            session,
            track=track,
            text="Made again.",
            input_tokens=1,
            output_tokens=1,
            at=NOW + HOUR,
        )

    row = await summary(database, video)
    assert row is not None
    assert (row.text, row.text_ru) == ("Made again.", None)


async def test_a_failure_is_counted_under_one_track_and_model(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    counts = []
    async with database.session() as session:
        counts.append(
            await record_failure(session, video=_video(video), at=NOW)
        )
        counts.append(
            await record_failure(session, video=_video(video), at=NOW)
        )
    # The next track starts the count over.
    await reread(database, video, at=LATER, kind=MANUAL)
    async with database.session() as session:
        counts.append(
            await record_failure(
                session, video=DueVideo(video, EN, LATER), at=NOW
            )
        )
    # And a summary clears it.
    track = await _track(database, video)
    async with database.session() as session:
        await store_summary(
            session,
            track=track,
            text="An invented summary.",
            input_tokens=1,
            output_tokens=1,
            at=NOW,
        )
        counts.append(
            await record_failure(session, video=_video(video), at=NOW)
        )

    assert counts == [1, 2, 1, 1]


async def test_a_refusal_without_a_request_is_no_ask_of_the_day(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    async with database.session() as session:
        await record_refusal(
            session,
            video=_video(video),
            at=NOW,
            reason="the track has nothing to say",
            asked=False,
        )

    read = await record(database, video)
    assert read is not None
    assert (read.failures, read.refused_at, read.reason) == (
        0,
        NOW,
        "the track has nothing to say",
    )
    assert read.last_attempt_at is None
    async with database.session() as session:
        assert await asked_in_last_day(session, now=NOW) == 0


async def test_an_attempt_is_counted_and_nothing_else(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    async with database.session() as session:
        await record_failure(session, video=_video(video), at=NOW)
        await record_attempt(session, video=_video(video), at=NOW + HOUR)

    read = await record(database, video)
    assert read is not None
    assert (read.failures, read.refused_at, read.last_attempt_at) == (
        1,
        None,
        NOW + HOUR,
    )


# --- the halt, the wait, a retry -------------------------------------------


async def test_every_halted_run_is_resumed_at_once(
    database: Database, configured: None
) -> None:
    halted = YtSummaryRunOutcome.HALTED
    await _run(
        database, YtSummaryRunOutcome.COMPLETE, started_at=NOW - 3 * HOUR
    )
    await _run(database, halted, started_at=NOW - 2 * HOUR)
    await _run(database, halted, started_at=NOW - HOUR)

    async with database.session() as session:
        open_ = await open_halt(session)
        assert open_ is not None and open_.started_at == NOW - HOUR
        resumed = await resume(session, at=NOW)
        assert await open_halt(session) is None

    assert resumed == 2
    assert [(run.outcome, run.resumed_at) for run in await runs(database)] == [
        (YtSummaryRunOutcome.COMPLETE, None),
        (halted, NOW),
        (halted, NOW),
    ]


async def test_no_run_asks_before_the_moment_a_rate_limited_one_named(
    database: Database, configured: None
) -> None:
    limited = YtSummaryRunOutcome.RATE_LIMITED
    async with database.session() as session:
        assert await waiting_until(session, now=NOW) is None

    await _run(
        database, limited, started_at=NOW - 2 * HOUR, wait_until=NOW - HOUR
    )
    async with database.session() as session:
        # A wait that lies in the past holds nobody.
        assert await waiting_until(session, now=NOW) is None

    half_an_hour = NOW + 30 * MINUTE
    await _run(database, limited, started_at=NOW, wait_until=half_an_hour)
    await _run(database, limited, started_at=NOW, wait_until=NOW + 2 * HOUR)
    async with database.session() as session:
        ahead = await waiting_until(session, now=NOW)
        after = await waiting_until(session, now=NOW + 2 * HOUR)

    assert ahead == NOW + 2 * HOUR
    assert after is None


async def test_a_refused_video_is_asked_again_by_hand(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    async with database.session() as session:
        await record_failure(session, video=_video(video), at=NOW)
        await record_refusal(
            session,
            video=_video(video),
            at=NOW,
            reason="An invented reason.",
            asked=True,
        )
    assert await _due(database) == []

    async with database.session() as session:
        assert await retry(session, video_id=video, at=NOW) is True
        # A video that is not stored is left alone.
        assert await retry(session, video_id=video_id(99), at=NOW) is False

    assert _keys(await _due(database)) == [(video, EN)]
    read = await record(database, video)
    assert read is not None
    assert (read.failures, read.refused_at, read.reason) == (0, None, None)
    assert await record(database, video_id(99)) is None


async def test_what_is_stored_of_a_video(
    database: Database, configured: None
) -> None:
    video = await seed(database, 1)
    async with database.session() as session:
        empty = await stored(session, video_id=video)
        assert await stored(session, video_id=video_id(99)) is None
    assert empty is not None and (empty.summary, empty.read) == (None, None)

    await written(database, video, lang=EN, read_at=READ_AT)
    async with database.session() as session:
        await record_refusal(
            session,
            video=_video(video),
            at=NOW,
            reason="An invented reason.",
            asked=True,
        )
        kept = await stored(session, video_id=video)

    assert kept is not None
    assert (
        kept.summary is not None
        and kept.summary.text == "An invented summary."
    )
    assert kept.read is not None and kept.read.reason == "An invented reason."
