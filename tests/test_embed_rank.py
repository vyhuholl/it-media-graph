"""The bot's ranker (`embed.rank`) and the block reader (`embed.search.blocks`).

Exercises the corpus coverage rules (seed only, no vacancies, username
required), the 10-character caption floor, cross-block chunk carrying,
the nine period x language lists, video deduplication by its best vector,
chunk hit title and timestamp, and `rank_against` excluding the alert video.
"""

from datetime import UTC, datetime, timedelta

from embedfakes import FakeEmbeddingModel, vector
from ytfakes import channel_id

from itgraph.db.models import (
    Channel,
    ChannelKind,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    RejectReason,
    TgChannelLang,
    TgPostEmbedding,
    YtChannel,
    YtChannelKind,
    YtDiscoveryPath,
    YtDiscoverySource,
    YtLang,
    YtRawChannel,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleChunkEmbedding,
    YtSubtitleEmbedding,
    YtSubtitleKind,
    YtSubtitleLang,
    YtVideoEmbedding,
    YtVideoSummary,
)
from itgraph.db.session import Database
from itgraph.embed.model import MODEL_KEY
from itgraph.embed.rank import ONE, Period, rank, rank_against
from itgraph.embed.search import _POSTS, Lang, _decode, blocks

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
YT_EN = channel_id(1)
YT_RU = channel_id(2)


def _msg(
    tg_id: int, msg_id: int, body: str, *, days_ago: int = 1
) -> RawMessage:
    published = NOW - timedelta(days=days_ago)
    return RawMessage(
        channel_id=tg_id,
        msg_id=msg_id,
        payload={
            "id": msg_id,
            "message": body,
            "date": published.isoformat(),
        },
    )


def _vid(
    video_id: str, yt_channel: str, title: str, *, days_ago: int = 1
) -> YtRawVideo:
    published = NOW - timedelta(days=days_ago)
    return YtRawVideo(
        video_id=video_id,
        payload={
            "snippet": {
                "title": title,
                "description": "",
                "channelId": yt_channel,
                "publishedAt": published.isoformat(),
            }
        },
        fetched_at=NOW,
        discovered_at=NOW,
        discovered_via=YtDiscoveryPath.FIRST,
    )


async def test_blocks_follow_key_order_and_end_on_short_block(
    database: Database,
) -> None:
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=10,
                username="fake_blk",
                title="Blocks",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        for msg_id in (5, 1, 3, 4, 2):
            session.add(_msg(10, msg_id, f"block message number {msg_id}"))
            session.add(
                TgPostEmbedding(
                    channel_id=10,
                    msg_id=msg_id,
                    model_key=MODEL_KEY,
                    vec=vector(1.0),
                )
            )

    seen_sizes: list[int] = []
    seen_ids: list[int] = []
    async with database.session() as session:
        async for rows in blocks(session, _POSTS, MODEL_KEY, block=2):
            seen_sizes.append(len(rows))
            seen_ids.extend(row[1] for row in rows)

    assert seen_sizes == [2, 2, 1]
    assert seen_ids == [1, 2, 3, 4, 5]


async def test_coverage_and_caption_rules(database: Database) -> None:
    """Seed personal with username only; 9 chars excluded, 10 included;
    page filled past dropped posts."""
    async with database.session() as session:
        session.add_all(
            [
                Channel(
                    tg_id=1,
                    username="fake_seed",
                    title="Seed",
                    status=ChannelStatus.SEED,
                    kind=ChannelKind.PERSONAL,
                    lang=TgChannelLang.RU,
                    discovered_via=DiscoverySource.MANUAL,
                ),
                Channel(
                    tg_id=2,
                    username="fake_vac",
                    title="Vacancies",
                    status=ChannelStatus.SEED,
                    kind=ChannelKind.VACANCIES,
                    lang=TgChannelLang.RU,
                    discovered_via=DiscoverySource.MANUAL,
                ),
                Channel(
                    tg_id=3,
                    username="fake_rej",
                    title="Rejected",
                    status=ChannelStatus.REJECTED,
                    reject_reason=RejectReason.NOT_IT,
                    kind=ChannelKind.PERSONAL,
                    lang=TgChannelLang.RU,
                    discovered_via=DiscoverySource.MANUAL,
                ),
                Channel(
                    tg_id=4,
                    username=None,
                    title="NoUsername",
                    status=ChannelStatus.SEED,
                    kind=ChannelKind.PERSONAL,
                    lang=TgChannelLang.RU,
                    discovered_via=DiscoverySource.MANUAL,
                ),
            ]
        )
        await session.flush()
        # Excluded channels rank closest (1.0) — must never appear.
        excluded = [
            (2, 1, "vacancy feed post long enough", vector(1.0)),
            (3, 1, "rejected channel post long enough", vector(1.0)),
            (4, 1, "no username channel post long enough", vector(1.0)),
        ]
        # Short captions rank closest (1.0 and 0.99) — must never appear.
        # "a" * 9 is 9 chars (out); "a" * 10 is 10 chars (in).
        posts = [
            *excluded,
            (1, 1, " . ", vector(1.0)),
            (1, 2, "a" * 9, vector(0.99, 0.14)),
            (1, 3, "a" * 10, vector(0.95, 0.31)),
            (1, 4, "ок", vector(0.94, 0.34)),
            (1, 5, "valid post one here", vector(0.90, 0.43)),
            (1, 6, "valid post two here", vector(0.85, 0.52)),
            (1, 7, "valid post three here", vector(0.80, 0.60)),
            (1, 8, "valid post four here", vector(0.75, 0.66)),
        ]
        for tg_id, msg_id, body, vec in posts:
            session.add(_msg(tg_id, msg_id, body))
            session.add(
                TgPostEmbedding(
                    channel_id=tg_id,
                    msg_id=msg_id,
                    model_key=MODEL_KEY,
                    vec=vec,
                )
            )

    model = FakeEmbeddingModel(query=vector(1.0))
    lists = await rank(database, model, "query text", top=5, block=2, now=NOW)
    hits = lists.posts[Period.ALL, Lang.ALL]

    assert [hit.link for hit in hits] == [
        "https://t.me/fake_seed/3",
        "https://t.me/fake_seed/5",
        "https://t.me/fake_seed/6",
        "https://t.me/fake_seed/7",
        "https://t.me/fake_seed/8",
    ]

    # Same exclusions apply to `rank_against` (`🔎 Похожее`).
    similar = await rank_against(
        database, _decode(vector(1.0)), top=5, block=2, now=NOW
    )
    assert [hit.link for hit in similar.posts[ONE[0]]] == [
        "https://t.me/fake_seed/3",
        "https://t.me/fake_seed/5",
        "https://t.me/fake_seed/6",
        "https://t.me/fake_seed/7",
        "https://t.me/fake_seed/8",
    ]


