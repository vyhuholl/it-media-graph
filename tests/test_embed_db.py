"""The embed loop's due-selection and upserts, against the real schema.

The four behaviours the spec names for texts, each with its own test: a
nightly increment embeds only what arrived, an interrupted backfill
resumes where its last commit stopped, a model change re-embeds
everything under the new name, and a YouTube text whose hash did not
change is left alone while one whose did is re-embedded — still one row.

And the order of a run, where more is due than one pass covers: another
model's texts are all embedded before the first track is chunked, the
newest-read track goes before older ones, a track read while the run is
among the tracks goes next, and a night's increment of all four kinds is
embedded whole.

And the ones for a video's subtitles: one track a video is chunked from,
the English one where one is stored; an unchanged track is left alone; a
better track, a late English track or another model chunks the video
again, with nothing of the old chunks left; a track with nothing to say
is recorded and not asked for again; and a run dying inside a video
leaves nothing of it.

And the ones for a video's summary: one written since the last run is
embedded whole; one replaced is embedded again, with no vector of the
old one left; one of another model is embedded again; and a summary
replaced between the selection and the write is left for the next run,
rather than given a vector of the text it replaced. And for the Russian
text beside a summary: one due for that text's vector alone is embedded
whole; one with both vectors is left alone; both of another model are
made again; and one made again loses both and gets new ones.

And the channels' languages: a run labels every Telegram channel from
the texts it now has, before its first batch, and commits the labels
there — a run that dies in that batch has still written them; a run with
nothing to embed labels all the same and writes no vector; and a video
embedded by hand labels nothing.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

import pytest
from embedfakes import FakeEmbeddingModel, FlakyModel, vector
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db import embed
from itgraph.db.embed import (
    _embed_summaries,
    _write_summaries,
    due_summaries,
    embed_recent_posts,
    embed_video,
    run_embed,
)
from itgraph.db.models import (
    Channel,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    TgChannelLang,
    TgPostEmbedding,
    YtDiscoveryPath,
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
from itgraph.db.yt_subtitles import store_track
from itgraph.db.yt_summaries import Track, store_summary
from itgraph.db.yt_videos import YtVideoLookupError
from itgraph.embed.model import MODEL_KEY

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=28)
OTHER_MODEL = "another-model-entirely"
ENGLISH = YtSubtitleLang.EN
RUSSIAN = YtSubtitleLang.RU
# The same in Russian, as a pass answering in two texts stores beside a
# summary — and what a summary made again says instead.
IN_RUSSIAN = "Выдуманная аннотация."
IN_RUSSIAN_AGAIN = "Новая аннотация."


def _message(msg_id: int, body: str) -> RawMessage:
    return RawMessage(
        channel_id=3,
        msg_id=msg_id,
        payload={
            "id": msg_id,
            "message": body,
            "date": "2026-11-20T09:00:00+00:00",
        },
    )


def _video_payload(
    *, title: str | None, description: str | None
) -> dict[str, object]:
    snippet: dict[str, object] = {"title": title, "publishedAt": "2026-11-20"}
    if description is not None:
        snippet["description"] = description
    return {"snippet": snippet}


def _video(number: int, payload: dict[str, object]) -> YtRawVideo:
    return YtRawVideo(
        video_id=f"fakevideo{number:02d}",
        payload=payload,
        fetched_at=NOW,
        discovered_at=NOW,
        discovered_via=YtDiscoveryPath.FIRST,
        due_at=None,
    )


async def _seed_base(database: Database) -> None:
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=3,
                username="fake_channel_3",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(_message(10, "первый пост"))
        session.add(_message(11, "второй пост"))
        session.add(_message(12, "третий пост"))
        session.add(RawMessage(channel_id=3, msg_id=13, payload={"id": 13}))


async def _embeddings(
    database: Database,
) -> tuple[list[tuple[int, int, str]], list[tuple[str, str, str]]]:
    """Every embedding row as (post keys, model) and (video, model, hash)."""
    async with database.session() as session:
        posts = (
            await session.execute(TgPostEmbedding.__table__.select())
        ).all()
        videos = (
            await session.execute(YtVideoEmbedding.__table__.select())
        ).all()
    return (
        [(row.channel_id, row.msg_id, row.model_key) for row in posts],
        [(row.video_id, row.model_key, row.content_hash) for row in videos],
    )


async def test_the_nightly_increment_embeds_only_what_arrived(
    database: Database,
) -> None:
    await _seed_base(database)
    first = FakeEmbeddingModel()

    summary = await run_embed(database, first)

    assert summary.posts == 3  # the media-only message is not a text
    assert sorted(first.passages_seen) == [
        "второй пост",
        "первый пост",
        "третий пост",
    ]

    arrived = FakeEmbeddingModel()
    async with database.session() as session:
        session.add(_message(14, "новый пост"))
    second = await run_embed(database, arrived)

    assert second.posts == 1
    assert arrived.passages_seen == ["новый пост"]
    posts, _ = await _embeddings(database)
    assert len(posts) == 4


async def test_an_interrupted_backfill_resumes_at_its_last_commit(
    database: Database,
) -> None:
    await _seed_base(database)
    async with database.session() as session:
        session.add(_message(14, "четвёртый"))
        session.add(_message(15, "пятый"))
    interrupted = FlakyModel(FakeEmbeddingModel(), calls_before_failure=1)

    try:
        await run_embed(database, interrupted, batch=2)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the interruption never arrived")

    posts, _ = await _embeddings(database)
    assert len(posts) == 2  # one committed batch, no more

    resumed = FakeEmbeddingModel()
    summary = await run_embed(database, resumed, batch=2)

    assert summary.posts == 3
    assert len(resumed.passages_seen) == 3
    posts, _ = await _embeddings(database)
    assert len(posts) == 5


async def test_a_model_change_re_embeds_under_the_new_name(
    database: Database,
) -> None:
    await _seed_base(database)
    await run_embed(database, FakeEmbeddingModel())

    changed = FakeEmbeddingModel()
    summary = await run_embed(database, changed, model_key=OTHER_MODEL)

    assert summary.posts == 3
    assert len(changed.passages_seen) == 3
    posts, _ = await _embeddings(database)
    assert posts and all(model == OTHER_MODEL for _, _, model in posts)


async def test_another_model_s_texts_are_embedded_before_the_first_track(
    database: Database,
) -> None:
    """Every vector made by another model, a batch of one row and four
    tracks a turn: the posts, the videos' texts and the summary are all
    embedded before a track is chunked. Interleaved as the job once took
    its selections, the track would come fourth."""
    await _seed_base(database)
    await _summary(database, 1, "An invented summary.")
    async with database.session() as session:
        session.add(
            _video(2, _video_payload(title="Another Title", description=None))
        )
    await _seed_tracks(
        database,
        3,
        _track("fakevideo03", ENGLISH, ["english one", "english two"]),
    )
    await run_embed(database, FakeEmbeddingModel())
    changed = FakeEmbeddingModel()

    summary = await run_embed(
        database, changed, model_key=OTHER_MODEL, batch=1, tracks=4
    )

    texts = {
        "первый пост",
        "второй пост",
        "третий пост",
        "A Title",
        "Another Title",
        "An invented summary.",
    }
    seen = changed.passages_seen
    assert set(seen[:-1]) == texts and len(seen) == len(texts) + 1
    assert seen[-1] == "english one english two"
    assert (summary.posts, summary.videos, summary.summaries) == (3, 2, 1)
    # The empty track takes a row and no chunk; the other, a chunk.
    assert (summary.tracks, summary.chunks) == (2, 1)


async def test_the_newest_read_track_is_chunked_before_older_ones(
    database: Database,
) -> None:
    """Tracks read three months ago, a day ago and an hour ago, all due,
    and one taken a turn: the hour-old is the first chunked and the
    oldest the last."""
    await _seed_tracks(
        database,
        1,
        _track(
            "fakevideo01",
            ENGLISH,
            ["oldest one", "oldest two"],
            read_at=NOW - timedelta(days=90),
        ),
    )
    await _seed_tracks(
        database,
        2,
        _track(
            "fakevideo02", ENGLISH, ["newest one", "newest two"], read_at=NOW
        ),
    )
    await _seed_tracks(
        database,
        3,
        _track(
            "fakevideo03",
            ENGLISH,
            ["older one", "older two"],
            read_at=NOW - timedelta(days=1),
        ),
    )
    model = FakeEmbeddingModel()

    summary = await run_embed(database, model, tracks=1)

    assert model.passages_seen == [
        "newest one newest two",
        "older one older two",
        "oldest one oldest two",
    ]
    assert (summary.tracks, summary.chunks) == (3, 3)


async def test_a_track_read_while_the_run_is_among_the_tracks_goes_first(
    database: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run takes one track a turn. While it chunks the first, another
    is read — stored as a pass stores it, at the moment of reading. The
    next turn takes it, ahead of the track read before it."""
    await _seed_tracks(
        database,
        1,
        _track(
            "fakevideo01",
            ENGLISH,
            ["oldest one", "oldest two"],
            read_at=NOW - timedelta(days=90),
        ),
    )
    await _seed_tracks(
        database,
        2,
        _track("fakevideo02", ENGLISH, ["day one", "day two"], read_at=NOW),
    )
    await _seed_tracks(database, 3)  # its track arrives during the run
    selecting = embed.due_tracks
    selections = 0

    async def arriving(session: AsyncSession, model_key: str, tracks: int):
        """The selection, and between the first turn and the second a
        track stored: as if read while the run chunked the first."""
        nonlocal selections
        selections += 1
        if selections == 2:
            session.add(
                _track(
                    "fakevideo03",
                    ENGLISH,
                    ["arrived one", "arrived two"],
                    read_at=LATER,
                )
            )
            await session.flush()
        return await selecting(session, model_key, tracks)

    monkeypatch.setattr(embed, "due_tracks", arriving)
    model = FakeEmbeddingModel()

    summary = await run_embed(database, model, tracks=1)

    assert model.passages_seen == [
        "day one day two",
        "arrived one arrived two",
        "oldest one oldest two",
    ]
    assert (summary.tracks, summary.chunks) == (3, 3)


