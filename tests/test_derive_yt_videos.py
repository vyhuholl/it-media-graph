"""Reading a stored YouTube video payload: the facts, the counters, the
format and the chapters.

Payloads are built by ``ytfakes.video_resource`` in the shape the
requested ``fields`` produce. The cases that matter are the absent ones:
a counter YouTube left out must read as absent, never as zero. The
chapters are read from a description of the suite's own, every title
invented.
"""

from datetime import UTC, datetime

import pytest
from ytfakes import channel_id, video_id, video_resource

from itgraph.db.models import YtVideoFormat
from itgraph.derive.yt_videos import (
    Chapter,
    Counters,
    chapters_of,
    counters_of,
    duration_of,
    facts_of,
    format_of,
)

PUBLISHED = datetime(2026, 10, 26, 12, 0, tzinfo=UTC)


def test_the_counters_are_read_from_strings() -> None:
    payload = video_resource(1, published=PUBLISHED, views=1200, likes=80)

    assert counters_of(payload) == Counters(views=1200, likes=80, comments=3)


def test_a_missing_like_count_is_absent_not_zero() -> None:
    payload = video_resource(1, published=PUBLISHED, likes=None)

    counters = counters_of(payload)
    assert counters.likes is None
    assert counters.views is not None


def test_counts_beyond_two_billion_survive() -> None:
    payload = video_resource(1, published=PUBLISHED, views=3_000_000_000)

    assert counters_of(payload).views == 3_000_000_000


def test_something_that_is_not_a_count_is_absent() -> None:
    payload = video_resource(1, published=PUBLISHED)
    payload["statistics"] = {
        "viewCount": True,
        "likeCount": "-4",
        "commentCount": "12k",
    }

    assert counters_of(payload) == Counters()


def test_a_payload_without_statistics_has_no_counters() -> None:
    assert counters_of({"id": video_id(1)}) == Counters()


def test_the_facts_of_an_ordinary_upload() -> None:
    facts = facts_of(video_resource(1, published=PUBLISHED, channel=4))

    assert facts.channel_id == channel_id(4)
    assert facts.published_at == PUBLISHED
    assert facts.actual_start is None
    assert facts.broadcast == "none"
    assert not facts.upcoming


def test_a_completed_stream_yields_its_actual_start() -> None:
    went_live = datetime(2026, 10, 26, 14, 0, tzinfo=UTC)
    facts = facts_of(
        video_resource(1, published=PUBLISHED, live_started=went_live)
    )

    assert facts.actual_start == went_live
    assert facts.broadcast == "none"


def test_an_upcoming_broadcast_is_recognised() -> None:
    tomorrow = datetime(2026, 10, 27, 18, 0, tzinfo=UTC)
    facts = facts_of(
        video_resource(
            1, published=PUBLISHED, broadcast="upcoming", scheduled=tomorrow
        )
    )

    assert facts.upcoming
    assert facts.scheduled_start == tomorrow
    assert facts.actual_start is None


def test_an_unknown_broadcast_state_reads_as_none() -> None:
    payload = video_resource(1, published=PUBLISHED)
    payload["snippet"]["liveBroadcastContent"] = "rerun"

    assert facts_of(payload).broadcast == "none"


def test_a_moment_without_a_zone_is_not_trusted() -> None:
    payload = video_resource(1, published=PUBLISHED)
    payload["snippet"]["publishedAt"] = "2026-10-26T12:00:00"

    assert facts_of(payload).published_at is None


# --- format, for scoring ---------------------------------------------


def _lasting(duration: str | None) -> dict[str, object]:
    payload = video_resource(1, published=PUBLISHED)
    if duration is None:
        del payload["contentDetails"]
    else:
        payload["contentDetails"] = {"duration": duration}
    return payload


@pytest.mark.parametrize(
    ("duration", "seconds", "expected"),
    [
        ("PT40S", 40, YtVideoFormat.SHORT),
        ("PT2M30S", 150, YtVideoFormat.SHORT),
        ("PT3M", 180, YtVideoFormat.SHORT),
        ("PT3M1S", 181, YtVideoFormat.LONG),
        ("PT1H", 3600, YtVideoFormat.LONG),
        ("P1DT2H", 93600, YtVideoFormat.LONG),
    ],
)
def test_the_format_is_the_duration_s(
    duration: str, seconds: int, expected: YtVideoFormat
) -> None:
    payload = _lasting(duration)

    assert duration_of(payload) == seconds
    assert format_of(payload, short_max_seconds=180) == expected


@pytest.mark.parametrize("duration", ["P0D", "PT0S", "P", "PT", "12:30", None])
def test_a_length_that_cannot_be_read_is_no_format(
    duration: str | None,
) -> None:
    payload = _lasting(duration)

    assert duration_of(payload) is None
    assert format_of(payload, short_max_seconds=180) is None


def test_a_finished_stream_is_not_scored() -> None:
    payload = video_resource(1, published=PUBLISHED, live_started=PUBLISHED)
    payload["contentDetails"] = {"duration": "PT40S"}

    assert format_of(payload, short_max_seconds=180) is None


def test_the_limit_is_the_caller_s() -> None:
    payload = _lasting("PT2M")

    assert format_of(payload, short_max_seconds=60) == YtVideoFormat.LONG


# --- chapters, for an alert's message ---------------------------------
#
# The scenarios of "An Alert Carries The Chapter List Of Its Video's
# Description" (youtube-alerts) that are the reading's own: what a
# description must hold for a list to be read from it.


