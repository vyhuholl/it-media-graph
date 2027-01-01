"""The radar's candidates, as the scoring pass records them.

Driven through the pass's own writers: `raise_yt_spikes` writes the alerts
and `record_candidates` decides which of them is a candidate, in the same
transaction. The world is synthetic (`ytscoring`) and every id invented.
"""

from datetime import UTC, datetime, timedelta

import pytest
import ytscoring
from sqlalchemy import text
from ytfakes import channel_id, video_id

from itgraph.config import Settings, settings
from itgraph.db.models import (
    BotSubscriber,
    Channel,
    ChannelKind,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    TgChannelLang,
    TgPostEmbedding,
    YtAlertKind,
    YtLang,
    YtRadarBasis,
    YtRadarVerdict,
    YtVideoFormat,
)
from itgraph.db.session import Database
from itgraph.db.yt_alerts import raise_yt_spikes
from itgraph.db.yt_baselines import load_languages
from itgraph.db.yt_radar import (
    make_copies,
    ready_candidates,
    record_candidates,
    record_verdict,
    russian_channels,
    window_posts,
)
from itgraph.scoring.fold import Head, Placed
from itgraph.scoring.score import Score, Spike
from itgraph.scoring.yt_refresh import refresh_yt_baselines
from itgraph.scoring.yt_run import sweep_yt_scoring

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)

PINNED = (
    "youtube_baseline_min_band_samples",
    "youtube_baseline_min_band_spread_posts",
    "youtube_baseline_min_channel_videos",
    "youtube_baseline_recent_videos",
    "youtube_baseline_recent_min_videos",
)

# A six-video channel is small; these let a reference be found in it.
FLOORS = {
    "youtube_baseline_min_band_samples": 3,
    "youtube_baseline_min_band_spread_posts": 5,
    "youtube_baseline_min_channel_videos": 3,
    "youtube_baseline_recent_videos": 5,
    "youtube_baseline_recent_min_videos": 3,
}

FORMATS = {
    video_id(101): YtVideoFormat.LONG,
    video_id(102): YtVideoFormat.LONG,
    video_id(103): YtVideoFormat.LONG,
    video_id(104): YtVideoFormat.LONG,
}


