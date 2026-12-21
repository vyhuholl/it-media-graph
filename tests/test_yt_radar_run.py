"""The radar pass: what it judges, in what order, and what it sends.

`judge` is arithmetic over vectors a test states exactly, so the thresholds
are tested at their edges. `run_radar` is the order of the work over a real
database: nothing ready is nothing done, the window's missing vectors are
made before the candidates are judged, and a passed candidate leaves a copy
for each started subscriber while a covered one leaves none.
"""

from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
import ytscoring
from embedfakes import FakeEmbeddingModel, vector
from sqlalchemy import text

from itgraph.config import settings
from itgraph.db.models import (
    BotSubscriber,
    Channel,
    ChannelKind,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    TgChannelLang,
    TgPostEmbedding,
    YtRadarBasis,
    YtRadarVerdict,
    YtRawSubtitle,
    YtSubtitleKind,
    YtSubtitleLang,
    YtVideoSummary,
)
from itgraph.db.session import Database
from itgraph.db.yt_radar import ReadyCandidate, WindowPost
from itgraph.embed.model import MODEL_KEY
from itgraph.yt.radar import judge, run_radar

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def unit(*values: float) -> np.ndarray:
    made = np.array(values, dtype=np.float32)
    return made / np.linalg.norm(made)


def ready(*, has_summary: bool = False) -> ReadyCandidate:
    return ReadyCandidate(
        video_id="fakevideo101",
        alert_id=1,
        raised_at=NOW - timedelta(hours=1),
        has_summary=has_summary,
    )


def post(family: int) -> WindowPost:
    return WindowPost(
        channel_id=11,
        msg_id=1,
        family=family,
        published=NOW,
        username=None,
        body="",
        vec=b"",
    )


def at_cosine(anchor: np.ndarray, cosine: float) -> np.ndarray:
    """A unit vector making ``cosine`` with ``anchor``, in its plane."""
    perpendicular = np.array([-anchor[1], anchor[0]], dtype=np.float32)
    angle = np.float32(np.arccos(cosine))
    return np.cos(angle) * anchor + np.sin(angle) * perpendicular


def test_the_blend_is_what_the_threshold_is_held_against() -> None:
    summary = unit(1, 0)
    title = unit(0, 1)
    blended = unit(0.7, 0.3)
    matrix = np.stack([at_cosine(blended, 0.86)])

    entry = judge(
        ready(has_summary=True),
        title=title,
        summary=summary,
        posts=[post(5)],
        matrix=matrix,
        threshold=0.85,
        fallback_threshold=0.86,
        max_families=1,
    )

    assert entry.basis is YtRadarBasis.SUMMARY
    assert entry.similarity == pytest.approx(0.86, abs=1e-5)
    assert (entry.families, entry.verdict) == (1, YtRadarVerdict.PASSED)


def test_the_title_alone_is_held_to_its_own_threshold() -> None:
    title = unit(1, 0)
    matrix = np.stack([at_cosine(title, 0.855)])

    entry = judge(
        ready(),
        title=title,
        summary=None,
        posts=[post(5)],
        matrix=matrix,
        threshold=0.85,
        fallback_threshold=0.86,
        max_families=1,
    )

    assert entry.basis is YtRadarBasis.TITLE
    assert entry.similarity == pytest.approx(0.855, abs=1e-5)
    # Past 0.85, short of 0.86: the title counts less easily.
    assert entry.families == 0


@pytest.mark.parametrize(
    ("families", "verdict"),
    [
        ([7, 7], YtRadarVerdict.PASSED),
        ([7, 8, 9], YtRadarVerdict.COVERED),
    ],
)
def test_families_and_not_posts_decide(
    families: list[int], verdict: YtRadarVerdict
) -> None:
    query = unit(1, 0)
    matrix = np.stack([query for _ in families])

    entry = judge(
        ready(),
        title=query,
        summary=None,
        posts=[post(family) for family in families],
        matrix=matrix,
        threshold=0.85,
        fallback_threshold=0.86,
        max_families=1,
    )

    assert entry.families == len(set(families))
    assert entry.verdict is verdict


