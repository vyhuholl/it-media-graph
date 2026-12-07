"""The top-comments button under an alert's message, and the press on it.

Pure, so the label and the data are testable without aiogram:
`bot/handlers.py` turns the keyboard here into Telegram's and the data a
button carries back into a press, and the delivery loop asks for the
keyboard of an alert (alert-comment-followups).

One button, alone on its row. Its data is `tg:<alert id>` or
`yt:<alert id>` — the platform's prefix, as the tables and the commands
carry it — and names the alert rather than the post: an alert's row names
its post or video, and a video YouTube no longer returns takes its alerts
with it. At most 64 bytes, as the Bot API requires.
"""

from dataclasses import dataclass

from itgraph.bot.tg_review import DATA_LIMIT, Keyboard
from itgraph.db.models import Platform

__all__ = ["TOP_COMMENTS", "Press", "button", "parse"]

TOP_COMMENTS = "👄 Топ комментариев"

PREFIX = {Platform.TELEGRAM: "tg", Platform.YOUTUBE: "yt"}


@dataclass(frozen=True, slots=True)
class Press:
    """One press: on which platform's alert."""

    platform: Platform
    alert_id: int


def button(platform: Platform, alert_id: int) -> Keyboard:
    """The keyboard of an alert's message: the one button, alone on its
    row."""
    return (((TOP_COMMENTS, f"{PREFIX[platform]}:{alert_id}"),),)


def parse(pressed: str | None) -> Press | None:
    """A button's data as a press, or ``None`` for anything else."""
    if not pressed or len(pressed.encode()) > DATA_LIMIT:
        return None
    prefix, separator, alert_id = pressed.partition(":")
    if not separator or not (alert_id.isascii() and alert_id.isdigit()):
        return None
    for platform, known in PREFIX.items():
        if known == prefix:
            return Press(platform, int(alert_id))
    return None
