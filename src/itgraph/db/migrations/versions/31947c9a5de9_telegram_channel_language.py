"""telegram channel language

Revision ID: 31947c9a5de9
Revises: 27b5e07ca47b
Create Date: 2026-12-21 07:21:04.760977

``tg_channels`` gains ``lang``: the language a channel writes in, ``en``
or ``ru``, worked out from its stored post texts alone and from nothing
else — by the rule the topic radar counted on the fly before this column:
``ru`` where at least half of a channel's stored texts that have text
hold a Cyrillic letter, ``en`` where fewer do. A channel with no stored
text has none. ``itgraph search`` ranks within a language by it,
``itgraph tg channels`` shows it, and the radar reads it.

**Written here, for every channel.** The statement is the one
``label_channels`` in ``db/tg_channels.py`` runs at the start of each
night's embedding job — this is its first run, in a revision's own words,
since a revision imports no application code. It is a requirement and not
a convenience: the radar's verdict is final and an empty comparison set
passes every candidate, so a radar reading no label would pass each
candidate it judged until the first nightly run.

**The grants.** The reader and the bot select the table whole, and the
column comes with it: nothing is granted here.

**The downgrade** drops the column with every label in it, and the type.
Both are derived, and the next upgrade makes them again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "31947c9a5de9"
down_revision: str | Sequence[str] | None = "27b5e07ca47b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "tg_channels"
COLUMN = "lang"
LANG = "tg_channel_lang"

# What counts as a Cyrillic letter: the two alphabets' ranges, and ё/Ё,
# which sit outside them — the rule's own, `CYRILLIC` in `db/tg_channels.py`.
CYRILLIC = "[А-Яа-яЁё]"

LABEL = f"""
UPDATE tg_channels AS c
   SET lang = counted.lang
  FROM (SELECT m.channel_id,
               CASE WHEN count(*) FILTER (
                         WHERE m.payload ->> 'message' ~ '{CYRILLIC}'
                    ) * 2 >= count(*)
                    THEN 'ru' ELSE 'en' END::{LANG} AS lang
          FROM tg_raw_messages m
         WHERE COALESCE(m.payload ->> 'message', '') <> ''
         GROUP BY m.channel_id) AS counted
 WHERE c.tg_id = counted.channel_id
"""


def upgrade() -> None:
    """Upgrade schema."""
    postgresql.ENUM("en", "ru", name=LANG).create(
        op.get_bind(), checkfirst=True
    )
    op.add_column(
        TABLE,
        sa.Column(
            COLUMN,
            postgresql.ENUM("en", "ru", name=LANG, create_type=False),
            nullable=True,
        ),
    )
    op.execute(LABEL)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column(TABLE, COLUMN)
    postgresql.ENUM(name=LANG).drop(op.get_bind(), checkfirst=True)
