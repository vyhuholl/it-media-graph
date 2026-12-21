"""a vector of the russian text beside a summary

Revision ID: 27b5e07ca47b
Revises: 0ef99ba7f0a4
Create Date: 2026-12-21 01:20:24.873706

Since the release that asks for a Russian text beside an English summary,
2026-12-20, ``text_ru`` has been stored for readers alone — quoted by the
topic radar's messages and by the Russian topic of the alert chat — and
never embedded: the search and the radar read ``text`` alone. A Russian
query finds an English text less well than a Russian one. Measured on
production on 2026-12-20 over 81 videos holding both texts: against a
Russian query the vector of the Russian text scores 0.038 above the
English summary's, the same for a query's best videos as for the rest.

``vec_ru`` is that vector, so that `itgraph search` ranks a video by the
best of its four vectors. The embedding job makes it — a due summary
whole, both vectors under the row's one model key and one moment — and
`embed/search.py` reads it; nothing else does. The radar compares by
``vec``, the summary in the language of the track, and its spec names
``vec_ru`` among the vectors it never compares.

**No grant.** The bot's ``SELECT`` on the table is a list of columns —
the video's id, the two texts and the moment — and names no vector. The
reader selects the table whole and takes the column with it.

**Null for every row at this revision.** The embedding job's first run
after the deploy embeds whole every summary that has a Russian text: the
ones stored since 2026-12-20. The 11,079 summaries of English tracks
stored before that release have no Russian text and never get a second
vector — the operator decided not to translate them.

The downgrade drops the column, and every Russian vector with it:
derived, and made again by the embedding job's next run.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "27b5e07ca47b"
down_revision: str | Sequence[str] | None = "0ef99ba7f0a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "yt_video_summaries"
COLUMN = "vec_ru"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(TABLE, sa.Column(COLUMN, sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column(TABLE, COLUMN)
