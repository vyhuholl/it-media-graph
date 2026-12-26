"""Strict parsing of item, channel, and date-range references for MCP tools.

Pure helpers: no database, no network. Reuses ``derive.tg_references`` and
``yt_entries.CHANNEL_ID`` so URL rules live in one place.
"""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import parse_qs, urlsplit

from itgraph.derive.tg_references import normalize_username, parse_tme_link
from itgraph.yt_entries import CHANNEL_ID

__all__ = [
    "ChannelRef",
    "DateWindow",
    "ItemRef",
    "parse_channel_ref",
    "parse_date_window",
    "parse_item_ref",
    "parse_video_id",
]

_VIDEO_ID = re.compile(r"^[0-9A-Za-z_-]{11}$")
_TG_ITEM = re.compile(r"^tg:(\d+):(\d+)$")
_TG_HANDLE_ITEM = re.compile(r"^tg:([A-Za-z][A-Za-z0-9_]{3,31}):(\d+)$")
_TG_CHANNEL_ID = re.compile(r"^tg:(\d+)$")
_YT_ITEM = re.compile(r"^yt:([0-9A-Za-z_-]{11})$")
_YT_CHANNEL = re.compile(r"^yt:(UC[0-9A-Za-z_-]{22})$")
_YT_HOSTS = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
)


@dataclass(frozen=True, slots=True)
class ItemRef:
    """Parsed reference to a Telegram post or YouTube video."""

    platform: str  # "tg" or "yt"
    channel_id: int | None = None
    username: str | None = None
    msg_id: int | None = None
    video_id: str | None = None

    @property
    def canonical(self) -> str:
        if self.platform == "yt":
            assert self.video_id is not None
            return f"yt:{self.video_id}"
        if self.channel_id is not None and self.msg_id is not None:
            return f"tg:{self.channel_id}:{self.msg_id}"
        raise ValueError("canonical Telegram ref requires numeric channel_id")


@dataclass(frozen=True, slots=True)
class ChannelRef:
    """Parsed reference to a Telegram or YouTube channel."""

    platform: str  # "tg" or "yt"
    channel_id: int | None = None
    username: str | None = None
    yt_channel_id: str | None = None
    yt_handle: str | None = None


@dataclass(frozen=True, slots=True)
class DateWindow:
    """Resolved inclusive-start / exclusive-end UTC window."""

    since: datetime | None
    until: datetime | None


def parse_video_id(raw: str) -> str | None:
    """Extract an 11-char YouTube video id from a bare id or URL."""
    text = raw.strip()
    if _VIDEO_ID.match(text):
        return text
    if text.startswith("yt:") and _VIDEO_ID.match(text[3:]):
        return text[3:]
    candidate = text if "://" in text else f"https://{text}"
    parts = urlsplit(candidate)
    host = parts.netloc.lower()
    if host not in _YT_HOSTS:
        return None
    if host == "youtu.be":
        vid = parts.path.strip("/").split("/")[0]
        return vid if _VIDEO_ID.match(vid) else None
    path = parts.path.strip("/")
    if path == "watch":
        qs = parse_qs(parts.query)
        vid = qs.get("v", [""])[0]
        return vid if _VIDEO_ID.match(vid) else None
    segments = path.split("/")
    if len(segments) >= 2 and segments[0] in {"shorts", "live", "embed", "v"}:
        return segments[1] if _VIDEO_ID.match(segments[1]) else None
    return None


def parse_item_ref(raw: str) -> ItemRef:
    """Parse a post or video reference (``tg:cid:mid``, ``yt:vid``, or URL)."""
    text = raw.strip()
    if not text:
        raise ValueError("ref must not be empty")

    if match := _TG_ITEM.match(text):
        return ItemRef(
            platform="tg",
            channel_id=int(match.group(1)),
            msg_id=int(match.group(2)),
        )
    if match := _TG_HANDLE_ITEM.match(text):
        return ItemRef(
            platform="tg",
            username=match.group(1).lower(),
            msg_id=int(match.group(2)),
        )
    if match := _YT_ITEM.match(text):
        return ItemRef(platform="yt", video_id=match.group(1))
    if vid := parse_video_id(text):
        return ItemRef(platform="yt", video_id=vid)

    if "t.me" in text.lower():
        ref = parse_tme_link(text)
        if ref is not None and ref.msg_id is not None:
            if ref.username is not None:
                return ItemRef(
                    platform="tg", username=ref.username, msg_id=ref.msg_id
                )
            if ref.channel_id is not None:
                return ItemRef(
                    platform="tg",
                    channel_id=ref.channel_id,
                    msg_id=ref.msg_id,
                )

    raise ValueError(
        f"Invalid item ref {raw!r}: expected tg:<channel_id>:<msg_id>, "
        "tg:<username>:<msg_id>, yt:<video_id>, or a t.me/YouTube post URL"
    )