async def test_a_night_s_increment_is_embedded_whole(
    database: Database,
) -> None:
    """The day's post, a video's text, its summary and its track: one run
    embeds all four."""
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=3,
                username="fake_channel_3",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(_message(10, "первый пост"))
    await _seed_complete_video(database, 1)

    summary = await run_embed(database, FakeEmbeddingModel())

    assert (summary.posts, summary.videos, summary.summaries) == (1, 1, 1)
    assert (summary.tracks, summary.chunks) == (1, 1)


async def test_an_unchanged_youtube_text_is_left_alone(
    database: Database,
) -> None:
    await _seed_base(database)
    async with database.session() as session:
        session.add(
            _video(
                1,
                _video_payload(
                    title="Stable Title", description="Stable description."
                ),
            )
        )
    await run_embed(database, FakeEmbeddingModel())

    again = FakeEmbeddingModel()
    summary = await run_embed(database, again)

    # The posts are done too; only that no video text came back due.
    assert summary.videos == 0
    assert all("Stable" not in text for text in again.passages_seen)
    _, videos = await _embeddings(database)
    assert len(videos) == 1


async def test_a_changed_description_re_embeds_one_row(
    database: Database,
) -> None:
    await _seed_base(database)
    async with database.session() as session:
        session.add(
            _video(
                1,
                _video_payload(title="Same Title", description="First take."),
            )
        )
        session.add(
            _video(
                2,
                _video_payload(title="Untouched", description="Same forever."),
            )
        )
    await run_embed(database, FakeEmbeddingModel())

    # The refresh: video 1's description changed, video 2's did not.
    async with database.session() as session:
        await session.execute(
            YtRawVideo.__table__.update()
            .where(YtRawVideo.video_id == "fakevideo01")
            .values(
                payload=_video_payload(
                    title="Same Title", description="Second take."
                ),
                fetched_at=NOW,
            )
        )
    edited = FakeEmbeddingModel()
    summary = await run_embed(database, edited)

    assert summary.videos == 1
    assert edited.passages_seen == ["Same Title\n\nSecond take."]
    _, videos = await _embeddings(database)
    assert len(videos) == 2
    hashes = {video_id: content_hash for video_id, _, content_hash in videos}
    assert hashes["fakevideo01"] != hashes["fakevideo02"]


