"""The revision that reads again the tracks kept in a wrong language, on a database the migrations built.

A database of each test's own, brought to the revision before it and
sown by the test with tracks as the pass stored them: the wrong ones —
generated, and in a language the video does not speak — beside the right
ones. The revision is then what a deploy runs, once: what the mended pass
stores after it is not a later deploy's to touch.
"""

import asyncio
from collections.abc import Callable

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy.engine import URL
from ytfakes import channel_id, video_id

BEFORE = "42739126aec3"
REVISION = "f9276034de5d"

# Small and patterned: channel 1, videos 1 to 6.
CHANNEL = channel_id(1)

# Written for the test: no real subtitle's text.
LINE = '[{"start": 0, "duration": 1500, "text": "An invented line."}]'

# What was stored before the revision, by video number, language and kind.
WRONG_ARABIC = (1, "ar", "asr")
WRONG_BENGALI = (2, "bn", "asr")
ENGLISH = (3, "en-US", "asr")
RUSSIAN = (4, "ru", "asr")
BY_HAND = (5, "iw", "manual")


def _stored(number: int, language: str, kind: str) -> str:
    """A video with a track and its readings, as the pass writes them for
    a video read at both ages."""
    video = video_id(number)
    return f"""
INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{video}', '{{"snippet": {{"channelId": "{CHANNEL}"}}}}', now(), now(), 'count');
INSERT INTO yt_raw_subtitles (video_id, language, kind, lines, fetched_at)
VALUES ('{video}', '{language}', '{kind}', '{LINE}', now());
INSERT INTO yt_subtitle_reads (video_id, first_read_at, first_outcome, second_read_at, second_outcome)
VALUES ('{video}', now(), 'found', now(), 'found');
"""


def _stored_ids(url: URL, table: str) -> object:
    return asyncio.run(
        scalar_at(
            url,
            f"SELECT string_agg(video_id, ',' ORDER BY video_id) FROM {table}",
        )
    )


@pytest.fixture
def migrated(migrated_database: Callable[..., URL]) -> URL:
    """A database of the test's own, at the revision before the one under
    test — so that this one is what the upgrade runs — and no later one:
    the next revision keeps English and Russian only, by hand or not. The
    tests may come in any order, and each sows what it reads."""
    return migrated_database("subtitles_reread", to=BEFORE, own=True)


def test_the_wrong_tracks_go_once_and_what_comes_after_stays(
    migrated: URL,
) -> None:
    asyncio.run(
        run_as(
            migrated,
            "".join(
                _stored(*row)
                for row in (
                    WRONG_ARABIC,
                    WRONG_BENGALI,
                    ENGLISH,
                    RUSSIAN,
                    BY_HAND,
                )
            ),
        )
    )
    assert (
        asyncio.run(
            scalar_at(migrated, "SELECT count(*) FROM yt_raw_subtitles")
        )
        == 5
    )

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr

    # The generated tracks outside English and Russian are gone with their
    # readings; `en-US` is English, and a track by hand stays whatever its language.
    kept = f"{video_id(3)},{video_id(4)},{video_id(5)}"
    assert _stored_ids(migrated, "yt_raw_subtitles") == kept
    assert _stored_ids(migrated, "yt_subtitle_reads") == kept
    # The videos themselves stay: the pass reads them again.
    assert (
        asyncio.run(scalar_at(migrated, "SELECT count(*) FROM yt_raw_videos"))
        == 5
    )

    # What the mended pass stores afterwards — a generated track in German,
    # rightly — is not a later deploy's to touch.
    asyncio.run(run_as(migrated, _stored(6, "de", "asr")))
    later = alembic(migrated, "upgrade", REVISION)
    assert later.returncode == 0, later.stdout + later.stderr
    assert "Running upgrade" not in later.stdout + later.stderr
    assert (
        _stored_ids(migrated, "yt_raw_subtitles") == kept + f",{video_id(6)}"
    )
    assert (
        _stored_ids(migrated, "yt_subtitle_reads") == kept + f",{video_id(6)}"
    )


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    assert (
        asyncio.run(
            scalar_at(migrated, "SELECT version_num FROM alembic_version")
        )
        == REVISION
    )