async def test_nine_lists_periods_languages_and_top_twenty(
    database: Database,
) -> None:
    async with database.session() as session:
        session.add_all(
            [
                Channel(
                    tg_id=10,
                    username="fake_ru",
                    title="RU Chan",
                    status=ChannelStatus.SEED,
                    kind=ChannelKind.PERSONAL,
                    lang=TgChannelLang.RU,
                    discovered_via=DiscoverySource.MANUAL,
                ),
                Channel(
                    tg_id=11,
                    username="fake_en",
                    title="EN Chan",
                    status=ChannelStatus.SEED,
                    kind=ChannelKind.PERSONAL,
                    lang=TgChannelLang.EN,
                    discovered_via=DiscoverySource.MANUAL,
                ),
                YtChannel(
                    channel_id=YT_EN,
                    status=ChannelStatus.SEED,
                    kind=YtChannelKind.PERSONAL,
                    lang=YtLang.EN,
                    discovered_via=YtDiscoverySource.MANUAL,
                ),
                YtChannel(
                    channel_id=YT_RU,
                    status=ChannelStatus.SEED,
                    kind=YtChannelKind.PERSONAL,
                    lang=YtLang.RU,
                    discovered_via=YtDiscoverySource.MANUAL,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                YtRawChannel(
                    channel_id=YT_EN,
                    payload={"snippet": {"title": "EN YT"}},
                    fetched_at=NOW,
                ),
                YtRawChannel(
                    channel_id=YT_RU,
                    payload={"snippet": {"title": "RU YT"}},
                    fetched_at=NOW,
                ),
            ]
        )
        # 25 RU posts within 2 days to prove the 20-item cap.
        for i in range(1, 26):
            session.add(
                _msg(10, i, f"russian recent post {i:02d}", days_ago=2)
            )
            session.add(
                TgPostEmbedding(
                    channel_id=10,
                    msg_id=i,
                    model_key=MODEL_KEY,
                    vec=vector(1.0),
                )
            )
        # EN post at 20 days ago (in 30d, out of 7d) and one at 60 days ago.
        session.add(_msg(11, 1, "english 20 days ago post", days_ago=20))
        session.add(_msg(11, 2, "english 60 days ago post", days_ago=60))
        for msg_id in (1, 2):
            session.add(
                TgPostEmbedding(
                    channel_id=11,
                    msg_id=msg_id,
                    model_key=MODEL_KEY,
                    vec=vector(1.0),
                )
            )
        # Videos: one EN at 3 days, one RU at 20 days, one EN at 60 days.
        session.add_all(
            [
                _vid("fakevidEn01", YT_EN, "EN Recent", days_ago=3),
                _vid("fakevidRu01", YT_RU, "RU Month", days_ago=20),
                _vid("fakevidEn02", YT_EN, "EN Old", days_ago=60),
            ]
        )
        await session.flush()
        for vid in ("fakevidEn01", "fakevidRu01", "fakevidEn02"):
            session.add(
                YtVideoEmbedding(
                    video_id=vid,
                    model_key=MODEL_KEY,
                    content_hash="a" * 64,
                    vec=vector(1.0),
                )
            )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "query text",
        top=20,
        block=5,
        now=NOW,
    )

    assert len(lists.posts[Period.ALL, Lang.ALL]) == 20
    assert len(lists.posts[Period.DAYS_7, Lang.RU]) == 20
    assert len(lists.posts[Period.DAYS_7, Lang.EN]) == 0
    assert [h.link for h in lists.posts[Period.DAYS_30, Lang.EN]] == [
        "https://t.me/fake_en/1"
    ]
    assert [h.link for h in lists.posts[Period.ALL, Lang.EN]] == [
        "https://t.me/fake_en/1",
        "https://t.me/fake_en/2",
    ]
    assert [h.link for h in lists.videos[Period.DAYS_7, Lang.ALL]] == [
        "https://www.youtube.com/watch?v=fakevidEn01"
    ]
    assert [h.link for h in lists.videos[Period.DAYS_30, Lang.RU]] == [
        "https://www.youtube.com/watch?v=fakevidRu01"
    ]
    assert len(lists.videos[Period.ALL, Lang.EN]) == 2