async def test_every_row_names_its_model(database: Database) -> None:
    await _seed_base(database)

    await run_embed(database, FakeEmbeddingModel())

    posts, videos = await _embeddings(database)
    assert posts and all(model == MODEL_KEY for _, _, model in posts)
    assert videos == []


async def test_a_video_without_a_title_is_not_embedded(
    database: Database,
) -> None:
    await _seed_base(database)
    async with database.session() as session:
        session.add(
            _video(9, _video_payload(title=None, description="orphan body"))
        )

    model = FakeEmbeddingModel()
    summary = await run_embed(database, model)

    assert summary.videos == 0
    assert "orphan body" not in model.passages_seen
    _, videos = await _embeddings(database)
    assert videos == []


def _lines(texts: Sequence[str]) -> list[dict[str, object]]:
    """A line a text, starting a thousand milliseconds apart."""
    return [
        {"start": 1_000 * number, "duration": 900, "text": text}
        for number, text in enumerate(texts)
    ]


def _track(
    video_id: str,
    lang: YtSubtitleLang,
    texts: Sequence[str],
    *,
    read_at: datetime = NOW,
    kind: YtSubtitleKind = YtSubtitleKind.ASR,
) -> YtRawSubtitle:
    """Written for the tests: no real subtitle's text."""
    return YtRawSubtitle(
        video_id=video_id,
        lang=lang,
        language=lang.value,
        kind=kind,
        lines=_lines(texts),
        fetched_at=read_at,
    )


async def _seed_tracks(
    database: Database, number: int, *tracks: YtRawSubtitle
) -> str:
    """A video without a title — so that it is not embedded as a text
    — with the tracks given, which name it by its id."""
    video_id = f"fakevideo{number:02d}"
    async with database.session() as session:
        session.add(
            _video(number, _video_payload(title=None, description=None))
        )
        await session.flush()
        for track in tracks:
            session.add(track)
    return video_id


async def _subtitle_rows(
    database: Database,
) -> list[tuple[str, YtSubtitleLang, datetime, str]]:
    """Every video's row: its video, the track's language, the reading's
    time and the model."""
    async with database.session() as session:
        rows = (
            await session.execute(
                YtSubtitleEmbedding.__table__.select().order_by(
                    YtSubtitleEmbedding.video_id
                )
            )
        ).all()
    return [
        (row.video_id, row.lang, row.track_read_at, row.model_key)
        for row in rows
    ]


async def _chunks(database: Database) -> list[tuple[str, int, int, int]]:
    """Every chunk: its video, number and the positions of its lines."""
    async with database.session() as session:
        rows = (
            await session.execute(
                YtSubtitleChunkEmbedding.__table__.select().order_by(
                    YtSubtitleChunkEmbedding.video_id,
                    YtSubtitleChunkEmbedding.chunk_no,
                )
            )
        ).all()
    return [
        (row.video_id, row.chunk_no, row.first_line, row.last_line)
        for row in rows
    ]


