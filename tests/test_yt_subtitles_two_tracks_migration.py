"""The revision that makes two tracks a video, on a database the migrations built.

A database of each test's own, brought to the revision before it. The
revision is then what a deploy runs, once, on tracks as the pass stored
them under the old rule — one track a video, in the video's own language;
and what the new pass stores after it is not a later deploy's to touch.
"""

import asyncio
from collections.abc import Callable

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy.engine import URL
from ytfakes import channel_id, video_id

BEFORE = "f9276034de5d"
REVISION = "029cdddf15c6"

# Small and patterned: channels 1 and 2, videos 1 to 10.
RUSSIAN = channel_id(1)
ENGLISH = channel_id(2)

# Written for the test: no real subtitle's text.
LINE = '[{"start": 0, "duration": 1500, "text": "An invented line."}]'


def _video(number: int, channel: str) -> str:
    return (
        "INSERT INTO yt_raw_videos"
        " (video_id, payload, fetched_at, discovered_at, discovered_via)"
        f" VALUES ('{video_id(number)}',"
        f' \'{{"snippet": {{"channelId": "{channel}"}}}}\','
        " now(), now(), 'count');"
    )


def _track(number: int, language: str, kind: str) -> str:
    """A track as the old pass stored it: one row a video, no ``lang``."""
    return (
        "INSERT INTO yt_raw_subtitles"
        " (video_id, language, kind, lines, fetched_at)"
        f" VALUES ('{video_id(number)}', '{language}', '{kind}',"
        f" '{LINE}', now());"
    )


def _read(number: int, *outcomes: str) -> str:
    """A reading at the first age for one outcome, and at both for two."""
    first, *second = outcomes
    columns = (
        "video_id, first_read_at, first_outcome, failures, last_attempt_at"
    )
    values = f"'{video_id(number)}', now(), '{first}', 0, now()"
    if second:
        columns += ", second_read_at, second_outcome"
        values += f", now(), '{second[0]}'"
    return f"INSERT INTO yt_subtitle_reads ({columns}) VALUES ({values});"


def _two_tracks(number: int) -> str:
    """What the new pass stores: the English track and the Russian one."""
    return (
        "INSERT INTO yt_raw_subtitles"
        " (video_id, lang, language, kind, lines, fetched_at)"
        f" VALUES ('{video_id(number)}', 'en', 'en', 'translation',"
        f" '{LINE}', now()),"
        f" ('{video_id(number)}', 'ru', 'ru', 'asr', '{LINE}', now());"
    )


CHANNELS = (
    "INSERT INTO yt_channels (channel_id, lang, discovered_via)"
    f" VALUES ('{RUSSIAN}', 'ru', 'manual'),"
    f" ('{ENGLISH}', 'en', 'manual');"
)

# What the old rule left, by video — one track a video, at most. On the
# Russian channel: a track in another language, read at both ages (1, 2);
# the English dub's captions recorded as generated, and a track by hand in
# English, both read at both ages (3, 4); a Russian track read at its
# first age (5); a Russian track whose video is recorded as unplayable (6).
# On the English channel: a video with its English track (7), one with a
# Russian track — the original's, whatever the reviewer marked the channel
# (8) — and one with no track (9).
SOWN = "".join(
    (
        CHANNELS,
        *(_video(number, RUSSIAN) for number in range(1, 7)),
        *(_video(number, ENGLISH) for number in range(7, 10)),
        _track(1, "iw", "manual"),
        _read(1, "found", "found"),
        _track(2, "es", "asr"),
        _read(2, "found", "found"),
        _track(3, "en", "asr"),
        _read(3, "found", "found"),
        _track(4, "en", "manual"),
        _read(4, "found", "found"),
        _track(5, "ru", "asr"),
        _read(5, "found"),
        _track(6, "ru", "asr"),
        _read(6, "unreadable"),
        _track(7, "en", "asr"),
        _read(7, "found"),
        _track(8, "ru", "asr"),
        _read(8, "found"),
        _read(9, "none"),
    )
)


def _tracks(url: URL) -> object:
    """Every stored track as ``video:lang:kind``, in order."""
    return asyncio.run(
        scalar_at(
            url,
            "SELECT coalesce(string_agg("
            "video_id || ':' || lang || ':' || kind, ',' ORDER BY video_id, lang"
            "), '') FROM yt_raw_subtitles",
        )
    )


def _kinds(url: URL) -> object:
    """Every stored track as ``video:kind``, in order."""
    return asyncio.run(
        scalar_at(
            url,
            "SELECT string_agg(video_id || ':' || kind, ',' ORDER BY video_id)"
            " FROM yt_raw_subtitles",
        )
    )


def _readings(url: URL) -> object:
    """The videos that hold a reading, in order."""
    return asyncio.run(
        scalar_at(
            url,
            "SELECT coalesce(string_agg(video_id, ',' ORDER BY video_id), '')"
            " FROM yt_subtitle_reads",
        )
    )


