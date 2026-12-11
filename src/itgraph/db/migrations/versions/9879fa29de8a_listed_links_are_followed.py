"""listed links are followed

Revision ID: 9879fa29de8a
Revises: 345747f7e572
Create Date: 2026-12-11 23:03:08.842534

A link a YouTube channel wrote — among the links its page lists or in
its description — that names a Telegram channel the inventory does not
hold is followed as far as a candidate, and the link signal reads the
listed links. Four things.

**The link sources.** ``tg_pending_link_sources``: a pending username and
the YouTube channel whose link parked it, the two a primary key — a pair
set, for the idempotence the mention sources are one. The foreign key
onto ``tg_pending_mentions`` is that table's own reason: the row goes
when the name resolves, and a rebuild empties the table with the queue.
The one onto ``yt_channels`` takes the row with a channel that leaves the
inventory. What a row buys is the order: a name with a link source is
resolved before any that is mentioned alone.

**The discovery source.** ``youtube_link`` of ``tg_discovery_source``: a
channel created by the resolution of a linked name is created under it.
The block commits the value before the rest runs, as ``029cdddf15c6``
commits its kinds.

**The evidence.** ``youtube_link_place`` of ``affiliation_candidates``:
where the YouTube channel's link was — its description, the links its
page lists, or both — null where its side named no Telegram channel.
Nothing is backfilled. A pair measured before this revision keeps its
direction with a null place, as it was computed, and the first detection
run after the upgrade measures the pairs it proposes again. The bot reads
the column, by column as it reads the rest of a pair (``d15ebddfc7d6``):
a card says where the link was.

**The shelf.** ``yt_channel_link_failures``: a channel whose page the
reader could not read, how many runs ended failed on it and what the
last one said. Empty: a failure alone writes a row, and a row with no
failure behind it is refused.

**The grants.** The bot's one column. The two tables are the owner's,
through its default privileges, and nothing else reads them.

**The downgrade** drops the two tables, and the column with its grant and
its enum type. A value cannot be taken out of an enum, so
``youtube_link`` stays in ``tg_discovery_source``; a record created under
it is put under ``mention`` first — the source of a name a lookup
resolved — because a release from before this revision cannot read a row
that carries the value.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "9879fa29de8a"
down_revision: str | Sequence[str] | None = "345747f7e572"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"
CANDIDATES = "affiliation_candidates"
PLACE = "affiliation_link_place"
PLACES = ("description", "listed", "both")


def upgrade() -> None:
    """Upgrade schema, and the source committed before the rest runs."""
    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE tg_discovery_source ADD VALUE IF NOT EXISTS "
            "'youtube_link'"
        )

    op.create_table(
        "tg_pending_link_sources",
        sa.Column("username", sa.Text(), nullable=False),
        sa.Column("yt_channel_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["username"],
            ["tg_pending_mentions.username"],
            name=op.f(
                "fk_tg_pending_link_sources_username_tg_pending_mentions"
            ),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["yt_channel_id"],
            ["yt_channels.channel_id"],
            name=op.f("fk_tg_pending_link_sources_yt_channel_id_yt_channels"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "username",
            "yt_channel_id",
            name=op.f("pk_tg_pending_link_sources"),
        ),
    )
    op.create_table(
        "yt_channel_link_failures",
        sa.Column("channel_id", sa.Text(), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column(
            "last_attempt_at", sa.DateTime(timezone=True), nullable=False
        ),
        sa.Column("last_error", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "attempts >= 1", name=op.f("ck_yt_channel_link_failures_counted")
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["yt_channels.channel_id"],
            name=op.f("fk_yt_channel_link_failures_channel_id_yt_channels"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "channel_id", name=op.f("pk_yt_channel_link_failures")
        ),
    )
    postgresql.ENUM(*PLACES, name=PLACE).create(op.get_bind(), checkfirst=True)
    op.add_column(
        CANDIDATES,
        sa.Column(
            "youtube_link_place",
            postgresql.ENUM(*PLACES, name=PLACE, create_type=False),
            nullable=True,
        ),
    )
    op.execute(f"GRANT SELECT (youtube_link_place) ON {CANDIDATES} TO {BOT}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(
        "UPDATE tg_channels SET discovered_via = 'mention' "
        "WHERE discovered_via = 'youtube_link'"
    )
    op.execute(
        f"REVOKE SELECT (youtube_link_place) ON {CANDIDATES} FROM {BOT}"
    )
    op.drop_column(CANDIDATES, "youtube_link_place")
    postgresql.ENUM(name=PLACE).drop(op.get_bind(), checkfirst=True)
    op.drop_table("yt_channel_link_failures")
    op.drop_table("tg_pending_link_sources")
