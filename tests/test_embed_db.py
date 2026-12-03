"""The embed loop's due-selection and upserts, against the real schema.

The four behaviours the spec names for texts, each with its own test: a
nightly increment embeds only what arrived, an interrupted backfill
resumes where its last commit stopped, a model change re-embeds
everything under the new name, and a YouTube text whose hash did not
change is left alone while one whose did is re-embedded — still one row.

And the ones for a video's subtitles: one track a video is chunked from,
the English one where one is stored; an unchanged track is left alone; a
better track, a late English track or another model chunks the video
again, with nothing of the old chunks left; a track with nothing to say
is recorded and not asked for again; and a run dying inside a video
leaves nothing of it.
"""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from embedfakes import FakeEmbeddingModel, FlakyModel

from itgraph.db.embed import run_embed
from itgraph.db.models import (
    Channel,
    ChannelStatus,
    DiscoverySource,
    RawMessage,
    TgPostEmbedding,
    YtDiscoveryPath,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleChunkEmbedding,
    YtSubtitleEmbedding,
    YtSubtitleKind,
    YtSubtitleLang,
    YtVideoEmbedding,
)
from itgraph.db.session import Database
from itgraph.db.yt_subtitles import store_track
from itgraph.embed.model import MODEL_KEY

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
LATER = NOW + timedelta(days=28)
OTHER_MODEL = "another-model-entirely"
ENGLISH = YtSubtitleLang.EN
RUSSIAN = YtSubtitleLang.RU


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
