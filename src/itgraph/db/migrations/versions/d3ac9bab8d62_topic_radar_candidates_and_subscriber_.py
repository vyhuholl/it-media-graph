"""topic radar candidates and subscriber copies

Revision ID: d3ac9bab8d62
Revises: 1d12cbc01f18
Create Date: 2026-12-14 09:45:22.576471

The radar's three tables, and the subscribers it writes to.

**A candidate is the alert.** ``yt_radar_candidates`` is one row a video
that alerted while long and English, naming whichever alert came first and
holding the judgement once it is made: the basis, the best likeness, the
families, the verdict and the moment. It is written in the alert's own
transaction, and the video is queued for urgent enrichment with it.

**A copy is a subscriber's.** ``yt_radar_deliveries`` keeps one row for
each subscriber a passed alert is meant for: the delivery state, the
message that carried it and the moment the top-comments button was put
under it. ``subscriber`` is a key of ``bot_subscribers``, not a chat id.

**A hash, not an id.** ``bot_subscribers`` holds blake2b of a chat id as
hex, with the moment it started and whether Telegram has since said it
blocked the bot. The ids themselves live only in the bot's Secret.

**The grants.** The bot reads the candidates, and on the copies reads and
updates the delivery columns alone: it never inserts a copy and never
deletes a row. It reads and inserts subscribers and updates their two
moments. The exporter reads the four columns the radar's series are worked
out from. The reader takes every table through the owner's default
privileges.

**The downgrade** drops the tables, their indexes and the grants with
them, and the three enum types.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d3ac9bab8d62"
down_revision: str | Sequence[str] | None = "1d12cbc01f18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CANDIDATES = "yt_radar_candidates"
DELIVERIES = "yt_radar_deliveries"
SUBSCRIBERS = "bot_subscribers"
BASIS = "yt_radar_basis"
VERDICT = "yt_radar_verdict"
DELIVERY = "yt_radar_delivery"
BOT = "itgraph_bot"
METRICS = "itgraph_metrics"

# What the bot may write on a copy: the delivery's state, never its key.
DELIVERY_COLUMNS = (
    "attempts",
    "last_error",
    "delivered_at",
    "outcome",
    "message_id",
    "comments_button_at",
)
# What the exporter's series are worked out from.
SERIES_COLUMNS = ("passed_at", "attempts", "delivered_at", "outcome")


def upgrade() -> None:
    """Upgrade schema."""
    bind = op.get_bind()
    postgresql.ENUM("summary", "title", name=BASIS).create(
        bind, checkfirst=True
    )
    postgresql.ENUM("passed", "covered", name=VERDICT).create(
        bind, checkfirst=True
    )
    postgresql.ENUM("direct", "closed", name=DELIVERY).create(
        bind, checkfirst=True
    )

    op.create_table(
        SUBSCRIBERS,
        sa.Column("subscriber", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("subscriber", name=op.f(f"pk_{SUBSCRIBERS}")),
    )
    op.create_table(
        CANDIDATES,
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("alert_id", sa.BigInteger(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "basis",
            postgresql.ENUM("summary", "title", name=BASIS, create_type=False),
            nullable=True,
        ),
        sa.Column("similarity", postgresql.REAL(), nullable=True),
        sa.Column("families", sa.Integer(), nullable=True),
        sa.Column(
            "verdict",
            postgresql.ENUM(
                "passed", "covered", name=VERDICT, create_type=False
            ),
            nullable=True,
        ),
        sa.ForeignKeyConstraint(
            ["video_id"],
            ["yt_raw_videos.video_id"],
            name=op.f(f"fk_{CANDIDATES}_video_id_yt_raw_videos"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["alert_id"],
            ["yt_alerts.id"],
            name=op.f(f"fk_{CANDIDATES}_alert_id_yt_alerts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("video_id", name=op.f(f"pk_{CANDIDATES}")),
    )
    op.create_index(
        op.f(f"ix_{CANDIDATES}_verdict"),
        CANDIDATES,
        ["verdict"],
        postgresql_where=sa.text("verdict IS NULL"),
    )
    op.create_table(
        DELIVERIES,
        sa.Column("video_id", sa.Text(), nullable=False),
        sa.Column("subscriber", sa.Text(), nullable=False),
        sa.Column("passed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "outcome",
            postgresql.ENUM(
                "direct", "closed", name=DELIVERY, create_type=False
            ),
            nullable=True,
        ),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "comments_button_at", sa.DateTime(timezone=True), nullable=True
        ),
        sa.ForeignKeyConstraint(
            ["video_id"],
            [f"{CANDIDATES}.video_id"],
            name=op.f(f"fk_{DELIVERIES}_video_id_{CANDIDATES}"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "video_id", "subscriber", name=op.f(f"pk_{DELIVERIES}")
        ),
    )
    op.create_index(
        op.f(f"ix_{DELIVERIES}_undelivered"),
        DELIVERIES,
        ["passed_at"],
        postgresql_where=sa.text("delivered_at IS NULL"),
    )
    op.create_index(
        op.f(f"ix_{DELIVERIES}_button"),
        DELIVERIES,
        ["delivered_at"],
        postgresql_where=sa.text(
            "delivered_at IS NOT NULL AND comments_button_at IS NULL"
        ),
    )

    op.execute(f"GRANT SELECT ON {CANDIDATES} TO {BOT}")
    op.execute(f"GRANT SELECT ON {DELIVERIES} TO {BOT}")
    op.execute(
        f"GRANT UPDATE ({', '.join(DELIVERY_COLUMNS)}) ON {DELIVERIES} TO {BOT}"
    )
    op.execute(f"GRANT SELECT, INSERT ON {SUBSCRIBERS} TO {BOT}")
    op.execute(
        f"GRANT UPDATE (started_at, stopped_at) ON {SUBSCRIBERS} TO {BOT}"
    )
    op.execute(
        f"GRANT SELECT ({', '.join(SERIES_COLUMNS)}) "
        f"ON {DELIVERIES} TO {METRICS}"
    )


def downgrade() -> None:
    """Downgrade schema: the tables, then the types they used."""
    op.drop_index(op.f(f"ix_{DELIVERIES}_button"), table_name=DELIVERIES)
    op.drop_index(op.f(f"ix_{DELIVERIES}_undelivered"), table_name=DELIVERIES)
    op.drop_table(DELIVERIES)
    op.drop_index(op.f(f"ix_{CANDIDATES}_verdict"), table_name=CANDIDATES)
    op.drop_table(CANDIDATES)
    op.drop_table(SUBSCRIBERS)
    bind = op.get_bind()
    postgresql.ENUM(name=DELIVERY).drop(bind, checkfirst=True)
    postgresql.ENUM(name=VERDICT).drop(bind, checkfirst=True)
    postgresql.ENUM(name=BASIS).drop(bind, checkfirst=True)
