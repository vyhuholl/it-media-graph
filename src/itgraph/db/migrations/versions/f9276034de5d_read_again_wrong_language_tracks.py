"""read again the tracks kept in a wrong language

Revision ID: f9276034de5d
Revises: 42739126aec3
Create Date: 2026-12-02 14:03:27.888522

From the release the subtitles pass first ran in production, 2026-11-29,
to the one this revision ships in, the pass kept the wrong track of a
video YouTube dubs automatically: such a video has a generated track for
every dubbed language, the engine listed a dub's before the original's,
and the pass took the first — Arabic, for most of the 1,448 tracks counted
on 2026-12-02, nearly all of them on English channels. From the release
this revision ships in, the pass tells the original's track by the video's
audio tracks, by YouTube's mark on the track, and where neither says, by
the channel's language (``yt/subtitles.py``, ``choose``).

**This revision deletes those rows once.** Every stored track that was
generated and speaks neither English nor Russian goes — the primary
subtag of its language decides, so ``en-US`` stays — and with it the
readings of its video, so that the pass reads the video again as one
never read: at its first age, and at its second where it is old enough.
Tracks written by hand stay: one was kept only where the generated
track's language was its own, which a dub's never was. The rule is the
operator's: nearly every seed channel speaks English or Russian, and a
few videos of the others read once more costs nothing.

**Once, and only once.** Alembic records the revision in
``alembic_version``, and a later ``upgrade head`` — the command the role
runs at a deploy — applies nothing it finds there: a track in German or
Hebrew that the mended pass stores afterwards is never touched. A
database restored from a dump older than this release meets the revision
again, and every generated track outside English and Russian in such a
dump was kept by the old rule.

**The downgrade does nothing:** what this deleted comes back as the pass
reads the videos again, and nothing else needs it. The dump taken before
an upgrade still holds it: the pre-migration tier, of which the five
newest are kept whatever their age.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f9276034de5d"
down_revision: str | Sequence[str] | None = "42739126aec3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The languages the operator's rule keeps, by the primary subtag.
KEPT = ("en", "ru")


def upgrade() -> None:
    wrong = "split_part(language, '-', 1) NOT IN ('en', 'ru')"
    # The readings first, found by the tracks they go with; then the tracks.
    op.execute(
        "DELETE FROM yt_subtitle_reads WHERE video_id IN "
        f"(SELECT video_id FROM yt_raw_subtitles WHERE kind = 'asr' AND {wrong})"
    )
    op.execute(f"DELETE FROM yt_raw_subtitles WHERE kind = 'asr' AND {wrong}")


def downgrade() -> None:
    """Nothing: see above."""
