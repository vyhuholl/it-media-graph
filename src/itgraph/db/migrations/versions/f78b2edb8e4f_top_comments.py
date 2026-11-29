"""top comments

Revision ID: f78b2edb8e4f
Revises: 72b4dd8340ea
Create Date: 2026-11-29 02:04:14.053755

The comments layer: what an audience answered under a post or a video,
kept as text and with nothing about who wrote it. Five tables, each kept
the way its platform's raw layer keeps everything.

Telegram's raw layer is immutable, so a comment is a reading —
``tg_raw_comments`` holds one row per comment per read, and a thread read
twice keeps both. Which posts are due is ``tg_comment_threads``: one row
per post seen with comments, carrying the record of each of its two
readings. ``tg_unreadable_chats`` names the discussion chats that refused
to be read, so that none of their posts is asked for again.

YouTube's raw layer is refreshed, so ``yt_raw_comment_threads`` holds one
row per thread, replaced by a later read, and ``yt_comment_reads`` the
record of a video's two readings.

Every key cascades from the raw row it derives from — a post, a channel,
a video — so removing one takes its comments as it takes its readings.
``yt_refresh_runs`` counts the videos whose comments a refresh found due
and read, as it counts the late readings.

**The grants.** Nothing reads these tables but the loop, the refresh and
the operator's console, each on the schema's own credential. The reader
takes the five through its default privileges.

Nothing is backfilled here: the loop and the refresh read what falls
due, and the backfill is a switch.

The downgrade drops the five tables and the two counts. What they held
were readings — moments that cannot be fetched again as they stood —
which is the cost of undoing any collection change; the dump taken before
the migration holds them. ``drop_table`` leaves nothing behind: no table
here uses an enum type of its own.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f78b2edb8e4f"
down_revision: str | Sequence[str] | None = "72b4dd8340ea"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TELEGRAM_TABLES = [
    "tg_comment_threads",
    "tg_raw_comments",
    "tg_unreadable_chats",
]
YOUTUBE_TABLES = ["yt_raw_comment_threads", "yt_comment_reads"]


def upgrade() -> None:
    op.create_table(
        "tg_comment_threads",
        sa.Column(
            "channel_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "msg_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("newest_comments", sa.Integer(), nullable=False),
        sa.Column(
            "last_attempt_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.Column("first_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_stored", sa.Integer(), nullable=True),
        sa.Column("second_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("second_stored", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["channel_id", "msg_id"],
            ["tg_raw_messages.channel_id", "tg_raw_messages.msg_id"],
            name=op.f("fk_tg_comment_threads_channel_id_tg_raw_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "channel_id", "msg_id", name=op.f("pk_tg_comment_threads")
        ),
    )
    op.create_index(
        op.f("ix_tg_comment_threads_published_at"),
        "tg_comment_threads",
        ["published_at"],
        unique=False,
    )
    op.create_table(
        "tg_raw_comments",
        sa.Column(
            "channel_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "msg_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "comment_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["channel_id", "msg_id"],
            ["tg_raw_messages.channel_id", "tg_raw_messages.msg_id"],
            name=op.f("fk_tg_raw_comments_channel_id_tg_raw_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "channel_id",
            "msg_id",
            "comment_id",
            "read_at",
            name=op.f("pk_tg_raw_comments"),
        ),
    )
    op.create_table(
        "tg_unreadable_chats",
        sa.Column(
            "channel_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column("refused_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["tg_channels.tg_id"],
            name=op.f("fk_tg_unreadable_chats_channel_id_tg_channels"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "channel_id", name=op.f("pk_tg_unreadable_chats")
        ),
    )
    op.create_table(
        "yt_raw_comment_threads",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("thread_id", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_raw_videos.video_id"],
            name=op.f("fk_yt_raw_comment_threads_video_id_yt_raw_videos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "video_id", "thread_id", name=op.f("pk_yt_raw_comment_threads")
        ),
    )
    op.create_table(
        "yt_comment_reads",
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("first_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_stored", sa.Integer(), nullable=True),
        sa.Column("first_total", sa.Integer(), nullable=True),
        sa.Column("second_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("second_stored", sa.Integer(), nullable=True),
        sa.Column("second_total", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_raw_videos.video_id"],
            name=op.f("fk_yt_comment_reads_video_id_yt_raw_videos"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f("pk_yt_comment_reads")),
    )
    op.add_column(
        "yt_refresh_runs",
        sa.Column(
            "comments_due",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.add_column(
        "yt_refresh_runs",
        sa.Column(
            "comments_read",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("yt_refresh_runs", "comments_read")
    op.drop_column("yt_refresh_runs", "comments_due")
    for table in reversed(YOUTUBE_TABLES):
        op.drop_table(table)
    for table in reversed(TELEGRAM_TABLES):
        op.drop_table(table)