async def test_a_video_with_both_tracks_is_chunked_from_the_english_one_alone(
    database: Database,
) -> None:
    video_id = await _seed_tracks(
        database,
        1,
        _track("fakevideo01", ENGLISH, ["english one", "english two"]),
        _track("fakevideo01", RUSSIAN, ["русский раз", "русский два"]),
    )

    model = FakeEmbeddingModel()
    summary = await run_embed(database, model)

    assert (summary.tracks, summary.chunks) == (1, 1)
    assert model.passages_seen == ["english one english two"]
    assert await _subtitle_rows(database) == [
        (video_id, ENGLISH, NOW, MODEL_KEY)
    ]
    assert await _chunks(database) == [(video_id, 1, 0, 1)]


async def test_a_video_with_russian_alone_is_chunked_from_it(
    database: Database,
) -> None:
    await _seed_tracks(
        database,
        1,
        _track("fakevideo01", RUSSIAN, ["русский раз", "русский два"]),
    )

    model = FakeEmbeddingModel()
    await run_embed(database, model)

    assert model.passages_seen == ["русский раз русский два"]
    assert [row[:2] for row in await _subtitle_rows(database)] == [
        ("fakevideo01", RUSSIAN)
    ]


async def test_an_unchanged_track_is_not_chunked_again(
    database: Database,
) -> None:
    await _seed_tracks(
        database,
        1,
        _track("fakevideo01", ENGLISH, ["english one", "english two"]),
    )
    await run_embed(database, FakeEmbeddingModel())

    again = FakeEmbeddingModel()
    summary = await run_embed(database, again)

    assert summary.tracks == 0
    assert again.passages_seen == []
    assert len(await _chunks(database)) == 1


async def test_a_better_track_chunks_the_video_again(
    database: Database,
) -> None:
    """Through the pass's own writer: a track written by hand takes the
    generated one's place, lines and time together."""
    await _seed_tracks(
        database,
        1,
        _track("fakevideo01", ENGLISH, ["first take one", "first take two"]),
    )
    await run_embed(database, FakeEmbeddingModel())
    async with database.session() as session:
        assert await store_track(
            session,
            video_id="fakevideo01",
            lang=ENGLISH,
            language="en",
            kind=YtSubtitleKind.MANUAL,
            lines=_lines(["second one", "second two"]),
            at=LATER,
        )

    again = FakeEmbeddingModel()
    summary = await run_embed(database, again)

    assert summary.tracks == 1
    assert again.passages_seen == ["second one second two"]
    assert await _subtitle_rows(database) == [
        ("fakevideo01", ENGLISH, LATER, MODEL_KEY)
    ]
    assert await _chunks(database) == [("fakevideo01", 1, 0, 1)]


async def test_the_english_track_arriving_chunks_the_video_again_from_it(
    database: Database,
) -> None:
    """Chunked from Russian at the first reading — three lines, two
    chunks — and from the English track the second reading stores."""
    await _seed_tracks(
        database,
        1,
        _track(
            "fakevideo01",
            RUSSIAN,
            ["раз два", "три четыре", "пять шесть"],
        ),
    )
    await run_embed(database, FakeEmbeddingModel())
    assert len(await _chunks(database)) == 2
    async with database.session() as session:
        assert await store_track(
            session,
            video_id="fakevideo01",
            lang=ENGLISH,
            language="en",
            kind=YtSubtitleKind.DUB,
            lines=_lines(["english one", "english two"]),
            at=LATER,
        )

    again = FakeEmbeddingModel()
    summary = await run_embed(database, again)

    assert summary.tracks == 1
    assert again.passages_seen == ["english one english two"]
    assert await _subtitle_rows(database) == [
        ("fakevideo01", ENGLISH, LATER, MODEL_KEY)
    ]
    # One chunk, of the English row: the Russian ones are gone.
    assert await _chunks(database) == [("fakevideo01", 1, 0, 1)]


async def test_another_model_chunks_the_video_again_under_its_name(
    database: Database,
) -> None:
    await _seed_tracks(
        database,
        1,
        _track("fakevideo01", ENGLISH, ["english one", "english two"]),
    )
    await run_embed(database, FakeEmbeddingModel())

    changed = FakeEmbeddingModel()
    summary = await run_embed(database, changed, model_key=OTHER_MODEL)

    assert summary.tracks == 1
    assert changed.passages_seen == ["english one english two"]
    assert await _subtitle_rows(database) == [
        ("fakevideo01", ENGLISH, NOW, OTHER_MODEL)
    ]


async def test_a_track_with_nothing_to_say_gets_its_row_and_no_chunk(
    database: Database,
) -> None:
    await _seed_tracks(
        database,
        1,
        _track("fakevideo01", ENGLISH, []),
        _track("fakevideo01", RUSSIAN, ["   "]),
    )
    await _seed_tracks(database, 2, _track("fakevideo02", RUSSIAN, []))

    model = FakeEmbeddingModel()
    summary = await run_embed(database, model)

    # Two videos — the first has two tracks and is one video — and no
    # chunk between them.
    assert (summary.tracks, summary.chunks) == (2, 0)
    assert model.passages_seen == []
    assert [row[0] for row in await _subtitle_rows(database)] == [
        "fakevideo01",
        "fakevideo02",
    ]
    assert await _chunks(database) == []

    again = FakeEmbeddingModel()
    assert (await run_embed(database, again)).tracks == 0


