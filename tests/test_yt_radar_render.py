"""The radar's message: a heading over the alert it carries.

`render_youtube` is the one renderer of a YouTube alert. The radar's heading
is its first paragraph, and is counted where the chapter list's room and the
entity limit are counted.
"""

from datetime import UTC, datetime

from itgraph.bot.render import (
    ENTITIES_PER_MESSAGE,
    ENTRY_LIMIT,
    entities,
    render_youtube,
    units,
)
from itgraph.db.models import YtAlertKind
from itgraph.derive.yt_videos import Chapter

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
HEADING = (
    "🔥 <b>Горячая тема на Западе, о которой ещё молчит RU IT-Telegram</b>"
)


def alert(**over: object) -> str:
    options: dict[str, object] = {
        "kind": YtAlertKind.VIEWS_SPIKE,
        "video_id": "fakevid0101",
        "title": "A Fake Video",
        "channel_title": "A Fake Channel",
        "started_at": NOW,
        "z": 3.4,
        "now": NOW,
    }
    options.update(over)
    return render_youtube(**options)  # type: ignore[arg-type]


def test_the_heading_comes_first_and_the_alert_reads_below() -> None:
    plain = alert()
    headed = alert(heading=HEADING)

    assert headed == HEADING + "\n\n" + plain


def test_a_full_summary_and_a_long_list_still_fit_one_message() -> None:
    summary = " ".join(["слово"] * 1000)
    chapters = [
        Chapter(
            seconds=number * 30,
            stamp=f"{number}:00",
            title=f"Chapter {number} " + "x" * 40,
        )
        for number in range(1, 62)
    ]

    message = alert(summary=summary, chapters=chapters, heading=HEADING)

    assert units(message) <= ENTRY_LIMIT
    assert entities(message) <= ENTITIES_PER_MESSAGE
