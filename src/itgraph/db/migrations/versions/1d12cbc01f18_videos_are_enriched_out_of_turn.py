"""videos are enriched out of turn

Revision ID: 1d12cbc01f18
Revises: 9879fa29de8a
Create Date: 2026-12-14 12:00:00.000000

A video just alerted about cannot wait for the ages the scheduled passes
read at — 48 hours for its subtitles, 7 days for its comments — nor for
the backlogs behind them. Four things let it be read at once, by ``yt
subtitles --fetch``, ``yt summarize --fetch``, ``yt comments --fetch``
and ``embed --fetch``, and ahead of the schedule from a queue.

**The queue.** ``yt_urgent_videos``: a video's id and the moment it was
queued, one row a video and gone with the video. The hourly subtitles and
summaries passes take these first, oldest first, and each takes a video
out of the queue once its part is done.

**The urgent readings.** ``urgent_read_at`` and ``urgent_outcome`` on
``yt_subtitle_reads``; ``urgent_read_at``, ``urgent_stored`` and
``urgent_total`` on ``yt_comment_reads``. A reading taken before an age
is due is written there and spends no age: the scheduled reading still
runs when the age comes, and catches a track upgraded late or threads
that grew. Nothing is backfilled — every row holds nulls until a video
is read out of turn.

**The command.** ``comments`` of ``yt_command``: what ``yt comments
--fetch`` books its unit under, so the quota report names it. The block
commits the value before the rest runs, as ``9879fa29de8a`` commits its
source.

**The grants.** None is written. The reader holds ``SELECT`` on every
table by the owner's default privileges, and the bot's on
``yt_comment_reads`` is the table's, which a column added to it is too.

**The downgrade** drops the table and the five columns. A value cannot
be taken out of an enum, so ``comments`` stays in ``yt_command``; a
journal row under it is put under ``refresh`` first — the command that
reads comments on the schedule, and of the same pool, so the ledger
counts the same — because a release from before this revision cannot
read a row that carries the value. The index goes with the table.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "1d12cbc01f18"
down_revision: str | Sequence[str] | None = "9879fa29de8a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QUEUE = "yt_urgent_videos"
SUBTITLES = "yt_subtitle_reads"
COMMENTS = "yt_comment_reads"
READING = "yt_subtitle_reading"


def upgrade() -> None:
    """Upgrade schema, and the command committed before the rest runs."""
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE yt_command ADD VALUE IF NOT EXISTS 'comments'")

    op.create_table(
        QUEUE,
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column(
            "queued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_raw_videos.video_id"],
            name=op.f(f"fk_{QUEUE}_video_id_yt_raw_videos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f(f"pk_{QUEUE}")),
    )
    op.create_index(
        op.f(f"ix_{QUEUE}_queued_at"), QUEUE, ["queued_at", "video_id"]
    )
    op.add_column(
        SUBTITLES,
        sa.Column("urgent_read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        SUBTITLES,
        sa.Column(
            "urgent_outcome",
            postgresql.ENUM(
                "found", "none", "unreadable", name=READING, create_type=False
            ),
            nullable=True,
        ),
    )
    op.add_column(
        COMMENTS,
        sa.Column("urgent_read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        COMMENTS, sa.Column("urgent_stored", sa.Integer(), nullable=True)
    )
    op.add_column(
        COMMENTS, sa.Column("urgent_total", sa.Integer(), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema: the journal under the command's name first."""
    op.execute(
        "UPDATE yt_requests SET command = 'refresh' WHERE command = 'comments'"
    )
    op.execute(
        "UPDATE yt_quota_exhausted SET command = 'refresh' "
        "WHERE command = 'comments'"
    )
    op.drop_column(COMMENTS, "urgent_total")
    op.drop_column(COMMENTS, "urgent_stored")
    op.drop_column(COMMENTS, "urgent_read_at")
    op.drop_column(SUBTITLES, "urgent_outcome")
    op.drop_column(SUBTITLES, "urgent_read_at")
    op.drop_index(op.f(f"ix_{QUEUE}_queued_at"), table_name=QUEUE)
    op.drop_table(QUEUE)
