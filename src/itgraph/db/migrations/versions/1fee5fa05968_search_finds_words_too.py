"""search finds words too

Revision ID: 1fee5fa05968
Revises: 89088ecce922
Create Date: 2026-12-21 20:20:13.437924

The bot's search ranked by meaning alone, and a small model's meaning
loses a specific word: asked three ways about AI agents for one
configuration tool, no text naming the tool reached its first page,
though asked for the tool alone the same model found twenty of twenty.
The search now ranks by the words a text holds as well — the probes of
`embed.words` and the fusion of `embed.rank` — and reads the words from
an index over the text where it is stored.

One function and four indexes, and nothing stored. ``track_text`` joins a
track's lines into one text, because an index's expression cannot hold an
aggregate over the row. Each index is a GIN index over the lexemes of a
kind's texts, made by PostgreSQL's own text search with its ``russian``
configuration, which stems both scripts and drops the function words of
both: a post's message, a video's title with its description, a summary
with the Russian text beside it, and a track as one text. Nothing is
written beside the vectors and no column is added: an index stores a
lexeme's row ids, a dump stores none of it, and a text and its words
cannot disagree. The embedding job changes in nothing, and the models
declare the indexes as they are made here.

**The build.** The indexes are built here over every stored row, with the
writers stopped as for any schema change — about half an hour on the
working database, the tracks twenty-eight minutes of it. A dump carries
none of it, and a restore rebuilds them in the same time. A track is cut
at its first million characters, where even the densest text makes a
lexicon far under ``to_tsvector``'s limit, and every other function of
each expression is immutable, so nothing a collector writes is refused. A
word of 2,048 characters or more is dropped with a notice: here for each
one stored, and by a collector for each new one.

**No grant.** A probe reads a summary's two texts, and the bot already
reads them — `b73148982163` gave ``text`` for an alert's quote and
`e1bd3912ba37` gave ``text_ru`` for the radar's — as it reads ``payload``
of the raw tables and ``lines`` of a track for the moments and the
fragments, and the embedding tables for the vectors.

**The downgrade** drops the indexes and the function, and the search is
by meaning alone again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "1fee5fa05968"
down_revision: str | Sequence[str] | None = "89088ecce922"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = "track_text"
# The words of each kind's text, by the table it is stored in. The models
# declare each index with the same expression (`models.py`), and the
# search's probe names it again, which is what makes the planner use the
# index: the three agree, or a probe reads the table whole.
INDEXES: tuple[tuple[str, str, str], ...] = (
    (
        "tg_raw_messages",
        "ix_tg_raw_messages_words",
        "to_tsvector('russian'::regconfig, payload ->> 'message')",
    ),
    (
        "yt_raw_videos",
        "ix_yt_raw_videos_words",
        (
            "to_tsvector('russian'::regconfig,"
            " (COALESCE(payload #>> '{snippet,title}'::text[], ''::text) || ' '::text)"
            " || COALESCE(payload #>> '{snippet,description}'::text[], ''::text))"
        ),
    ),
    (
        "yt_video_summaries",
        "ix_yt_video_summaries_words",
        (
            "to_tsvector('russian'::regconfig,"
            " (text || ' '::text) || COALESCE(text_ru, ''::text))"
        ),
    ),
    (
        "yt_raw_subtitles",
        "ix_yt_raw_subtitles_words",
        f"to_tsvector('russian'::regconfig, left({FUNCTION}(lines), 1000000))",
    ),
)


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        f"""
        CREATE FUNCTION {FUNCTION}(lines jsonb) RETURNS text
            LANGUAGE sql IMMUTABLE PARALLEL SAFE AS
        $$ SELECT string_agg(line ->> 'text', ' ')
             FROM jsonb_array_elements(lines) AS line $$
        """
    )
    for table, name, words in INDEXES:
        op.create_index(name, table, [sa.text(words)], postgresql_using="gin")


def downgrade() -> None:
    """Downgrade schema."""
    for table, name, _words in INDEXES:
        op.drop_index(name, table_name=table)
    op.execute(f"DROP FUNCTION {FUNCTION}(jsonb)")
