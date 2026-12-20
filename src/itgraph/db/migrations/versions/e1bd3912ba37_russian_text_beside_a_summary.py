"""russian text beside a summary

Revision ID: e1bd3912ba37
Revises: 5b3fa6fcead1
Create Date: 2026-12-20 20:30:00.000000

``yt_video_summaries`` gains ``text_ru``: the same summary in Russian,
written by the request that wrote the English one, for readers who write
in Russian — the radar's subscribers and the Russian topic of the alert
chat. A summary made from an English track has it where the model gave
it; one made from a Russian track has none, being in Russian already. It
is shown and is not embedded: the vector is made from ``text``, the
summary in the language of the track, as before.

Null for every row at this revision. A video is summarized again only
when its track or the configured model changes, and the operator decided
not to ask again for the summaries stored before it: those are quoted in
English, as they were.

**The grant.** The bot's ``SELECT`` on the table is a list of columns —
the video's id, the summary's text and when it was stored — and gains
this one, since an alert quotes the Russian text where one is stored.
The reader selects the table whole and takes the column with it.

The downgrade revokes first — the revoke names a column, which has to
still be there for it to name — and then drops the column, and every
Russian text stored with it: derived, and made again only where a video
is summarized again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e1bd3912ba37"
down_revision: str | Sequence[str] | None = "5b3fa6fcead1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

BOT = "itgraph_bot"
TABLE = "yt_video_summaries"
COLUMN = "text_ru"


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(TABLE, sa.Column(COLUMN, sa.Text(), nullable=True))
    op.execute(f"GRANT SELECT ({COLUMN}) ON {TABLE} TO {BOT}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"REVOKE SELECT ({COLUMN}) ON {TABLE} FROM {BOT}")
    op.drop_column(TABLE, COLUMN)
