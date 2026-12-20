"""part the answers stored in two languages

Revision ID: 0ef99ba7f0a4
Revises: e1bd3912ba37
Create Date: 2026-12-21 00:07:41.356491

From the release that asks for a Russian text beside an English summary,
2026-12-20, to the one this revision ships in, the pass parted an answer
at its divider lines alone. The model leaves the divider out of about a
third of its answers and writes the two texts one under the other: the
English summary, a blank line, the Russian. The pass stored the whole of
such an answer as the English summary, with no Russian text beside it.
So a reader was shown two languages as one summary, no vector of the
Russian text was ever to be made, and the vector of the summary was one
of two languages, which reads like a Russian one: against Russian posts
it is closer by 0.03 than the English summary's is, and the radar's
thresholds were measured on English summaries.

**This revision parts them.** Every summary from an English track that
has no Russian text beside it is cut where the pass now cuts an answer
with no divider — at the first blank line that parts a paragraph written
in Cyrillic from text before it written in Latin letters — and its
Russian is moved to ``text_ru``. The vector goes with the change: the
English text is another one now, and the embedding job embeds the row
again as it stands. A verdict the radar recorded on such a vector
meanwhile stays recorded: a verdict is never revised.

Only what the two-text release stored can match. Measured on production
on 2026-12-21: none of the 11,079 summaries stored before that release
holds both a blank line and a Cyrillic letter.

**The rule here is a frozen copy**, in PL/pgSQL, of what ``_parted`` in
``yt/summaries.py`` did when this revision was written. A migration must
not change what it does after it has run somewhere, while the pass's rule
may grow; a rule that grows needs a revision of its own for what is
already stored, and ``tests/test_yt_summaries_glued_migration.py`` holds
the copy equal to the pass's.

**Once, and only once.** Alembic records the revision in
``alembic_version``, and a later ``upgrade head`` — the command the role
runs at a deploy — applies nothing it finds there: from the release this
revision ships in, the pass parts such an answer itself.

**The downgrade does nothing:** the two texts are where the pass would
have put them, and the vector comes back from the next embedding run.
The dump taken before an upgrade still holds every answer as it was
stored.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0ef99ba7f0a4"
down_revision: str | Sequence[str] | None = "e1bd3912ba37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The letters a paragraph is judged by: the Latin alphabet, and the
# Russian one — `_LATIN` and `_CYRILLIC` in `yt/summaries.py`.
LATIN = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
CYRILLIC = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя"

# A copy of `_parted`: an answer in its two texts, or NULL where no blank
# line parts a paragraph in Cyrillic from text before it in Latin letters.
# The function lives for the connection that runs the revision.
PART_TWO_LANGUAGES = f"""
CREATE FUNCTION pg_temp.part_two_languages(answer text)
RETURNS text[]
LANGUAGE plpgsql IMMUTABLE AS
$$
DECLARE
    rest text := answer;
    blank text;
    cut_at integer;
    skipped integer := 0;
    head text;
    tail text;
    paragraph text;
    latin integer;
    cyrillic integer;
BEGIN
    LOOP
        blank := substring(rest from '\\n\\s*\\n');
        EXIT WHEN blank IS NULL;
        cut_at := position(blank in rest);
        tail := substr(rest, cut_at + length(blank));
        paragraph := (regexp_split_to_array(tail, '\\n\\s*\\n'))[1];
        latin := length(paragraph)
            - length(translate(paragraph, '{LATIN}', ''));
        cyrillic := length(paragraph)
            - length(translate(paragraph, '{CYRILLIC}', ''));
        IF cyrillic <= latin THEN
            skipped := skipped + cut_at - 1 + length(blank);
            rest := tail;
            CONTINUE;
        END IF;
        head := left(answer, skipped + cut_at - 1);
        latin := length(head) - length(translate(head, '{LATIN}', ''));
        cyrillic := length(head)
            - length(translate(head, '{CYRILLIC}', ''));
        IF latin <= cyrillic THEN
            RETURN NULL;
        END IF;
        RETURN ARRAY[
            btrim(head, U&'\\0009\\000A\\000D\\0020\\00A0'),
            btrim(tail, U&'\\0009\\000A\\000D\\0020\\00A0')
        ];
    END LOOP;
    RETURN NULL;
END
$$
"""

# Every summary of an English track with no Russian text beside it, parted
# where the copy parts it: the two texts in their columns, and no vector.
PART_THE_GLUED = """
UPDATE yt_video_summaries AS s
   SET text = parted[1],
       text_ru = parted[2],
       vec = NULL,
       model_key = NULL,
       embedded_at = NULL
  FROM (SELECT video_id, pg_temp.part_two_languages(text) AS parted
          FROM yt_video_summaries
         WHERE lang = 'en' AND text_ru IS NULL) AS p
 WHERE s.video_id = p.video_id
   AND p.parted IS NOT NULL
"""


def upgrade() -> None:
    """Part the summaries stored as two languages in one text."""
    op.execute(PART_TWO_LANGUAGES)
    op.execute(PART_THE_GLUED)


def downgrade() -> None:
    """Nothing: see above."""
