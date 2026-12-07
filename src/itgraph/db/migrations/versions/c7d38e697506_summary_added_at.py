"""summary added at

Revision ID: c7d38e697506
Revises: c2c9dd443363
Create Date: 2026-12-07 19:57:56.693895

``yt_alerts`` gains ``summary_added_at``: when the bot wrote a summary of
the video into the message that carried the alert — or gave up, the chat
no longer holding the message. A summary is almost never stored by the
time an alert is sent: a track is first read 48 hours after publication
and the summaries pass then works through its queue. Where one is stored
afterwards, the bot edits the alert's message as its poll comes round,
sending nothing, and marks the alert so that it is edited once — a
summary made again is not written in.

Null for every alert, and never cleared. YouTube's queue alone: a post
has no summary.

**The grants.** The bot's ``UPDATE`` on ``yt_alerts`` is a list of
columns, as every revision kept it, and gains this one. To tell an alert
that carried a summary from one that did not, the bot also reads when
each summary was stored: its ``SELECT`` on ``yt_video_summaries`` is a
list of columns too, which ``b73148982163`` made of the video's id and
the summary's text, and gains ``summarized_at``. The reader selects
``yt_alerts`` whole and takes the column with it; the exporter's grant is
a list of its own, which this revision leaves alone.

The downgrade revokes first — each revoke names a column, which has to
still be there for it to name — and then drops the one it added.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7d38e697506"
down_revision: str | Sequence[str] | None = "c2c9dd443363"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"
TABLE = "yt_alerts"
COLUMN = "summary_added_at"
SUMMARIES = "yt_video_summaries"
SUMMARIZED_AT = "summarized_at"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        TABLE, sa.Column(COLUMN, sa.DateTime(timezone=True), nullable=True)
    )
    op.execute(f"GRANT UPDATE ({COLUMN}) ON {TABLE} TO {BOT}")
    op.execute(f"GRANT SELECT ({SUMMARIZED_AT}) ON {SUMMARIES} TO {BOT}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"REVOKE SELECT ({SUMMARIZED_AT}) ON {SUMMARIES} FROM {BOT}")
    op.execute(f"REVOKE UPDATE ({COLUMN}) ON {TABLE} FROM {BOT}")
    op.drop_column(TABLE, COLUMN)
