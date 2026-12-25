"""The embedding job: what is due, embedded, and written back.

Every run does the same thing — select up to a batch of texts whose
embedding is missing, whose ``model_key`` is not the configured model,
or (YouTube only) whose text has changed since it was embedded; embed;
upsert; commit; repeat until nothing is due. The first run on a
database is therefore the backfill, an interrupted run is resumed by the
next, and a model change re-embeds the corpus with no special mode.

Before the first batch, a run works out every Telegram channel's
language again from its stored post texts, and commits that on its own:
``itgraph search`` ranks within a language by the label and the topic
radar reads it, and this job is what keeps it current. A video embedded
by hand — ``embed --fetch`` — labels nothing: it reads that video's rows
and no other row of the corpus.

The YouTube join and its hash are stated here in SQL, so due rows are
found without shipping every payload to Python.

Summaries are a fourth. A video's summary is one text, or two — the
summary and the same in Russian beside it — that change only by being
replaced, whole, in one write, and that write clears both vectors. So
the job selects the rows whose vector of a stored text is missing or of
another model, and embeds a due summary whole: every text it holds, both
vectors in one write under one model key. The vectors are written only
onto the summary that was read, named by its moment: one replaced
between the selection and here is left for the next run, rather than
given a vector of the text it replaced.

Subtitles are a third selection. A video's searchable track is its
English one where one is stored and otherwise its Russian one, worked
out here and stored nowhere. A video is due when it has no row, or a
row of another track, another reading or another model: a stored track
changes only by a reading that replaces it with a better one, its lines
and its time together, so the reading's time names its content. A video
is chunked whole and written in one commit with a few others — its row
replaced, which takes the old chunks with it, and the new chunks after
— so a run that dies inside a video leaves nothing half of it.

The order of a run is the selections', one drained before the next:
the posts, the videos' texts, the summaries, and then the tracks. A
night's increment is minutes in each, and the order is felt only where
more is due than one pass of a selection covers — a model change, which
makes every kind the whole corpus. The texts a search lists beside the
fragments are then hours of the model's time and the tracks' chunks
days, so no track is chunked while a text is waiting. The tracks due
are taken newest-read first: a track read a moment ago goes in the next
turn, and nothing waits behind the backlog.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import bindparam, delete, func, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import (
    TgPostEmbedding,
    YtRawSubtitle,
    YtRawVideo,
    YtSubtitleChunkEmbedding,
    YtSubtitleEmbedding,
    YtSubtitleLang,
    YtVideoEmbedding,
    YtVideoSummary,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import label_channels
from itgraph.db.yt_videos import YtVideoLookupError
from itgraph.embed.chunks import Chunk, chunk
from itgraph.embed.model import MODEL_KEY, EmbeddingModel

# The rows of one selection and one commit: minutes of work on four
# threads, and one commit's worth of loss on an interrupt. Memory is not
# the batch's but the wrapper's run (`embed.model.RUN`): a batch's texts
# reach the model eight at a time, sorted by their tokens, however many
# of them a batch holds. A chunk that fills the window costs what a
# text does.
BATCH = 64

# Videos whose subtitle chunks are written in one commit: what an
# interrupted run loses is at most these, minutes of work on the longest
# tracks. Their chunks reach the model a call of ``BATCH`` pieces, eight
# at a time inside a call.
TRACKS = 4

# `yt_text` for Postgres: the title alone when there is no description,
# title, blank line, description when there is. The escaped blank line
# is a SQL literal — backslash-n inside E'…', not a newline in Python.
_YT_TEXT = (
    "CASE WHEN COALESCE(v.payload #>> '{snippet,description}', '') = '' "
    "THEN v.payload #>> '{snippet,title}' "
    "ELSE (v.payload #>> '{snippet,title}') || E'\\n\\n' "
    "|| (v.payload #>> '{snippet,description}') END"
)

# `content_hash` for Postgres: sha256 over the UTF-8 bytes, hex.
_YT_HASH = f"encode(sha256(convert_to({_YT_TEXT}, 'UTF8')), 'hex')"

_DUE_POSTS = text(
    """
    SELECT m.channel_id AS channel_id, m.msg_id AS msg_id,
           m.payload ->> 'message' AS body
      FROM tg_raw_messages m
      LEFT JOIN tg_post_embeddings e
             ON e.channel_id = m.channel_id AND e.msg_id = m.msg_id
     WHERE COALESCE(m.payload ->> 'message', '') <> ''
       AND (e.channel_id IS NULL OR e.model_key != :model_key)
     ORDER BY m.channel_id, m.msg_id
     LIMIT :batch