async def test_a_run_dying_inside_a_track_leaves_nothing_of_it(
    database: Database,
) -> None:
    """Three lines are two chunks, and one chunk goes to a call: the
    second call dies inside the first video."""
    await _seed_tracks(
        database,
        1,
        _track("fakevideo01", ENGLISH, ["one two", "three four", "five six"]),
    )
    await _seed_tracks(
        database,
        2,
        _track(
            "fakevideo02",
            ENGLISH,
            ["seven eight", "nine ten", "eleven twelve"],
        ),
    )
    interrupted = FlakyModel(FakeEmbeddingModel(), calls_before_failure=1)

    try:
        await run_embed(database, interrupted, batch=1)
    except RuntimeError:
        pass
    else:
        raise AssertionError("the interruption never arrived")

    assert await _subtitle_rows(database) == []
    assert await _chunks(database) == []

    resumed = FakeEmbeddingModel()
    summary = await run_embed(database, resumed, batch=1)

    assert (summary.tracks, summary.chunks) == (2, 4)
    # From the first line: the chunk the dead run had embedded comes
    # first again.
    assert resumed.passages_seen[:2] == ["one two three four", "five six"]


# --- a video's summary -----------------------------------------------------


async def _summary(
    database: Database,
    number: int,
    text: str,
    *,
    at: datetime = NOW,
    text_ru: str | None = None,
    model_key: str | None = None,
    vec: bytes | None = None,
    vec_ru: bytes | None = None,
) -> str:
    """A video with a stored summary, as the pass writes one — never
    embedded unless told — made from a track the video has, and with the
    same in Russian beside it where ``text_ru`` is given."""
    video = f"fakevideo{number:02d}"
    async with database.session() as session:
        session.add(
            _video(number, _video_payload(title="A Title", description=None))
        )
        await session.flush()
        session.add(
            YtRawSubtitle(
                video_id=video,
                lang=ENGLISH,
                language="en",
                kind=YtSubtitleKind.ASR,
                lines=[],
                fetched_at=NOW,
            )
        )
        await session.flush()
        session.add(
            YtVideoSummary(
                video_id=video,
                lang=ENGLISH,
                track_read_at=NOW,
                summarizer_key="fake-summarizer",
                text=text,
                text_ru=text_ru,
                input_tokens=1,
                output_tokens=1,
                summarized_at=at,
                vec=vec,
                vec_ru=vec_ru,
                model_key=model_key,
            )
        )
    return video


async def _vector(
    database: Database, video: str
) -> tuple[bytes | None, str | None, datetime | None]:
    """A summary's vector, the model that made it and the moment, as stored."""
    async with database.session() as session:
        row = await session.get(YtVideoSummary, video)
        assert row is not None
        return row.vec, row.model_key, row.embedded_at


async def _russian(database: Database, video: str) -> bytes | None:
    """The vector of the summary's Russian text, as stored."""
    async with database.session() as session:
        row = await session.get(YtVideoSummary, video)
        assert row is not None
        return row.vec_ru


async def test_a_summary_written_since_the_last_run_is_embedded_whole(
    database: Database,
) -> None:
    video = await _summary(database, 1, "An invented summary.")
    model = FakeEmbeddingModel(passages={"An invented summary.": vector(1.0)})

    summary = await run_embed(database, model)

    assert summary.summaries == 1
    assert "An invented summary." in model.passages_seen
    vec, made_by, at = await _vector(database, video)
    assert vec == vector(1.0)
    assert (made_by, at is not None) == (MODEL_KEY, True)
    # No Russian text beside it: no second vector for it.
    assert await _russian(database, video) is None

    # The next run leaves it alone.
    again = FakeEmbeddingModel()
    summary = await run_embed(database, again)

    assert summary.summaries == 0
    assert "An invented summary." not in again.passages_seen
    assert await _vector(database, video) == (vec, made_by, at)


async def test_a_replaced_summary_is_embedded_again_and_no_vector_of_the_old_remains(
    database: Database,
) -> None:
    video = await _summary(database, 1, "The old one.")
    await run_embed(
        database, FakeEmbeddingModel(passages={"The old one.": vector(1.0)})
    )

    # Summarized again: the new text in place of the old, and the vector
    # cleared with the old — as the pass writes it.
    async with database.session() as session:
        row = await session.get(YtVideoSummary, video)
        assert row is not None
        row.text, row.summarized_at = "The new one.", LATER
        row.vec, row.model_key, row.embedded_at = None, None, None
    model = FakeEmbeddingModel(passages={"The new one.": vector(0.0, 1.0)})

    summary = await run_embed(database, model)

    assert summary.summaries == 1
    assert "The new one." in model.passages_seen
    assert "The old one." not in model.passages_seen
    assert await _vector(database, video) == (
        vector(0.0, 1.0),
        MODEL_KEY,
        (await _vector(database, video))[2],
    )