@pytest.fixture(autouse=True)
def shipped(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in PINNED:
        monkeypatch.setattr(
            settings, name, Settings.model_fields[name].default
        )
    for name, value in FLOORS.items():
        monkeypatch.setattr(settings, name, value)


async def world(database: Database) -> None:
    """One channel of each label, and a long video of each."""
    for number, lang in ((1, "en"), (2, "ru"), (3, "other")):
        await ytscoring.seed_channel(database, number, lang=lang)
    await ytscoring.seed_videos(
        database,
        [
            ytscoring.Video(
                number=number,
                channel=channel,
                published=NOW - timedelta(days=1),
                readings=((NOW - timedelta(hours=1), 100, 10, 1),),
            )
            for number, channel in ((101, 1), (102, 1), (103, 2), (104, 3))
        ],
    )


def spike(
    number: int,
    channel: int,
    *,
    kind: YtAlertKind = YtAlertKind.VIEWS_SPIKE,
    at: datetime = NOW - timedelta(hours=1),
) -> Spike[str, str]:
    metric = {
        YtAlertKind.VIEWS_SPIKE: "views",
        YtAlertKind.LIKE_SPIKE: "likes",
        YtAlertKind.COMMENT_SPIKE: "comments",
    }[kind]
    return Spike(
        post_key=(channel_id(channel), video_id(number)),
        score=Score(
            metric=metric,
            age=timedelta(hours=1),
            observed=100,
            expected=10,
            z=4.0,
        ),
        crossed_at=at,
        scored_at=at,
    )


async def a_candidate(
    database: Database, *, number: int = 101, channel: int = 1
) -> int:
    """Raise one alert and record it; returns the alert's id."""
    await world(database)
    async with database.session() as session:
        raised = await raise_yt_spikes(
            session, [Placed(spike=spike(number, channel), into=None)]
        )
        await record_candidates(
            session,
            raised.rows,
            channels={video_id(number): channel_id(channel)},
            formats=FORMATS,
            languages=await load_languages(session),
            at=NOW,
        )
    return raised.rows[0][0]


async def record_in(
    database: Database,
    placed: list[Placed[str, str]],
    *,
    channels: dict[str, str],
) -> tuple[tuple[int, YtAlertKind, str], ...]:
    """Raise the spikes and record their rows, as the pass does."""
    async with database.session() as session:
        raised = await raise_yt_spikes(session, placed)
        await record_candidates(
            session,
            raised.rows,
            channels=channels,
            formats=FORMATS,
            languages=await load_languages(session),
            at=NOW,
        )
    return raised.rows


async def candidates(database: Database) -> list[tuple[str, int]]:
    async with database.session() as session:
        rows = await session.execute(
            text(
                "SELECT video_id, alert_id FROM yt_radar_candidates "
                "ORDER BY video_id"
            )
        )
        return [(video, alert) for video, alert in rows.tuples()]


async def urgent(database: Database) -> list[str]:
    async with database.session() as session:
        rows = await session.execute(
            text("SELECT video_id FROM yt_urgent_videos ORDER BY video_id")
        )
        return list(rows.scalars())


async def test_a_long_english_alert_records_a_candidate(
    database: Database,
) -> None:
    alert_id = await a_candidate(database)

    assert await candidates(database) == [(video_id(101), alert_id)]
    assert await urgent(database) == [video_id(101)]


async def test_a_second_alert_adds_none(database: Database) -> None:
    first = await a_candidate(database)

    [(alert_id, _, _)] = await record_in(
        database,
        [Placed(spike=spike(101, 1, kind=YtAlertKind.LIKE_SPIKE), into=None)],
        channels={video_id(101): channel_id(1)},
    )

    assert alert_id != first
    assert await candidates(database) == [(video_id(101), first)]
    assert await urgent(database) == [video_id(101)]


@pytest.mark.parametrize(
    ("number", "channel", "fmt", "lang"),
    [
        # A short: not the topic radar's.
        (101, 1, YtVideoFormat.SHORT, YtLang.EN),
        # A Russian channel: the Russian side is already what it compares to.
        (103, 2, YtVideoFormat.LONG, YtLang.RU),
        # An unlabelled one, here labelled `other`.
        (104, 3, YtVideoFormat.LONG, YtLang.OTHER),
    ],
)
async def test_what_is_not_a_long_english_video_records_nothing(
    database: Database,
    number: int,
    channel: int,
    fmt: YtVideoFormat,
    lang: YtLang,
) -> None:
    await world(database)
    async with database.session() as session:
        raised = await raise_yt_spikes(
            session, [Placed(spike=spike(number, channel), into=None)]
        )
        await record_candidates(
            session,
            raised.rows,
            channels={video_id(number): channel_id(channel)},
            formats={video_id(number): fmt},
            languages={channel_id(channel): lang},
            at=NOW,
        )

    assert await candidates(database) == []
    assert await urgent(database) == []


async def test_a_folded_alert_s_video_is_a_candidate_naming_it(
    database: Database,
) -> None:
    head = await a_candidate(database)

    [(folded, _, _)] = await record_in(
        database,
        [
            Placed(
                spike=spike(102, 1),
                into=Head(
                    alert_id=head,
                    post_key=(channel_id(1), video_id(101)),
                    raised_at=NOW - timedelta(hours=2),
                ),
            )
        ],
        channels={video_id(102): channel_id(1)},
    )

    assert await candidates(database) == [
        (video_id(101), head),
        (video_id(102), folded),
    ]


async def test_a_replay_records_nothing(database: Database) -> None:
    for channel in (1, 2, 3):
        await ytscoring.a_channel(database, channel, now=NOW)
    await refresh_yt_baselines(database, now=NOW - timedelta(hours=1))
    await ytscoring.seed_videos(
        database,
        [ytscoring.watched(900, 1, now=NOW, days_ago=1, boost=5)],
    )

    [found] = await sweep_yt_scoring(
        database, days=2, now=NOW, thresholds=[-1000.0]
    )

    assert found.spikes
    assert await candidates(database) == []
    assert await urgent(database) == []


async def test_a_transaction_rolled_back_leaves_neither(
    database: Database,
) -> None:
    await world(database)
    with pytest.raises(RuntimeError):
        async with database.session() as session:
            raised = await raise_yt_spikes(
                session, [Placed(spike=spike(101, 1), into=None)]
            )
            await record_candidates(
                session,
                raised.rows,
                channels={video_id(101): channel_id(1)},
                formats=FORMATS,
                languages=await load_languages(session),
                at=NOW,
            )
            raise RuntimeError("stopped before the commit")

    async with database.session() as session:
        alerts = await session.scalar(text("SELECT count(*) FROM yt_alerts"))
    assert alerts == 0
    assert await candidates(database) == []
    assert await urgent(database) == []


# --- what is ready, what it is compared with, and what it records -------

MODEL = "model-under-test"
VEC = bytes(range(8))  # any fp16 bytes: the db layer moves them, not maths


async def tg_channels(database: Database, *numbers: int) -> None:
    async with database.session() as session:
        session.add_all(
            Channel(
                tg_id=number,
                username=f"fake_channel_{number}",
                status=ChannelStatus.SEED,
                kind=ChannelKind.PERSONAL,
                discovered_via=DiscoverySource.MANUAL,
            )
            for number in numbers
        )


async def post(
    database: Database,
    *,
    channel: int,
    msg: int,
    body: str,
    published: datetime,
    vec: bytes | None = VEC,
    model: str = MODEL,
) -> None:
    async with database.session() as session:
        session.add(
            RawMessage(
                channel_id=channel,
                msg_id=msg,
                payload={
                    "id": msg,
                    "message": body,
                    "date": published.isoformat(),
                },
            )
        )
        await session.flush()
        if vec is not None:
            session.add(
                TgPostEmbedding(
                    channel_id=channel,
                    msg_id=msg,
                    model_key=model,
                    vec=vec,
                )
            )


async def queue(database: Database, *, video: str, at: datetime) -> None:
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO yt_urgent_videos (video_id, queued_at) "
                "VALUES (:video, :at)"
            ),
            {"video": video, "at": at},
        )


