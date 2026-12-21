"""bot admin and subscription lifecycle

Revision ID: 5e511321daeb
Revises: 1fee5fa05968
Create Date: 2026-12-21 22:48:46.754824

Moves subscription membership and lifecycle state into PostgreSQL so
both ``itgraph-bot`` and ``yt-radar`` share one source of truth, and
adds ``bot_known_chats`` so the admin can add subscribers by
``@username`` among users who have interacted with the bot.

``bot_subscribers.subscriber`` stays the unkeyed blake2b hash primary
key so ``yt_radar_deliveries`` keeps its key unchanged. ``chat_id`` is
nullable until the bot's one-time startup bootstrap backfills legacy
hash-only rows from ``BOT_SUBSCRIBER_IDS``; ``started_at`` becomes
nullable so an admin-added subscriber gets unlimited search before
sending ``/start``. ``bot_known_chats.username`` is indexed non-uniquely
so recycled usernames do not fail upserts.

**The grants.** ``itgraph_bot`` may read, insert, and update lifecycle
and profile columns on ``bot_subscribers`` (never the primary key and
never ``DELETE``), and read, insert, and update ``username`` /
``seen_at`` on ``bot_known_chats`` (never ``DELETE``). No collection,
raw, alert, or embedding privilege changes.

**The downgrade** drops ``bot_known_chats`` and the new columns on
``bot_subscribers``, restores ``started_at`` to ``NOT NULL`` (only valid
when all rows have ``started_at``), and narrows ``itgraph_bot``'s update
grant back to ``started_at`` and ``stopped_at``.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5e511321daeb"
down_revision: str | Sequence[str] | None = "1fee5fa05968"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"
SUBSCRIBERS = "bot_subscribers"
KNOWN_CHATS = "bot_known_chats"
SUBSCRIBER_UPDATE_COLUMNS = (
    "chat_id",
    "username",
    "added_at",
    "started_at",
    "stopped_at",
    "expires_at",
    "revoked_at",
    "last_day_notified_at",
    "expired_notified_at",
)


def upgrade() -> None:
    """Upgrade schema."""
    op.alter_column(
        SUBSCRIBERS,
        "started_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=True,
    )
    op.add_column(
        SUBSCRIBERS,
        sa.Column("chat_id", sa.BigInteger(), nullable=True),
    )
    op.create_unique_constraint(
        op.f(f"uq_{SUBSCRIBERS}_chat_id"), SUBSCRIBERS, ["chat_id"]
    )
    op.add_column(
        SUBSCRIBERS,
        sa.Column("username", sa.Text(), nullable=True),
    )
    op.add_column(
        SUBSCRIBERS,
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        SUBSCRIBERS,
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        SUBSCRIBERS,
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        SUBSCRIBERS,
        sa.Column(
            "last_day_notified_at", sa.DateTime(timezone=True), nullable=True
        ),
    )
    op.add_column(
        SUBSCRIBERS,
        sa.Column(
            "expired_notified_at", sa.DateTime(timezone=True), nullable=True
        ),
    )

    op.create_table(
        KNOWN_CHATS,
        sa.Column("chat_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("chat_id", name=op.f(f"pk_{KNOWN_CHATS}")),
    )
    op.create_index(
        op.f(f"ix_{KNOWN_CHATS}_username"),
        KNOWN_CHATS,
        ["username"],
        unique=False,
    )

    op.execute(
        f"GRANT UPDATE ({', '.join(SUBSCRIBER_UPDATE_COLUMNS)}) "
        f"ON {SUBSCRIBERS} TO {BOT}"
    )
    op.execute(f"GRANT SELECT, INSERT ON {KNOWN_CHATS} TO {BOT}")
    op.execute(f"GRANT UPDATE (username, seen_at) ON {KNOWN_CHATS} TO {BOT}")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f(f"ix_{KNOWN_CHATS}_username"), table_name=KNOWN_CHATS)
    op.drop_table(KNOWN_CHATS)

    op.drop_constraint(
        op.f(f"uq_{SUBSCRIBERS}_chat_id"), SUBSCRIBERS, type_="unique"
    )
    for column in (
        "expired_notified_at",
        "last_day_notified_at",
        "revoked_at",
        "expires_at",
        "added_at",
        "username",
        "chat_id",
    ):
        op.drop_column(SUBSCRIBERS, column)
    op.alter_column(
        SUBSCRIBERS,
        "started_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
    )