async def test_a_summary_of_another_model_is_embedded_again(
    database: Database,
) -> None:
    video = await _summary(
        database,
        1,
        "An invented summary.",
        model_key=OTHER_MODEL,
        vec=vector(5.0),
    )
    model = FakeEmbeddingModel(passages={"An invented summary.": vector(1.0)})

    summary = await run_embed(database, model)

    assert summary.summaries == 1
    assert (await _vector(database, video))[:2] == (vector(1.0), MODEL_KEY)


async def test_a_summary_due_for_its_russian_text_alone_is_embedded_whole(
    database: Database,
) -> None:
    """Only the Russian text has no vector: both texts are embedded, and
    written together under one model key and one moment."""
    video = await _summary(
        database,
        1,
        "An invented summary.",
        text_ru=IN_RUSSIAN,
        model_key=MODEL_KEY,
        vec=vector(1.0),
    )
    model = FakeEmbeddingModel(
        passages={
            "An invented summary.": vector(1.0),
            IN_RUSSIAN: vector(0.0, 1.0),
        }
    )

    summary = await run_embed(database, model)

    assert summary.summaries == 1
    # The video's title is embedded in the same run; the summary's two
    # texts go to the model one after the other.
    assert model.passages_seen[-2:] == ["An invented summary.", IN_RUSSIAN]
    assert (await _vector(database, video))[:2] == (vector(1.0), MODEL_KEY)
    assert await _russian(database, video) == vector(0.0, 1.0)


async def test_a_summary_with_both_its_vectors_is_left_alone(
    database: Database,
) -> None:
    """Both embedded under the configured model: not embedded again."""
    video = await _summary(
        database,
        1,
        "An invented summary.",
        text_ru=IN_RUSSIAN,
        model_key=MODEL_KEY,
        vec=vector(1.0),
        vec_ru=vector(0.0, 1.0),
    )
    before = await _vector(database, video)
    model = FakeEmbeddingModel()

    summary = await run_embed(database, model)

    assert summary.summaries == 0
    assert not {"An invented summary.", IN_RUSSIAN} & set(model.passages_seen)
    assert await _vector(database, video) == before
    assert await _russian(database, video) == vector(0.0, 1.0)


async def test_a_summary_with_both_its_vectors_of_another_model_is_embedded_again(
    database: Database,
) -> None:
    """Both of another model: both texts are embedded again, under the
    configured model's name, and neither old vector remains."""
    video = await _summary(
        database,
        1,
        "An invented summary.",
        text_ru=IN_RUSSIAN,
        model_key=OTHER_MODEL,
        vec=vector(0.0, 0.0, 1.0),
        vec_ru=vector(0.0, 0.0, 0.0, 1.0),
    )
    model = FakeEmbeddingModel(
        passages={
            "An invented summary.": vector(1.0),
            IN_RUSSIAN: vector(0.0, 1.0),
        }
    )

    summary = await run_embed(database, model)

    assert summary.summaries == 1
    assert model.passages_seen[-2:] == ["An invented summary.", IN_RUSSIAN]
    assert (await _vector(database, video))[:2] == (vector(1.0), MODEL_KEY)
    assert await _russian(database, video) == vector(0.0, 1.0)


async def test_a_summary_made_again_loses_both_vectors_and_gets_new_ones(
    database: Database,
) -> None:
    """Made again by the pass, both texts replaced in one write: no vector
    of the replaced texts remains once it is written, and the job embeds
    the new ones."""
    video = await _summary(
        database,
        1,
        "The old one.",
        text_ru=IN_RUSSIAN,
        model_key=MODEL_KEY,
        vec=vector(0.0, 0.0, 1.0),
        vec_ru=vector(0.0, 0.0, 0.0, 1.0),
    )
    async with database.session() as session:
        await store_summary(
            session,
            track=Track(
                video_id=video,
                lang=ENGLISH,
                track_read_at=NOW,
                title="A Title",
                description="",
                lines=[],
            ),
            text="The new one.",
            input_tokens=1,
            output_tokens=1,
            at=LATER,
            text_ru=IN_RUSSIAN_AGAIN,
        )
    assert await _vector(database, video) == (None, None, None)
    assert await _russian(database, video) is None

    model = FakeEmbeddingModel(
        passages={
            "The new one.": vector(1.0),
            IN_RUSSIAN_AGAIN: vector(0.0, 1.0),
        }
    )

    summary = await run_embed(database, model)

    assert summary.summaries == 1
    assert model.passages_seen[-2:] == ["The new one.", IN_RUSSIAN_AGAIN]
    assert not {"The old one.", IN_RUSSIAN} & set(model.passages_seen)
    assert (await _vector(database, video))[:2] == (vector(1.0), MODEL_KEY)
    assert await _russian(database, video) == vector(0.0, 1.0)


