"""video summaries

Revision ID: 94747add27b8
Revises: c62f5d0c5021
Create Date: 2026-12-06 20:00:00.000000

What a model wrote of a video's subtitles, and the record of asking it.
Three tables and one type.

``yt_video_summaries`` holds a video's summary — one row a video, in the
language of the track it was made from, which the row names as the
subtitle embeddings do, by its language and the time of its reading,
beside the model that wrote it. It carries its own vector, cleared when
the summary is replaced, so that the embedding job finds the ones it has
not made. ``yt_summary_reads`` is a video's record under one track and
one model: the route's failures, a refusal and its reason, and when the
pass last asked for the video — what the day's ceiling counts.
``yt_summary_runs`` is the record of a run: how it ended — complete,
rate-limited by the provider, halted on a key it refuses or a code that
names the account, its plan or its key, or failed — and what it spent in
videos, requests and tokens. A run halted that nobody has resumed keeps
every later run from making a request; a run rate-limited keeps them
from making one before the moment it waits until.

Both keys cascade from the video, so removing one takes its summary and
its record as it takes its payload; the summary's cascades from its
track too, so a track removed on its own takes the summary made from it.

**Why the tokens are counted on the run.** The monthly budget is a sum
over the last thirty days, which is a sum over moments, so a run holds
what it spent as a subtitles run holds its bytes. A run is written once,
at its end: one killed part way leaves no row and its tokens uncounted —
at most the run's bound of requests, which the budget's headroom carries.

**The grants.** The exporter reads of a run when it started and ended,
how it ended and when it was resumed, and nothing of its counts, its
tokens, its error or the moment it waits until. The reader takes the
three tables through its default privileges.

Nothing is backfilled here: the pass reads what falls due, and both of
its ceilings and the backfill are the operator's to set.

The downgrade drops the three tables and the one type, which no other
table uses. What they held is derived, and is not free to make again —
quota on a free model, money on a paid one — so the dump taken before
the migration holds it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "94747add27b8"
down_revision: str | Sequence[str] | None = "c62f5d0c5021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

METRICS = "itgraph_metrics"

# The track's language, a type of `yt_raw_subtitles` that stays.
LANG = "yt_subtitle_lang"

YT_SUMMARY_RUN_OUTCOME = postgresql.ENUM(
    "complete",
    "rate_limited",
    "halted",
    "failed",
    name="yt_summary_run_outcome",
)
NEW_TYPES = (YT_SUMMARY_RUN_OUTCOME,)

# What the series need of a run.
METRICS_READS = ("started_at", "finished_at", "outcome", "resumed_at")


def _column_type(type_: postgresql.ENUM) -> postgresql.ENUM:
    """A type created elsewhere, as a column refers to it: without creating it."""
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
        "yt_video_summaries",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column(
            "lang",
            postgresql.ENUM("en", "ru", name=LANG, create_type=False),
            nullable=False,
        ),
        sa.Column("track_read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("summarizer_key", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("summarized_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("vec", sa.LargeBinary(), nullable=True),
        sa.Column("model_key", sa.Text(), nullable=True),
        sa.Column("embedded_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["video_id", "lang"],
            ["yt_raw_subtitles.video_id", "yt_raw_subtitles.lang"],
            name=op.f("fk_yt_video_summaries_video_id_yt_raw_subtitles"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "video_id", name=op.f("pk_yt_video_summaries")
        ),
    )
    op.create_table(
        "yt_summary_reads",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column(
            "lang",
            postgresql.ENUM("en", "ru", name=LANG, create_type=False),
            nullable=False,
        ),
        sa.Column("track_read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("summarizer_key", sa.Text(), nullable=False),
        sa.Column(
            "failures", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column("refused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column(
            "last_attempt_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_raw_videos.video_id"],
            name=op.f("fk_yt_summary_reads_video_id_yt_raw_videos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f("pk_yt_summary_reads")),
    )
    op.create_index(
        op.f("ix_yt_summary_reads_last_attempt_at"),
        "yt_summary_reads",
        ["last_attempt_at"],
        unique=False,
    )
    op.create_table(
        "yt_summary_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "outcome",
            _column_type(YT_SUMMARY_RUN_OUTCOME),
            nullable=False,
        ),
        sa.Column(
            "videos_due", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column(
            "videos_summarized",
            sa.Integer(),
            server_default=_zero(),
            nullable=False,
        ),
        sa.Column(
            "videos_refused",
            sa.Integer(),
            server_default=_zero(),
            nullable=False,
        ),
        sa.Column(
            "requests", sa.Integer(), server_default=_zero(), nullable=False
        ),
        sa.Column(
            "input_tokens",
            sa.BigInteger(),
            server_default=_zero(),
            nullable=False,
        ),
        sa.Column(
            "output_tokens",
            sa.BigInteger(),
            server_default=_zero(),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("wait_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_yt_summary_runs")),
    )
    op.create_index(
        op.f("ix_yt_summary_runs_started_at"),
        "yt_summary_runs",
        ["started_at"],
        unique=False,
    )
    op.execute(
        f"GRANT SELECT ({', '.join(METRICS_READS)}) ON yt_summary_runs "
        f"TO {METRICS}"
    )


def downgrade() -> None:
    """Downgrade schema.

    The grant goes with the table, and the type with the last of the
    tables that used it.
    """
    op.drop_table("yt_summary_runs")
    op.drop_table("yt_summary_reads")
    op.drop_table("yt_video_summaries")
    for type_ in NEW_TYPES:
        type_.drop(op.get_bind())
