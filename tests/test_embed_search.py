"""Ranking the texts against one query, with vectors the test names.

What is pinned: the cosine order (not the insertion order) decides, a
foreign model's vectors are not ranked, links take the username form
where there is a username and the ``t.me/c/…`` form where there is
none, a database with nothing embedded is a clean emptiness, not an
error — and, for subtitles: a video found by a chunk of them is listed
once, with the chunk's time and a link to the video there; a video
found by both its vectors is listed once, by the better; a source
asked for alone lists its platform alone — and, for summaries: a video
found by its summary alone is listed with its title and no time; found
by its title, its summary and a chunk, once, by the best; a summary of
another model is not ranked — and, for the Russian text beside a
summary: found by it alone, a video is listed with its title and no
time; found by all four of its vectors, once, by the best. And what a search
holds in memory: a kind's matrix, made unit in place — never beside a
copy of itself.
"""

import tracemalloc
from datetime import UTC, datetime

import numpy as np
import pytest
from embedfakes import FakeEmbeddingModel, vector
from sqlalchemy import insert
from ytfakes import channel_id

from itgraph.db.models import (
    Channel,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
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
from itgraph.embed.search import TELEGRAM, YOUTUBE, Source, search

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
YT_CHANNEL = channel_id(1)
THE_MODEL = "snowflake-arctic-embed-m-v2.0-int8"


# A video id as a hit's link carries it, without the time a fragment adds.
def _video_of(link: str) -> str:
    return link.split("v=", 1)[1].split("&", 1)[0]


def _message(channel_id: int, msg_id: int, body: str) -> RawMessage:
    return RawMessage(
        channel_id=channel_id,
        msg_id=msg_id,
        payload={
            "id": msg_id,
            "message": body,
            "date": "2026-11-20T09:00:00+00:00",
        },
    )


def _video(number: int, *, title: str, description: str = "") -> YtRawVideo:
    payload = {
        "snippet": {
            "title": title,
            "description": description,
            "channelId": YT_CHANNEL,
            "publishedAt": "2026-11-19T18:00:00+00:00",
        }
    }
    return YtRawVideo(
        video_id=f"fakevideo{number:02d}",
        payload=payload,
        fetched_at=NOW,
        discovered_at=NOW,
        discovered_via=YtDiscoveryPath.FIRST,
        due_at=None,
    )


async def _seed(database: Database) -> None:
    """Two named channels, an unnamed one, two videos, one channel."""
    async with database.session() as session:
        session.add_all(
            [
                Channel(
                    tg_id=3,
                    username="fake_named",
                    title="Named Channel",
                    status=ChannelStatus.SEED,
                    discovered_via=DiscoverySource.MANUAL,
                ),
                Channel(
                    tg_id=4,
                    status=ChannelStatus.SEED,
                    discovered_via=DiscoverySource.MANUAL,
                ),
            ]
        )
        await session.flush()
        session.add(_message(3, 10, "the post that matches"))
        session.add(_message(3, 11, "the mediocre middle"))
        session.add(_message(4, 20, "a post of the unnamed channel"))
        session.add(_message(4, 21, "a post under the old model"))
        session.add(_video(1, title="The Video That Matches"))
        session.add(_video(2, title="The Unrelated Video"))
        session.add(
            YtChannel(
                channel_id=YT_CHANNEL,
                status=ChannelStatus.SEED,
                kind=YtChannelKind.PERSONAL,
                lang=YtLang.EN,
                discovered_via=YtDiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            YtRawChannel(
                channel_id=YT_CHANNEL,
                payload={"snippet": {"title": "Fake YouTube Channel"}},
                fetched_at=NOW,
            )
        )
        await session.flush()
        session.add_all(
            [
                # (1, 0) is the query's own direction; (0.6, 0.8) leans
                # towards it; (0, 1) is orthogonal.
                TgPostEmbedding(
                    channel_id=3,
                    msg_id=10,
                    model_key="snowflake-arctic-embed-m-v2.0-int8",
                    vec=vector(1.0),
                ),
                TgPostEmbedding(
                    channel_id=3,
                    msg_id=11,
                    model_key="snowflake-arctic-embed-m-v2.0-int8",
                    vec=vector(0.6, 0.8),
                ),
                TgPostEmbedding(
                    channel_id=4,
                    msg_id=20,
                    model_key="snowflake-arctic-embed-m-v2.0-int8",
                    vec=vector(0.0, 1.0),
                ),
                # A foreign model's vector: perfectly aligned with the
                # query, and not ranked for exactly that reason.
                TgPostEmbedding(
                    channel_id=4,
                    msg_id=21,
                    model_key="the-old-model",
                    vec=vector(1.0),
                ),
                YtVideoEmbedding(
                    video_id="fakevideo01",
                    model_key="snowflake-arctic-embed-m-v2.0-int8",
                    content_hash="a" * 64,
                    vec=vector(0.6, 0.8),
                ),
                YtVideoEmbedding(
                    video_id="fakevideo02",
                    model_key="snowflake-arctic-embed-m-v2.0-int8",
                    content_hash="b" * 64,
                    vec=vector(0.0, 1.0),
                ),
            ]
        )


def _model() -> FakeEmbeddingModel:
    return FakeEmbeddingModel(query=vector(1.0))


async def test_both_platforms_rank_together_by_cosine(
    database: Database,
) -> None:
    await _seed(database)

    hits = await search(database, _model(), "what the query is about")

    # The middle two share a vector, so they share a score, and the
    # stable sort keeps Telegram before YouTube at a tie.
    assert [(hit.platform, hit.link) for hit in hits] == [
        (TELEGRAM, "https://t.me/fake_named/10"),
        (TELEGRAM, "https://t.me/fake_named/11"),
        (YOUTUBE, "https://www.youtube.com/watch?v=fakevideo01"),
        (TELEGRAM, "https://t.me/c/4/20"),
        (YOUTUBE, "https://www.youtube.com/watch?v=fakevideo02"),
    ]
    assert hits[0].score == pytest.approx(1.0, abs=1e-3)
    assert hits[-1].score == pytest.approx(0.0, abs=1e-3)


async def test_hits_carry_channel_date_and_text_head(
    database: Database,
) -> None:
    await _seed(database)

    hits = await search(database, _model(), "what the query is about")
    best = hits[0]

    assert best.channel == "Named Channel"
    assert best.date == "2026-11-20"
    assert best.body_head == "the post that matches"

    video = hits[2]
    assert video.channel == "Fake YouTube Channel"
    assert video.date == "2026-11-19"
    assert video.body_head == "The Video That Matches"

    unnamed = hits[3]
    assert unnamed.channel == "4"  # no title, no username: the id
    assert unnamed.link == "https://t.me/c/4/20"


async def test_top_bounds_the_list(database: Database) -> None:
    await _seed(database)

    hits = await search(database, _model(), "anything", top=2)

    assert [hit.link for hit in hits] == [
        "https://t.me/fake_named/10",
        "https://t.me/fake_named/11",
    ]


# Written for the tests: no real subtitle's text. The third line opens
# the chunk that matches the query, 12:34 into the video.
LINES = [
    {"start": 0, "duration": 900, "text": "an opening line"},
    {"start": 1_000, "duration": 900, "text": "and another"},
    {"start": 754_000, "duration": 900, "text": "the line that matches"},
    {"start": 755_000, "duration": 900, "text": "and the one after it"},
]


async def _seed_fragments(database: Database) -> None:
    """Four videos with subtitle chunks, beside `_seed`'s two:

    - 3, found in its subtitles: a title that says nothing, a first
      chunk orthogonal to the query and a second aligned with it;
    - 4, found twice: its title and description lean towards the query
      and a chunk is aligned with it;
    - 5, found twice the other way: its title and description aligned,
      a chunk leaning;
    - 6, chunked under a model that is no longer the configured one.
    """
    aligned, leaning, sideways = (
        vector(1.0),
        vector(0.6, 0.8),
        vector(0.0, 1.0),
    )
    async with database.session() as session:
        session.add_all(
            [
                _video(3, title="A Title That Says Nothing"),
                _video(4, title="The Video Found Twice By Its Chunk"),
                _video(5, title="The Video Found Twice By Its Title"),
                _video(6, title="The Video Chunked Under The Old Model"),
            ]
        )
        await session.flush()
        for number in (3, 4, 5, 6):
            video_id = f"fakevideo{number:02d}"
            session.add(
                YtRawSubtitle(
                    video_id=video_id,
                    lang=YtSubtitleLang.EN,
                    language="en",
                    kind=YtSubtitleKind.ASR,
                    lines=LINES,
                    fetched_at=NOW,
                )
            )
        await session.flush()
        for number in (3, 4, 5, 6):
            video_id = f"fakevideo{number:02d}"
            session.add(
                YtSubtitleEmbedding(
                    video_id=video_id,
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    model_key=(THE_MODEL if number != 6 else "the-old-model"),
                )
            )
        await session.flush()
        for number, (first, second) in {
            3: (sideways, aligned),
            4: (sideways, aligned),
            5: (leaning, sideways),
            6: (aligned, aligned),
        }.items():
            video_id = f"fakevideo{number:02d}"
            session.add_all(
                [
                    YtSubtitleChunkEmbedding(
                        video_id=video_id,
                        chunk_no=1,
                        first_line=0,
                        last_line=1,
                        vec=first,
                    ),
                    YtSubtitleChunkEmbedding(
                        video_id=video_id,
                        chunk_no=2,
                        first_line=2,
                        last_line=3,
                        vec=second,
                    ),
                ]
            )
        session.add_all(
            [
                YtVideoEmbedding(
                    video_id="fakevideo04",
                    model_key=THE_MODEL,
                    content_hash="c" * 64,
                    vec=leaning,
                ),
                YtVideoEmbedding(
                    video_id="fakevideo05",
                    model_key=THE_MODEL,
                    content_hash="d" * 64,
                    vec=aligned,
                ),
            ]
        )


async def test_a_video_found_in_its_subtitles_is_listed_with_the_time(
    database: Database,
) -> None:
    """A video with no embedding of its title and description, listed by
    a chunk alone: once, with the chunk's time, its text where a title
    goes, and a link that opens the video at it."""
    await _seed(database)
    await _seed_fragments(database)

    hits = await search(
        database, _model(), "what the query is about", source=Source.YT
    )

    hit = {_video_of(found.link): found for found in hits}["fakevideo03"]
    assert hit.platform == YOUTUBE
    assert hit.at == "12:34"
    assert hit.link == "https://www.youtube.com/watch?v=fakevideo03&t=754s"
    assert hit.body_head == "the line that matches and the one after it"
    assert hit.channel == "Fake YouTube Channel"
    assert hit.date == "2026-11-19"
    assert hit.score == pytest.approx(1.0, abs=1e-3)


async def test_a_video_found_twice_is_listed_once_by_the_better_vector(
    database: Database,
) -> None:
    await _seed(database)
    await _seed_fragments(database)

    hits = await search(
        database, _model(), "what the query is about", source=Source.YT
    )

    # Every video once, its two chunks not twice.
    listed = {_video_of(hit.link): hit for hit in hits}
    assert len(listed) == len(hits) == 5
    # The chunk outranks the title, and is what lists the video.
    assert listed["fakevideo04"].at == "12:34"
    assert (
        listed["fakevideo04"].body_head
        == "the line that matches and the one after it"
    )
    # The title outranks the chunk: listed by it, with no time.
    assert listed["fakevideo05"].at is None
    assert (
        listed["fakevideo05"].link
        == "https://www.youtube.com/watch?v=fakevideo05"
    )
    assert (
        listed["fakevideo05"].body_head == "The Video Found Twice By Its Title"
    )


async def test_telegram_alone_lists_posts_and_nothing_else(
    database: Database,
) -> None:
    await _seed(database)
    await _seed_fragments(database)

    hits = await search(
        database, _model(), "what the query is about", source=Source.TG
    )

    assert [hit.platform for hit in hits] == [TELEGRAM] * 3


async def test_youtube_alone_lists_videos_and_nothing_else(
    database: Database,
) -> None:
    await _seed(database)
    await _seed_fragments(database)

    hits = await search(
        database, _model(), "what the query is about", source=Source.YT
    )

    assert [hit.platform for hit in hits] == [YOUTUBE] * 5


async def test_chunks_under_another_model_are_not_ranked(
    database: Database,
) -> None:
    """Aligned with the query twice over, and not among the hits: the
    video's row names a model the query was not embedded with."""
    await _seed(database)
    await _seed_fragments(database)

    hits = await search(
        database, _model(), "what the query is about", source=Source.YT
    )

    assert "fakevideo06" not in {_video_of(hit.link) for hit in hits}


async def test_an_hour_of_a_fragment_prints_as_one(database: Database) -> None:
    """The clock reads past an hour as a person does: 1:02:03."""
    await _seed_fragments(database)
    lines = [dict(line) for line in LINES]
    for line in lines[2:]:
        line["start"] += (3_723 - 754) * 1000
    async with database.session() as session:
        await session.execute(
            YtRawSubtitle.__table__.update().values(lines=lines)
        )

    hits = await search(
        database, _model(), "what the query is about", source=Source.YT
    )

    hit = {_video_of(found.link): found for found in hits}["fakevideo03"]
    assert hit.at == "1:02:03"
    assert hit.link.endswith("&t=3723s")


async def _seed_summaries(database: Database) -> None:
    """Four videos with summaries, beside `_seed`'s two and the
    fragments' four:

    - 7, found by its summary alone: no embedding of its title and
      description, none of its track's chunks, a summary aligned with the
      query;
    - 8, found three times, the chunk the best of them: its title and
      description leaning, its summary sideways, one chunk aligned;
    - 9, whose summary alone was embedded, under a model that is no
      longer the configured one — its Russian text's vector too;
    - 10, found three times, the summary the best of them: its title and
      description sideways, a chunk leaning, the summary aligned.
    """
    aligned, leaning, sideways = (
        vector(1.0),
        vector(0.6, 0.8),
        vector(0.0, 1.0),
    )
    async with database.session() as session:
        session.add_all(
            [
                _video(7, title="The Video Found By Its Summary"),
                _video(8, title="The Video Found Three Times By Its Chunk"),
                _video(9, title="The Video Summarized Under The Old Model"),
                _video(10, title="The Video Found Three Times By Its Summary"),
            ]
        )
        await session.flush()
        for number in (7, 8, 9, 10):
            session.add(
                YtRawSubtitle(
                    video_id=f"fakevideo{number:02d}",
                    lang=YtSubtitleLang.EN,
                    language="en",
                    kind=YtSubtitleKind.ASR,
                    lines=LINES,
                    fetched_at=NOW,
                )
            )
        await session.flush()
        for number, (text, vec, vec_ru, model) in {
            7: ("An invented summary.", aligned, None, THE_MODEL),
            8: ("Another invented summary.", sideways, None, THE_MODEL),
            # The old model made the Russian text's vector of video 9 too.
            9: (
                "A third invented summary.",
                aligned,
                aligned,
                "the-old-model",
            ),
            10: ("A fourth invented summary.", aligned, None, THE_MODEL),
        }.items():
            session.add(
                YtVideoSummary(
                    video_id=f"fakevideo{number:02d}",
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    summarizer_key="fake-summarizer",
                    text=text,
                    input_tokens=1,
                    output_tokens=1,
                    summarized_at=NOW,
                    vec=vec,
                    vec_ru=vec_ru,
                    model_key=model,
                )
            )
        await session.flush()
        for number in (8, 10):
            video_id = f"fakevideo{number:02d}"
            session.add(
                YtSubtitleEmbedding(
                    video_id=video_id,
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    model_key=THE_MODEL,
                )
            )
        await session.flush()
        for number, (first, second) in {
            8: (sideways, aligned),
            10: (leaning, sideways),
        }.items():
            video_id = f"fakevideo{number:02d}"
            session.add_all(
                [
                    YtSubtitleChunkEmbedding(
                        video_id=video_id,
                        chunk_no=1,
                        first_line=0,
                        last_line=1,
                        vec=first,
                    ),
                    YtSubtitleChunkEmbedding(
                        video_id=video_id,
                        chunk_no=2,
                        first_line=2,
                        last_line=3,
                        vec=second,
                    ),
                ]
            )
        session.add_all(
            [
                YtVideoEmbedding(
                    video_id="fakevideo08",
                    model_key=THE_MODEL,
                    content_hash="e" * 64,
                    vec=leaning,
                ),
                YtVideoEmbedding(
                    video_id="fakevideo10",
                    model_key=THE_MODEL,
                    content_hash="f" * 64,
                    vec=sideways,
                ),
            ]
        )


async def _youtube_hits(database: Database) -> dict[str, object]:
    from itgraph.embed.search import Hit

    hits = await search(
        database, _model(), "what the query is about", source=Source.YT
    )
    listed: dict[str, Hit] = {_video_of(hit.link): hit for hit in hits}
    return listed


async def test_a_video_found_by_its_summary_alone_is_listed_with_its_title(
    database: Database,
) -> None:
    """No embedding of its title and description and no track: listed
    once, with the title where a text goes and a link without a time."""
    await _seed(database)
    await _seed_summaries(database)

    listed = await _youtube_hits(database)

    hit = listed["fakevideo07"]
    assert hit.platform == YOUTUBE
    assert hit.at is None
    assert hit.link == "https://www.youtube.com/watch?v=fakevideo07"
    assert hit.body_head == "The Video Found By Its Summary"
    assert hit.channel == "Fake YouTube Channel"
    assert hit.date == "2026-11-19"
    assert hit.score == pytest.approx(1.0, abs=1e-3)


async def test_a_video_found_three_times_is_listed_once_by_the_best_of_them(
    database: Database,
) -> None:
    await _seed(database)
    await _seed_fragments(database)
    await _seed_summaries(database)

    listed = await _youtube_hits(database)

    # Every video once: the two with titles, three of the fragments, and
    # these three — not the one whose summary is of another model.
    assert len(listed) == len(listed.keys()) == 8
    assert set(listed) == {
        "fakevideo01",
        "fakevideo02",
        "fakevideo03",
        "fakevideo04",
        "fakevideo05",
        "fakevideo07",
        "fakevideo08",
        "fakevideo10",
    }
    # Of video 8 the chunk ranks highest: listed by it, with its time.
    assert listed["fakevideo08"].at == "12:34"
    # Of video 10 the summary does: listed with the title and no time.
    best = listed["fakevideo10"]
    assert best.at is None
    assert best.body_head == "The Video Found Three Times By Its Summary"
    assert best.link == "https://www.youtube.com/watch?v=fakevideo10"
    assert best.score == pytest.approx(1.0, abs=1e-3)


async def test_a_summary_under_another_model_is_not_ranked(
    database: Database,
) -> None:
    """Aligned with the query, and not among the hits: the summary's row
    names a model the query was not embedded with — and neither of its
    two vectors is ranked."""
    await _seed(database)
    await _seed_summaries(database)

    assert "fakevideo09" not in await _youtube_hits(database)


# Written for the tests: what stands for the Russian text beside a summary.
IN_RUSSIAN = "Выдуманная аннотация."


async def _seed_russian(database: Database) -> None:
    """Two videos with the Russian text beside their summaries, beside
    the others:

    - 11, found by that Russian text alone: no embedding of its title and
      description, no chunk, its summary leaning and its Russian text
      aligned with the query;
    - 12, found four times, the Russian text the best of them: its title
      and description and a chunk leaning, its summary sideways, its
      Russian text aligned.
    """
    aligned, leaning, sideways = (
        vector(1.0),
        vector(0.6, 0.8),
        vector(0.0, 1.0),
    )
    async with database.session() as session:
        session.add_all(
            [
                _video(11, title="The Video Found By Its Russian Text"),
                _video(
                    12, title="The Video Found Four Times By Its Russian Text"
                ),
            ]
        )
        await session.flush()
        for number in (11, 12):
            session.add(
                YtRawSubtitle(
                    video_id=f"fakevideo{number:02d}",
                    lang=YtSubtitleLang.EN,
                    language="en",
                    kind=YtSubtitleKind.ASR,
                    lines=LINES,
                    fetched_at=NOW,
                )
            )
        await session.flush()
        for number, vec in {11: leaning, 12: sideways}.items():
            session.add(
                YtVideoSummary(
                    video_id=f"fakevideo{number:02d}",
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    summarizer_key="fake-summarizer",
                    text="An invented summary.",
                    text_ru=IN_RUSSIAN,
                    input_tokens=1,
                    output_tokens=1,
                    summarized_at=NOW,
                    vec=vec,
                    vec_ru=aligned,
                    model_key=THE_MODEL,
                )
            )
        await session.flush()
        session.add_all(
            [
                YtSubtitleEmbedding(
                    video_id="fakevideo12",
                    lang=YtSubtitleLang.EN,
                    track_read_at=NOW,
                    model_key=THE_MODEL,
                ),
                YtVideoEmbedding(
                    video_id="fakevideo12",
                    model_key=THE_MODEL,
                    content_hash="a" * 64,
                    vec=leaning,
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                YtSubtitleChunkEmbedding(
                    video_id="fakevideo12",
                    chunk_no=1,
                    first_line=0,
                    last_line=1,
                    vec=sideways,
                ),
                YtSubtitleChunkEmbedding(
                    video_id="fakevideo12",
                    chunk_no=2,
                    first_line=2,
                    last_line=3,
                    vec=leaning,
                ),
            ]
        )


async def test_a_video_found_by_its_russian_text_alone_is_listed_with_its_title(
    database: Database,
) -> None:
    """Its summary leaning, nothing else of it embedded: listed once, by
    the Russian text beside the summary, with the title where a text goes
    and a link without a time — as one found by its summary is."""
    await _seed(database)
    await _seed_russian(database)

    listed = await _youtube_hits(database)

    hit = listed["fakevideo11"]
    assert hit.platform == YOUTUBE
    assert hit.at is None
    assert hit.link == "https://www.youtube.com/watch?v=fakevideo11"
    assert hit.body_head == "The Video Found By Its Russian Text"
    assert hit.score == pytest.approx(1.0, abs=1e-3)


async def test_a_video_found_four_times_is_listed_once_by_the_best_of_them(
    database: Database,
) -> None:
    await _seed(database)
    await _seed_fragments(database)
    await _seed_summaries(database)
    await _seed_russian(database)

    listed = await _youtube_hits(database)

    # Every video once: the eight there were, and these two.
    assert len(listed) == 10
    # Of video 12 the Russian text ranks highest: listed by it — the
    # title, a link and no time — and not by its chunk, which ranks lower.
    best = listed["fakevideo12"]
    assert best.at is None
    assert best.link == "https://www.youtube.com/watch?v=fakevideo12"
    assert best.body_head == "The Video Found Four Times By Its Russian Text"
    assert best.score == pytest.approx(1.0, abs=1e-3)


# --- the memory of a kind read whole ---------------------------------------------


# A vector at the model's width, and how many chunks make a matrix worth
# measuring: ten thousand rows of 768 are 29 MiB.
WIDTH = 768
ROWS = 10_000


async def _seed_many_chunks(database: Database) -> None:
    """One video with ten thousand chunks, every vector twice the unit on
    its first axis."""
    stored = np.zeros(WIDTH, dtype="<f2")
    stored[0] = 2.0
    blob = stored.tobytes()
    video = _video(9, title="A Video Of Many Chunks")
    async with database.session() as session:
        session.add(video)
        await session.flush()
        session.add(
            YtRawSubtitle(
                video_id=video.video_id,
                lang=YtSubtitleLang.EN,
                language="en",
                kind=YtSubtitleKind.ASR,
                lines=[{"start": 0, "duration": 900, "text": "one line"}],
                fetched_at=NOW,
            )
        )
        await session.flush()
        session.add(
            YtSubtitleEmbedding(
                video_id=video.video_id,
                lang=YtSubtitleLang.EN,
                track_read_at=NOW,
                model_key=THE_MODEL,
            )
        )
        await session.flush()
        await session.execute(
            insert(YtSubtitleChunkEmbedding),
            [
                {
                    "video_id": video.video_id,
                    "chunk_no": number,
                    "first_line": 0,
                    "last_line": 0,
                    "vec": blob,
                }
                for number in range(1, ROWS + 1)
            ],
        )


async def test_a_kind_read_whole_is_made_unit_without_a_copy_of_itself(
    database: Database,
) -> None:
    """The console holds a kind's whole matrix, and the subtitle chunks'
    is the largest there is. Made unit through ``np.linalg.norm`` over
    the axes, a second matrix the size of it stood beside the first for
    a moment — at the model's 768 dimensions, past the heavy profile's
    limit beside the model. So a search's peak holds one matrix and the
    rows it came from, and never two."""
    await _seed_many_chunks(database)
    query = np.zeros(WIDTH, dtype="<f2")
    query[0] = 1.0
    model = FakeEmbeddingModel(query=query.tobytes())

    tracemalloc.start()
    try:
        hits = await search(
            database, model, "what the query is about", source=Source.YT
        )
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    # Twice the unit as stored, scored as the unit: the rows were made
    # unit, and ranked.
    assert [hit.score for hit in hits] == [pytest.approx(1.0, abs=1e-3)]
    assert peak < 2 * ROWS * WIDTH * 4, (
        f"the search peaked at {peak / 2**20:.0f} MiB"
    )
