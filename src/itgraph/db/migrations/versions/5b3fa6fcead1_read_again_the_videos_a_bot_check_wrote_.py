"""read again the videos a bot check wrote off

Revision ID: 5b3fa6fcead1
Revises: d3ac9bab8d62
Create Date: 2026-12-20 09:11:33.560245

From the release the subtitles pass first ran in production,
2026-11-29, to the one this revision ships in, the pass read YouTube's
bot check as a refusal. Its phrase was written in the pass with the
keyboard's apostrophe, and YouTube writes its own: no answer that said
the caller is a bot was one, and each was recorded as a video YouTube
will not serve — never asked for again. The rule of three channels
refused in a row ended a run at last, two hours and eight minutes after
the first. In all, 51 videos were written off between 2026-12-04 and
2026-12-18: 23 at their first reading, 27 at their second with a track
stored, and one from the urgent queue.

**This revision gives each of them back to the pass, as it stood before
the refusal.** A reading is written in one moment, and a video written
off is asked for no more: so every reading at the row's last attempt is
the bot check's. Where that is every reading on the row and nothing has
failed before it, the row goes, and the pass reads the video as one never
read — at its first age, and at its second where it is old enough. Where
a reading of before is on the row, or a failure is counted, the bot
check's readings come off and the reason with them, and the rest stays: a
track stored stays, and the second reading comes round again.
``last_attempt_at`` stays as it is: YouTube was asked for the video then,
and that is what it records. A video the urgent queue had read is not
queued again — its first age reads it — and the radar, which queues a
video once, judged that one by its title meanwhile.

**Once, and only once.** Alembic records the revision in
``alembic_version``, and a later ``upgrade head`` — the command the role
runs at a deploy — applies nothing it finds there: from the release this
revision ships in, a bot check ends a run and writes nothing off, and a
reason stored with a refusal is YouTube's for a video it will not serve.

**The downgrade does nothing:** what a video gets back it gets from the
pass reading it again, and nothing else needs it. The dump taken before
an upgrade still holds what was written off.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5b3fa6fcead1"
down_revision: str | Sequence[str] | None = "d3ac9bab8d62"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# What the pass stored with a bot check it read as a refusal: YouTube's
# phrase, with whichever apostrophe wrote it. And on a row whose last
# attempt wrote a reading — that reading is the bot check's.
REFUSED = (
    "reason ~ 'confirm you[''’]re not a bot' AND ("
    "first_read_at = last_attempt_at OR second_read_at = last_attempt_at "
    "OR urgent_read_at = last_attempt_at)"
)


def upgrade() -> None:
    # Never read, and nothing failed before it — every reading on the row
    # is the bot check's: the row goes, and the pass reads the video as
    # one never read.
    op.execute(
        "DELETE FROM yt_subtitle_reads WHERE "
        f"{REFUSED} AND failures = 0 AND verdict_failures = 0 AND "
        "(first_read_at IS NULL OR first_read_at = last_attempt_at) AND "
        "(second_read_at IS NULL OR second_read_at = last_attempt_at) AND "
        "(urgent_read_at IS NULL OR urgent_read_at = last_attempt_at)"
    )
    # A reading of before is on the row, or a failure is counted: the bot
    # check's readings come off, and the reason with them.
    op.execute(
        "UPDATE yt_subtitle_reads SET "
        "first_read_at = NULLIF(first_read_at, last_attempt_at), "
        "first_outcome = CASE WHEN first_read_at = last_attempt_at "
        "THEN NULL ELSE first_outcome END, "
        "second_read_at = NULLIF(second_read_at, last_attempt_at), "
        "second_outcome = CASE WHEN second_read_at = last_attempt_at "
        "THEN NULL ELSE second_outcome END, "
        "urgent_read_at = NULLIF(urgent_read_at, last_attempt_at), "
        "urgent_outcome = CASE WHEN urgent_read_at = last_attempt_at "
        "THEN NULL ELSE urgent_outcome END, "
        f"reason = NULL WHERE {REFUSED}"
    )


def downgrade() -> None:
    """Nothing: see above."""
