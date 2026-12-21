"""bot search trials

Revision ID: 89088ecce922
Revises: 31947c9a5de9
Create Date: 2026-12-21 12:10:38.506787

The bot answers strangers now, and searches for them. ``bot_search_trials``
counts a private chat's trial queries — ten a lifetime — and marks the
one early-access application an account may send. ``account`` is blake2b
of the chat's id keyed with a secret the bot alone holds, sixteen bytes as
hex: ``bot_subscribers`` keys the same hash unkeyed, and a stranger is not
a subscriber. Nothing else of the chat is here — never the id, an
``@username`` or what was typed; a query's text reaches no table.

``used`` is never reset: a listed chat searches without a count and writes
no row, and a chat taken off the list finds its count again.

**The grants.** The bot reads and inserts trials and updates the count and
the three moments alone. It also comes to read what a search ranks: the
Telegram posts', the videos' and the subtitle chunks' vectors, whole; the
columns the ranking and the lines of its results name of the subtitles'
three tables — the chunk's track and its model, and a summary's two
vectors with their model, beside the four columns an alert quotes. The
reader takes the table through the owner's default privileges.

**The downgrade** revokes and drops the table with every count in it.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "89088ecce922"
down_revision: str | Sequence[str] | None = "31947c9a5de9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"
TRIALS = "bot_search_trials"
# What the bot may change on a trial: the count and the moments, never the
# account it is kept under.
TRIAL_COLUMNS = (
    "used",
    "first_used_at",
    "last_used_at",
    "access_requested_at",
)
# The vectors a search ranks, whole.
VECTOR_TABLES = (
    "tg_post_embeddings",
    "yt_video_embeddings",
    "yt_subtitle_chunk_embeddings",
)
# What the ranking, the lines of its results, and `🔎 Похожее`'s video
# vector lookup (`yt_radar.video_vectors`) read of the subtitles' tables,
# by column.
TRACK_COLUMNS = ("video_id", "lang", "model_key")
RAW_TRACK_COLUMNS = ("video_id", "lang", "lines", "fetched_at")
SUMMARY_COLUMNS = (
    "lang",
    "track_read_at",
    "summarizer_key",
    "model_key",
    "vec",
    "vec_ru",
)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        TRIALS,
        sa.Column("account", sa.Text(), nullable=False),
        sa.Column("used", sa.SmallInteger(), nullable=False),
        sa.Column("first_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "access_requested_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.PrimaryKeyConstraint("account", name=op.f(f"pk_{TRIALS}")),
    )
    _grants(revoke=False)


def downgrade() -> None:
    """Downgrade schema."""
    _grants(revoke=True)
    op.drop_table(TRIALS)


def _grants(*, revoke: bool) -> None:
    """The bot's reading of what a search ranks, and its writing of a trial."""
    verb = "REVOKE" if revoke else "GRANT"
    way = "FROM" if revoke else "TO"
    for table in VECTOR_TABLES:
        op.execute(f"{verb} SELECT ON {table} {way} {BOT}")
    for table, columns in (
        ("yt_subtitle_embeddings", TRACK_COLUMNS),
        ("yt_raw_subtitles", RAW_TRACK_COLUMNS),
        ("yt_video_summaries", SUMMARY_COLUMNS),
    ):
        op.execute(
            f"{verb} SELECT ({', '.join(columns)}) ON {table} {way} {BOT}"
        )
    op.execute(f"{verb} SELECT, INSERT ON {TRIALS} {way} {BOT}")
    op.execute(
        f"{verb} UPDATE ({', '.join(TRIAL_COLUMNS)}) ON {TRIALS} {way} {BOT}"
    )
