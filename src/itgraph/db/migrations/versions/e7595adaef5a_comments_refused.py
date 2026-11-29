"""comments refused

Revision ID: e7595adaef5a
Revises: d7378f61c3c4
Create Date: 2026-11-29 14:06:50.020247

``yt_refresh_runs`` gains ``comments_refused``: how many videos of a
refresh's comments step YouTube would not give the threads of. The
reference lists that answer as a 403 of its own, ``forbidden``, beside
``commentsDisabled``; the step knew the second and stopped on the first,
and the first production run — 2026-11-29, a members-only video at the
head of the list — ended there, with 39,040 videos behind it and none
read. The step now records such a video as an empty reading and goes on,
and the count says how many were missed, as ``comments_due`` and
``comments_read`` say how many were due and read.

The exporter reads a run's end and its outcome, and none of its counts —
these two included. No grant changes.

The downgrade drops the count and nothing else.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e7595adaef5a"
down_revision: str | Sequence[str] | None = "d7378f61c3c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "yt_refresh_runs",
        sa.Column(
            "comments_refused",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("yt_refresh_runs", "comments_refused")
