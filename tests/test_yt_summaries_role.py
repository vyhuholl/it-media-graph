"""The summaries' revision, on a database the migrations built.

A database of its own, for the reasons `test_alert_roles` gives: what is
under test is what the revision grants, and the suite's shared schema
comes from `create_all`, which grants nothing. The exporter reads of a
run its moments and its outcome; of what a run spent, of the moment it
waits until, of a summary and of a read, it reads nothing. The reader
reads all three tables.

Ids are small and patterned: no real video has them.
"""

import asyncio
from collections.abc import Callable, Iterator

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError

METRICS = "itgraph_metrics"
READER = "itgraph_reader"
REVISION = "94747add27b8"
BEFORE = "c62f5d0c5021"

# An invented video with its track, the summary written of it and the
# video's record, and three invented runs: one that completed, one a 429
# ended, and one halted on a key the provider refuses that nobody has
# resumed — the newest to have ended, as the series find it.
SEED = """
INSERT INTO yt_raw_videos
    (video_id, payload, fetched_at, discovered_at, discovered_via, due_at)
VALUES ('fakevideo00',
        '{"id": "fakevideo00",
          "snippet": {"channelId": "fakechannel0000",
                      "publishedAt": "2026-11-01T00:00:00Z"},
          "contentDetails": {"duration": "PT10M0S"}}',
        '2026-11-20 03:00+00', '2026-11-20 03:00+00', 'first', NULL);
INSERT INTO yt_raw_subtitles
    (video_id, lang, language, kind, lines, fetched_at)
VALUES ('fakevideo00', 'en', 'en', 'asr',
        '[{"start": 0, "duration": 1500, "text": "An invented line."}]',
        '2026-11-21 03:07+00');
INSERT INTO yt_video_summaries
    (video_id, lang, track_read_at, summarizer_key, text, input_tokens,
     output_tokens, summarized_at)
VALUES ('fakevideo00', 'en', '2026-11-21 03:07+00', 'fake-summarizer',
        'An invented summary.', 400, 60, '2026-12-06 10:27+00');
INSERT INTO yt_summary_reads
    (video_id, lang, track_read_at, summarizer_key, failures,
     last_attempt_at)
VALUES ('fakevideo00', 'en', '2026-11-21 03:07+00', 'fake-summarizer', 0,
        '2026-12-06 10:27+00');
INSERT INTO yt_summary_runs
    (started_at, finished_at, outcome, videos_due, videos_summarized,
     videos_refused, requests, input_tokens, output_tokens)
VALUES ('2026-12-06 08:27+00', '2026-12-06 08:29+00', 'complete', 3, 3, 0,
        3, 1200, 180),
       ('2026-12-06 09:27+00', '2026-12-06 09:28+00', 'rate_limited', 5, 2,
        0, 3, 900, 120),
       ('2026-12-06 10:27+00', '2026-12-06 10:28+00', 'halted', 5, 0, 0,
        1, 0, 0)
"""

TABLES = ("yt_video_summaries", "yt_summary_reads", "yt_summary_runs")


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("yt_summaries", SEED, to=REVISION)


def test_the_exporter_reads_a_run_s_moments_and_its_outcome(
    migrated: URL,
) -> None:
    asyncio.run(
        run_as(
            migrated,
            "SELECT started_at, finished_at, outcome, resumed_at "
            "FROM yt_summary_runs ORDER BY finished_at DESC LIMIT 1",
            role=METRICS,
        )
    )


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT id FROM yt_summary_runs",
        "SELECT videos_due FROM yt_summary_runs",
        "SELECT videos_summarized FROM yt_summary_runs",
        "SELECT videos_refused FROM yt_summary_runs",
        "SELECT requests FROM yt_summary_runs",
        "SELECT input_tokens FROM yt_summary_runs",
        "SELECT output_tokens FROM yt_summary_runs",
        "SELECT error FROM yt_summary_runs",
        "SELECT wait_until FROM yt_summary_runs",
    ],
)
def test_the_exporter_cannot_read_what_a_run_spent(
    migrated: URL, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=METRICS))


@pytest.mark.parametrize(
    "statement",
    [
        "SELECT text FROM yt_video_summaries",
        (
            "SELECT lang, track_read_at, summarizer_key, input_tokens "
            "FROM yt_video_summaries"
        ),
        (
            "SELECT vec, model_key, embedded_at, summarized_at "
            "FROM yt_video_summaries"
        ),
        "SELECT failures, refused_at FROM yt_summary_reads",
        (
            "SELECT lang, track_read_at, summarizer_key, reason, "
            "last_attempt_at FROM yt_summary_reads"
        ),
    ],
)
def test_the_exporter_cannot_read_a_summary_or_a_read(
    migrated: URL, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=METRICS))


@pytest.mark.parametrize(
    "statement",
    [
        (
            "INSERT INTO yt_summary_runs (started_at, finished_at, outcome) "
            "VALUES (now(), now(), 'complete')"
        ),
        "UPDATE yt_summary_runs SET resumed_at = now()",
        "DELETE FROM yt_summary_runs",
        "UPDATE yt_summary_reads SET failures = 0",
        "DELETE FROM yt_summary_reads",
        "DELETE FROM yt_video_summaries",
    ],
)
def test_the_exporter_writes_nothing(migrated: URL, statement: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=METRICS))


@pytest.mark.parametrize("table", TABLES)
def test_the_reader_selects_the_three_tables(
    migrated: URL, table: str
) -> None:
    asyncio.run(run_as(migrated, f"SELECT * FROM {table}", role=READER))


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    for table in TABLES:
        assert (
            asyncio.run(scalar_at(migrated, f"SELECT to_regclass('{table}')"))
            is None
        )
    # The type goes with the tables, and the track's own stays.
    assert (
        asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM pg_type WHERE typtype = 'e' "
                "AND typname = 'yt_summary_run_outcome'",
            )
        )
        == 0
    )
    assert (
        asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM pg_type WHERE typtype = 'e' "
                "AND typname = 'yt_subtitle_lang'",
            )
        )
        == 1
    )

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    asyncio.run(
        run_as(
            migrated,
            "SELECT finished_at, outcome FROM yt_summary_runs",
            role=METRICS,
        )
    )
