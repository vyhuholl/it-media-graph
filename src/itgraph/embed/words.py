"""The words of a query, and which stored texts hold them.

The bot's search ranks by meaning and by words together. The words came
for a model whose meaning lost a specific word — asked about AI agents
for one configuration tool, the best of the texts naming the tool ranked
far below the first page — and they stay for the rare terms, where a
meaning can still miss a word that almost no text holds. So, before the
vectors are read, the query is made into lexemes by PostgreSQL's own
text search — its ``russian`` configuration, which stems both scripts,
drops the function words of both, and reads ``AI-агенты`` as
``ai-агент``, ``ai`` and ``агент`` — and each lexeme is looked for where
the texts already are: a post's message, a video's title with its
description, its summary with the Russian text beside it, and its
subtitle track as one text.

A word held by more than one row in five hundred of its kind is not
searched for: it says almost nothing about a text, and on broad words
the ranking by words cost the better model's meaning more than it found.
Each probe stops after that many rows and one more, so a common word
costs a few rows and never the count of every row that holds it. A word
that remains weighs the more the fewer rows hold it, and a row ranks by
the words it holds.

Nothing is stored here. The words are read from an index over the text
itself, which every write rebuilds with its row: a lexicon stored beside
each vector would be gigabytes in four columns and in every dump after
it, and could disagree with its text. A video's track is searched whole,
and the moment and the fragment of a video found by a word said in its
subtitles are the meaning's, as of any other video.

``rank`` calls this from the bot's search alone. The console's
``embed.search`` and ``🔎 Похожее`` rank by meaning.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple

from sqlalchemy import TextClause, text
from sqlalchemy.engine import Row
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db.models import (
    POST_WORDS,
    SUMMARY_WORDS,
    TRACK_WORDS,
    VIDEO_WORDS,
)
from itgraph.embed.search import _SUMMARIES, _VIDEOS, TELEGRAM, YOUTUBE

__all__ = ["COMMON", "WORDS", "Counts", "Held", "counted", "held", "lexemes"]

# The query's first so many lexemes are searched for: a query is a phrase,
# and its eighth word is already an afterthought.
WORDS = 8
# A word held by more than one row in ``COMMON`` of its kind is not
# searched for in that kind. The corpus grows and what is common grows
# with it, where a number would not. One in five hundred was measured on
# the operator's marks beside the model the search runs: the loosest
# bound that takes most of what the broad words cost the meaning, and
# still holds the rare terms.
COMMON = 500

POSTS = TELEGRAM
VIDEOS = YOUTUBE
# A video's three kinds of text, each probed on its own: its title with its
# description, its summary, and its track.
TITLES, SUMMARIES, TRACKS = "titles", "summaries", "tracks"

# The lexemes of the query, each once, in the query's order: a lexicon
# lists its words by spelling, so each is placed where it first stands.
_LEXEMES = text(
    """
    SELECT lexeme
      FROM unnest(to_tsvector('russian'::regconfig, :query))
     ORDER BY positions[1]
     LIMIT :words
"""
)

# How many rows of each YouTube kind a search may list — what a word's
# commonness is measured against. The posts are counted by the ranker,
# which reads them for their moments.
_COUNTS = text(
    f"""
    SELECT ({_VIDEOS.count}) AS titles,
           ({_SUMMARIES.count}) AS summaries,
           (SELECT count(*)
              FROM yt_raw_subtitles r
              JOIN yt_subtitle_embeddings e
                ON e.video_id = r.video_id AND e.lang = r.lang
             WHERE e.model_key = :model_key) AS tracks
"""
)


# Each kind's rows holding one lexeme: the kind's vector beside its text,
# and the indexed expression named again, as the index names it — which
# is what makes the planner use the index. The lexeme is passed as the
# stem it already is, in single quotes: stemming a stem again does not
# always give the same stem. Only the channels a stranger may open are
# probed among the posts; a probe stops after its bound and one more.
_PROBES: dict[str, TextClause] = {
    POSTS: text(
        f"""
        SELECT tg_raw_messages.channel_id, tg_raw_messages.msg_id
          FROM tg_raw_messages
          JOIN tg_post_embeddings e
            ON e.channel_id = tg_raw_messages.channel_id
           AND e.msg_id = tg_raw_messages.msg_id
         WHERE tg_raw_messages.channel_id = ANY(:channels)
           AND e.model_key = :model_key
           AND {POST_WORDS} @@ CAST(:lexeme AS tsquery)
         LIMIT :limit
"""
    ),
    TITLES: text(
        f"""
        SELECT yt_raw_videos.video_id
          FROM yt_raw_videos
          JOIN yt_video_embeddings e ON e.video_id = yt_raw_videos.video_id
         WHERE e.model_key = :model_key
           AND {VIDEO_WORDS} @@ CAST(:lexeme AS tsquery)
         LIMIT :limit
"""
    ),
    SUMMARIES: text(
        f"""
        SELECT video_id
          FROM yt_video_summaries
         WHERE model_key = :model_key
           AND {SUMMARY_WORDS} @@ CAST(:lexeme AS tsquery)
         LIMIT :limit