def parse_channel_ref(raw: str) -> ChannelRef:
    """Parse a Telegram or YouTube channel reference."""
    text = raw.strip()
    if not text:
        raise ValueError("channel ref must not be empty")

    if match := _TG_CHANNEL_ID.match(text):
        return ChannelRef(platform="tg", channel_id=int(match.group(1)))
    if match := _YT_CHANNEL.match(text):
        return ChannelRef(platform="yt", yt_channel_id=match.group(1))
    if CHANNEL_ID.match(text):
        return ChannelRef(platform="yt", yt_channel_id=text)
    if text.isdigit():
        return ChannelRef(platform="tg", channel_id=int(text))

    lowered = text.lower()
    if "youtube.com" in lowered:
        candidate = text if "://" in text else f"https://{text}"
        parts = urlsplit(candidate)
        segments = [s for s in parts.path.split("/") if s]
        if (
            len(segments) >= 2
            and segments[0] == "channel"
            and CHANNEL_ID.match(segments[1])
        ):
            return ChannelRef(platform="yt", yt_channel_id=segments[1])
        if segments and segments[0].startswith("@") and len(segments[0]) > 1:
            return ChannelRef(platform="yt", yt_handle=segments[0][1:].lower())
        raise ValueError(
            f"Unsupported YouTube channel URL {raw!r}: use a UC... id or @handle"
        )

    if "t.me" in lowered:
        ref = parse_tme_link(text)
        if ref is not None:
            if ref.username is not None:
                return ChannelRef(platform="tg", username=ref.username)
            if ref.channel_id is not None:
                return ChannelRef(platform="tg", channel_id=ref.channel_id)
        raise ValueError(f"Invalid Telegram channel URL {raw!r}")

    if text.startswith("yt:@") and len(text) > 4:
        return ChannelRef(platform="yt", yt_handle=text[4:].lower())
    if text.startswith("tg:"):
        username = normalize_username(text[3:])
        if username is not None:
            return ChannelRef(platform="tg", username=username)
        raise ValueError(f"Invalid Telegram channel ref {raw!r}")
    if text.startswith("@"):
        username = normalize_username(text)
        if username is not None:
            return ChannelRef(platform="tg", username=username)
        raise ValueError(f"Invalid channel handle {raw!r}")

    username = normalize_username(text)
    if username is not None:
        return ChannelRef(platform="tg", username=username)
    raise ValueError(
        f"Invalid channel ref {raw!r}: use @username, tg:<id>, t.me/<name>, "
        "UC..., or youtube.com/@handle"
    )


def _parse_bound(raw: str, *, end: bool, label: str) -> datetime:
    value = raw.strip()
    try:
        if "T" not in value and " " not in value:
            day = date.fromisoformat(value)
            if end:
                return datetime.combine(
                    day + timedelta(days=1), time(0, 0), tzinfo=UTC
                )
            return datetime.combine(day, time(0, 0), tzinfo=UTC)
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"Invalid {label} value {raw!r}: use ISO 8601 date or timestamp"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    if end:
        # Moment maps to the end of its UTC calendar day.
        day = parsed.astimezone(UTC).date()
        return datetime.combine(
            day + timedelta(days=1), time(0, 0), tzinfo=UTC
        )
    day = parsed.astimezone(UTC).date()
    return datetime.combine(day, time(0, 0), tzinfo=UTC)


def parse_date_window(
    *,
    days: int | None = None,
    since: str | None = None,
    until: str | None = None,
    now: datetime,
) -> DateWindow:
    """Validate and resolve ``days`` or ``since``/``until`` into UTC instants."""
    if days is not None and (since is not None or until is not None):
        raise ValueError("Pass either 'days' or 'since'/'until', not both")
    if days is not None:
        if days < 0:
            raise ValueError(f"'days' must be >= 0, got {days}")
        return DateWindow(since=now - timedelta(days=days), until=None)
    start = (
        _parse_bound(since, end=False, label="since")
        if since is not None
        else None
    )
    end = (
        _parse_bound(until, end=True, label="until")
        if until is not None
        else None
    )
    if start is not None and end is not None and end <= start:
        raise ValueError(
            f"'until' ({until}) must not precede 'since' ({since})"
        )
    return DateWindow(since=start, until=end)
