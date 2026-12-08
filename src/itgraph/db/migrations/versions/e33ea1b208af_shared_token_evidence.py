"""shared token evidence

Revision ID: e33ea1b208af
Revises: 4486245a0bf3
Create Date: 2026-12-08 23:40:00.000000

The shared token signal reads a token from a channel's title as well as
from its username — its handle on YouTube — in one field, and proposes a
pair only by how much of the two names the token is. Three columns on
each candidates table say what it found, and one on each runs table
says under which minimum the run was gated.

**The evidence.** Beside `shared_token` and `shared_token_channels`:
`shared_token_field`, the name the token sat in, an enum of the
platform's own — `tg_token_field` (username, title) and `yt_token_field`
(title, handle), separate for the reason `d4a7f2e83c16` gives its three;
how many rare tokens the two names share there; and the recorded
token's coverage of each name, a share above 0 and at most 1. The
carrier count stays as what the cap admitted, and weighs nothing.

**The check** ties the three to the token: null together, never set
while `shared_token` is null, the count at least 1 and the coverage
above 0 and at most 1. Nothing is backfilled. A row measured before
this revision keeps its token and its carrier count with nulls in the
three — the values it was computed under stay as they were — which is
why the check asks nothing of a row that has a token alone. The first
detection run after the upgrade measures the pairs it proposes again.

**The runs.** `min_token_coverage`, nullable as `7a1e3c9d40b2` made the
named handle's parameters: a run recorded before the gate existed had
no such minimum, and a server default would claim it ran under one it
never saw.

**The grants.** The bot reads the three columns of each candidates
table, by column as it reads the rest of a pair (`4486245a0bf3`): a card
says which name the token sat in.

**The downgrade** drops the columns with their grants and the two enum
types, and takes back the runs' column. No decision column is touched
and no row is: a rollback costs one re-run of either `affiliates`,
whose older rule stores its own evidence over the pairs it still
proposes, and stores again the hidden pending pairs a run of the newer
rule had removed — none of them decided.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e33ea1b208af"
down_revision: str | Sequence[str] | None = "4486245a0bf3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"

# Each platform's candidates table with the enum of its field: which of a
# channel's two names a shared token sat in.
CANDIDATES = {
    "tg_affiliation_candidates": ("tg_token_field", ("username", "title")),
    "yt_affiliation_candidates": ("yt_token_field", ("title", "handle")),
}
RUNS = ("tg_affiliation_runs", "yt_affiliation_runs")
EVIDENCE = (
    "shared_token_field",
    "shared_token_shared",
    "shared_token_coverage",
)
CHECK = "shared_token_evidence"

# What the check holds. The models say the same (`SHARED_TOKEN_EVIDENCE`);
# said here too because a migration states the database at its revision,
# not what the module says today.
SHARED_TOKEN_EVIDENCE = (
    "(shared_token_field IS NULL) = (shared_token_shared IS NULL)"
    " AND (shared_token_field IS NULL) = (shared_token_coverage IS NULL)"
    " AND (shared_token_field IS NULL OR shared_token IS NOT NULL)"
    " AND (shared_token_shared IS NULL OR shared_token_shared >= 1)"
    " AND (shared_token_coverage IS NULL"
    " OR (shared_token_coverage > 0 AND shared_token_coverage <= 1))"
)


def upgrade() -> None:
    """Upgrade schema."""
    for table, (enum, values) in CANDIDATES.items():
        postgresql.ENUM(*values, name=enum).create(
            op.get_bind(), checkfirst=True
        )
        op.add_column(
            table,
            sa.Column(
                EVIDENCE[0],
                postgresql.ENUM(*values, name=enum, create_type=False),
                nullable=True,
            ),
        )
        op.add_column(
            table, sa.Column(EVIDENCE[1], sa.Integer(), nullable=True)
        )
        op.add_column(table, sa.Column(EVIDENCE[2], sa.Float(), nullable=True))
        op.create_check_constraint(CHECK, table, SHARED_TOKEN_EVIDENCE)
        op.execute(f"GRANT SELECT ({', '.join(EVIDENCE)}) ON {table} TO {BOT}")
    for table in RUNS:
        op.add_column(
            table, sa.Column("min_token_coverage", sa.Float(), nullable=True)
        )


def downgrade() -> None:
    """Downgrade schema."""
    for table in RUNS:
        op.drop_column(table, "min_token_coverage")
    for table, (enum, _values) in CANDIDATES.items():
        op.execute(
            f"REVOKE SELECT ({', '.join(EVIDENCE)}) ON {table} FROM {BOT}"
        )
        op.drop_constraint(op.f(f"ck_{table}_{CHECK}"), table, type_="check")
        for column in reversed(EVIDENCE):
            op.drop_column(table, column)
        postgresql.ENUM(name=enum).drop(op.get_bind(), checkfirst=True)