# --- the pass ---------------------------------------------------------


async def seed_candidate(
    database: Database,
    *,
    number: int,
    raised_at: datetime,
) -> str:
    """A long English video, its alert, and its ready candidate."""
    video = f"fakevid{number:04d}"
    if not await _stored(database, video):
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
                "INSERT INTO yt_radar_candidates (video_id, alert_id) "
                "VALUES (:video, :alert)"
            ),
            {"video": video, "alert": alert},
        )
    return video


async def _stored(database: Database, video: str) -> bool:
    async with database.session() as session:
        return (
            await session.scalar(
                text("SELECT count(*) FROM yt_raw_videos WHERE video_id = :v"),
                {"v": video},
            )
        ) == 1


async def run(database: Database, model: FakeEmbeddingModel, **over: object):
    options = {
        "now": NOW,
        "window_days": 14,
        "max_families": 1,
        "threshold": 0.85,
        "fallback_threshold": 0.86,
        "max_age": timedelta(hours=48),
        **over,
    }
    return await run_radar(database, model, **options)


async def test_nothing_ready_loads_and_writes_nothing(
    database: Database,
) -> None:
    model = FakeEmbeddingModel()

    summary = await run(database, model)

    assert summary.judged == 0
    assert model.passages_seen == []


async def test_two_ready_are_judged_oldest_first(database: Database) -> None:
    await ytscoring.seed_channel(database, 1, lang="en")
    await seed_candidate(
        database, number=102, raised_at=NOW - timedelta(hours=5)
    )
    await seed_candidate(
        database, number=101, raised_at=NOW - timedelta(hours=1)
    )
    model = FakeEmbeddingModel()

    summary = await run(database, model)

    assert (summary.judged, summary.passed, summary.covered) == (2, 2, 0)
    # The titles, in the order the alerts were raised.
    assert model.passages_seen == [
        "Fake Video 102\n\nAn invented video for tests.",
        "Fake Video 101\n\nAn invented video for tests.",
    ]


async def test_a_post_of_the_last_hours_is_embedded_and_counted(
    database: Database,
) -> None:
    await ytscoring.seed_channel(database, 1, lang="en")
    await seed_candidate(
        database, number=101, raised_at=NOW - timedelta(hours=3)
    )
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=11,
                username="fake_channel_11",
                status=ChannelStatus.SEED,
                kind=ChannelKind.PERSONAL,
                lang=TgChannelLang.RU,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            RawMessage(
                channel_id=11,
                msg_id=1,
                payload={
                    "id": 1,
                    "message": "свежая новость",
                    "date": (NOW - timedelta(hours=2)).isoformat(),
                },
            )
        )
    # The post, embedded on demand, lands on the video's own direction.
    model = FakeEmbeddingModel(
        passages={
            "свежая новость": vector(1.0),
            "Fake Video 101\n\nAn invented video for tests.": vector(1.0),
        }
    )

    summary = await run(database, model, max_families=0)

    assert "свежая новость" in model.passages_seen
    # One family covered it, and none is allowed: the post counted.
    assert (summary.judged, summary.covered) == (1, 1)


async def test_copies_go_to_started_subscribers_only(
    database: Database,
) -> None:
    await ytscoring.seed_channel(database, 1, lang="en")
    await seed_candidate(
        database, number=101, raised_at=NOW - timedelta(hours=3)
    )
    async with database.session() as session:
        session.add_all(
            [
                BotSubscriber(
                    subscriber="started", chat_id=101, started_at=NOW
                ),
                BotSubscriber(
                    subscriber="stopped",
                    chat_id=102,
                    started_at=NOW,
                    stopped_at=NOW,
                ),
            ]
        )
    model = FakeEmbeddingModel()

    summary = await run(database, model)

    assert (summary.passed, summary.copies) == (1, 1)
    async with database.session() as session:
        rows = await session.execute(
            text("SELECT subscriber FROM yt_radar_deliveries")
        )
    assert list(rows.scalars()) == ["started"]


