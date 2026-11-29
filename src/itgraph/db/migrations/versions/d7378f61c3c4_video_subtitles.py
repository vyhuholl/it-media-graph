"""video subtitles

Revision ID: d7378f61c3c4
Revises: f78b2edb8e4f
Create Date: 2026-11-29 09:30:00.000000

The subtitles layer: the one caption track of a video in its own
language, kept as its lines with their timings. Three tables.

``yt_raw_subtitles`` holds a video's track — replaced by a later reading
only with a better track, gone with its video — as YouTube's raw layer
keeps everything. ``yt_subtitle_reads`` is the record of a video's two
readings and of its failures, and ``yt_subtitle_runs`` the record of a
run: how it ended — complete, halted on YouTube's bot check, or failed —
and what it spent in videos, requests and bytes. A run halted that
nobody has resumed is what keeps every later run from making a request.

Every key cascades from the video, so removing one takes its track, its
readings and its failures as it takes its payload.

**The grants.** The exporter reads of a run when it started and ended,
how it ended and when it was resumed, and nothing of its counts or its
error. The reader takes the three through its default privileges.

Nothing is backfilled here: the pass reads what falls due, and the
backfill is a switch.

The downgrade drops the three tables and their three enum types, which
no other table uses. What they held were readings — a track as YouTube
had it on a day — which cannot be fetched again as they stood; the dump
taken before the migration holds them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d7378f61c3c4"
down_revision: str | Sequence[str] | None = "f78b2edb8e4f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

METRICS = "itgraph_metrics"

YT_SUBTITLE_KIND = postgresql.ENUM("manual", "asr", name="yt_subtitle_kind")
YT_SUBTITLE_READING = postgresql.ENUM(
    "found", "none", "unreadable", name="yt_subtitle_reading"
)
YT_SUBTITLE_RUN_OUTCOME = postgresql.ENUM(
    "complete", "halted", "failed", name="yt_subtitle_run_outcome"
)
NEW_TYPES = (YT_SUBTITLE_KIND, YT_SUBTITLE_READING, YT_SUBTITLE_RUN_OUTCOME)

# What the series need of a run.
METRICS_READS = ("started_at", "finished_at", "outcome", "resumed_at")


def _column_type(type_: postgresql.ENUM) -> postgresql.ENUM:
    """A type created above, as a column refers to it: without creating it."""
    return postgresql.ENUM(*type_.enums, name=type_.name, create_type=False)


def _zero() -> sa.TextClause:
    """A count that starts at nothing."""
    return sa.text("0")


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    for type_ in NEW_TYPES:
        type_.create(bind)

    op.create_table(
        "yt_raw_subtitles",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column(
            "kind",
            _column_type(YT_SUBTITLE_KIND),
            nullable=False,
        ),
        sa.Column(
            "lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_raw_videos.video_id"],
            name=op.f("fk_yt_raw_subtitles_video_id_yt_raw_videos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f("pk_yt_raw_subtitles")),
    )
    op.create_table(
        "yt_subtitle_reads",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("first_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "first_outcome",
            _column_type(YT_SUBTITLE_READING),
            nullable=True,
        ),
        sa.Column("second_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "second_outcome",
            _column_type(YT_SUBTITLE_READING),
            nullable=True,
        ),
        sa.Column(
            "failures", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column(
            "last_attempt_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_raw_videos.video_id"],
            name=op.f("fk_yt_subtitle_reads_video_id_yt_raw_videos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f("pk_yt_subtitle_reads")),
    )
    op.create_index(
        op.f("ix_yt_subtitle_reads_last_attempt_at"),
        "yt_subtitle_reads",
        ["last_attempt_at"],
        unique=False,
    )
    op.create_table(
        "yt_subtitle_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "outcome",
            _column_type(YT_SUBTITLE_RUN_OUTCOME),
            nullable=False,
        ),
        sa.Column(
            "videos_due", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column(
            "videos_read",
            sa.Integer(),
            server_default=_zero(),
            nullable=False,
        ),
        sa.Column(
            "found", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column(
            "none", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column(
            "unreadable",
            sa.Integer(),
            server_default=_zero(),
            nullable=False,
        ),
        sa.Column(
            "requests", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column(
            "bytes", sa.BigInteger(), server_default=_zero(), nullable=False
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_yt_subtitle_runs")),
    )
    op.create_index(
        op.f("ix_yt_subtitle_runs_started_at"),
        "yt_subtitle_runs",
        ["started_at"],
        unique=False,
    )
    op.execute(
        f"GRANT SELECT ({', '.join(METRICS_READS)}) ON yt_subtitle_runs "
        f"TO {METRICS}"
    )


def downgrade() -> None:
    """Downgrade schema.

    The grant goes with the table, and the types with the last of the
    tables that used them.
    """
    op.drop_table("yt_subtitle_runs")
    op.drop_table("yt_subtitle_reads")
    op.drop_table("yt_raw_subtitles")
    for type_ in NEW_TYPES:
        type_.drop(op.get_bind())