"""
)

# The same selection for a set of channels and a moment on: what the radar
# embeds before it compares, so a post of the last hours counts.
_DUE_POSTS_SINCE = text(
    """
    SELECT m.channel_id AS channel_id, m.msg_id AS msg_id,
           m.payload ->> 'message' AS body
      FROM tg_raw_messages m
      LEFT JOIN tg_post_embeddings e
             ON e.channel_id = m.channel_id AND e.msg_id = m.msg_id
     WHERE m.channel_id IN :channels
       AND (m.payload ->> 'date')::timestamptz >= :since
       AND COALESCE(m.payload ->> 'message', '') <> ''
       AND (e.channel_id IS NULL OR e.model_key != :model_key)
     ORDER BY m.channel_id, m.msg_id
     LIMIT :batch
"""
).bindparams(bindparam("channels", expanding=True))

_DUE_VIDEOS = text(
    f"""
    SELECT v.video_id AS video_id, {_YT_TEXT} AS body,
           {_YT_HASH} AS content_hash
      FROM yt_raw_videos v
      LEFT JOIN yt_video_embeddings e ON e.video_id = v.video_id
     WHERE COALESCE(v.payload #>> '{{snippet,title}}', '') <> ''
       AND (e.video_id IS NULL OR e.model_key != :model_key
            OR e.content_hash != {_YT_HASH})
     ORDER BY v.video_id
     LIMIT :batch
"""
)

# A video's searchable track: its English one where one is stored, and
# otherwise its Russian one — English sorted first, one row kept a video.
_SEARCHABLE = """
    SELECT DISTINCT ON (s.video_id)
           s.video_id AS video_id, s.lang AS lang,
           s.fetched_at AS track_read_at
      FROM yt_raw_subtitles s
     ORDER BY s.video_id, (s.lang = 'en') DESC
"""

_DUE_TRACKS = text(
    f"""
    SELECT searchable.video_id AS video_id, searchable.lang AS lang
      FROM ({_SEARCHABLE}) AS searchable
      LEFT JOIN yt_subtitle_embeddings e ON e.video_id = searchable.video_id
     WHERE e.video_id IS NULL
        OR e.lang IS DISTINCT FROM searchable.lang
        OR e.track_read_at IS DISTINCT FROM searchable.track_read_at
        OR e.model_key != :model_key
     ORDER BY searchable.track_read_at DESC, searchable.video_id
     LIMIT :tracks
"""
)


# A summary due — its vectors of another model, its text's vector missing,
# or a Russian text stored beside it with no vector of its own — with the
# texts and the moment that names the row read.
_DUE = """
    s.model_key IS DISTINCT FROM :model_key OR s.vec IS NULL
        OR (s.text_ru IS NOT NULL AND s.vec_ru IS NULL)
"""

_DUE_SUMMARIES = text(
    f"""
    SELECT s.video_id AS video_id, s.text AS text, s.text_ru AS text_ru,
           s.summarized_at AS summarized_at
      FROM yt_video_summaries s
     WHERE {_DUE}
     ORDER BY s.video_id
     LIMIT :batch
"""
)

# The same three selections narrowed to one video, for `embed --fetch`:
# the video's own rows are read and no other row of the corpus is.
_DUE_VIDEO_ONE = text(
    f"""
    SELECT v.video_id AS video_id, {_YT_TEXT} AS body,
           {_YT_HASH} AS content_hash
      FROM yt_raw_videos v
      LEFT JOIN yt_video_embeddings e ON e.video_id = v.video_id
     WHERE v.video_id = :video_id
       AND COALESCE(v.payload #>> '{{snippet,title}}', '') <> ''
       AND (e.video_id IS NULL OR e.model_key != :model_key
            OR e.content_hash != {_YT_HASH})
"""
)

_DUE_SUMMARY_ONE = text(
    f"""
    SELECT s.video_id AS video_id, s.text AS text, s.text_ru AS text_ru,
           s.summarized_at AS summarized_at
      FROM yt_video_summaries s
     WHERE s.video_id = :video_id
       AND ({_DUE})
"""
)

_DUE_TRACK_ONE = text(
    f"""
    SELECT searchable.video_id AS video_id, searchable.lang AS lang
      FROM ({_SEARCHABLE}) AS searchable
      LEFT JOIN yt_subtitle_embeddings e ON e.video_id = searchable.video_id
     WHERE searchable.video_id = :video_id
       AND (e.video_id IS NULL
        OR e.lang IS DISTINCT FROM searchable.lang
        OR e.track_read_at IS DISTINCT FROM searchable.track_read_at
        OR e.model_key != :model_key)
"""
)


@dataclass(frozen=True)
class DuePost:
    """A Telegram text to embed, addressed by its raw row."""

    channel_id: int
    msg_id: int
    body: str


@dataclass(frozen=True)
class DueVideo:
    """A YouTube text to embed, with the hash the selection computed."""

    video_id: str
    body: str
    content_hash: str


@dataclass(frozen=True)
class DueSummary:
    """A video's summary to embed, whole, with the moment that names the
    row: its text, and the Russian beside it where one is stored."""

    video_id: str
    text: str
    text_ru: str | None
    summarized_at: datetime


@dataclass(frozen=True)
class DueTrack:
    """A video's track its chunks are to be made from, by its two keys."""

    video_id: str
    lang: YtSubtitleLang


@dataclass(frozen=True)
class EmbedSummary:
    """What one run embedded, as the command's one line."""

    posts: int
    videos: int
    summaries: int
    tracks: int
    chunks: int

    def line(self) -> str:
        return (
            f"embedded {self.posts} Telegram and {self.videos} YouTube "
            f"texts, {self.summaries} summaries, and chunked "
            f"{self.tracks} subtitle tracks into {self.chunks} chunks "
            f"({MODEL_KEY})"
        )


async def due_posts(
    session: AsyncSession, model_key: str, batch: int
) -> list[DuePost]:
    """Up to ``batch`` Telegram texts whose embedding is missing or stale."""
    rows = await session.execute(
        _DUE_POSTS, {"model_key": model_key, "batch": batch}
    )
    return [
        DuePost(channel_id=row.channel_id, msg_id=row.msg_id, body=row.body)
        for row in rows
    ]


async def due_videos(
    session: AsyncSession, model_key: str, batch: int
) -> list[DueVideo]:
    """Up to ``batch`` YouTube texts due: missing, stale, or changed."""
    rows = await session.execute(
        _DUE_VIDEOS, {"model_key": model_key, "batch": batch}
    )
    return [
        DueVideo(
            video_id=row.video_id, body=row.body, content_hash=row.content_hash
        )
        for row in rows
    ]


async def due_summaries(
    session: AsyncSession, model_key: str, batch: int
) -> list[DueSummary]:
    """Up to ``batch`` summaries due: a vector of a stored text missing,
    or made by another model."""
    rows = await session.execute(
        _DUE_SUMMARIES, {"model_key": model_key, "batch": batch}
    )
    return [
        DueSummary(
            video_id=row.video_id,
            text=row.text,
            text_ru=row.text_ru,
            summarized_at=row.summarized_at,
        )
        for row in rows
    ]


async def due_tracks(
    session: AsyncSession, model_key: str, tracks: int
) -> list[DueTrack]:
    """Up to ``tracks`` videos whose subtitles are due: never chunked, or
    chunked from another track, another reading of the track or another
    model. The newest read comes first, and at a tie the video's id."""
    rows = await session.execute(
        _DUE_TRACKS, {"model_key": model_key, "tracks": tracks}
    )
    return [
        DueTrack(video_id=row.video_id, lang=YtSubtitleLang(row.lang))
        for row in rows
    ]


async def _upsert_posts(
    session: AsyncSession,
    due: list[DuePost],
    vecs: list[bytes],
    model_key: str,
) -> None:
    statement = insert(TgPostEmbedding).values(
        [
            {
                "channel_id": row.channel_id,
                "msg_id": row.msg_id,
                "model_key": model_key,
                "vec": vec,
            }
            for row, vec in zip(due, vecs, strict=True)
        ]
    )
    statement = statement.on_conflict_do_update(
        index_elements=[TgPostEmbedding.channel_id, TgPostEmbedding.msg_id],
        set_={
            "model_key": statement.excluded.model_key,
            "vec": statement.excluded.vec,
            # The update path names it because the column's default
            # speaks only on insert: a re-embed is a new embedding, and
            # an old timestamp on a new vector is a lie.
            "embedded_at": func.now(),
        },
    )
    await session.execute(statement)


async def _upsert_videos(
    session: AsyncSession,
    due: list[DueVideo],
    vecs: list[bytes],
    model_key: str,
) -> None:
    statement = insert(YtVideoEmbedding).values(
        [
            {
                "video_id": row.video_id,
                "model_key": model_key,
                "content_hash": row.content_hash,
                "vec": vec,
            }
            for row, vec in zip(due, vecs, strict=True)
        ]
    )
    statement = statement.on_conflict_do_update(
        index_elements=[YtVideoEmbedding.video_id],
        set_={
            "model_key": statement.excluded.model_key,
            "content_hash": statement.excluded.content_hash,
            "vec": statement.excluded.vec,
            "embedded_at": func.now(),
        },
    )
    await session.execute(statement)


def _embed_summaries(
    model: EmbeddingModel, due: Sequence[DueSummary]
) -> list[tuple[bytes, bytes | None]]:
    """Each due summary's vectors: its text's, and its Russian text's
    where one is stored. The model is asked once for every text of the
    batch, a summary's two texts one after the other."""
    vectors = iter(
        model.embed_passages(
            [
                text
                for row in due
                for text in (row.text, row.text_ru)
                if text is not None
            ]
        )
    )
    return [
        (next(vectors), next(vectors) if row.text_ru is not None else None)
        for row in due
    ]


async def _write_summaries(
    session: AsyncSession,
    due: Sequence[DueSummary],
    vectors: Sequence[tuple[bytes, bytes | None]],
    model_key: str,
) -> None:
    """A due summary's vectors written together onto the summary that was
    read for them, and onto no other: a summary replaced since the
    selection keeps its vectors absent, and the next run embeds it as it
    is now. One with no Russian text gets none for it."""
    await session.execute(
        update(YtVideoSummary)
        .where(YtVideoSummary.summarized_at == bindparam("_summarized_at"))
        .values(
            vec=bindparam("_vec"),
            vec_ru=bindparam("_vec_ru"),
            model_key=model_key,
            embedded_at=func.now(),
        )
        # The session holds no summary it need keep in step: the rows were
        # read as plain ones, and nothing reads them back through it.
        .execution_options(synchronize_session=None),
        [
            {
                "video_id": row.video_id,
                "_summarized_at": row.summarized_at,
                "_vec": vec,
                "_vec_ru": vec_ru,
            }
            for row, (vec, vec_ru) in zip(due, vectors, strict=True)
        ],
    )


def _embed_chunks(
    model: EmbeddingModel, lines: Sequence[dict[str, Any]], batch: int
) -> list[tuple[Chunk, bytes]]:
    """A track's chunks, each with its vector: to the model in batches."""
    pieces = chunk(lines, model.count_tokens, model.passage_budget())
    vectors: list[bytes] = []
    for start in range(0, len(pieces), batch):
        vectors.extend(
            model.embed_passages(
                [piece.text for piece in pieces[start : start + batch]]
            )
        )
    return list(zip(pieces, vectors, strict=True))


async def _write_tracks(
    session: AsyncSession,
    written: Sequence[tuple[DueTrack, datetime, list[tuple[Chunk, bytes]]]],
    model_key: str,
) -> None:
    """The videos' rows replaced and their chunks written, in the caller's
    transaction: the row going takes the chunks that were made under it."""
    await session.execute(
        delete(YtSubtitleEmbedding).where(
            YtSubtitleEmbedding.video_id.in_(
                [track.video_id for track, _, _ in written]
            )
        )
    )
    session.add_all(
        YtSubtitleEmbedding(
            video_id=track.video_id,
            lang=track.lang,
            track_read_at=read_at,
            model_key=model_key,
        )
        for track, read_at, _ in written
    )
    await session.flush()
    session.add_all(
        YtSubtitleChunkEmbedding(
            video_id=track.video_id,
            chunk_no=number,
            first_line=piece.first_line,
            last_line=piece.last_line,
            vec=vec,
        )
        for track, _, pieces in written
        for number, (piece, vec) in enumerate(pieces, start=1)
    )


async def _embed_due_posts(
    session: AsyncSession, model: EmbeddingModel, model_key: str, batch: int
) -> int:
    """Up to ``batch`` due posts, embedded and committed; how many."""
    due = await due_posts(session, model_key, batch)
    if due:
        await _upsert_posts(
            session,
            due,
            model.embed_passages([row.body for row in due]),
            model_key,
        )
        await session.commit()
    return len(due)


async def _embed_due_videos(
    session: AsyncSession, model: EmbeddingModel, model_key: str, batch: int
) -> int:
    """Up to ``batch`` due videos' texts, embedded and committed; how many."""
    due = await due_videos(session, model_key, batch)
    if due:
        await _upsert_videos(
            session,
            due,
            model.embed_passages([row.body for row in due]),
            model_key,
        )
        await session.commit()
    return len(due)


async def _embed_due_summaries(
    session: AsyncSession, model: EmbeddingModel, model_key: str, batch: int
) -> int:
    """Up to ``batch`` due summaries, embedded whole and committed; how
    many."""
    due = await due_summaries(session, model_key, batch)
    if due:
        await _write_summaries(
            session, due, _embed_summaries(model, due), model_key
        )
        await session.commit()
    return len(due)


# One text selection of a run's: a batch embedded and committed, and how
# many rows it held.
_DueBatch = Callable[[AsyncSession, EmbeddingModel, str, int], Awaitable[int]]


async def _chunk_due_tracks(
    session: AsyncSession,
    model: EmbeddingModel,
    model_key: str,
    batch: int,
    tracks: int,
) -> tuple[int, int]:
    """The due videos chunked, up to ``tracks`` a turn and a turn a
    commit, until none is due: how many videos were, and their chunks."""
    videos = chunks = 0
    while True:
        written: list[
            tuple[DueTrack, datetime, list[tuple[Chunk, bytes]]]
        ] = []
        for due in await due_tracks(session, model_key, tracks):
            # The row as it is now, lines and time of one reading: a
            # track replaced between the selection and here is
            # chunked as its new self, and recorded at its new time.
            stored = await session.get(YtRawSubtitle, (due.video_id, due.lang))
            if stored is None:
                continue  # gone between the two: nothing to chunk
            written.append(
                (
                    due,
                    stored.fetched_at,
                    _embed_chunks(model, stored.lines, batch),
                )
            )
        if not written:
            return videos, chunks
        await _write_tracks(session, written, model_key)
        await session.commit()
        videos += len(written)
        chunks += sum(len(pieces) for _, _, pieces in written)


async def run_embed(
    database: Database,
    model: EmbeddingModel,
    *,
    model_key: str = MODEL_KEY,
    batch: int = BATCH,
    tracks: int = TRACKS,
) -> EmbedSummary:
    """Embed everything due, one committed batch at a time.

    A batch is lost, not the run, when the process dies mid-loop: the
    next run's selection skips what the last commit covered. The
    selections are drained one after the other — the posts, the videos'
    texts, the summaries, and the tracks last — so that no track is
    chunked while a text is waiting, and a burst of posts holds that
    day's videos' texts behind it for as long as the posts take (the
    module's docstring says why the first matters more).

    The channels' languages are written first, and committed on their
    own, so that a run interrupted in its first batch has still labelled
    what the collectors brought.
    """

    async def drained(embed: _DueBatch) -> int:
        """One text selection, a batch at a time until nothing of it is
        due; how many were embedded."""
        total = 0
        while count := await embed(session, model, model_key, batch):
            total += count
        return total

    async with database.session() as session:
        await label_channels(session)
        await session.commit()
        posts = await drained(_embed_due_posts)
        videos = await drained(_embed_due_videos)
        summaries = await drained(_embed_due_summaries)
        tracks_done, chunks = await _chunk_due_tracks(
            session, model, model_key, batch, tracks
        )
    return EmbedSummary(
        posts=posts,
        videos=videos,
        summaries=summaries,
        tracks=tracks_done,
        chunks=chunks,
    )


async def embed_recent_posts(
    database: Database,
    model: EmbeddingModel,
    *,
    channel_ids: Sequence[int],
    since: datetime,
    model_key: str = MODEL_KEY,
    batch: int = BATCH,
) -> int:
    """Embed the missing or stale vectors of these channels' texts since a
    moment, one committed batch at a time. Returns how many were written.

    What the topic radar calls before it compares: the nightly job embeds
    Telegram's texts once a day, so a post of the last hours may have none,
    and a topic covered an hour ago would go unseen. The upsert is the
    job's own, so the job then finds nothing due for these rows.
    """
    if not channel_ids:
        return 0
    written = 0
    while True:
        async with database.session() as session:
            rows = await session.execute(
                _DUE_POSTS_SINCE,
                {
                    "channels": list(channel_ids),
                    "since": since,
                    "model_key": model_key,
                    "batch": batch,
                },
            )
            due = [
                DuePost(
                    channel_id=row.channel_id, msg_id=row.msg_id, body=row.body
                )
                for row in rows
            ]
            if not due:
                return written
            await _upsert_posts(
                session,
                due,
                model.embed_passages([row.body for row in due]),
                model_key,
            )
        written += len(due)


async def embed_video(
    database: Database,
    model: EmbeddingModel,
    *,
    video_id: str,
    model_key: str = MODEL_KEY,
    batch: int = BATCH,
    chunks: bool = True,
) -> EmbedSummary:
    """One stored video's missing or stale vectors, and nothing else.

    What ``embed --fetch`` runs, and what an in-process caller such as the
    topic radar invokes: each of the video's own selections is narrowed to
    it, so no other row of the corpus is read. The video's text, its
    summary — whole, both its texts where two are stored — and its
    searchable track are written in one transaction, as the loop writes
    one video's track whole.

    ``chunks`` False leaves the track alone: the radar compares a video's
    title and summary with posts, and a track's three hundred chunks are
    neither read nor written. The nightly job still chunks it when it is
    due.

    ``YtVideoLookupError`` is raised where the video is not stored,
    before the model is asked for anything.
    """
    async with database.session() as session:
        if await session.get(YtRawVideo, video_id) is None:
            raise YtVideoLookupError(f"no video {video_id} is stored")

    videos = summaries = tracks = 0
    chunk_count = 0
    async with database.session() as session:
        row = (
            await session.execute(
                _DUE_VIDEO_ONE,
                {"video_id": video_id, "model_key": model_key},
            )
        ).first()
        if row is not None:
            due_video = DueVideo(
                video_id=row.video_id,
                body=row.body,
                content_hash=row.content_hash,
            )
            await _upsert_videos(
                session,
                [due_video],
                model.embed_passages([due_video.body]),
                model_key,
            )
            videos = 1

        row = (
            await session.execute(
                _DUE_SUMMARY_ONE,
                {"video_id": video_id, "model_key": model_key},
            )
        ).first()
        if row is not None:
            due_summary = DueSummary(
                video_id=row.video_id,
                text=row.text,
                text_ru=row.text_ru,
                summarized_at=row.summarized_at,
            )
            await _write_summaries(
                session,
                [due_summary],
                _embed_summaries(model, [due_summary]),
                model_key,
            )
            summaries = 1

        if chunks:
            row = (
                await session.execute(
                    _DUE_TRACK_ONE,
                    {"video_id": video_id, "model_key": model_key},
                )
            ).first()
            if row is not None:
                due_track = DueTrack(
                    video_id=row.video_id, lang=YtSubtitleLang(row.lang)
                )
                # The row as it is now: a track replaced since the selection
                # is chunked as its new self, at its new time.
                stored = await session.get(
                    YtRawSubtitle, (due_track.video_id, due_track.lang)
                )
                if stored is not None:
                    pieces = _embed_chunks(model, stored.lines, batch)
                    await _write_tracks(
                        session,
                        [(due_track, stored.fetched_at, pieces)],
                        model_key,
                    )
                    tracks = 1
                    chunk_count = len(pieces)

        await session.commit()

    return EmbedSummary(
        posts=0,
        videos=videos,
        summaries=summaries,
        tracks=tracks,
        chunks=chunk_count,
    )