async def candidate(
    database: Database,
    *,
    number: int = 101,
    raised_at: datetime = NOW,
    queued_at: datetime | None = None,
    summary: bool = False,
    verdict: str | None = None,
) -> str:
    """A long English video, its alert, and its candidate."""
    video = video_id(number)
    if not await has_video(database, video):
        await ytscoring.seed_videos(
            database,
            [
                ytscoring.Video(
                    number=number,
                    channel=1,
                    published=raised_at - timedelta(days=1),
                    readings=((raised_at, 100, 10, 1),),
                )
            ],
        )
    async with database.session() as session:
        alert = await session.scalar(
            text(
                "INSERT INTO yt_alerts (kind, video_id, scored_at, band, "
                "value, raised_at) VALUES ('views_spike', :video, :at, 1, 4, "
                ":at) RETURNING id"
            ),
            {"video": video, "at": raised_at},
        )
        await session.execute(
            text(
                "INSERT INTO yt_radar_candidates (video_id, alert_id, "
                "verdict) VALUES (:video, :alert, "
                "CAST(:verdict AS yt_radar_verdict))"
            ),
            {"video": video, "alert": alert, "verdict": verdict},
        )
        if summary:
            await session.execute(
                text(
                    "INSERT INTO yt_raw_subtitles (video_id, lang, language, "
                    "kind, lines, fetched_at) VALUES (:video, 'en', 'en', "
                    "'asr', '[]', :at)"
                ),
                {"video": video, "at": raised_at},
            )
            await session.execute(
                text(
                    "INSERT INTO yt_video_summaries (video_id, lang, "
                    "track_read_at, summarizer_key, text, input_tokens, "
                    "output_tokens, summarized_at) VALUES (:video, 'en', "
                    ":at, :key, 'An invented summary.', 1, 1, :at)"
                ),
                {
                    "video": video,
                    "at": raised_at,
                    "key": settings.youtube_summaries_model,
                },
            )
    if queued_at is not None:
        await queue(database, video=video, at=queued_at)
    return video


async def has_video(database: Database, video: str) -> bool:
    async with database.session() as session:
        return (
            await session.scalar(
                text("SELECT count(*) FROM yt_raw_videos WHERE video_id = :v"),
                {"v": video},
            )
            == 1
        )


