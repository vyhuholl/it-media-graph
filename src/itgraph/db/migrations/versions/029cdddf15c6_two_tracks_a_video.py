"""two tracks a video

Revision ID: 029cdddf15c6
Revises: f9276034de5d
Create Date: 2026-12-02 20:45:00.000000

One track a video, in the video's own language, became two: the English
one for every video, and where the video is Russian the Russian original
beside it. The English track of a video that does not speak English is
either the captions of YouTube's English dub or YouTube's translation of
the video's own track, so ``kind`` gains ``dub`` and ``translation``; the
key of ``yt_raw_subtitles`` gains ``lang``, to tell one of a video's
tracks from the other; and what the old rule left is put right once, in
this order:

1. Every track in a language that is neither English nor Russian goes,
   with its video's readings — the rule of ``f9276034de5d`` once more, now
   that nothing in another language is kept.
2. ``lang`` is added, filled from each row's primary subtag — English or
   Russian for every row that remains — and made part of the key.
3. The English tracks the old pass recorded as generated on videos of
   Russian channels are marked as what they are, a dub's captions: on a
   Russian video, a generated track in English could only be that, and no
   video holds another track, the key having been one row a video. Where
   the inference is wrong — a video that speaks English on a Russian
   channel — the re-read replaces the row with the original's own, the
   better kind.
4. The readings of every stored video that lacks a track the rule asks
   for are deleted, so that the pass reads the video again at once: the
   listing, and the missing track. A video recorded as unplayable is left
   alone, so that a skip by hand stays; one with no track is left alone
   too — nothing was had for it, and its second age asks again.

**The kinds are added in an autocommit block, and not in a revision of
their own** as ``eccc180aac8e`` adds its values. That pattern holds where
the next revision does not use the value: Alembic runs a whole
``upgrade head`` in one transaction here, and Postgres will not let a
value be used until the transaction that added it has committed. Step 3
writes ``dub``, and in one transaction Postgres refuses it — "unsafe use
of new value ... New enum values must be committed before they can be
used". The block commits the two ``ADD VALUE`` s before the rest runs, and
``IF NOT EXISTS`` makes a re-run after a half-applied upgrade a no-op.

**Once, and only once.** Step 4 matches a video only while it lacks a
track and holds a reading, and the pass gives it both; a later
``upgrade head`` finds nothing to delete or mark. The count is whatever
the upgrade finds: 595 videos on the evening of 2026-12-02, growing while
the pass ran under the old rule, at about 1.9 MB each to read again. A
database restored from a dump older than this release meets the revision
again, and every track in it was kept by the old rule.

**The downgrade** returns one row a video — the Russian track goes where
an English one stays — marks ``dub`` and ``translation`` as ``asr``, what
the old pass wrote for a generated track, and drops ``lang`` with its type
and the key of two. The kinds' values stay: Postgres has no ``DROP VALUE``.

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "029cdddf15c6"
down_revision: str | Sequence[str] | None = "f9276034de5d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

LANG = "yt_subtitle_lang"
TABLE = "yt_raw_subtitles"
KEY = "pk_yt_raw_subtitles"

# A language's primary subtag decides: `en-US` is English.
_ANOTHER_LANGUAGE = "split_part(language, '-', 1) NOT IN ('en', 'ru')"

# The English tracks the old pass recorded as generated on videos of
# Russian channels. No video holds another track: the key was one row a
# video.
_DUB_CAPTIONS = """
UPDATE yt_raw_subtitles AS english
SET kind = 'dub'
WHERE english.lang = 'en' AND english.kind = 'asr'
  AND EXISTS (
      SELECT 1 FROM yt_raw_videos AS video
      JOIN yt_channels AS channel ON channel.channel_id = video.channel_id
      WHERE video.video_id = english.video_id AND channel.lang = 'ru'
  )
"""

# The readings of every stored video that lacks a track the rule asks for:
# English; and Russian too, where the channel speaks Russian or a Russian
# track is stored. A video recorded as unplayable keeps its readings.
_INCOMPLETE = """
WITH per_video AS (
    SELECT track.video_id,
           bool_or(track.lang = 'en') AS has_english,
           bool_or(track.lang = 'ru') AS has_russian
    FROM yt_raw_subtitles AS track
    GROUP BY track.video_id
),
incomplete AS (
    SELECT per_video.video_id
    FROM per_video
    LEFT JOIN yt_raw_videos AS video ON video.video_id = per_video.video_id
    LEFT JOIN yt_channels AS channel ON channel.channel_id = video.channel_id
    WHERE NOT (
        has_english
        AND (has_russian OR channel.lang IS DISTINCT FROM 'ru')
    )
)
DELETE FROM yt_subtitle_reads
WHERE video_id IN (SELECT video_id FROM incomplete)
  AND first_outcome IS DISTINCT FROM 'unreadable'
  AND second_outcome IS DISTINCT FROM 'unreadable'
"""


def upgrade() -> None:
    """Upgrade schema, and what the old rule left.

    The kinds first, committed before the value is written.
    """
    with op.get_context().autocommit_block():
        op.execute("ALTER TYPE yt_subtitle_kind ADD VALUE IF NOT EXISTS 'dub'")
        op.execute(
            "ALTER TYPE yt_subtitle_kind ADD VALUE IF NOT EXISTS 'translation'"
        )

    # 1. Tracks in another language, and their videos' readings.
    op.execute(
        "DELETE FROM yt_subtitle_reads WHERE video_id IN "
        f"(SELECT video_id FROM {TABLE} WHERE {_ANOTHER_LANGUAGE})"
    )
    op.execute(f"DELETE FROM {TABLE} WHERE {_ANOTHER_LANGUAGE}")

    # 2. `lang`, and the key of two.
    postgresql.ENUM("en", "ru", name=LANG).create(
        op.get_bind(), checkfirst=True
    )
    op.add_column(
        TABLE,
        sa.Column(
            "lang",
            postgresql.ENUM("en", "ru", name=LANG, create_type=False),
            nullable=True,
        ),
    )
    op.execute(
        f"UPDATE {TABLE} SET lang = split_part(language, '-', 1)::{LANG}"
    )
    op.alter_column(TABLE, "lang", nullable=False)
    op.drop_constraint(KEY, TABLE, type_="primary")
    op.create_primary_key(KEY, TABLE, ["video_id", "lang"])

    # 3. Dub captions, marked.
    op.execute(_DUB_CAPTIONS)
    # 4. The readings of the videos that lack a track.
    op.execute(_INCOMPLETE)


def downgrade() -> None:
    """Downgrade schema: one row a video again, as it was kept before."""
    op.execute(
        f"DELETE FROM {TABLE} AS russian USING {TABLE} AS english "
        "WHERE english.video_id = russian.video_id "
        "AND english.lang = 'en' AND russian.lang = 'ru'"
    )
    op.execute(
        f"UPDATE {TABLE} SET kind = 'asr' WHERE kind IN ('dub', 'translation')"
    )
    op.drop_constraint(KEY, TABLE, type_="primary")
    op.create_primary_key(KEY, TABLE, ["video_id"])
    op.drop_column(TABLE, "lang")
    postgresql.ENUM(name=LANG).drop(op.get_bind(), checkfirst=True)
