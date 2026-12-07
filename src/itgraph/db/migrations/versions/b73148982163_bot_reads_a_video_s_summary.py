"""bot reads a video's summary

Revision ID: b73148982163
Revises: 94747add27b8
Create Date: 2026-12-07 14:21:50.968108

A YouTube alert quotes the summary of its video where one is stored, read
at the moment the message is rendered as everything else in it is. The
bot's role is granted the reading of it: `94747add27b8` gave the role
nothing on `yt_video_summaries`, since nothing the bot rendered read the
table.

By column, and not the whole table as the bot's earlier ones were
granted: a row carries the summary's vector and its tokens beside its
text, and the bot has no use for them.

The downgrade takes the grant back. Nothing else moves: no table is
created or changed and nothing is backfilled, so there is nothing a dump
taken before this revision needs to hold.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b73148982163"
down_revision: str | Sequence[str] | None = "94747add27b8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

ROLE = "itgraph_bot"
TABLE = "yt_video_summaries"
# What an alert quotes: which video, and what was written of it.
COLUMNS = ("video_id", "text")


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(f"GRANT SELECT ({', '.join(COLUMNS)}) ON {TABLE} TO {ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"REVOKE SELECT ({', '.join(COLUMNS)}) ON {TABLE} FROM {ROLE}")
