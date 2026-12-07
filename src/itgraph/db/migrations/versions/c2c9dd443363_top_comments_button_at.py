"""top comments button at

Revision ID: c2c9dd443363
Revises: b73148982163
Create Date: 2026-12-07 15:35:01.823389

``comments_sent_at`` on both alert queues is renamed ``comments_button_at``.
It was the moment the bot answered an alert with a message of its post's
or video's top comments; that message is gone — the top is had by a press
on a button the bot puts under the alert's message, without sending
anything — and the column now says when that button was put.

A rename and nothing else. The values stay: an alert the old pass answered
keeps its mark, so no button is put under a message whose top already
stands under it.

The column-level ``UPDATE`` the bot holds on ``yt_alerts`` names the
column. Postgres keeps a column's privileges through a rename, and the
role's tests say so.

The downgrade renames it back.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c2c9dd443363"
down_revision: str | Sequence[str] | None = "b73148982163"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QUEUES = ("tg_alerts", "yt_alerts")
SENT = "comments_sent_at"
BUTTON = "comments_button_at"


def upgrade() -> None:
    """Upgrade schema."""
    for table in QUEUES:
        op.alter_column(table, SENT, new_column_name=BUTTON)


def downgrade() -> None:
    """Downgrade schema."""
    for table in QUEUES:
        op.alter_column(table, BUTTON, new_column_name=SENT)
