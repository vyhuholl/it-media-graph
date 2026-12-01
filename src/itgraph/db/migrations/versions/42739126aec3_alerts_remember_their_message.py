"""alerts remember their message

Revision ID: 42739126aec3
Revises: e7595adaef5a
Create Date: 2026-11-29 21:36:01.190030

Both alert queues gain ``message_id`` and ``comments_sent_at``, the bot's
columns beside ``delivered_at``. Once the first comments reading of an
alerted post or video is in, the bot answers the alert with a message of
their top comments — and a reply needs the id of the message it answers,
which the Bot API gives a bot no way to read back. The bot writes it as it
marks an alert delivered: the id of the alert's own message, or of the
digest's part that carried it. ``comments_sent_at`` is when the alert was
so answered; a post or video with any alert carrying it is answered.

Null for every alert sent before this revision — which therefore gets no
follow-up — and for a fold, which is never sent.

**The grants.** The bot reads the comments it shows, the schedule and the
raw comments of either platform, and writes nothing in them. On
``yt_alerts`` its ``UPDATE`` is a list of columns, as every revision kept
it, and gains the two; on ``tg_alerts`` it is the table's already. The
reader takes the columns through its ``SELECT`` on the tables, and the
exporter's is a list of its own, which this revision leaves alone.

The downgrade drops the columns and revokes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "42739126aec3"
down_revision: str | Sequence[str] | None = "e7595adaef5a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"
QUEUES = ("tg_alerts", "yt_alerts")
COLUMNS = ("message_id", "comments_sent_at")
COMMENTS = (
    "tg_comment_threads",
    "tg_raw_comments",
    "yt_comment_reads",
    "yt_raw_comment_threads",
)


def upgrade() -> None:
    """Upgrade schema."""
    for table in QUEUES:
        op.add_column(
            table, sa.Column("message_id", sa.BigInteger(), nullable=True)
        )
        op.add_column(
            table,
            sa.Column(
                "comments_sent_at", sa.DateTime(timezone=True), nullable=True
            ),
        )
    for table in COMMENTS:
        op.execute(f"GRANT SELECT ON {table} TO {BOT}")
    op.execute(f"GRANT UPDATE ({', '.join(COLUMNS)}) ON yt_alerts TO {BOT}")


def downgrade() -> None:
    """Downgrade schema.

    The revokes come first: the one on ``yt_alerts`` names the columns,
    which have to still be there for it to name.
    """
    op.execute(f"REVOKE UPDATE ({', '.join(COLUMNS)}) ON yt_alerts FROM {BOT}")
    for table in COMMENTS:
        op.execute(f"REVOKE SELECT ON {table} FROM {BOT}")
    for table in QUEUES:
        op.drop_column(table, "comments_sent_at")
        op.drop_column(table, "message_id")