async def one_yt_channel(database: Database) -> None:
    await ytscoring.seed_channel(database, 1, lang="en")


async def ready(database: Database, max_hours: float = 48) -> list[str]:
    async with database.session() as session:
        rows = await ready_candidates(
            session, now=NOW, max_age=timedelta(hours=max_hours)
        )
    return [row.video_id for row in rows]


async def test_a_summary_makes_a_candidate_ready(database: Database) -> None:
    await one_yt_channel(database)
    await candidate(database, summary=True, queued_at=NOW - timedelta(hours=1))

    assert await ready(database) == [video_id(101)]


async def test_a_video_out_of_the_queue_is_ready(database: Database) -> None:
    await one_yt_channel(database)
    await candidate(database)

    assert await ready(database) == [video_id(101)]


async def test_a_queued_young_candidate_waits(database: Database) -> None:
    await one_yt_channel(database)
    await candidate(database, queued_at=NOW - timedelta(hours=2))

    assert await ready(database) == []


async def test_a_queued_young_candidate_waits_while_another_is_summarized(
    database: Database,
) -> None:
    await one_yt_channel(database)
    await candidate(
        database,
        number=102,
        raised_at=NOW - timedelta(days=3),
        summary=True,
        verdict="passed",
    )
    await candidate(database, number=101, queued_at=NOW - timedelta(hours=2))

    assert await ready(database) == []


async def test_a_queued_candidate_past_the_age_is_ready(
    database: Database,
) -> None:
    await one_yt_channel(database)
    await candidate(
        database,
        raised_at=NOW - timedelta(days=2, hours=1),
        queued_at=NOW - timedelta(days=2),
    )

    assert await ready(database) == [video_id(101)]


async def test_a_judged_candidate_is_not_ready_again(
    database: Database,
) -> None:
    await one_yt_channel(database)
    await candidate(database, summary=True, verdict="covered")

    assert await ready(database) == []


async def test_ready_candidates_come_oldest_first(database: Database) -> None:
    await one_yt_channel(database)
    await candidate(database, number=102, raised_at=NOW - timedelta(hours=5))
    await candidate(database, number=101, raised_at=NOW - timedelta(hours=1))

    assert await ready(database) == [video_id(102), video_id(101)]


async def labelled(
    database: Database, *languages: tuple[int, TgChannelLang]
) -> None:
    """Each channel's language, as the embedding job would have left it."""
    async with database.session() as session:
        for tg_id, lang in languages:
            channel = await session.get(Channel, tg_id)
            assert channel is not None
            channel.lang = lang


async def test_only_the_channels_labelled_russian_are_compared(
    database: Database,
) -> None:
    """The label on the record, and not a count made here: no channel has a
    stored text, and one labelled is compared all the same."""
    await tg_channels(database, 11, 12, 13)
    async with database.session() as session:
        feed = await session.get(Channel, 13)
        assert feed is not None
        feed.kind = ChannelKind.VACANCIES
    await labelled(
        database,
        (11, TgChannelLang.EN),
        (12, TgChannelLang.RU),
        (13, TgChannelLang.RU),
    )

    async with database.session() as session:
        assert await russian_channels(session) == [12]


async def test_the_label_decides_and_not_the_texts_of_the_moment(
    database: Database,
) -> None:
    """A channel's texts are what its label was made from, and are not read
    again: the seeds say the opposite of their labels."""
    await tg_channels(database, 11, 12)
    await labelled(database, (11, TgChannelLang.EN), (12, TgChannelLang.RU))
    # Nine tenths Cyrillic where the label is `en`, a tenth where it is `ru`.
    for number in range(10):
        await post(
            database,
            channel=11,
            msg=number,
            body="hello" if number == 0 else "привет",
            published=NOW,
            vec=None,
        )
    for number in range(10):
        await post(
            database,
            channel=12,
            msg=number,
            body="привет" if number == 0 else "hello",
            published=NOW,
            vec=None,
        )

    async with database.session() as session:
        assert await russian_channels(session) == [12]


