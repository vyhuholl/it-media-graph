"""The bot's ranker (`embed.rank`) and the block reader (`embed.search.blocks`).

Exercises the corpus coverage rules (seed only, no vacancies, username
required), the 10-character caption floor, cross-block chunk carrying,
the nine period x language lists, video deduplication by its best vector,
chunk hit title and timestamp, and `rank_against` excluding the alert video.

And that a search finds words as well as meaning, at `rank` — the seam
where the ranker runs against the database and a faked model. A word held
by more than one row in five hundred of its kind is not searched for, so
what a seed needs depends on how many rows the kind has: under five
hundred, a word held by two is common; at a thousand, the line is three.
Whether a row ranks by the count of its words or by their weight alone
can disagree only where the line is some dozens — a quarter of a million
posts at five hundred — so that one test runs at the bound it was
written for. Every word that must be found is made up, and every id is
small.

And a lane a language, at `rank` given a translation: a model answering
a query by its text makes the query and its translation two vectors, and
a seed lies near the one and far from the other.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from embedfakes import FakeEmbeddingModel, vector
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession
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
from itgraph.embed.search import _POSTS, Hit, Lang, _decode, blocks

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
YT_EN = channel_id(1)
YT_RU = channel_id(2)

# The lists the tests of words read, and the scores against the tests'
# query — the first axis — that a seed is laid on.
ALL = (Period.ALL, Lang.ALL)
NEAR, MIDDLE, LOW, FAR, ASIDE = (
    vector(0.95, 0.31),
    vector(0.8, 0.6),
    vector(0.5, 0.86),
    vector(0.3, 0.95),
    vector(0.0, 1.0),
)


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


# --- a search finds words as well as meaning ---------------------------------------


def _links(hits: Sequence[Hit]) -> list[str]:
    return [hit.link for hit in hits]


def _post(tg_id: int, msg_id: int) -> str:
    return f"https://t.me/fake_{tg_id}/{msg_id}"


async def _channel(
    session: AsyncSession,
    tg_id: int,
    *,
    named: bool = True,
    lang: TgChannelLang = TgChannelLang.RU,
    kind: ChannelKind = ChannelKind.PERSONAL,
) -> None:
    """A seed channel, named ``fake_<id>`` unless ``named`` is false, of
    the language and kind given."""
    session.add(
        Channel(
            tg_id=tg_id,
            username=f"fake_{tg_id}" if named else None,
            title=f"Fake {tg_id}",
            status=ChannelStatus.SEED,
            kind=kind,
            lang=lang,
            discovered_via=DiscoverySource.MANUAL,
        )
    )
    await session.flush()


async def _sown(
    session: AsyncSession,
    tg_id: int,
    posts: Sequence[tuple[int, str, bytes]],
    *,
    days_ago: int = 1,
) -> None:
    """A channel's posts with their vectors, written in bulk: each its
    message id, its text and its vector."""
    published = (NOW - timedelta(days=days_ago)).isoformat()
    await session.execute(
        insert(RawMessage),
        [
            {
                "channel_id": tg_id,
                "msg_id": msg_id,
                "payload": {"id": msg_id, "message": body, "date": published},
            }
            for msg_id, body, _ in posts
        ],
    )
    await session.execute(
        insert(TgPostEmbedding),
        [
            {
                "channel_id": tg_id,
                "msg_id": msg_id,
                "model_key": MODEL_KEY,
                "vec": vec,
            }
            for msg_id, _, vec in posts
        ],
    )


def _falling(count: int) -> list[bytes]:
    """``count`` vectors, each scoring against the query a little under
    the one before it."""
    return [
        vector(0.99 - 0.002 * step, 0.01 + 0.002 * step)
        for step in range(count)
    ]


async def test_a_specific_word_is_not_drowned(database: Database) -> None:
    """A common topic and one specific word. Thirty posts of the topic
    rank first by meaning; the three naming the tool rank thirty-first;
    and the tool is named by three posts, which a thousand still let be
    searched."""
    async with database.session() as session:
        await _channel(session, 20)
        await _sown(
            session,
            20,
            [
                *[
                    (n, f"агенты уже здесь, заметка {n}", NEAR)
                    for n in range(1, 31)
                ],
                *[(n, "Ansible в production", FAR) for n in range(900, 903)],
                *[
                    (n, f"просто заметка номер {n}", ASIDE)
                    for n in range(31, 900)
                ],
                *[
                    (n, f"просто заметка номер {n}", ASIDE)
                    for n in range(1000, 1100)
                ],
            ],
        )

    model = FakeEmbeddingModel(query=vector(1.0))
    lists = await rank(
        database, model, "агенты Ansible", top=5, block=40, now=NOW
    )

    assert _links(lists.posts[ALL]) == [
        _post(20, 900),
        _post(20, 901),
        _post(20, 902),
        _post(20, 1),
        _post(20, 2),
    ]
    # `🔎 Похожее` brings a vector and no text: by meaning alone, the
    # posts naming the tool stay where they ranked.
    similar = await rank_against(
        database, _decode(vector(1.0)), top=5, block=40, now=NOW
    )
    assert _links(similar.posts[ONE[0]]) == [_post(20, n) for n in range(1, 6)]


async def test_another_form_of_the_word_is_found(database: Database) -> None:
    """The query asks for «zorbleks»; the post says «Zorblek» — another
    number and case of the one stem."""
    async with database.session() as session:
        await _channel(session, 21)
        await _sown(
            session,
            21,
            [
                *[
                    (n, f"maintenance notes, item {n}", NEAR)
                    for n in range(1, 26)
                ],
                (900, "Zorblek checklist for the night shift", FAR),
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "maintenance zorbleks",
        top=5,
        block=10,
        now=NOW,
    )

    assert _links(lists.posts[ALL])[:2] == [_post(21, 900), _post(21, 1)]


async def test_a_query_of_common_words_alone_ranks_by_meaning(
    database: Database,
) -> None:
    """Both words are held by four posts and more of a hundred and ten:
    neither is searched, and a post holding one of them, far by meaning,
    stays where it ranked."""
    async with database.session() as session:
        await _channel(session, 22)
        await _sown(
            session,
            22,
            [
                *[(n, "агенты и LLM", NEAR) for n in range(1, 5)],
                (900, "LLM повсюду", LOW),
                *[
                    (n, f"просто заметка номер {n}", MIDDLE)
                    for n in range(10, 20)
                ],
                *[
                    (n, f"просто заметка номер {n}", ASIDE)
                    for n in range(20, 115)
                ],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "агенты LLM",
        top=5,
        block=50,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [
        _post(22, 1),
        _post(22, 2),
        _post(22, 3),
        _post(22, 4),
        _post(22, 10),
    ]
    assert all(hit.fused is None for hit in lists.posts[ALL])


async def test_a_word_held_by_more_than_one_row_in_five_hundred_is_not_searched(
    database: Database,
) -> None:
    """A thousand posts, so the line is three. One word is held by four
    of them and is not searched: its posts, as near by meaning as the
    other word's, stay where they ranked. The other is held by three and
    is searched: its posts reach the page by it."""
    just_under = vector(0.9, 0.44)
    async with database.session() as session:
        await _channel(session, 19)
        await _sown(
            session,
            19,
            [
                *[
                    (n, f"просто заметка номер {n}", NEAR)
                    for n in range(1, 60)
                ],
                *[
                    (n, "кварторий в деле", just_under)
                    for n in range(901, 905)
                ],
                *[(n, "светоток в деле", just_under) for n in range(906, 909)],
                *[
                    (n, f"другая заметка номер {n}", MIDDLE)
                    for n in range(1000, 1934)
                ],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "кварторий светоток",
        top=5,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [
        _post(19, 906),
        _post(19, 907),
        _post(19, 908),
        _post(19, 1),
        _post(19, 2),
    ]


async def test_more_words_first(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One post holds two words that fifty-two other posts hold each, and
    another holds a word no other post holds — the rarer, heavier by
    itself than the two together. It is the count that is looked at
    first: the post holding both ranks above the other. Only where the
    line is some dozens can the two disagree, so the test runs at the
    bound it was written for, one in fifty, with 2,600 posts sown; at
    one in five hundred the same disagreement would take a quarter of a
    million."""
    monkeypatch.setattr("itgraph.embed.words.COMMON", 50)
    async with database.session() as session:
        await _channel(session, 23)
        await _sown(
            session,
            23,
            [
                (1, "просто заметка", NEAR),
                (2, "светоток и волноток", vector(0.9, 0.44)),
                (3, "кварторий дома", vector(0.85, 0.53)),
                *[(n, "светоток дома", MIDDLE) for n in range(101, 153)],
                *[(n, "волноток дома", MIDDLE) for n in range(201, 253)],
                *[
                    (n, f"просто заметка номер {n}", ASIDE)
                    for n in range(1000, 3493)
                ],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "светоток волноток кварторий",
        top=5,
        block=1000,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [
        _post(23, 2),
        _post(23, 3),
        _post(23, 101),
        _post(23, 102),
        _post(23, 103),
    ]


async def test_a_filter_narrows_the_words_as_the_meaning(
    database: Database,
) -> None:
    """Three posts name the tool: one two months ago, one in an English
    channel, one recent and Russian. Each list holds the ones its period
    and language hold, as it does for the meaning. A thousand posts and
    more are kept, so the word held by three is searched."""
    async with database.session() as session:
        await _channel(session, 24, lang=TgChannelLang.RU)
        await _sown(
            session,
            24,
            [
                *[
                    (n, f"агенты уже здесь, заметка {n}", NEAR)
                    for n in range(1, 31)
                ],
                (900, "Ansible в production", FAR),
                *[
                    (n, f"просто заметка номер {n}", ASIDE)
                    for n in range(31, 900)
                ],
                *[
                    (n, f"просто заметка номер {n}", ASIDE)
                    for n in range(1000, 1100)
                ],
            ],
        )
        await _sown(
            session, 24, [(901, "Ansible в production", FAR)], days_ago=60
        )
        await _channel(session, 25, lang=TgChannelLang.EN)
        await _sown(
            session,
            25,
            [
                (900, "Ansible in production", FAR),
                *[(n, f"just a note number {n}", ASIDE) for n in range(1, 60)],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "агенты Ansible",
        top=5,
        block=70,
        now=NOW,
    )

    assert _links(lists.posts[ALL])[:3] == [
        _post(24, 900),
        _post(24, 901),
        _post(25, 900),
    ]

    week = _links(lists.posts[Period.DAYS_7, Lang.RU])
    assert week[0] == _post(24, 900)
    assert _post(24, 901) not in week and _post(25, 900) not in week

    month = _links(lists.posts[Period.DAYS_30, Lang.RU])
    assert month[0] == _post(24, 900)
    assert _post(24, 901) not in month and _post(25, 900) not in month

    assert _links(lists.posts[Period.ALL, Lang.RU])[:3] == [
        _post(24, 900),
        _post(24, 901),
        _post(24, 1),
    ]

    english = _links(lists.posts[Period.ALL, Lang.EN])
    assert english[0] == _post(25, 900)
    assert _post(24, 900) not in english and _post(24, 901) not in english


async def test_a_word_said_in_the_subtitles_is_found(
    database: Database,
) -> None:
    """The video's title and description do not hold the word; its track
    does. The video is found, with the moment and the fragment its best
    chunk by meaning gives — the chunk is not the one that says it."""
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
                payload={"snippet": {"title": "Quiet Chan"}},
                fetched_at=NOW,
            )
        )
        session.add_all(
            [
                _vid("fakevideoW1", YT_EN, "Quiet Video Title"),
                _vid("fakevideoN1", YT_EN, "Near Video Title"),
            ]
        )
        await session.flush()
        session.add(
            YtRawSubtitle(
                video_id="fakevideoW1",
                lang=YtSubtitleLang.EN,
                language="en",
                kind=YtSubtitleKind.ASR,
                lines=[
                    {
                        "start": 0,
                        "duration": 1000,
                        "text": "an ordinary opening",
                    },
                    {
                        "start": 754000,
                        "duration": 1000,
                        "text": "matching fragment about zorblek",
                    },
                ],
                fetched_at=NOW,
            )
        )
        await session.flush()
        session.add(
            YtSubtitleEmbedding(
                video_id="fakevideoW1",
                lang=YtSubtitleLang.EN,
                track_read_at=NOW,
                model_key=MODEL_KEY,
            )
        )
        await session.flush()
        session.add_all(
            [
                YtSubtitleChunkEmbedding(
                    video_id="fakevideoW1",
                    chunk_no=1,
                    first_line=0,
                    last_line=0,
                    vec=vector(0.3, 0.95),
                ),
                YtSubtitleChunkEmbedding(
                    video_id="fakevideoW1",
                    chunk_no=2,
                    first_line=1,
                    last_line=1,
                    vec=vector(0.5, 0.86),
                ),
                YtVideoEmbedding(
                    video_id="fakevideoW1",
                    model_key=MODEL_KEY,
                    content_hash="a" * 64,
                    vec=vector(0.2, 0.98),
                ),
                YtVideoEmbedding(
                    video_id="fakevideoN1",
                    model_key=MODEL_KEY,
                    content_hash="b" * 64,
                    vec=NEAR,
                ),
            ]
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "maintenance zorbleks",
        top=5,
        block=2,
        now=NOW,
    )

    found = lists.videos[ALL]
    assert _links(found) == [
        "https://www.youtube.com/watch?v=fakevideoW1&t=754s",
        "https://www.youtube.com/watch?v=fakevideoN1",
    ]
    assert (found[0].at, found[0].excerpt, found[0].title) == (
        "12:34",
        "matching fragment about zorblek",
        "Quiet Video Title",
    )


async def test_the_strangers_exclusions_hold_for_words(
    database: Database,
) -> None:
    """The word is in a vacancy feed's post, in a channel without a
    username, and in a post under ten characters: none is a result. The
    kept channel holds five hundred posts, so a word held by two of them
    is still searched — were the excluded ones read too, it would not
    be."""
    async with database.session() as session:
        await _channel(session, 26)
        await _channel(session, 27, kind=ChannelKind.VACANCIES)
        await _channel(session, 28, named=False)
        await _sown(
            session,
            26,
            [
                (900, "zorblek is on the checklist", FAR),
                (901, "zorblek", FAR),
                *[
                    (n, f"просто заметка номер {n}", NEAR)
                    for n in range(1, 49)
                ],
                *[
                    (n, f"другая заметка номер {n}", ASIDE)
                    for n in range(1000, 1450)
                ],
            ],
        )
        await _sown(
            session,
            27,
            [(900, "zorblek vacancy post long enough", vector(1.0))],
        )
        await _sown(
            session,
            28,
            [(900, "zorblek in a channel without a name", vector(1.0))],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "maintenance zorbleks",
        top=5,
        block=20,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [_post(26, 900)] + [
        _post(26, n) for n in range(1, 5)
    ]


async def test_a_track_longer_than_a_million_characters(
    database: Database,
) -> None:
    """The word stands in one track at its start, and in another only
    after its millionth character. The first video is found by it; the
    second, the nearer by meaning, is not."""
    over = "an ordinary line " * 60_000  # 1,020,000 characters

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
        session.add_all(
            [
                _vid("fakevideoC1", YT_EN, "Cut Video Title"),
                _vid("fakevideoS1", YT_EN, "Said Video Title"),
                _vid("fakevideoN2", YT_EN, "Near Video Title"),
            ]
        )
        await session.flush()
        session.add_all(
            [
                YtRawSubtitle(
                    video_id="fakevideoC1",
                    lang=YtSubtitleLang.EN,
                    language="en",
                    kind=YtSubtitleKind.ASR,
                    lines=[
                        {"start": 0, "duration": 1000, "text": over},
                        {
                            "start": 1000,
                            "duration": 1000,
                            "text": "here comes zorblek",
                        },
                    ],
                    fetched_at=NOW,
                ),
                YtRawSubtitle(
                    video_id="fakevideoS1",
                    lang=YtSubtitleLang.EN,
                    language="en",
                    kind=YtSubtitleKind.ASR,
                    lines=[
                        {
                            "start": 5000,
                            "duration": 1000,
                            "text": "zorblek said early",
                        }
                    ],
                    fetched_at=NOW,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                YtSubtitleEmbedding(
                    video_id="fakevideoC1",
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    model_key=MODEL_KEY,
                ),
                YtSubtitleEmbedding(
                    video_id="fakevideoS1",
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    model_key=MODEL_KEY,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                YtSubtitleChunkEmbedding(
                    video_id="fakevideoC1",
                    chunk_no=1,
                    first_line=0,
                    last_line=1,
                    vec=vector(0.5, 0.86),
                ),
                YtSubtitleChunkEmbedding(
                    video_id="fakevideoS1",
                    chunk_no=1,
                    first_line=0,
                    last_line=0,
                    vec=FAR,
                ),
                YtVideoEmbedding(
                    video_id="fakevideoC1",
                    model_key=MODEL_KEY,
                    content_hash="a" * 64,
                    vec=vector(0.4, 0.92),
                ),
                YtVideoEmbedding(
                    video_id="fakevideoS1",
                    model_key=MODEL_KEY,
                    content_hash="b" * 64,
                    vec=vector(0.2, 0.98),
                ),
                YtVideoEmbedding(
                    video_id="fakevideoN2",
                    model_key=MODEL_KEY,
                    content_hash="c" * 64,
                    vec=NEAR,
                ),
            ]
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "maintenance zorbleks",
        top=3,
        block=5,
        now=NOW,
    )

    assert _links(lists.videos[ALL])[:2] == [
        "https://www.youtube.com/watch?v=fakevideoS1&t=5s",
        "https://www.youtube.com/watch?v=fakevideoN2",
    ]


async def test_a_row_first_by_words_and_a_hundred_and_first_by_meaning_reaches_the_page(
    database: Database,
) -> None:
    """A hundred posts rank by meaning ahead of the one holding the word:
    it is outside the meaning's hundred, and reaches the page by the
    words' alone. Its one term equals the meaning's first, and the tie
    goes to the meaning's order; every row by meaning alone but that
    first it comes before."""
    async with database.session() as session:
        await _channel(session, 29)
        await _sown(
            session,
            29,
            [
                *[
                    (n, f"просто заметка номер {n}", vec)
                    for n, vec in enumerate(_falling(100), 1)
                ],
                (999, "кварторий дома", LOW),
                *[
                    (n, f"другая заметка номер {n}", ASIDE)
                    for n in range(800, 808)
                ],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "кварторий",
        top=5,
        block=64,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [
        _post(29, 1),
        _post(29, 999),
        _post(29, 2),
        _post(29, 3),
        _post(29, 4),
    ]


async def test_a_row_in_one_ranking_alone_keeps_that_one_term(
    database: Database,
) -> None:
    """Three posts hold the word: two among the meaning's first, one far
    below. The two keep both terms; the far one keeps its term by words
    alone, which places it above the meaning's fourth — keeping its own
    term alone — and below the meaning's first. Twelve hundred posts are
    sown, so the word held by three is searched."""
    async with database.session() as session:
        await _channel(session, 30)
        await _sown(
            session,
            30,
            [
                *[
                    (
                        n,
                        f"кварторий: заметка номер {n}"
                        if n in (2, 3)
                        else f"просто заметка номер {n}",
                        vec,
                    )
                    for n, vec in enumerate(_falling(100), 1)
                ],
                (999, "кварторий дома", LOW),
                *[
                    (n, f"другая заметка номер {n}", ASIDE)
                    for n in range(1000, 2100)
                ],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "кварторий",
        top=5,
        block=64,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [
        _post(30, 2),
        _post(30, 3),
        _post(30, 1),
        _post(30, 999),
        _post(30, 4),
    ]


async def test_the_first_eight_lexemes_alone_are_searched(
    database: Database,
) -> None:
    """Nine made-up words, each in a post of its own. The first eight in
    the query's order are searched; the ninth post stays where it ranks
    by meaning, under twenty posts nearer the query. The ninth word is
    not the last by spelling, so it is the query's order that is read."""
    words = [
        "iablex",
        "aablex",
        "cablex",
        "hablex",
        "bablex",
        "gablex",
        "dablex",
        "fablex",
        "eablex",
    ]

    async with database.session() as session:
        await _channel(session, 31)
        await _sown(
            session,
            31,
            [
                *[
                    (n, f"{word} is here", LOW)
                    for n, word in enumerate(words, 1)
                ],
                *[
                    (n, f"просто заметка номер {n}", NEAR)
                    for n in range(20, 40)
                ],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        " ".join(words),
        top=10,
        block=7,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [_post(31, n) for n in range(1, 9)] + [
        _post(31, 20),
        _post(31, 21),
    ]


async def test_a_hyphenated_word_is_searched_whole_and_by_its_parts(
    database: Database,
) -> None:
    """``AI-агенты`` is one lexeme and two: a post saying «AI-агенты»
    holds all three and ranks above a post holding two rarer words of
    its own, which ranks above the posts saying «агенты» and «AI» alone
    — found each through a part. Five hundred posts are sown, so the
    parts, held by two each, are searched."""
    async with database.session() as session:
        await _channel(session, 32)
        await _sown(
            session,
            32,
            [
                (1, "AI-агенты уже здесь", LOW),
                (2, "агенты приходят завтра", LOW),
                (3, "новости про AI", LOW),
                (4, "кварторий и светоток", LOW),
                *[
                    (n, f"просто заметка номер {n}", NEAR)
                    for n in range(10, 106)
                ],
                *[
                    (n, f"другая заметка номер {n}", ASIDE)
                    for n in range(1000, 1400)
                ],
            ],
        )

    lists = await rank(
        database,
        FakeEmbeddingModel(query=vector(1.0)),
        "AI-агенты кварторий светоток",
        top=5,
        block=64,
        now=NOW,
    )

    assert _links(lists.posts[ALL]) == [
        _post(32, 1),
        _post(32, 4),
        _post(32, 2),
        _post(32, 3),
        _post(32, 10),
    ]


# --- a lane a language: the query translated ---------------------------------------


class ByText(FakeEmbeddingModel):
    """A model answering a query by its text: a query and its translation
    are two vectors of the test's choosing."""

    def __init__(self, by_text: dict[str, bytes]) -> None:
        super().__init__()
        self.by_text = by_text

    def embed_query(self, text: str) -> bytes:
        self.queries_seen.append(text)
        return self.by_text[text]


RUSSIAN, ENGLISH = "запрос на русском", "a query in english"
# The query written in Russian lies on one axis and its translation on
# another: a seed near the query's phrasing (`NEAR`) is far from the
# translation's, and one near the translation's (`FAR`) far from the
# query's; `ASIDE` is the translation's own axis, scoring nothing against
# the query.
OWN, OTHER = vector(1.0), vector(0.0, 1.0)


def _both() -> ByText:
    return ByText({RUSSIAN: OWN, ENGLISH: OTHER})


def _video(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


async def _videos(
    session: AsyncSession,
    channel: str,
    videos: Sequence[tuple[str, str, bytes]],
) -> None:
    """An English seed channel's videos with their vectors: each its id,
    its title and its vector."""
    session.add_all(
        [
            YtChannel(
                channel_id=channel,
                status=ChannelStatus.SEED,
                kind=YtChannelKind.PERSONAL,
                lang=YtLang.EN,
                discovered_via=YtDiscoverySource.MANUAL,
            ),
            YtRawChannel(
                channel_id=channel,
                payload={"snippet": {"title": "Fake YT"}},
                fetched_at=NOW,
            ),
        ]
    )
    await session.flush()
    session.add_all(
        [_vid(video_id, channel, title) for video_id, title, _ in videos]
    )
    await session.flush()
    session.add_all(
        [
            YtVideoEmbedding(
                video_id=video_id,
                model_key=MODEL_KEY,
                content_hash="a" * 64,
                vec=vec,
            )
            for video_id, _, vec in videos
        ]
    )


async def test_a_russian_query_finds_english_texts(database: Database) -> None:
    """Twenty-five Russian posts near the query; English videos on the
    topic, near its translation and scoring nothing against the query as
    written; and twenty-five English videos off the topic, the other way
    about. Without a translation the page is Russian; with one, the
    English videos on the topic are in it, one to a Russian post, and the
    off-topic ones stay below."""
    on = [
        (f"fakevidOn{n:02d}", "AI agents for Ansible", ASIDE)
        for n in (1, 2, 3)
    ]
    off = [(f"fakevidOf{n:02d}", "off the topic", NEAR) for n in range(1, 26)]
    async with database.session() as session:
        await _channel(session, 40, lang=TgChannelLang.RU)
        await _sown(
            session, 40, [(n, "просто заметка", NEAR) for n in range(1, 26)]
        )
        await _videos(session, YT_EN, [*on, *off])

    lists = await rank(
        database,
        _both(),
        RUSSIAN,
        translated=ENGLISH,
        top=5,
        block=40,
        now=NOW,
    )

    page = _links(lists.merged(*ALL))
    assert page == [
        _post(40, 1),
        _video("fakevidOn01"),
        _post(40, 2),
        _video("fakevidOn02"),
        _post(40, 3),
    ]
    assert all(hit.fused is not None for hit in lists.merged(*ALL))

    # The same query alone: no English video on the topic in the page.
    plain = await rank(database, _both(), RUSSIAN, top=5, block=40, now=NOW)
    alone = _links(plain.merged(*ALL))
    assert not any(_video(video) in alone for video, _, _ in on)


async def test_both_languages_one_list(database: Database) -> None:
    """One topic asked in Russian and in English, each with its
    translation: the two `Все языки` lists hold the same rows — three of
    each language in six, as twenty hold ten — a tie going to the query's
    lane. Asked alone, each lists its own language's rows and none of the
    other's."""
    async with database.session() as session:
        await _channel(session, 41, lang=TgChannelLang.RU)
        await _sown(
            session, 41, [(n, "заметка на русском", NEAR) for n in range(1, 6)]
        )
        await _channel(session, 42, lang=TgChannelLang.EN)
        await _sown(
            session, 42, [(n, "a note in English", FAR) for n in range(1, 6)]
        )

    asked_in_russian = await rank(
        database,
        _both(),
        RUSSIAN,
        translated=ENGLISH,
        top=6,
        block=40,
        now=NOW,
    )
    asked_in_english = await rank(
        database,
        _both(),
        ENGLISH,
        translated=RUSSIAN,
        top=6,
        block=40,
        now=NOW,
    )

    one = _links(asked_in_russian.posts[ALL])
    other = _links(asked_in_english.posts[ALL])
    assert one == [
        _post(41, 1),
        _post(42, 1),
        _post(41, 2),
        _post(42, 2),
        _post(41, 3),
        _post(42, 3),
    ]
    assert other == [
        _post(42, 1),
        _post(41, 1),
        _post(42, 2),
        _post(41, 2),
        _post(42, 3),
        _post(41, 3),
    ]
    assert set(one) == set(other)

    alone_russian = await rank(
        database, _both(), RUSSIAN, top=5, block=40, now=NOW
    )
    alone_english = await rank(
        database, _both(), ENGLISH, top=5, block=40, now=NOW
    )
    assert _links(alone_russian.posts[ALL]) == [
        _post(41, n) for n in range(1, 6)
    ]
    assert _links(alone_english.posts[ALL]) == [
        _post(42, n) for n in range(1, 6)
    ]


async def test_the_other_language_s_filter_ranks_by_the_translation(
    database: Database,
) -> None:
    """Under `🇺🇸 Английский` the English rows are ranked by the
    translation: those on its topic first, wherever the query as written
    would have them; the list is the lane's whole one, and no Russian row
    is in it."""
    async with database.session() as session:
        await _channel(session, 43, lang=TgChannelLang.RU)
        await _sown(
            session, 43, [(n, "просто заметка", NEAR) for n in range(1, 6)]
        )
        await _channel(session, 44, lang=TgChannelLang.EN)
        await _sown(
            session,
            44,
            [(n, "on the translation's topic", ASIDE) for n in range(1, 6)]
            + [(n, "near the query alone", NEAR) for n in range(6, 11)],
        )

    lists = await rank(
        database,
        _both(),
        RUSSIAN,
        translated=ENGLISH,
        top=5,
        block=40,
        now=NOW,
    )

    english = _links(lists.posts[Period.ALL, Lang.EN])
    assert english == [_post(44, n) for n in range(1, 6)]
    assert all(hit.fused is None for hit in lists.posts[Period.ALL, Lang.EN])
    assert _links(lists.videos[Period.ALL, Lang.EN]) == []


async def test_the_query_s_own_language_s_filter_ranks_by_the_query(
    database: Database,
) -> None:
    """Under `🇷🇺 Русский` the Russian rows are ranked by the query as
    written, not by its translation: those near the query first, and
    those near the translation alone after."""
    async with database.session() as session:
        await _channel(session, 45, lang=TgChannelLang.RU)
        await _sown(
            session,
            45,
            [(n, "близко к запросу", NEAR) for n in range(1, 6)]
            + [(n, "близко к переводу", FAR) for n in range(6, 11)],
        )

    lists = await rank(
        database,
        _both(),
        RUSSIAN,
        translated=ENGLISH,
        top=5,
        block=40,
        now=NOW,
    )

    assert _links(lists.posts[Period.ALL, Lang.RU]) == [
        _post(45, n) for n in range(1, 6)
    ]


async def test_each_language_s_words_are_its_own(database: Database) -> None:
    """The translation holds a word the query does not. Under
    `🇺🇸 Английский` the English post holding that word is found by it,
    from the far end of the translation's meaning; the query's own words
    would not have found it."""
    async with database.session() as session:
        await _channel(session, 46, lang=TgChannelLang.EN)
        await _sown(
            session,
            46,
            [(900, "Ansible в production", NEAR)]
            + [(n, "just a note", FAR) for n in range(1, 5)],
        )

    lists = await rank(
        database,
        ByText({"заметка про выкатку": OWN, "Ansible": OTHER}),
        "заметка про выкатку",
        translated="Ansible",
        top=5,
        block=40,
        now=NOW,
    )

    english = lists.posts[Period.ALL, Lang.EN]
    assert [hit.link for hit in english] == [_post(46, 900)] + [
        _post(46, n) for n in range(1, 5)
    ]
    assert english[0].fused is not None
