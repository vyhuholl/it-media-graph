"""hot topics opt out

Revision ID: f8d798e1e5c6
Revises: a7c3e91b42d0
Create Date: 2027-01-01 01:44:07.100471

A subscriber can turn the hot-topic alerts off from the reply keyboard
and keep the rest of the subscription: unlimited search and MCP. The
choice is a stamp of its own, ``bot_subscribers.hot_topics_off_at``,
null while the alerts are on. It is not ``stopped_at``, which records
that Telegram said the chat blocked the bot, so the admin reads the two
apart and the last-day and expiry notices still reach a subscriber who
turned the alerts off.

The column is nullable with no default, so no row is rewritten: every
subscriber starts with the alerts on, as they had them. Both
``start_subscriber`` and ``grant_subscription`` leave it alone, so the
choice survives ``/start`` and a subscription granted again.

**The grants.** ``itgraph_bot`` may update the new column, as it updates
the row's other lifecycle columns. Its ``SELECT`` on the table is
table-level and the radar Job connects as ``itgraph_bot`` too, so the
predicate that leaves opted-out subscribers out needs no grant;
``itgraph_mcp``'s column-level ``SELECT`` names three other columns and
MCP access does not depend on this one.

**The downgrade** drops the column and with it every subscriber's
choice, and narrows the update grant back.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f8d798e1e5c6"
down_revision: str | Sequence[str] | None = "a7c3e91b42d0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"
SUBSCRIBERS = "bot_subscribers"
COLUMN = "hot_topics_off_at"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        SUBSCRIBERS,
        sa.Column(COLUMN, sa.DateTime(timezone=True), nullable=True),
    )
    op.execute(f"GRANT UPDATE ({COLUMN}) ON {SUBSCRIBERS} TO {BOT}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"REVOKE UPDATE ({COLUMN}) ON {SUBSCRIBERS} FROM {BOT}")
    op.drop_column(SUBSCRIBERS, COLUMN)