async def test_the_window_holds_what_was_published_in_it(
    database: Database,
) -> None:
    await tg_channels(database, 11, 12)
    await post(
        database,
        channel=11,
        msg=1,
        body="inside",
        published=NOW - timedelta(days=10),
    )
    await post(
        database,
        channel=11,
        msg=2,
        body="outside",
        published=NOW - timedelta(days=15),
    )
    await post(
        database, channel=12, msg=3, body="no vector", published=NOW, vec=None
    )
    await post(
        database,
        channel=12,
        msg=4,
        body="another model",
        published=NOW,
        model="other",
    )

    async with database.session() as session:
        posts = await window_posts(
            session,
            channel_ids=[11, 12],
            since=NOW - timedelta(days=14),
            until=NOW,
            model_key=MODEL,
        )

    assert [post.body for post in posts] == ["inside"]


async def test_a_post_s_family_is_its_channel_s_where_it_has_one(
    database: Database,
) -> None:
    await tg_channels(database, 11, 12)
    async with database.session() as session:
        await session.execute(
            text(
                "INSERT INTO tg_affiliation_candidates (channel_a, "
                "channel_b, score, decision, decided_at) VALUES "
                "(11, 12, 0.9, 'confirmed', :now)"
            ),
            {"now": NOW},
        )
    await post(
        database,
        channel=11,
        msg=1,
        body="one",
        published=NOW - timedelta(hours=1),
    )
    await post(
        database,
        channel=12,
        msg=2,
        body="two",
        published=NOW - timedelta(hours=1),
    )

    async with database.session() as session:
        posts = await window_posts(
            session,
            channel_ids=[11, 12],
            since=NOW - timedelta(days=1),
            until=NOW,
            model_key=MODEL,
        )

    assert {post.family for post in posts} == {11}


async def test_a_verdict_is_recorded_once(database: Database) -> None:
    await one_yt_channel(database)
    video = await candidate(database, summary=True)

    async with database.session() as session:
        first = await record_verdict(
            session,
            video_id=video,
            at=NOW,
            basis=YtRadarBasis.SUMMARY,
            similarity=0.91,
            families=3,
            verdict=YtRadarVerdict.COVERED,
        )
    async with database.session() as session:
        second = await record_verdict(
            session,
            video_id=video,
            at=NOW,
            basis=YtRadarBasis.TITLE,
            similarity=0.7,
            families=0,
            verdict=YtRadarVerdict.PASSED,
        )

    assert (first, second) == (True, False)
    async with database.session() as session:
        row = (
            await session.execute(
                text(
                    "SELECT basis::text, similarity, families, "
                    "verdict::text, checked_at FROM yt_radar_candidates"
                )
            )
        ).one()
    assert tuple(row)[:4] == ("summary", pytest.approx(0.91), 3, "covered")
    assert row[4] == NOW


async def test_copies_go_to_started_subscribers_who_take_them(
    database: Database,
) -> None:
    await one_yt_channel(database)
    video = await candidate(database, summary=True)
    async with database.session() as session:
        session.add_all(
            [
                BotSubscriber(
                    subscriber="started", chat_id=700001, started_at=NOW
                ),
                BotSubscriber(
                    subscriber="stopped",
                    chat_id=700002,
                    started_at=NOW,
                    stopped_at=NOW,
                ),
                BotSubscriber(
                    subscriber="unstarted", chat_id=700003, started_at=None
                ),
                BotSubscriber(
                    subscriber="revoked",
                    chat_id=700004,
                    started_at=NOW,
                    revoked_at=NOW,
                ),
                BotSubscriber(
                    subscriber="expired",
                    chat_id=700005,
                    started_at=NOW,
                    expires_at=NOW,
                ),
                BotSubscriber(
                    subscriber="topics off",
                    chat_id=700006,
                    started_at=NOW,
                    hot_topics_off_at=NOW,
                ),
            ]
        )
    async with database.session() as session:
        assert await make_copies(session, video_id=video, passed_at=NOW) == 1
    async with database.session() as session:
        assert await make_copies(session, video_id=video, passed_at=NOW) == 0
    async with database.session() as session:
        rows = await session.execute(
            text("SELECT subscriber, passed_at FROM yt_radar_deliveries")
        )
    assert [tuple(row) for row in rows] == [("started", NOW)]