async def test_video_once_by_best_vector_and_chunk_across_block_edge(
    database: Database,
) -> None:
    """Block size 2 splits fakevid01's three chunks across two blocks;
    its best chunk (chunk 3, aligned) beats its title and summary and
    carries the video's title and timestamp."""
    async with database.session() as session:
        session.add(
            YtChannel(
                channel_id=YT_EN,
                status=ChannelStatus.SEED,
                kind=YtChannelKind.PERSONAL,
                lang=YtLang.EN,
                discovered_via=YtDiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            YtRawChannel(
                channel_id=YT_EN,
                payload={"snippet": {"title": "Chunk Chan"}},
                fetched_at=NOW,
            )
        )
        session.add_all(
            [
                _vid("fakevideo01", YT_EN, "Chunked Video Title"),
                _vid("fakevideo02", YT_EN, "Summary Video Title"),
            ]
        )
        await session.flush()
        lines = [
            {"start": 0, "duration": 1000, "text": "opening line"},
            {"start": 1000, "duration": 1000, "text": "middle line"},
            {"start": 754000, "duration": 1000, "text": "matching fragment"},
        ]
        for vid in ("fakevideo01", "fakevideo02"):
            session.add(
                YtRawSubtitle(
                    video_id=vid,
                    lang=YtSubtitleLang.EN,
                    language="en",
                    kind=YtSubtitleKind.ASR,
                    lines=lines,
                    fetched_at=NOW,
                )
            )
        await session.flush()
        session.add(
            YtSubtitleEmbedding(
                video_id="fakevideo01",
                lang=YtSubtitleLang.EN,
                track_read_at=NOW,
                model_key=MODEL_KEY,
            )
        )
        await session.flush()
        session.add_all(
            [
                YtSubtitleChunkEmbedding(
                    video_id="fakevideo01",
                    chunk_no=1,
                    first_line=0,
                    last_line=0,
                    vec=vector(0.0, 1.0),
                ),
                YtSubtitleChunkEmbedding(
                    video_id="fakevideo01",
                    chunk_no=2,
                    first_line=1,
                    last_line=1,
                    vec=vector(0.5, 0.86),
                ),
                # Chunk 3 sits in the next block when block=2.
                YtSubtitleChunkEmbedding(
                    video_id="fakevideo01",
                    chunk_no=3,
                    first_line=2,
                    last_line=2,
                    vec=vector(1.0),
                ),
                YtVideoEmbedding(
                    video_id="fakevideo01",
                    model_key=MODEL_KEY,
                    content_hash="a" * 64,
                    vec=vector(0.6, 0.8),
                ),
                YtVideoEmbedding(
                    video_id="fakevideo02",
                    model_key=MODEL_KEY,
                    content_hash="b" * 64,
                    vec=vector(0.2, 0.98),
                ),
                YtVideoSummary(
                    video_id="fakevideo02",
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    summarizer_key="fake-summarizer",
                    text="An invented summary.",
                    input_tokens=1,
                    output_tokens=1,
                    summarized_at=NOW,
                    model_key=MODEL_KEY,
                    vec=vector(0.9, 0.43),
                ),
            ]
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "query text",
        top=5,
        block=2,
        now=NOW,
    )
    videos = lists.videos[Period.ALL, Lang.ALL]
    assert len(videos) == 2
    assert videos[0].title == "Chunked Video Title"
    assert videos[0].at == "12:34"
    assert videos[0].excerpt == "matching fragment"
    assert (
        videos[0].link == "https://www.youtube.com/watch?v=fakevideo01&t=754s"
    )
    assert videos[1].title == "Summary Video Title"
    assert videos[1].at is None

    # `rank_against` excludes `without`.
    similar = await rank_against(
        database,
        _decode(vector(1.0)),
        without="fakevideo01",
        top=5,
        block=2,
        now=NOW,
    )
    assert [hit.link for hit in similar.videos[ONE[0]]] == [
        "https://www.youtube.com/watch?v=fakevideo02"
    ]