"""
    ),
    TRACKS: text(
        f"""
        SELECT yt_raw_subtitles.video_id
          FROM yt_raw_subtitles
          JOIN yt_subtitle_embeddings e
            ON e.video_id = yt_raw_subtitles.video_id
           AND e.lang = yt_raw_subtitles.lang
         WHERE e.model_key = :model_key
           AND {TRACK_WORDS} @@ CAST(:lexeme AS tsquery)
         LIMIT :limit
"""
    ),
}


@dataclass(frozen=True)
class Held:
    """What the probes found: the query's words each row holds — a post's
    by its channel and message, a video's by its id, from any of its
    three texts — and what each word weighs in each platform."""

    posts: dict[tuple[int, int], frozenset[str]]
    videos: dict[str, frozenset[str]]
    # By platform, each word's weight: the natural logarithm of one and
    # the rows of its kind over the rows holding it.
    weights: dict[str, dict[str, float]]

    def __bool__(self) -> bool:
        return bool(self.posts or self.videos)

    def weigh(self, platform: str, words: frozenset[str]) -> float:
        """What the ``words`` of one row weigh, taken together."""
        return sum(self.weights[platform][word] for word in words)


class Counts(NamedTuple):
    """How many rows of each YouTube kind a search may list: what a
    word's commonness is measured against."""

    titles: int
    summaries: int
    tracks: int


async def counted(session: AsyncSession, model_key: str) -> Counts:
    """The three counts, read once for every phrasing of a search: the
    posts are counted by the ranker, which reads them for their
    moments."""
    titles, summaries, tracks = (
        await session.execute(_COUNTS, {"model_key": model_key})
    ).one()
    return Counts(titles, summaries, tracks)


async def lexemes(session: AsyncSession, query: str) -> list[str]:
    """The query's lexemes, as PostgreSQL's text search makes them: each
    once, the first ``WORDS`` in the query's order.

    A hyphenated word gives two or three — ``AI-агенты`` is ``ai-агент``,
    ``ai`` and ``агент`` — and all are kept, so that a text saying
    «агенты» is found through ``агент``. A query of function words alone
    has none, and is ranked by meaning alone.
    """
    rows = await session.execute(_LEXEMES, {"query": query, "words": WORDS})
    return [str(row[0]) for row in rows]


async def held(
    session: AsyncSession,
    words: Sequence[str],
    *,
    channels: Sequence[int],
    posts: int,
    model_key: str,
    counts: Counts | None = None,
) -> Held:
    """Probe the four kinds for each of ``words``, among the posts of
    ``channels`` — ``posts`` rows with a vector — and the texts whose
    vectors were made by ``model_key``.

    A word is probed a kind at a time, stopping after the kind's bound —
    its rows in five hundred, and one: a probe that returns that many and one
    more says the word is common in the kind, and the kind's rows are
    dropped from what it holds. A word common in every kind is in no
    ranking by words. A video's word is weighed where it is rarest of its
    three kinds. ``counts`` are the three YouTube kinds' rows, where a
    search has already read them for another phrasing; unread, they are
    read here.
    """
    empty = Held({}, {}, {POSTS: {}, VIDEOS: {}})
    if not words:
        return empty
    titles, summaries, tracks = (
        counts if counts is not None else await counted(session, model_key)
    )
    rows_of = {
        POSTS: posts,
        TITLES: titles,
        SUMMARIES: summaries,
        TRACKS: tracks,
    }
    found: dict[str, dict[str, Sequence[Row[Any]]]] = {
        kind: {} for kind in _PROBES
    }
    for word in words:
        for kind, probe in _PROBES.items():
            bound = rows_of[kind] // COMMON + 1
            of_posts = {"channels": list(channels)} if kind == POSTS else {}
            rows = (
                await session.execute(
                    probe,
                    {
                        "model_key": model_key,
                        "lexeme": word,
                        "limit": bound + 1,
                        **of_posts,
                    },
                )
            ).all()
            if rows and len(rows) <= bound:
                found[kind][word] = rows

    weights: dict[str, dict[str, float]] = {POSTS: {}, VIDEOS: {}}
    held_by_post: dict[tuple[int, int], set[str]] = {}
    for word, rows in found[POSTS].items():
        weights[POSTS][word] = math.log(1 + posts / len(rows))
        for channel, msg in rows:
            held_by_post.setdefault((channel, msg), set()).add(word)
    held_by_video: dict[str, set[str]] = {}
    for kind in (TITLES, SUMMARIES, TRACKS):
        for word, rows in found[kind].items():
            weight = math.log(1 + rows_of[kind] / len(rows))
            weights[VIDEOS][word] = max(weights[VIDEOS].get(word, 0.0), weight)
            for (video,) in rows:
                held_by_video.setdefault(video, set()).add(word)
    return Held(
        posts={key: frozenset(held) for key, held in held_by_post.items()},
        videos={key: frozenset(held) for key, held in held_by_video.items()},
        weights=weights,
    )
