"""Pure helpers for bot search: topic check, filters, callback data,
in-memory record cache, pagination, and keyboards.

Nothing here imports aiogram or touches the database. A query's text
lives only in ``RecordStore`` (bounded by count and age) and vanishes
on restart; presses under an older results message then return ``None``
and prompt for a new search without spending anything.
"""

from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal

from itgraph.bot.copy import (
    BTN_ABOUT,
    BTN_CANCEL,
    BTN_NEW_SEARCH,
    BTN_NEXT,
    BTN_PREV,
    BTN_REQUEST_ACCESS,
    BTN_SEARCH,
)
from itgraph.bot.tg_review import Keyboard
from itgraph.db.bot_trials import trial_key
from itgraph.embed.rank import Lists, Period
from itgraph.embed.search import Hit, Lang, Source

__all__ = [
    "DEFAULT_REPLY_BUTTONS",
    "MAX_RECORDS",
    "MAX_RESULTS",
    "PAGE_SIZE",
    "RECORD_TTL",
    "REQUEST_ACCESS_DATA",
    "SEARCH_REPLY_BUTTONS",
    "RecordStore",
    "SearchAction",
    "SearchFilter",
    "SearchRecord",
    "apply_action",
    "filter_rows",
    "is_topic",
    "is_word",
    "page_slice",
    "parse_action",
    "pick_hits",
    "trial_key",
]

PAGE_SIZE = 5
MAX_RESULTS = 20
MAX_RECORDS = 500
RECORD_TTL = timedelta(days=1)

# Callback data constants (all well under Telegram's 64-byte limit).
REQUEST_ACCESS_DATA = "ea:ask"
NOOP_DATA = "q:x"
NEW_SEARCH_DATA = "q:new"

# Reply keyboards as plain tuples; `bot/public.py` wraps them for aiogram.
DEFAULT_REPLY_BUTTONS: tuple[tuple[str, ...], ...] = ((BTN_SEARCH, BTN_ABOUT),)
SEARCH_REPLY_BUTTONS: tuple[tuple[str, ...], ...] = ((BTN_CANCEL,),)

_SOURCE_CHOICES: tuple[tuple[Source, str, str], ...] = (
    (Source.ALL, "♾", "Всё"),
    (Source.TG, "✈️", "Telegram"),
    (Source.YT, "▶️", "YouTube"),
)
_LANG_CHOICES: tuple[tuple[Lang, str, str], ...] = (
    (Lang.ALL, "♾", "Все языки"),
    (Lang.RU, "🇷🇺", "Русский"),
    (Lang.EN, "🇺🇸", "Английский"),
)
_PERIOD_CHOICES: tuple[tuple[Period, str, str], ...] = (
    (Period.DAYS_7, "🕒", "7 дней"),
    (Period.DAYS_30, "🗓", "30 дней"),
    (Period.ALL, "♾", "Всё время"),
)


def is_word(token: str) -> bool:
    """A word is a whitespace-separated token with a letter or digit."""
    return any(ch.isalnum() for ch in token)


def is_topic(text: str) -> bool:
    """Whether ``text`` holds at least two words."""
    return sum(1 for token in text.split() if is_word(token)) >= 2


@dataclass(frozen=True, slots=True)
class SearchFilter:
    """What a results message is currently displaying."""

    source: Source = Source.ALL
    lang: Lang = Lang.ALL
    period: Period = Period.ALL
    page: int = 1


@dataclass(frozen=True, slots=True)
class SearchAction:
    """A parsed press on a results message's inline keyboard."""

    kind: Literal["source", "lang", "period", "page", "noop", "new"]
    value: Source | Lang | Period | int | None = None


def source_data(source: Source) -> str:
    return f"q:s:{source.value}"


def lang_data(lang: Lang) -> str:
    return f"q:l:{lang.value}"


def period_data(period: Period) -> str:
    return f"q:p:{period.value}"


def page_data(page: int) -> str:
    return f"q:n:{page}"


def parse_action(data: str) -> SearchAction | None:
    """Parse ``q:*`` callback data, returning ``None`` for unknown shapes."""
    if data == NOOP_DATA:
        return SearchAction(kind="noop")
    if data == NEW_SEARCH_DATA:
        return SearchAction(kind="new")
    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "q":
        return None
    kind, raw = parts[1], parts[2]
    try:
        if kind == "s":
            return SearchAction(kind="source", value=Source(raw))
        if kind == "l":
            return SearchAction(kind="lang", value=Lang(raw))
        if kind == "p":
            return SearchAction(kind="period", value=Period(raw))
        if kind == "n":
            page = int(raw)
            if page < 1:
                return None
            return SearchAction(kind="page", value=page)
    except ValueError:
        return None
    return None


