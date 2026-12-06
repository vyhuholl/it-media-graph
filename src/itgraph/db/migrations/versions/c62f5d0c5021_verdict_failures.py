"""verdict failures

Revision ID: c62f5d0c5021
Revises: 7be1c4d2a9f0
Create Date: 2026-12-06 04:00:00.000000

``verdict_failures`` on ``yt_subtitle_reads`` counts the times the pass
could not say which of a video's generated tracks is the video's own.
From the second the video is shelved: asked again only at the second
age, after everything else due, and no run ends on it.

``failures`` goes on counting every failure that is not YouTube's
answer, these among them: it is what puts a video that has failed once
after those that have not.

Nothing is backfilled. A stored failure does not say of which kind it
was — a row keeps one last attempt, not one a failure — so the count
starts from what the next runs see.

**The grants.** None is written: the reader holds ``SELECT`` on the
table, and a column added to a table is the table's.

The downgrade drops the column. Nothing else uses it: no index, no
constraint, no grant.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c62f5d0c5021"
down_revision: str | Sequence[str] | None = "7be1c4d2a9f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "yt_subtitle_reads",
        sa.Column(
            "verdict_failures",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("yt_subtitle_reads", "verdict_failures")
