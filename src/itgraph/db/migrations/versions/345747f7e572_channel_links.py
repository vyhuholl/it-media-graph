"""channel links

Revision ID: 345747f7e572
Revises: d15ebddfc7d6
Create Date: 2026-12-11 02:40:54.584508

The links a YouTube channel lists on its page — its Telegram, its chat,
its siblings — which the Data API does not carry. One table.

``yt_raw_channel_links`` holds a channel's reading as the site gave it:
each link's title and address in the page's order, or YouTube's reason
where it would not serve the page, and never both — the check
``reading`` says so. What a page cost in bytes is kept with it: the
reader's traffic is counted in the month's budget of the exit beside the
runs of the subtitles pass. A channel is read once; reading it again on
a schedule is what the measurement decides.

The key cascades from the channel, as a payload's does: a channel that
leaves the inventory takes its reading.

**The grants.** None. The reader takes the table through its default
privileges; the exporter reads nothing of it while the reader has no
schedule, and the bot nothing at all.

Nothing is backfilled: the reader reads what is due, by hand and under
a limit.

The downgrade drops the table. What it held were readings of pages —
links as YouTube listed them on a day — which are read again at the
cost of a request a channel.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "345747f7e572"
down_revision: str | Sequence[str] | None = "d15ebddfc7d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "yt_raw_channel_links",
        sa.Column("channel_id", sa.Text(), nullable=False),
        sa.Column(
            "links", postgresql.JSONB(astext_type=sa.Text()), nullable=True
        ),
        sa.Column("refused", sa.Text(), nullable=True),
        sa.Column("bytes", sa.BigInteger(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "num_nonnulls(links, refused) = 1",
            name=op.f("ck_yt_raw_channel_links_reading"),
        ),
        sa.ForeignKeyConstraint(
            ["channel_id"],
            ["yt_channels.channel_id"],
            name=op.f("fk_yt_raw_channel_links_channel_id_yt_channels"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "channel_id", name=op.f("pk_yt_raw_channel_links")
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("yt_raw_channel_links")
