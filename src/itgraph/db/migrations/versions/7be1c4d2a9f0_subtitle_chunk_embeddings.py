"""subtitle chunk embeddings

Revision ID: 7be1c4d2a9f0
Revises: 029cdddf15c6
Create Date: 2026-12-03 14:00:00.000000

A video's subtitles as vectors, in two tables. ``yt_subtitle_embeddings``
holds one row a video: which reading of which of its tracks its chunks
were made from, and which model made them. ``yt_subtitle_chunk_embeddings``
holds the chunks — a run of the track's lines each, as one float16 vector,
with the positions of its first and last line; the chunk's time and text
are read from the track, never copied. A video is chunked from one track,
its English one where one is stored and otherwise its Russian one, so the
row's key is the video alone.

**Why the reading's time and not a hash.** ``yt_video_embeddings`` carries
a ``content_hash`` because a refreshed payload changes under it. A stored
track does not: a later reading replaces it only with a better kind, its
lines and its time together, or not at all. So ``track_read_at`` names the
content and the job compares times, where hashing every line of every
track on every run would read about 1.3 billion characters a night once
the subtitles backfill ends — to learn what the subtitles layer already
states.

**The cascades.** The row's foreign key is to the track, by both of its
keys: a track removed takes its row and its chunks with it, and a video
left with its other track is chunked again from it. The chunks' foreign
key is to the row. A video YouTube stops returning takes its tracks, and
with them everything here.

**The grants.** None is written: no workload reads these tables but the
console, which runs under its own credential as every operator command
does, and the reader takes them through its default privileges.

Nothing is backfilled: the first ``itgraph embed`` run chunks what the
subtitles pass has stored. The downgrade drops two tables that use no
type of their own — ``yt_subtitle_lang`` is ``yt_raw_subtitles``'s, and
stays.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "7be1c4d2a9f0"
down_revision: str | Sequence[str] | None = "029cdddf15c6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LANG = "yt_subtitle_lang"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "yt_subtitle_embeddings",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column(
            "lang",
            postgresql.ENUM("en", "ru", name=LANG, create_type=False),
            nullable=False,
        ),
        sa.Column("track_read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("model_key", sa.Text(), nullable=False),
        sa.Column(
            "embedded_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["video_id", "lang"],
            ["yt_raw_subtitles.video_id", "yt_raw_subtitles.lang"],
            name=op.f("fk_yt_subtitle_embeddings_video_id_yt_raw_subtitles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "video_id", name=op.f("pk_yt_subtitle_embeddings")
        ),
    )
    op.create_table(
        "yt_subtitle_chunk_embeddings",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("chunk_no", sa.Integer(), nullable=False),
        sa.Column("first_line", sa.Integer(), nullable=False),
        sa.Column("last_line", sa.Integer(), nullable=False),
        sa.Column("vec", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_subtitle_embeddings.video_id"],
            name=op.f(
                "fk_yt_subtitle_chunk_embeddings_video_id_yt_subtitle_embeddings"
            ),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "video_id",
            "chunk_no",
            name=op.f("pk_yt_subtitle_chunk_embeddings"),
        ),
    )


def downgrade() -> None:
    """Downgrade schema.

    The rows are a pure derivation of tracks the raw layer still holds,
    so dropping them loses nothing a later ``itgraph embed`` run does not
    rebuild.
    """
    op.drop_table("yt_subtitle_chunk_embeddings")
    op.drop_table("yt_subtitle_embeddings")