async def test_a_vector_is_written_onto_the_summary_read_and_onto_no_other(
    database: Database,
) -> None:
    """A summary replaced between the selection and the write keeps its
    vector absent: a vector of the text it replaced would never be
    found again, the model's name being right."""
    video = await _summary(database, 1, "The old one.")
    model = FakeEmbeddingModel(passages={"The old one.": vector(1.0)})
    async with database.session() as session:
        due = await due_summaries(session, MODEL_KEY, 64)
        assert [row.text for row in due] == ["The old one."]
        row = await session.get(YtVideoSummary, video)
        assert row is not None
        row.text, row.summarized_at = "The new one.", LATER
        row.vec, row.model_key = None, None
        await session.flush()
        await _write_summaries(
            session, due, _embed_summaries(model, due), MODEL_KEY
        )
        await session.commit()

    assert await _vector(database, video) == (None, None, None)

    # And the next run embeds it as it is now.
    summary = await run_embed(
        database,
        FakeEmbeddingModel(passages={"The new one.": vector(0.0, 1.0)}),
    )

    assert summary.summaries == 1
    assert (await _vector(database, video))[0] == vector(0.0, 1.0)


async def test_the_line_counts_the_summaries(database: Database) -> None:
    await _summary(database, 1, "An invented summary.")

    summary = await run_embed(database, FakeEmbeddingModel())

    assert summary.line() == (
        # The video's track has no text: it takes a row and no chunk.
        "embedded 0 Telegram and 1 YouTube texts, 1 summaries, and chunked "
        "1 subtitle tracks into 0 chunks (snowflake-arctic-embed-m-v2.0-int8)"
    )


# --- one video by fetch ---------------------------------------------------


async def _seed_complete_video(
    database: Database,
    number: int,
    *,
    title: str = "A Title",
    summary_text: str = "An invented summary.",
    summary_ru: str | None = IN_RUSSIAN,
    lines: Sequence[str] = ("one two", "three four"),
) -> str:
    """A video with a text, a searchable track and a stored summary — the
    same in Russian beside it where ``summary_ru`` is given."""
    video = f"fakevideo{number:02d}"
    async with database.session() as session:
        session.add(
            _video(
                number,
                _video_payload(title=title, description="A description."),
            )
        )
        await session.flush()
        session.add(
            YtRawSubtitle(
                video_id=video,
                lang=ENGLISH,
                language="en",
                kind=YtSubtitleKind.ASR,
                lines=_lines(lines),
                fetched_at=NOW,
            )
        )
        await session.flush()
        session.add(
            YtVideoSummary(
                video_id=video,
                lang=ENGLISH,
                track_read_at=NOW,
                summarizer_key="fake-summarizer",
                text=summary_text,
                text_ru=summary_ru,
                input_tokens=1,
                output_tokens=1,
                summarized_at=NOW,
            )
        )
    return video


async def test_embed_video_embeds_only_the_video_named(
    database: Database,
) -> None:
    target = await _seed_complete_video(database, 1)
    await _seed_complete_video(database, 2, title="Another Title")
    model = FakeEmbeddingModel()

    summary = await embed_video(database, model, video_id=target)

    assert (summary.posts, summary.videos) == (0, 1)
    assert (summary.summaries, summary.tracks, summary.chunks) == (1, 1, 1)
    # The summary whole: its text, then the Russian beside it.
    assert model.passages_seen == [
        "A Title\n\nA description.",
        "An invented summary.",
        IN_RUSSIAN,
        "one two three four",
    ]
    assert await _russian(database, target) is not None
    _, videos = await _embeddings(database)
    assert [video_id for video_id, _, _ in videos] == [target]
    assert [row[0] for row in await _subtitle_rows(database)] == [target]
    assert [row[0] for row in await _chunks(database)] == [target]


async def test_embed_video_leaves_an_embedded_video_alone(
    database: Database,
) -> None:
    target = await _seed_complete_video(database, 1)
    await embed_video(database, FakeEmbeddingModel(), video_id=target)

    again = FakeEmbeddingModel()
    summary = await embed_video(database, again, video_id=target)

    assert again.passages_seen == []
    assert (summary.videos, summary.summaries, summary.tracks) == (0, 0, 0)


async def test_embed_video_can_leave_the_track_alone(
    database: Database,
) -> None:
    """The radar's call: the video's text and summary, and no chunk."""
    target = await _seed_complete_video(database, 1)
    model = FakeEmbeddingModel()

    summary = await embed_video(database, model, video_id=target, chunks=False)

    assert (summary.videos, summary.summaries) == (1, 1)
    assert (summary.tracks, summary.chunks) == (0, 0)
    # The summary whole, its Russian text with it, and no chunk.
    assert model.passages_seen == [
        "A Title\n\nA description.",
        "An invented summary.",
        IN_RUSSIAN,
    ]
    assert await _russian(database, target) is not None
    assert await _subtitle_rows(database) == []
    assert await _chunks(database) == []


