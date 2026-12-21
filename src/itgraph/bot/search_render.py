"""HTML rendering for bot search pages and ``🔎 Похожее`` replies.

Pure: hits in, HTML out. All text from channels, posts, titles,
subtitles, and user queries is escaped before insertion; dates are
formatted in Moscow time with Russian abbreviated months; no raw cosine
scores or ``UTC`` strings ever appear.
"""

import html
from collections.abc import Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from itgraph.bot.copy import (
    SEARCH_EMPTY,
    SIMILAR_EMPTY,
    SIMILAR_HEADING,
    remaining_counter,
)
from itgraph.embed.search import TELEGRAM, Hit

__all__ = [
    "CHANNEL_CHARS",
    "CHUNK_EXCERPT_CHARS",
    "MOSCOW",
    "POST_EXCERPT_CHARS",
    "QUERY_CHARS",
    "TITLE_CHARS",
    "moscow_date",
    "render_item",
    "render_search_page",
    "render_similar_page",
]

MOSCOW = ZoneInfo("Europe/Moscow")
_MONTHS = (
    "янв",
    "фев",
    "мар",
    "апр",
    "май",
    "июн",
    "июл",
    "авг",
    "сен",
    "окт",
    "ноя",
    "дек",
)

QUERY_CHARS = 80
CHANNEL_CHARS = 80
POST_EXCERPT_CHARS = 160
TITLE_CHARS = 200
CHUNK_EXCERPT_CHARS = 200


def _escape(text: str) -> str:
    return html.escape(text, quote=True)


def moscow_date(hit: Hit, *, now: datetime) -> str:
    """Human Russian date in Moscow time, omitting the current year."""
    if hit.published_at is not None:
        local = hit.published_at.astimezone(MOSCOW)
        month = _MONTHS[local.month - 1]
        now_year = now.astimezone(MOSCOW).year
        if local.year == now_year:
            return f"{local.day} {month}"
        return f"{local.day} {month} {local.year}"
    if len(hit.date) >= 10:
        try:
            parsed = datetime.fromisoformat(hit.date[:10])
        except ValueError:
            return ""
        month = _MONTHS[parsed.month - 1]
        now_year = now.astimezone(MOSCOW).year
        if parsed.year == now_year:
            return f"{parsed.day} {month}"
        return f"{parsed.day} {month} {parsed.year}"
    return ""


def _one_line(text: str) -> str:
    return " ".join(text.split())


def render_item(hit: Hit, *, now: datetime) -> str:
    """One hit formatted with two HTML entities (a bold or link plus the action link)."""
    channel = _escape(_one_line(hit.channel)[:CHANNEL_CHARS])
    date = moscow_date(hit, now=now)
    date_part = f" · {date}" if date else ""
    link = _escape(hit.link)

    if hit.platform == TELEGRAM:
        excerpt = _escape(
            _one_line(hit.excerpt or hit.body_head)[:POST_EXCERPT_CHARS]
        )
        return (
            f'✈️ <a href="{link}">{channel}</a>{date_part}\n'
            f"{excerpt}\n"
            f'<a href="{link}">Открыть пост</a>'
        )

    title = _escape(_one_line(hit.title or hit.body_head)[:TITLE_CHARS])
    if hit.at is not None:
        excerpt = _escape(
            _one_line(hit.excerpt or hit.body_head)[:CHUNK_EXCERPT_CHARS]
        )
        at = _escape(hit.at)
        return (
            f"▶️ <b>{title}</b>\n"
            f"⏱ {at} · {channel}{date_part}\n"
            f"{excerpt}\n"
            f'<a href="{link}">Смотреть с {at}</a>'
        )

    return (
        f"▶️ <b>{title}</b>\n"
        f"{channel}{date_part}\n"
        f'<a href="{link}">Открыть видео</a>'
    )


def render_search_page(
    query: str,
    hits: Sequence[Hit],
    *,
    now: datetime,
    remaining: int | None = None,
    limit: int = 10,
) -> str:
    """A full search results message (or empty filter state under its header)."""
    short_query = _escape(_one_line(query)[:QUERY_CHARS])
    header_lines = [f"🔍 <b>{short_query}</b>"]
    if remaining is not None:
        header_lines.append(remaining_counter(remaining, limit))
    header = "\n".join(header_lines)
    if not hits:
        return f"{header}\n\n{SEARCH_EMPTY}"
    items = "\n\n".join(render_item(hit, now=now) for hit in hits)
    return f"{header}\n\n{items}"


def render_similar_page(hits: Sequence[Hit], *, now: datetime) -> str:
    """Reply message for ``🔎 Похожее``: up to five items, no filters."""
    if not hits:
        return SIMILAR_EMPTY
    items = "\n\n".join(render_item(hit, now=now) for hit in hits)
    return f"{SIMILAR_HEADING}\n\n{items}"