def apply_action(current: SearchFilter, action: SearchAction) -> SearchFilter:
    """Next filter state for a source/lang/period/page press."""
    if action.kind == "source":
        assert isinstance(action.value, Source)
        return replace(current, source=action.value, page=1)
    if action.kind == "lang":
        assert isinstance(action.value, Lang)
        return replace(current, lang=action.value, page=1)
    if action.kind == "period":
        assert isinstance(action.value, Period)
        return replace(current, period=action.value, page=1)
    if action.kind == "page":
        assert isinstance(action.value, int)
        return replace(current, page=action.value)
    return current


def pick_hits(lists: Lists, selected: SearchFilter) -> list[Hit]:
    """The ranked list for ``selected``, capped at ``MAX_RESULTS``."""
    pair = (selected.period, selected.lang)
    if selected.source is Source.TG:
        return list(lists.posts[pair])[:MAX_RESULTS]
    if selected.source is Source.YT:
        return list(lists.videos[pair])[:MAX_RESULTS]
    return lists.merged(selected.period, selected.lang)[:MAX_RESULTS]


def page_slice(
    hits: Sequence[Hit], page: int, *, size: int = PAGE_SIZE
) -> tuple[list[Hit], int, int]:
    """One page of ``hits``: ``(items, clamped_page, total_pages)``."""
    if not hits:
        return [], 1, 1
    total_pages = (len(hits) + size - 1) // size
    clamped = min(max(page, 1), total_pages)
    start = (clamped - 1) * size
    return list(hits[start : start + size]), clamped, total_pages


def _label(icon: str, text: str, *, active: bool) -> str:
    return f"✅ {text}" if active else f"{icon} {text}"


def filter_rows(
    selected: SearchFilter,
    *,
    total_pages: int,
    page: int,
    show_request_access: bool = False,
) -> Keyboard:
    """Inline keyboard under a search results message."""
    rows: list[tuple[tuple[str, str], ...]] = [
        tuple(
            (
                _label(icon, label, active=selected.source is value),
                source_data(value),
            )
            for value, icon, label in _SOURCE_CHOICES
        ),
        tuple(
            (
                _label(icon, label, active=selected.lang is value),
                lang_data(value),
            )
            for value, icon, label in _LANG_CHOICES
        ),
        tuple(
            (
                _label(icon, label, active=selected.period is value),
                period_data(value),
            )
            for value, icon, label in _PERIOD_CHOICES
        ),
    ]
    if total_pages > 1:
        prev_target = page_data(page - 1) if page > 1 else NOOP_DATA
        next_target = page_data(page + 1) if page < total_pages else NOOP_DATA
        rows.append(
            (
                (BTN_PREV, prev_target),
                (f"📄 {page}/{total_pages}", NOOP_DATA),
                (BTN_NEXT, next_target),
            )
        )
    rows.append(((BTN_NEW_SEARCH, NEW_SEARCH_DATA),))
    if show_request_access:
        rows.append(((BTN_REQUEST_ACCESS, REQUEST_ACCESS_DATA),))
    return tuple(rows)


@dataclass(frozen=True, slots=True)
class SearchRecord:
    """One ranked query held in memory beside the message that shows it."""

    query: str
    searched_at: datetime
    lists: Lists
    selected: SearchFilter = SearchFilter()


class RecordStore:
    """Bounded in-memory cache of search records, keyed by chat and message."""

    def __init__(
        self,
        *,
        max_records: int = MAX_RECORDS,
        ttl: timedelta = RECORD_TTL,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._max_records = max_records
        self._ttl = ttl
        self._clock = clock or (lambda: datetime.now(UTC))
        self._items: OrderedDict[tuple[int, int], SearchRecord] = OrderedDict()

    def put(self, chat_id: int, message_id: int, record: SearchRecord) -> None:
        key = (chat_id, message_id)
        self._items[key] = record
        self._items.move_to_end(key)
        while len(self._items) > self._max_records:
            self._items.popitem(last=False)

    def get(self, chat_id: int, message_id: int) -> SearchRecord | None:
        key = (chat_id, message_id)
        record = self._items.get(key)
        if record is None:
            return None
        if self._clock() - record.searched_at > self._ttl:
            del self._items[key]
            return None
        return record