async def test_a_covered_candidate_makes_no_copy(database: Database) -> None:
    await ytscoring.seed_channel(database, 1, lang="en")
    await seed_candidate(
        database, number=101, raised_at=NOW - timedelta(hours=3)
    )
    async with database.session() as session:
        session.add(
            BotSubscriber(subscriber="started", chat_id=101, started_at=NOW)
        )
        session.add(
            Channel(
                tg_id=11,
                status=ChannelStatus.SEED,
                kind=ChannelKind.PERSONAL,
                lang=TgChannelLang.RU,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            RawMessage(
                channel_id=11,
                msg_id=1,
                payload={
                    "id": 1,
                    "message": "та же тема",
                    "date": (NOW - timedelta(hours=2)).isoformat(),
                },
            )
        )
    model = FakeEmbeddingModel(
        passages={
            "та же тема": vector(1.0),
            "Fake Video 101\n\nAn invented video for tests.": vector(1.0),
        }
    )

    summary = await run(database, model, max_families=0)

    assert (summary.covered, summary.copies) == (1, 0)
    async with database.session() as session:
        rows = await session.execute(
            text("SELECT count(*) FROM yt_radar_deliveries")
        )
    assert rows.scalar() == 0


async def test_the_russian_text_beside_a_summary_is_never_compared(
    database: Database,
) -> None:
    """A candidate whose summary in English is far from every post of the
    window, while the Russian text beside it and its title lie close to
    one: compared by the English summary, no post is close, and it
    passes. Were the Russian text's vector taken for the summary's, the
    blend would lie on the post and one family would cover it."""
    await ytscoring.seed_channel(database, 1, lang="en")
    video = await seed_candidate(
        database, number=101, raised_at=NOW - timedelta(hours=3)
    )
    read_at = NOW - timedelta(hours=2)
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=11,
                status=ChannelStatus.SEED,
                kind=ChannelKind.PERSONAL,
                lang=TgChannelLang.RU,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            RawMessage(
                channel_id=11,
                msg_id=1,
                payload={
                    "id": 1,
                    "message": "та же тема",
                    "date": (NOW - timedelta(hours=2)).isoformat(),
                },
            )
        )
        await session.flush()
        session.add_all(
            [
                # The post, in the direction the title and the Russian
                # text are given too.
                TgPostEmbedding(
                    channel_id=11,
                    msg_id=1,
                    model_key=MODEL_KEY,
                    vec=vector(1.0),
                ),
                YtRawSubtitle(
                    video_id=video,
                    lang=YtSubtitleLang.EN,
                    language="en",
                    kind=YtSubtitleKind.ASR,
                    lines=[],
                    fetched_at=read_at,
                ),
            ]
        )
        await session.flush()
        session.add(
            # The summary in English, at right angles to the post; its
            # Russian text on it.
            YtVideoSummary(
                video_id=video,
                lang=YtSubtitleLang.EN,
                track_read_at=read_at,
                summarizer_key=settings.youtube_summaries_model,
                text="An invented summary.",
                text_ru="Выдуманная аннотация.",
                input_tokens=1,
                output_tokens=1,
                summarized_at=read_at,
                vec=vector(0.0, 1.0),
                vec_ru=vector(1.0),
                model_key=MODEL_KEY,
            )
        )
    # The title, embedded by the pass before the comparison, lands on the
    # post's direction as well.
    title = "Fake Video 101\n\nAn invented video for tests."
    model = FakeEmbeddingModel(passages={title: vector(1.0)})

    summary = await run(database, model, max_families=0)

    assert (summary.judged, summary.passed, summary.covered) == (1, 1, 0)
    # Only the title was left for the pass to embed: both of the summary's
    # vectors were stored.
    assert model.passages_seen == [title]