def _described(description: str | None) -> dict[str, object]:
    """A video whose description says ``description`` — or that has none."""
    payload = video_resource(1, published=PUBLISHED)
    if description is None:
        del payload["snippet"]["description"]
    else:
        payload["snippet"]["description"] = description
    return payload


FIVE = (
    Chapter(seconds=0, stamp="0:00", title="An invented opening"),
    Chapter(seconds=90, stamp="1:30", title="An invented middle"),
    Chapter(seconds=180, stamp="3:00", title="An invented turn"),
    Chapter(seconds=270, stamp="4:30", title="An invented aside"),
    Chapter(seconds=300, stamp="5:00", title="An invented end"),
)
FIVE_LISTED = (
    "0:00 An invented opening\n"
    "1:30 An invented middle\n"
    "3:00 An invented turn\n"
    "4:30 An invented aside\n"
    "5:00 An invented end"
)


def test_no_list() -> None:
    """Two lines open with a timestamp and a third holds one inside: no
    three in a row, and so no list — and none of them is carried."""
    described = (
        "0:00 An invented opening\n"
        "1:30 An invented middle\n"
        "It goes on at 3:00 for a while."
    )

    assert chapters_of(_described(described)) == ()


def test_a_list_and_another_time_elsewhere() -> None:
    described = (
        f"{FIVE_LISTED}\n"
        "\n"
        "An invented paragraph of its own.\n"
        "\n"
        "12:00 An invented time that is no chapter"
    )

    assert chapters_of(_described(described)) == FIVE


def test_a_list_that_starts_past_zero() -> None:
    described = (
        "2:31 An invented start\n"
        "10:00 An invented middle\n"
        "45:12 An invented end"
    )

    assert chapters_of(_described(described)) == (
        Chapter(seconds=151, stamp="2:31", title="An invented start"),
        Chapter(seconds=600, stamp="10:00", title="An invented middle"),
        Chapter(seconds=2712, stamp="45:12", title="An invented end"),
    )


def test_the_forms_a_list_takes() -> None:
    described = (
        "[0:00] Intro\n00:00 - A guest\n1:16:05 A topic\n00:00:00 — An outro"
    )

    assert chapters_of(_described(described)) == (
        Chapter(seconds=0, stamp="0:00", title="Intro"),
        Chapter(seconds=0, stamp="00:00", title="A guest"),
        Chapter(seconds=4565, stamp="1:16:05", title="A topic"),
        Chapter(seconds=0, stamp="00:00:00", title="An outro"),
    )


def test_a_chapter_without_a_title() -> None:
    described = "0:00 An invented opening\n1:30\n3:00 An invented turn"

    assert chapters_of(_described(described)) == (
        FIVE[0],
        Chapter(seconds=90, stamp="1:30", title=""),
        FIVE[2],
    )


def test_a_payload_with_no_description_yields_no_list() -> None:
    assert chapters_of(_described(None)) == ()


def test_the_shapes_a_line_takes_besides_the_scenario_s() -> None:
    """Leading spaces, round brackets and whitespace collapsed."""
    described = (
        "   0:00 An invented opening\n"
        "(1:30) An invented middle\n"
        "3:00   An   invented   turn"
    )

    assert chapters_of(_described(described)) == (FIVE[0], FIVE[1], FIVE[2])


def test_what_separates_a_timestamp_from_its_title() -> None:
    """A dash straight after the timestamp separates them, as a space
    does. A title straight after it makes no chapter line: it breaks the
    run, and the two lines after it are too few."""
    described = (
        "0:00-An invented opening\n"
        "1:30 –An invented middle\n"
        "3:00 An invented turn\n"
        "4:30An invented line that is no chapter\n"
        "5:00 An invented closing\n"
        "6:00 An invented last"
    )

    assert chapters_of(_described(described)) == (FIVE[0], FIVE[1], FIVE[2])


@pytest.mark.parametrize(
    "line",
    [
        "1:75 An invented line",
        "123:45 An invented line",
        "0:0 An invented line",
        "• 1:30 An invented line",
    ],
)
def test_what_is_not_a_timestamp_at_a_line_s_head_opens_no_chapter(
    line: str,
) -> None:
    described = f"0:00 An invented opening\n{line}\n3:00 An invented turn"

    assert chapters_of(_described(described)) == ()


def test_of_two_runs_the_longer_is_carried() -> None:
    described = (
        "0:00 An invented opening\n"
        "1:30 An invented middle\n"
        "3:00 An invented turn\n"
        "\n"
        "4:00 Another invented opening\n"
        "5:30 Another invented middle\n"
        "7:00 Another invented end\n"
        "8:30 Another invented last"
    )

    assert chapters_of(_described(described)) == (
        Chapter(seconds=240, stamp="4:00", title="Another invented opening"),
        Chapter(seconds=330, stamp="5:30", title="Another invented middle"),
        Chapter(seconds=420, stamp="7:00", title="Another invented end"),
        Chapter(seconds=510, stamp="8:30", title="Another invented last"),
    )


def test_where_two_runs_are_as_long_the_first_is_carried() -> None:
    described = (
        f"{FIVE_LISTED}\n"
        "\n"
        "10:00 Another invented opening\n"
        "11:30 Another invented middle\n"
        "13:00 Another invented end\n"
        "14:30 Another invented aside\n"
        "15:00 Another invented last"
    )

    assert chapters_of(_described(described)) == FIVE


def test_the_chapters_are_carried_as_written_not_sorted() -> None:
    described = (
        "5:00 An invented end\n"
        "0:00 An invented opening\n"
        "3:00 An invented middle"
    )

    assert [
        chapter.stamp for chapter in chapters_of(_described(described))
    ] == [
        "5:00",
        "0:00",
        "3:00",
    ]