def _key(url: URL) -> object:
    return asyncio.run(
        scalar_at(
            url,
            "SELECT string_agg(column_name, ',' ORDER BY ordinal_position)"
            " FROM information_schema.key_column_usage"
            " WHERE constraint_name = 'pk_yt_raw_subtitles'",
        )
    )


def _columns(url: URL) -> object:
    return asyncio.run(
        scalar_at(
            url,
            "SELECT string_agg(column_name, ',' ORDER BY ordinal_position)"
            " FROM information_schema.columns WHERE table_name = 'yt_raw_subtitles'",
        )
    )


def _at(url: URL) -> object:
    return asyncio.run(
        scalar_at(url, "SELECT version_num FROM alembic_version")
    )


@pytest.fixture
def migrated(migrated_database: Callable[..., URL]) -> URL:
    """A database of the test's own, at the revision before the one under
    test — so that this one is what the upgrade runs: the kinds it adds
    and the rows that use them, in one upgrade — named, not `head`, since
    revisions follow it. The tests may come in any order, and each brings
    the database to where it starts."""
    return migrated_database("subtitles_two_tracks", to=BEFORE, own=True)


def _put_right(migrated: URL) -> None:
    """The revision run on what the old rule left, and what the new pass
    stored after it: what the way back starts from."""
    asyncio.run(run_as(migrated, SOWN))
    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    asyncio.run(
        run_as(
            migrated,
            _video(10, RUSSIAN) + _two_tracks(10) + _read(10, "found"),
        )
    )


def test_what_the_old_rule_left_is_put_right_once(migrated: URL) -> None:
    asyncio.run(run_as(migrated, SOWN))
    assert _columns(migrated) == "video_id,language,kind,lines,fetched_at"

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    assert _at(migrated) == REVISION

    kept = ",".join(
        (
            f"{video_id(3)}:en:dub",
            f"{video_id(4)}:en:manual",
            f"{video_id(5)}:ru:asr",
            f"{video_id(6)}:ru:asr",
            f"{video_id(7)}:en:asr",
            f"{video_id(8)}:ru:asr",
        )
    )
    # The tracks in another language are gone, and nothing else is: the
    # rest is kept, by which track it is — the Russian one on the English
    # channel too, as it is the original's — and the dub's captions the
    # old pass recorded as generated are marked as what they are.
    assert _tracks(migrated) == kept
    # The key is of two.
    assert _key(migrated) == "video_id,lang"
    # The readings of the videos that lack a track are gone — of one read
    # at both ages, never to be read again, as of one read once; of one
    # with its Russian track and no English, on either channel — so that
    # the pass reads them again. An unplayable video's stay, so that a
    # skip by hand stays; and so do a complete video's and one's with no
    # track.
    assert _readings(migrated) == ",".join(
        video_id(number) for number in (6, 7, 9)
    )

    # What the new pass stores afterwards is not a later deploy's to touch.
    asyncio.run(
        run_as(
            migrated,
            _video(10, RUSSIAN) + _two_tracks(10) + _read(10, "found"),
        )
    )
    stored = f"{kept},{video_id(10)}:en:translation,{video_id(10)}:ru:asr"
    assert _tracks(migrated) == stored
    later = alembic(migrated, "upgrade", REVISION)
    assert later.returncode == 0, later.stdout + later.stderr
    assert "Running upgrade" not in later.stdout + later.stderr
    assert _tracks(migrated) == stored
    assert _readings(migrated) == ",".join(
        video_id(number) for number in (6, 7, 9, 10)
    )


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    _put_right(migrated)

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr

    # One row a video again, as the old pass stored it: the Russian track
    # goes where an English one stays, and nothing is marked as a dub's
    # captions or a translation.
    assert _columns(migrated) == "video_id,language,kind,lines,fetched_at"
    assert _key(migrated) == "video_id"
    assert _kinds(migrated) == ",".join(
        f"{video_id(number)}:{kind}"
        for number, kind in (
            (3, "asr"),
            (4, "manual"),
            (5, "asr"),
            (6, "asr"),
            (7, "asr"),
            (8, "asr"),
            (10, "asr"),
        )
    )

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    assert _at(migrated) == REVISION
    # Up again: the dub's captions are marked once more, and the tracks
    # the downgrade took do not come back — the pass reads them, their
    # readings gone with the Russian track. The unplayable video's, the
    # complete one's and the one's with no track stay, as before.
    assert _tracks(migrated) == ",".join(
        (
            f"{video_id(3)}:en:dub",
            f"{video_id(4)}:en:manual",
            f"{video_id(5)}:ru:asr",
            f"{video_id(6)}:ru:asr",
            f"{video_id(7)}:en:asr",
            f"{video_id(8)}:ru:asr",
            f"{video_id(10)}:en:dub",
        )
    )
    assert _readings(migrated) == ",".join(
        video_id(number) for number in (6, 7, 9)
    )