async def test_the_recent_texts_of_given_channels_are_embedded(
    database: Database,
) -> None:
    await _seed_base(database)
    async with database.session() as session:
        session.add(
            Channel(
                tg_id=4,
                username="fake_channel_4",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
            )
        )
        await session.flush()
        session.add(
            RawMessage(
                channel_id=4,
                msg_id=20,
                payload={
                    "id": 20,
                    "message": "чужой пост",
                    "date": "2026-11-21T09:00:00+00:00",
                },
            )
        )
        session.add(
            RawMessage(
                channel_id=3,
                msg_id=14,
                payload={
                    "id": 14,
                    "message": "старый пост",
                    "date": "2026-11-01T09:00:00+00:00",
                },
            )
        )
    model = FakeEmbeddingModel()

    written = await embed_recent_posts(
        database,
        model,
        channel_ids=[3],
        since=NOW - timedelta(days=2),
    )

    assert written == 3
    assert model.passages_seen == ["первый пост", "второй пост", "третий пост"]
    posts, _ = await _embeddings(database)
    assert [(channel, msg) for channel, msg, _ in posts] == [
        (3, 10),
        (3, 11),
        (3, 12),
    ]

    # The job finds nothing due for what was embedded on demand.
    again = FakeEmbeddingModel()
    await run_embed(database, again)
    assert not {"первый пост", "второй пост", "третий пост"} & set(
        again.passages_seen
    )


async def test_embed_video_refuses_a_video_not_stored(
    database: Database,
) -> None:
    model = FakeEmbeddingModel()

    with pytest.raises(YtVideoLookupError):
        await embed_video(database, model, video_id="fakevideo99")

    assert model.passages_seen == []


# --- the channels' languages ------------------------------------------------


def _text(channel: int, msg_id: int, body: str) -> RawMessage:
    return RawMessage(
        channel_id=channel,
        msg_id=msg_id,
        payload={
            "id": msg_id,
            "message": body,
            "date": "2026-11-20T09:00:00+00:00",
        },
    )


async def _labelled(
    database: Database, *languages: TgChannelLang | None
) -> None:
    """A seed channel a language, numbered from 3: what a run left."""
    async with database.session() as session:
        session.add_all(
            Channel(
                tg_id=tg_id,
                username=f"fake_channel_{tg_id}",
                status=ChannelStatus.SEED,
                discovered_via=DiscoverySource.MANUAL,
                lang=lang,
            )
            for tg_id, lang in enumerate(languages, start=3)
        )


async def _language(database: Database, tg_id: int) -> TgChannelLang | None:
    async with database.session() as session:
        channel = await session.get(Channel, tg_id)
        assert channel is not None
        return channel.lang


async def test_a_run_labels_every_channel_from_the_texts_it_now_has(
    database: Database,
) -> None:
    """A night's work: a channel whose texts arrived since the last run,
    one labelled before whose texts since became Cyrillic, one still
    Russian, and one that holds no text."""
    await _labelled(database, None, TgChannelLang.EN, TgChannelLang.RU, None)
    async with database.session() as session:
        session.add_all(
            [_text(3, 10, "новый канал"), _text(3, 11, "ещё пост")]
        )
        # Channel 4 was labelled `en` by its first ten texts, and has
        # written in Cyrillic since; channel 5's are still nine tenths so.
        session.add_all(_text(4, msg_id, "a post") for msg_id in range(1, 11))
        session.add_all(_text(4, msg_id, "пост") for msg_id in range(11, 101))
        session.add_all(_text(5, msg_id, "пост") for msg_id in range(1, 11))

    summary = await run_embed(database, FakeEmbeddingModel())

    assert [await _language(database, tg_id) for tg_id in (3, 4, 5, 6)] == [
        TgChannelLang.RU,
        TgChannelLang.RU,
        TgChannelLang.RU,
        None,
    ]
    # And the texts are embedded as every run embeds them.
    assert summary.posts == 112


async def test_the_labels_are_committed_before_the_first_batch(
    database: Database,
) -> None:
    await _labelled(database, None)
    async with database.session() as session:
        session.add(_text(3, 10, "пост без вектора"))

    # The model gives up on its first call: the run dies in its first batch.
    with pytest.raises(RuntimeError, match="interrupted"):
        await run_embed(
            database, FlakyModel(FakeEmbeddingModel(), calls_before_failure=0)
        )

    assert await _language(database, 3) is TgChannelLang.RU
    assert await _embeddings(database) == ([], [])


async def test_a_run_with_nothing_to_embed_labels_the_channels_all_the_same(
    database: Database,
) -> None:
    await _labelled(database, TgChannelLang.EN)
    async with database.session() as session:
        session.add_all(_text(3, msg_id, "пост") for msg_id in range(1, 11))
    # Embedded before, as the radar embeds on demand: nothing is due.
    await embed_recent_posts(
        database,
        FakeEmbeddingModel(),
        channel_ids=[3],
        since=datetime(2026, 1, 1, tzinfo=UTC),
    )
    model = FakeEmbeddingModel()

    summary = await run_embed(database, model)

    assert await _language(database, 3) is TgChannelLang.RU
    assert model.passages_seen == []
    assert (summary.posts, summary.videos, summary.tracks) == (0, 0, 0)


async def test_a_video_embedded_by_hand_labels_nothing(
    database: Database,
) -> None:
    await _labelled(database, TgChannelLang.EN)
    async with database.session() as session:
        session.add_all(_text(3, msg_id, "пост") for msg_id in range(1, 11))
    video = await _seed_complete_video(database, 1)

    await embed_video(database, FakeEmbeddingModel(), video_id=video)

    assert await _language(database, 3) is TgChannelLang.EN
