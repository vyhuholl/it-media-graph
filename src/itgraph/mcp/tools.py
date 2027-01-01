"""Read-only implementations for the ten curated itgraph MCP tools.

Every function accepts validated inputs and an ``AsyncSession``, enforces
the public ``seed`` boundary (excluding TG ``vacancies``, username-less
TG channels, curation/provenance notes, unconfirmed affiliation pairs,
and personal data), and returns ``(data, recommended_chain)``.
"""

from datetime import date, datetime
from itertools import zip_longest
from typing import Any, Literal, get_args

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.config import settings
from itgraph.db.models import ChannelKind, ChannelStatus
from itgraph.db.tg_comments import load_post_comments
from itgraph.db.yt_comments import load_video_comments
from itgraph.db.yt_radar import video_vectors
from itgraph.embed.model import MODEL_KEY, EmbeddingModel
from itgraph.embed.radar import blend, decode
from itgraph.embed.search import Lang, Source, post_link, video_link
from itgraph.mcp.refs import (
    ChannelRef,
    ItemRef,
    parse_channel_ref,
    parse_date_window,
    parse_item_ref,
    parse_video_id,
)
from itgraph.mcp.search import (
    SearchFilterSpec,
    has_search_term,
    hybrid_search,
    keyword_search,
    reactions_total,
    similar_search,
)
from itgraph.yt.radar import SUMMARY_WEIGHT

__all__ = [
    "ItemNotFound",
    "KindArg",
    "LangArg",
    "ModeArg",
    "SignalArg",
    "SourceArg",
    "ValidationError",
    "find_similar",
    "get_channel",
    "get_item",
    "get_outliers",
    "get_radar_gaps",
    "get_top_comments",
    "get_video_transcript",
    "get_weekly_top",
    "search_channels",
    "search_content",
]

MAX_LIST_LIMIT = 25
MAX_COMMENTS_LIMIT = 50

# What the tool schemas declare, so a client reads the valid values instead
# of guessing them: the database's own enums, held to them by a test.
SourceArg = Literal["tg", "yt", "all"]
LangArg = Literal["ru", "en", "all"]
ModeArg = Literal["hybrid", "keyword"]
# A channel's kind, and not its platform (``source`` is the platform): the
# two platforms' kinds together, without Telegram's vacancy feeds.
KindArg = Literal[
    "personal",
    "aggregator",
    "company",
    "media",
    "community",
    "event",
    "education",
]
# An alert's signal: Telegram's and YouTube's kinds together.
SignalArg = Literal[
    "repost_cascade",
    "views_spike",
    "reaction_spike",
    "forward_spike",
    "comment_spike",
    "like_spike",
]
_PUBLIC_KINDS = frozenset(get_args(KindArg))
_PUBLIC_SIGNALS = frozenset(get_args(SignalArg))


def _tg_public(alias: str = "") -> str:
    prefix = f"{alias}." if alias else ""
    return (
        f"{prefix}status = '{ChannelStatus.SEED.value}' "
        f"AND {prefix}kind IS DISTINCT FROM '{ChannelKind.VACANCIES.value}' "
        f"AND {prefix}username IS NOT NULL"
    )


_TG_PUBLIC_CLAUSE = _tg_public()
_YT_PUBLIC_CLAUSE = f"status = '{ChannelStatus.SEED.value}'"


class ValidationError(ValueError):
    """Invalid caller arguments (must spend no daily quota)."""


class ItemNotFound(LookupError):
    """Requested public item or channel does not exist (spends no quota)."""


def _check_limit(limit: int, *, maximum: int = MAX_LIST_LIMIT) -> int:
    if limit < 1 or limit > maximum:
        raise ValidationError(
            f"'limit' must be between 1 and {maximum}, got {limit}"
        )
    return limit


def _parse_source(raw: str) -> Source:
    try:
        return Source(raw.lower())
    except ValueError as exc:
        raise ValidationError(
            f"Invalid source {raw!r}: expected 'tg', 'yt', or 'all'"
        ) from exc


def _parse_lang(raw: str) -> Lang:
    try:
        return Lang(raw.lower())
    except ValueError as exc:
        raise ValidationError(
            f"Invalid lang {raw!r}: expected 'ru', 'en', or 'all'"
        ) from exc


def _parse_kind(kind: str | None) -> str | None:
    """A channel's kind, or a refusal naming what a kind is.

    An unknown value used to filter every channel out and answer with an
    empty list, which a reader cannot tell from nothing matching: the
    parameter reads as the platform, and ``"tg"`` is what that reading
    sends.
    """
    if kind is None or not kind.strip():
        return None
    cleaned = kind.strip().lower()
    if cleaned == ChannelKind.VACANCIES.value:
        raise ValidationError("Vacancy feeds are excluded from public MCP")
    if cleaned not in _PUBLIC_KINDS:
        raise ValidationError(
            f"Invalid kind {kind!r}: kind is the channel's type, not its "
            f"platform — one of {', '.join(sorted(_PUBLIC_KINDS))}. "
            "The platform is source: 'tg', 'yt' or 'all'."
        )
    return cleaned


def _parse_signal(signal: str | None) -> str | None:
    if signal is None or not signal.strip():
        return None
    cleaned = signal.strip().lower()
    if cleaned not in _PUBLIC_SIGNALS:
        raise ValidationError(
            f"Invalid signal {signal!r}: expected one of "
            f"{', '.join(sorted(_PUBLIC_SIGNALS))}"
        )
    return cleaned


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


# What a YouTube alert was scored on, read from the reading it points at:
# the alert keeps the expectation and the moment, and copies no count.
_YT_ALERT_OBSERVED = (
    "CASE a.kind::text WHEN 'views_spike' THEN s.views "
    "WHEN 'like_spike' THEN s.likes WHEN 'comment_spike' THEN s.comments END"
)
# The same read for a weekly entry, whose metric is named without the spike.
_YT_WEEKLY_OBSERVED = (
    "CASE e.metric::text WHEN 'views' THEN s.views "
    "WHEN 'likes' THEN s.likes WHEN 'comments' THEN s.comments END"
)


def _alert_entry(
    *,
    signal: str,
    band: int,
    value: Any,
    observed: Any,
    expected: Any,
    raised_at: Any,
) -> dict[str, Any]:
    """One alert, as every tool that shows an alert gives it.

    The same keys wherever an alert appears, each filled or null: an
    entry's composition used to follow its signal and its platform — a
    YouTube alert had no ``observed`` key at all — so a client checked
    for a value, for null and for absence alike. ``observed`` and
    ``expected`` are the count and expectation the alert was scored
    against where these were recorded: a comment spike's own, and a
    YouTube alert's count through the reading it was scored on. The
    other Telegram spikes keep neither, and say so with null.
    """
    return {
        "signal": signal,
        "band": band,
        "z_score": round(float(value), 2),
        "observed": round(float(observed), 2)
        if observed is not None
        else None,
        "expected": round(float(expected), 2)
        if expected is not None
        else None,
        "raised_at": _iso(raised_at),
    }


def _alert_of(row: Any) -> dict[str, Any]:
    """The alert in a row that carries one beside other columns."""
    return _alert_entry(
        signal=row.signal,
        band=row.band,
        value=row.value,
        observed=row.observed,
        expected=row.expected,
        raised_at=row.raised_at,
    )


def _item_chain(
    ref: str, *, platform: str, channel_ref: str
) -> list[dict[str, Any]]:
    chain: list[dict[str, Any]] = [
        {"tool": "get_top_comments", "args": {"ref": ref}},
        {"tool": "find_similar", "args": {"ref": ref}},
        {"tool": "get_channel", "args": {"ref": channel_ref}},
    ]
    if platform == "yt":
        chain.insert(
            0, {"tool": "get_video_transcript", "args": {"video_id": ref}}
        )
    return chain


async def _resolve_tg_post_key(
    session: AsyncSession, ref: ItemRef
) -> tuple[int, int, str, str | None]:
    """Verify a Telegram post belongs to a public non-vacancy seed channel."""
    assert ref.platform == "tg" and ref.msg_id is not None
    if ref.channel_id is not None:
        row = (
            await session.execute(
                text(
                    f"SELECT tg_id, username, title FROM tg_channels "
                    f"WHERE tg_id = :cid AND {_TG_PUBLIC_CLAUSE}"
                ),
                {"cid": ref.channel_id},
            )
        ).one_or_none()
    elif ref.username is not None:
        row = (
            await session.execute(
                text(
                    f"SELECT tg_id, username, title FROM tg_channels "
                    f"WHERE lower(username) = :u AND {_TG_PUBLIC_CLAUSE}"
                ),
                {"u": ref.username},
            )
        ).one_or_none()
    else:
        raise ValidationError("Invalid Telegram post reference")
    if row is None:
        raise ItemNotFound(f"Public Telegram post {ref!r} not found")
    return (
        int(row.tg_id),
        int(ref.msg_id),
        str(row.title or row.username or row.tg_id),
        str(row.username) if row.username else None,
    )


async def _verify_yt_seed_video(
    session: AsyncSession, video_id: str
) -> dict[str, Any]:
    row = (
        (
            await session.execute(
                text(
                    f"""
                SELECT v.video_id, v.channel_id,
                       COALESCE(rc.payload #>> '{{snippet,title}}', v.channel_id) AS channel_title,
                       v.payload #>> '{{snippet,title}}' AS title,
                       v.payload #>> '{{snippet,description}}' AS description,
                       v.payload #>> '{{snippet,publishedAt}}' AS published_at,
                       v.payload #>> '{{contentDetails,duration}}' AS duration,
                       c.lang::text AS lang,
                       c.kind::text AS kind
                  FROM yt_raw_videos v
                  JOIN yt_channels c ON c.channel_id = v.channel_id
                  LEFT JOIN yt_raw_channels rc ON rc.channel_id = v.channel_id
                 WHERE v.video_id = :vid AND c.{_YT_PUBLIC_CLAUSE}
                """
                ),
                {"vid": video_id},
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise ItemNotFound(f"Public YouTube video 'yt:{video_id}' not found")
    return dict(row)


def build_search_spec(
    *,
    source: str = "all",
    lang: str = "all",
    days: int | None = None,
    since: str | None = None,
    until: str | None = None,
    kind: str | None = None,
    channel: str | None = None,
    limit: int = 10,
    now: datetime,
) -> SearchFilterSpec:
    """Validate search filters before touching quota or vector workers."""
    try:
        window = parse_date_window(
            days=days, since=since, until=until, now=now
        )
        ch_ref = parse_channel_ref(channel) if channel else None
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    return SearchFilterSpec(
        source=_parse_source(source),
        lang=_parse_lang(lang),
        window=window,
        kind=_parse_kind(kind),
        channel=ch_ref,
        limit=_check_limit(limit),
    )


async def search_content(
    session: AsyncSession,
    *,
    query: str,
    mode: str,
    spec: SearchFilterSpec,
    model: EmbeddingModel | None = None,
    model_key: str = MODEL_KEY,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 1: ``search_content`` (``hybrid`` or ``keyword``)."""
    mode_norm = mode.strip().lower()
    if mode_norm not in {"hybrid", "keyword"}:
        raise ValidationError(
            f"Invalid mode {mode!r}: expected 'hybrid' or 'keyword'"
        )
    if not has_search_term(query):
        raise ValidationError(
            "query must contain at least 2 alphanumeric characters"
        )
    if mode_norm == "keyword":
        items = await keyword_search(session, query=query, spec=spec)
    else:
        assert model is not None
        items = await hybrid_search(
            session, model, query=query, spec=spec, model_key=model_key
        )
    data = {
        "mode": mode_norm,
        "count": len(items),
        "items": [item.as_dict() for item in items],
    }
    chain: list[dict[str, Any]] = []
    if items:
        first = items[0]
        chain.append({"tool": "get_item", "args": {"ref": first.ref}})
        if first.platform == "yt":
            chain.append(
                {
                    "tool": "get_video_transcript",
                    "args": {
                        "video_id": first.ref,
                        "start_sec": first.at_sec or 0,
                    },
                }
            )
        chain.append({"tool": "get_top_comments", "args": {"ref": first.ref}})
        chain.append({"tool": "find_similar", "args": {"ref": first.ref}})
    return data, chain


async def _post_spread(
    session: AsyncSession, channel_id: int, msg_id: int
) -> dict[str, Any]:
    """Distinct unaffiliated public seed families carrying this TG post."""
    own_family = await session.scalar(
        text(
            "SELECT COALESCE(family_key, :cid)::text "
            "FROM tg_channel_families WHERE channel_id = :cid"
        ),
        {"cid": channel_id},
    )
    own_key = own_family or str(channel_id)
    rows = (
        await session.execute(
            text(
                f"""
                SELECT COALESCE(f.family_key, s.tg_id)::text AS fam,
                       s.tg_id, s.username, s.title,
                       min(e.kind::text) AS edge_kind,
                       min(e.published_at) AS first_at
                  FROM tg_edges e
                  JOIN tg_channels s ON s.tg_id = e.src_channel_id
                  LEFT JOIN tg_channel_families f ON f.channel_id = s.tg_id
                 WHERE e.dst_channel_id = :cid
                   AND e.dst_msg_id = :mid
                   AND {_tg_public("s")}
                   AND COALESCE(f.family_key, s.tg_id)::text <> :own
                 GROUP BY fam, s.tg_id, s.username, s.title
                 ORDER BY first_at ASC
                """
            ),
            {"cid": channel_id, "mid": msg_id, "own": own_key},
        )
    ).all()
    seen_families: dict[str, dict[str, Any]] = {}
    for row in rows:
        if row.fam not in seen_families:
            seen_families[row.fam] = {
                "channel": row.title or row.username or str(row.tg_id),
                "channel_ref": f"@{row.username}",
                "edge_kind": row.edge_kind,
                "at": _iso(row.first_at),
            }
    families = list(seen_families.values())
    return {
        "distinct_families": len(families),
        "carriers": families[:10],
    }


async def _weekly_entry(
    session: AsyncSession,
    *,
    channel_id: int | None,
    msg_id: int | None,
    video_id: str | None,
) -> dict[str, Any] | None:
    """The item's entry on a stored weekly list, where it has one.

    The alert of a Telegram post that is not a comment spike keeps
    neither the count it crossed with nor the expectation it was scored
    against; the weekly entry keeps both. It is another measurement and
    is kept apart from the alerts: a post's best score over every
    reading of its week, each against the baseline run in force when it
    was taken, where an alert is the score of the reading that first
    crossed. A post is on one list at most — a week's is the week it
    was published in — so the newest entry is the only one.
    """
    if video_id is not None:
        row = (
            await session.execute(
                text(
                    f"""
                    SELECT l.week_start, e.rank, e.metric::text, e.value,
                           e.expected, e.scored_at,
                           {_YT_WEEKLY_OBSERVED} AS observed
                      FROM yt_weekly_entries e
                      JOIN yt_weekly_lists l ON l.id = e.list_id
                      LEFT JOIN yt_raw_video_stats s
                        ON s.video_id = e.video_id AND s.observed_at = e.scored_at
                     WHERE e.video_id = :vid
                     ORDER BY l.week_start DESC LIMIT 1
                    """
                ),
                {"vid": video_id},
            )
        ).one_or_none()
    else:
        assert channel_id is not None and msg_id is not None
        row = (
            await session.execute(
                text(
                    """
                    SELECT l.week_start, e.rank, e.metric::text, e.value,
                           e.observed, e.expected, e.scored_at
                      FROM tg_weekly_entries e
                      JOIN tg_weekly_lists l ON l.id = e.list_id
                     WHERE e.channel_id = :cid AND e.msg_id = :mid
                     ORDER BY l.week_start DESC LIMIT 1
                    """
                ),
                {"cid": channel_id, "mid": msg_id},
            )
        ).one_or_none()
    if row is None:
        return None
    return {
        "week_start": _iso(row.week_start),
        "rank": row.rank,
        "metric": row.metric,
        "z_score": round(float(row.value), 2),
        "observed": (
            round(float(row.observed), 2) if row.observed is not None else None
        ),
        "expected": round(float(row.expected), 2),
        "scored_at": _iso(row.scored_at),
    }


async def get_item(
    session: AsyncSession, *, ref: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 2: ``get_item`` (full post or video + summaries + metrics + spread)."""
    try:
        parsed = parse_item_ref(ref)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    if parsed.platform == "tg":
        cid, mid, ch_title, username = await _resolve_tg_post_key(
            session, parsed
        )
        msg = (
            await session.execute(
                text(
                    "SELECT payload ->> 'message' AS body, "
                    "(payload ->> 'date')::timestamptz AS published_at "
                    "FROM tg_raw_messages "
                    "WHERE channel_id = :cid AND msg_id = :mid"
                ),
                {"cid": cid, "mid": mid},
            )
        ).one_or_none()
        if msg is None:
            raise ItemNotFound(f"Telegram post tg:{cid}:{mid} not found")
        metric = (
            await session.execute(
                text(
                    "SELECT observed_at, views, forwards, reactions, comments "
                    "FROM tg_message_metrics "
                    "WHERE channel_id = :cid AND msg_id = :mid "
                    "ORDER BY observed_at DESC LIMIT 1"
                ),
                {"cid": cid, "mid": mid},
            )
        ).one_or_none()
        baselines = (
            await session.execute(
                text(
                    """
                    SELECT metric::text, median, samples
                      FROM tg_channel_baselines
                     WHERE channel_id = :cid
                       AND run_id = (
                           SELECT max(id) FROM tg_baseline_runs
                            WHERE completed_at IS NOT NULL
                       )
                    """
                ),
                {"cid": cid},
            )
        ).all()
        alerts = (
            await session.execute(
                text(
                    "SELECT kind::text AS signal, band, value, observed, "
                    "expected, raised_at FROM tg_alerts "
                    "WHERE channel_id = :cid AND msg_id = :mid "
                    "AND folded_into IS NULL "
                    "ORDER BY raised_at DESC, value DESC"
                ),
                {"cid": cid, "mid": mid},
            )
        ).all()
        spread = await _post_spread(session, cid, mid)
        canonical = f"tg:{cid}:{mid}"
        ch_ref = f"@{username}" if username else f"tg:{cid}"
        data: dict[str, Any] = {
            "ref": canonical,
            "platform": "tg",
            "channel": ch_title,
            "channel_ref": ch_ref,
            "published_at": _iso(msg.published_at),
            "link": post_link(cid, mid, username),
            "text": msg.body or "",
            "metrics": (
                {
                    "observed_at": _iso(metric.observed_at),
                    "views": metric.views,
                    "forwards": metric.forwards,
                    "reactions_total": reactions_total(metric.reactions),
                    "comments": metric.comments,
                }
                if metric is not None
                else None
            ),
            "baseline_medians": {
                r.metric: round(float(r.median), 2) for r in baselines
            },
            "alerts": [_alert_of(r) for r in alerts],
            "weekly": await _weekly_entry(
                session, channel_id=cid, msg_id=mid, video_id=None
            ),
            "spread": spread,
        }
        return data, _item_chain(canonical, platform="tg", channel_ref=ch_ref)

    assert parsed.video_id is not None
    vid = parsed.video_id
    video = await _verify_yt_seed_video(session, vid)
    summary = (
        await session.execute(
            text(
                "SELECT lang::text, text, text_ru, summarized_at "
                "FROM yt_video_summaries WHERE video_id = :vid"
            ),
            {"vid": vid},
        )
    ).one_or_none()
    stat = (
        await session.execute(
            text(
                "SELECT observed_at, views, likes, comments "
                "FROM yt_raw_video_stats WHERE video_id = :vid "
                "ORDER BY observed_at DESC LIMIT 1"
            ),
            {"vid": vid},
        )
    ).one_or_none()
    baselines = (
        await session.execute(
            text(
                """
                SELECT format::text, metric::text, median
                  FROM yt_channel_baselines
                 WHERE channel_id = :cid
                   AND run_id = (
                       SELECT max(id) FROM yt_baseline_runs
                        WHERE completed_at IS NOT NULL
                   )
                """
            ),
            {"cid": video["channel_id"]},
        )
    ).all()
    alerts = (
        await session.execute(
            text(
                f"""
                SELECT a.kind::text AS signal, a.band, a.value, a.expected,
                       a.raised_at, {_YT_ALERT_OBSERVED} AS observed
                  FROM yt_alerts a
                  LEFT JOIN yt_raw_video_stats s
                    ON s.video_id = a.video_id AND s.observed_at = a.scored_at
                 WHERE a.video_id = :vid AND a.folded_into IS NULL
                 ORDER BY a.raised_at DESC, a.value DESC
                """
            ),
            {"vid": vid},
        )
    ).all()
    canonical = f"yt:{vid}"
    ch_ref = f"yt:{video['channel_id']}"
    data = {
        "ref": canonical,
        "platform": "yt",
        "channel": video["channel_title"],
        "channel_ref": ch_ref,
        "lang": video["lang"],
        "kind": video["kind"],
        "title": video["title"],
        "published_at": video["published_at"],
        "duration": video["duration"],
        "link": video_link(vid),
        "description": video["description"] or "",
        "summary": (
            {
                "lang": summary.lang,
                "text": summary.text,
                "text_ru": summary.text_ru,
                "summarized_at": _iso(summary.summarized_at),
            }
            if summary is not None
            else None
        ),
        "metrics": (
            {
                "observed_at": _iso(stat.observed_at),
                "views": stat.views,
                "likes": stat.likes,
                "comments": stat.comments,
            }
            if stat is not None
            else None
        ),
        "baseline_medians": {
            f"{r.format}:{r.metric}": round(float(r.median), 2)
            for r in baselines
        },
        "alerts": [_alert_of(r) for r in alerts],
        "weekly": await _weekly_entry(
            session, channel_id=None, msg_id=None, video_id=vid
        ),
    }
    return data, _item_chain(canonical, platform="yt", channel_ref=ch_ref)


def _fmt_sec(sec: int) -> str:
    h, rem = divmod(max(sec, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


async def get_video_transcript(
    session: AsyncSession,
    *,
    video_id: str,
    start_sec: int = 0,
    end_sec: int | None = None,
    max_chars: int | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 3: ``get_video_transcript`` (time-range sliced with hard cap)."""
    vid = parse_video_id(video_id)
    if vid is None:
        raise ValidationError(f"Invalid YouTube video_id or URL: {video_id!r}")
    if start_sec < 0:
        raise ValidationError(f"'start_sec' must be >= 0, got {start_sec}")
    if end_sec is not None and end_sec <= start_sec:
        raise ValidationError("'end_sec' must be greater than 'start_sec'")
    cap = (
        settings.mcp_transcript_default_chars
        if max_chars is None
        else max_chars
    )
    if cap < 1 or cap > settings.mcp_transcript_max_chars:
        raise ValidationError(
            f"'max_chars' must be between 1 and "
            f"{settings.mcp_transcript_max_chars}, got {cap}"
        )

    video = await _verify_yt_seed_video(session, vid)
    track = (
        await session.execute(
            text(
                "SELECT lang::text, kind::text, lines "
                "FROM yt_raw_subtitles WHERE video_id = :vid "
                "ORDER BY CASE WHEN lang::text = 'en' THEN 0 ELSE 1 END LIMIT 1"
            ),
            {"vid": vid},
        )
    ).one_or_none()
    if track is None:
        raise ItemNotFound(f"No stored transcript for 'yt:{vid}'")

    start_ms = start_sec * 1000
    end_ms = end_sec * 1000 if end_sec is not None else None
    parts: list[str] = []
    used = 0
    has_more = False
    next_start_sec: int | None = None
    last_sec = start_sec

    for line in track.lines or []:
        if not isinstance(line, dict):
            continue
        t_ms = int(line.get("start") or 0)
        if t_ms < start_ms:
            continue
        if end_ms is not None and t_ms > end_ms:
            break
        t_sec = t_ms // 1000
        body = " ".join(str(line.get("text") or "").split())
        if not body:
            continue
        entry = f"[{_fmt_sec(t_sec)}] {body}"
        if parts and used + len(entry) + 1 > cap:
            has_more = True
            next_start_sec = t_sec
            break
        if not parts and len(entry) > cap:
            entry = entry[:cap]
            has_more = True
            next_start_sec = t_sec + 1
            parts.append(entry)
            used = len(entry)
            break
        parts.append(entry)
        used += len(entry) + (1 if len(parts) > 1 else 0)
        last_sec = t_sec

    ref = f"yt:{vid}"
    chain: list[dict[str, Any]] = []
    if has_more and next_start_sec is not None:
        chain.append(
            {
                "tool": "get_video_transcript",
                "args": {"video_id": ref, "start_sec": next_start_sec},
            }
        )
    chain.extend(
        [
            {"tool": "get_item", "args": {"ref": ref}},
            {"tool": "get_top_comments", "args": {"ref": ref}},
        ]
    )
    return (
        {
            "ref": ref,
            "title": video["title"],
            "channel": video["channel_title"],
            "lang": track.lang,
            "kind": track.kind,
            "start_sec": start_sec,
            "last_sec": last_sec,
            "has_more": has_more,
            "next_start_sec": next_start_sec,
            "text": "\n".join(parts),
        },
        chain,
    )


async def get_top_comments(
    session: AsyncSession, *, ref: str, limit: int = 20
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 4: ``get_top_comments`` reusing ``db.tg_comments``/``yt_comments``."""
    _check_limit(limit, maximum=MAX_COMMENTS_LIMIT)
    try:
        parsed = parse_item_ref(ref)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    if parsed.platform == "tg":
        cid, mid, ch_title, username = await _resolve_tg_post_key(
            session, parsed
        )
        top = await load_post_comments(
            session, channel_id=cid, msg_id=mid, limit=limit
        )
        canonical = f"tg:{cid}:{mid}"
        ch_ref = f"@{username}" if username else f"tg:{cid}"
        if top is None or top.read_at is None:
            return (
                {
                    "ref": canonical,
                    "platform": "tg",
                    "channel": ch_title,
                    "total_comments": top.total if top is not None else 0,
                    "comments": [],
                },
                [{"tool": "get_item", "args": {"ref": canonical}}],
            )
        return (
            {
                "ref": canonical,
                "platform": "tg",
                "channel": ch_title,
                "total_comments": top.total,
                "comments": [
                    {
                        "date": c.date,
                        "reactions": c.reactions,
                        "text": c.text,
                    }
                    for c in top.comments
                ],
            },
            [
                {"tool": "get_item", "args": {"ref": canonical}},
                {"tool": "find_similar", "args": {"ref": canonical}},
                {"tool": "get_channel", "args": {"ref": ch_ref}},
            ],
        )

    assert parsed.video_id is not None
    vid = parsed.video_id
    video = await _verify_yt_seed_video(session, vid)
    top_yt = await load_video_comments(session, video_id=vid, limit=limit)
    canonical = f"yt:{vid}"
    ch_ref = f"yt:{video['channel_id']}"
    if top_yt is None or top_yt.read_at is None:
        return (
            {
                "ref": canonical,
                "platform": "yt",
                "channel": video["channel_title"],
                "total_threads": top_yt.total if top_yt is not None else 0,
                "threads": [],
            },
            [{"tool": "get_item", "args": {"ref": canonical}}],
        )
    return (
        {
            "ref": canonical,
            "platform": "yt",
            "channel": video["channel_title"],
            "total_threads": top_yt.total,
            "threads": [
                {
                    "date": t.date,
                    "likes": t.likes,
                    "text": t.text,
                    "by_video_owner": t.by_video_owner,
                    "replies": [
                        {
                            "date": r.date,
                            "likes": r.likes,
                            "text": r.text,
                            "by_video_owner": r.by_video_owner,
                        }
                        for r in t.replies
                    ],
                }
                for t in top_yt.threads
            ],
        },
        [
            {"tool": "get_item", "args": {"ref": canonical}},
            {"tool": "find_similar", "args": {"ref": canonical}},
            {"tool": "get_channel", "args": {"ref": ch_ref}},
        ],
    )


async def resolve_similarity_target(
    session: AsyncSession, *, ref: str, model_key: str = MODEL_KEY
) -> tuple[Any, tuple[int, int] | None, str | None, str]:
    """Validate and fetch stored target vector for ``find_similar``."""
    try:
        parsed = parse_item_ref(ref)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    if parsed.platform == "tg":
        cid, mid, _, _ = await _resolve_tg_post_key(session, parsed)
        vec_blob = await session.scalar(
            text(
                "SELECT vec FROM tg_post_embeddings "
                "WHERE channel_id = :cid AND msg_id = :mid "
                "AND model_key = :model_key"
            ),
            {"cid": cid, "mid": mid, "model_key": model_key},
        )
        if vec_blob is None:
            raise ItemNotFound(
                f"No stored embedding for Telegram post 'tg:{cid}:{mid}'"
            )
        return decode(bytes(vec_blob)), (cid, mid), None, f"tg:{cid}:{mid}"

    assert parsed.video_id is not None
    vid = parsed.video_id
    await _verify_yt_seed_video(session, vid)
    found = (
        await video_vectors(session, video_ids=[vid], model_key=model_key)
    ).get(vid)
    if found is None or (found.title is None and found.summary is None):
        raise ItemNotFound(f"No stored embedding for YouTube video 'yt:{vid}'")
    if found.summary is not None and found.title is not None:
        vec = blend(decode(found.summary), decode(found.title), SUMMARY_WEIGHT)
    elif found.title is not None:
        vec = decode(found.title)
    else:
        assert found.summary is not None
        vec = decode(found.summary)
    return vec, None, vid, f"yt:{vid}"


async def find_similar(
    session: AsyncSession,
    *,
    target_vector: Any,
    exclude_tg: tuple[int, int] | None,
    exclude_yt: str | None,
    canonical_ref: str,
    spec: SearchFilterSpec,
    model_key: str = MODEL_KEY,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 5: ``find_similar`` (stored vectors only, no model run)."""
    items = await similar_search(
        session,
        target_vector=target_vector,
        exclude_tg=exclude_tg,
        exclude_yt=exclude_yt,
        spec=spec,
        model_key=model_key,
    )
    chain: list[dict[str, Any]] = []
    if items:
        chain.append({"tool": "get_item", "args": {"ref": items[0].ref}})
        chain.append(
            {"tool": "get_top_comments", "args": {"ref": items[0].ref}}
        )
    return (
        {
            "source_ref": canonical_ref,
            "count": len(items),
            "items": [item.as_dict() for item in items],
        },
        chain,
    )


async def get_outliers(
    session: AsyncSession,
    *,
    source: str = "all",
    lang: str = "all",
    days: int | None = 30,
    kind: str | None = None,
    signal: str | None = None,
    limit: int = 10,
    now: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 6: ``get_outliers`` (alert heads only, public seed channels)."""
    src = _parse_source(source)
    ln = _parse_lang(lang)
    k = _parse_kind(kind)
    sig = _parse_signal(signal)
    lim = _check_limit(limit)
    try:
        window = parse_date_window(days=days, since=None, until=None, now=now)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    rows_out: list[dict[str, Any]] = []
    params: dict[str, Any] = {"limit": lim}
    since_clause_tg = ""
    since_clause_yt = ""
    if window.since is not None:
        params["since"] = window.since
        since_clause_tg = "AND a.raised_at >= :since"
        since_clause_yt = "AND a.raised_at >= :since"

    if src.telegram:
        filters = [_tg_public("c"), "a.folded_into IS NULL"]
        if ln is not Lang.ALL:
            filters.append("c.lang::text = :lang")
            params["lang"] = ln.value
        if k is not None:
            filters.append("c.kind::text = :kind")
            params["kind"] = k
        if sig is not None:
            filters.append("a.kind::text = :signal")
            params["signal"] = sig
        rows = await session.execute(
            text(
                f"""
                SELECT a.channel_id, a.msg_id, a.kind::text AS signal, a.band,
                       a.value, a.observed, a.expected, a.raised_at,
                       c.username, COALESCE(c.title, c.username) AS channel,
                       c.lang::text AS lang, c.kind::text AS ch_kind,
                       left(m.payload ->> 'message', 240) AS excerpt,
                       (m.payload ->> 'date')::timestamptz AS published_at
                  FROM tg_alerts a
                  JOIN tg_channels c ON c.tg_id = a.channel_id
                  LEFT JOIN tg_raw_messages m
                    ON m.channel_id = a.channel_id AND m.msg_id = a.msg_id
                 WHERE {" AND ".join(filters)} {since_clause_tg}
                 ORDER BY a.value DESC, a.raised_at DESC
                 LIMIT :limit
                """
            ),
            params,
        )
        for r in rows:
            rows_out.append(
                {
                    "ref": f"tg:{r.channel_id}:{r.msg_id}",
                    "platform": "tg",
                    "channel": r.channel,
                    "channel_ref": f"@{r.username}",
                    "lang": r.lang,
                    "kind": r.ch_kind,
                    "published_at": _iso(r.published_at),
                    "link": post_link(r.channel_id, r.msg_id, r.username),
                    "excerpt": " ".join((r.excerpt or "").split()),
                    **_alert_of(r),
                }
            )

    if src.youtube:
        filters = [f"c.{_YT_PUBLIC_CLAUSE}", "a.folded_into IS NULL"]
        if ln is not Lang.ALL:
            filters.append("c.lang::text = :lang")
            params["lang"] = ln.value
        if k is not None:
            filters.append("c.kind::text = :kind")
            params["kind"] = k
        if sig is not None:
            filters.append("a.kind::text = :signal")
            params["signal"] = sig
        rows = await session.execute(
            text(
                f"""
                SELECT a.video_id, a.kind::text AS signal, a.band,
                       a.value, a.expected, a.raised_at,
                       {_YT_ALERT_OBSERVED} AS observed,
                       v.channel_id,
                       COALESCE(rc.payload #>> '{{snippet,title}}', v.channel_id) AS channel,
                       c.lang::text AS lang, c.kind::text AS ch_kind,
                       v.payload #>> '{{snippet,title}}' AS title,
                       v.payload #>> '{{snippet,publishedAt}}' AS published_at
                  FROM yt_alerts a
                  JOIN yt_raw_videos v ON v.video_id = a.video_id
                  JOIN yt_channels c ON c.channel_id = v.channel_id
                  LEFT JOIN yt_raw_channels rc ON rc.channel_id = v.channel_id
                  LEFT JOIN yt_raw_video_stats s
                    ON s.video_id = a.video_id AND s.observed_at = a.scored_at
                 WHERE {" AND ".join(filters)} {since_clause_yt}
                 ORDER BY a.value DESC, a.raised_at DESC
                 LIMIT :limit
                """
            ),
            params,
        )
        for r in rows:
            rows_out.append(
                {
                    "ref": f"yt:{r.video_id}",
                    "platform": "yt",
                    "channel": r.channel,
                    "channel_ref": f"yt:{r.channel_id}",
                    "lang": r.lang,
                    "kind": r.ch_kind,
                    "published_at": r.published_at,
                    "link": video_link(r.video_id),
                    "title": r.title,
                    **_alert_of(r),
                }
            )

    rows_out.sort(key=lambda item: float(item["z_score"]), reverse=True)
    selected = rows_out[:lim]
    chain: list[dict[str, Any]] = []
    if selected:
        chain.append({"tool": "get_item", "args": {"ref": selected[0]["ref"]}})
        chain.append(
            {"tool": "get_top_comments", "args": {"ref": selected[0]["ref"]}}
        )
    return {"count": len(selected), "items": selected}, chain


async def get_radar_gaps(
    session: AsyncSession,
    *,
    days: int | None = None,
    limit: int = 10,
    now: datetime,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 7: ``get_radar_gaps`` (``verdict = 'passed'`` only)."""
    lim = _check_limit(limit)
    try:
        window = parse_date_window(days=days, since=None, until=None, now=now)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    params: dict[str, Any] = {"limit": lim}
    since_sql = ""
    if window.since is not None:
        since_sql = "AND r.checked_at >= :since"
        params["since"] = window.since
    rows = await session.execute(
        text(
            f"""
            SELECT r.video_id, r.checked_at, r.basis::text, r.similarity, r.families,
                   v.channel_id,
                   COALESCE(rc.payload #>> '{{snippet,title}}', v.channel_id) AS channel,
                   v.payload #>> '{{snippet,title}}' AS title,
                   v.payload #>> '{{snippet,publishedAt}}' AS published_at,
                   a.kind::text AS signal, a.value AS alert_value,
                   s.text AS summary_text, s.text_ru AS summary_ru
              FROM yt_radar_candidates r
              JOIN yt_raw_videos v ON v.video_id = r.video_id
              JOIN yt_channels c ON c.channel_id = v.channel_id
              LEFT JOIN yt_raw_channels rc ON rc.channel_id = v.channel_id
              LEFT JOIN yt_alerts a ON a.id = r.alert_id
              LEFT JOIN yt_video_summaries s ON s.video_id = r.video_id
             WHERE r.verdict::text = 'passed' AND c.{_YT_PUBLIC_CLAUSE} {since_sql}
             ORDER BY r.checked_at DESC
             LIMIT :limit
            """
        ),
        params,
    )
    items = [
        {
            "ref": f"yt:{r.video_id}",
            "channel": r.channel,
            "channel_ref": f"yt:{r.channel_id}",
            "title": r.title,
            "published_at": r.published_at,
            "checked_at": _iso(r.checked_at),
            "basis": r.basis,
            "signal": r.signal,
            "alert_value": (
                round(float(r.alert_value), 2)
                if r.alert_value is not None
                else None
            ),
            "summary": r.summary_text,
            "summary_ru": r.summary_ru,
            "link": video_link(r.video_id),
        }
        for r in rows
    ]
    chain: list[dict[str, Any]] = []
    if items:
        first_ref = items[0]["ref"]
        chain = [
            {
                "tool": "get_video_transcript",
                "args": {"video_id": first_ref},
            },
            {"tool": "get_top_comments", "args": {"ref": first_ref}},
            {"tool": "find_similar", "args": {"ref": first_ref}},
        ]
    return {"count": len(items), "items": items}, chain


async def get_weekly_top(
    session: AsyncSession,
    *,
    source: str = "all",
    lang: str = "all",
    week: str | None = None,
    limit: int = 10,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 8: ``get_weekly_top`` (latest ended week by default)."""
    src = _parse_source(source)
    ln = _parse_lang(lang)
    lim = _check_limit(limit)
    week_date: date | None = None
    if week is not None:
        try:
            week_date = date.fromisoformat(week.strip())
        except ValueError as exc:
            raise ValidationError(
                f"Invalid week {week!r}: expected YYYY-MM-DD Monday date"
            ) from exc
        if week_date.weekday() != 0:
            raise ValidationError(
                f"week {week!r} must be a Monday date (YYYY-MM-DD)"
            )

    items: list[dict[str, Any]] = []
    if src.telegram:
        target_week = week_date or await session.scalar(
            text("SELECT max(week_start) FROM tg_weekly_lists")
        )
        if target_week is not None:
            filters = [
                "l.week_start = :week",
                _tg_public("c"),
            ]
            params: dict[str, Any] = {"week": target_week, "limit": lim}
            if ln is not Lang.ALL:
                filters.append("c.lang::text = :lang")
                params["lang"] = ln.value
            rows = await session.execute(
                text(
                    f"""
                    SELECT l.week_start, e.rank, e.channel_id, e.msg_id,
                           e.metric::text, e.value, e.observed, e.expected,
                           e.scored_at,
                           c.username, COALESCE(c.title, c.username) AS channel,
                           c.lang::text AS lang,
                           left(m.payload ->> 'message', 240) AS excerpt
                      FROM tg_weekly_entries e
                      JOIN tg_weekly_lists l ON l.id = e.list_id
                      JOIN tg_channels c ON c.tg_id = e.channel_id
                      LEFT JOIN tg_raw_messages m
                        ON m.channel_id = e.channel_id AND m.msg_id = e.msg_id
                     WHERE {" AND ".join(filters)}
                     ORDER BY e.rank ASC
                     LIMIT :limit
                    """
                ),
                params,
            )
            for r in rows:
                items.append(
                    {
                        "ref": f"tg:{r.channel_id}:{r.msg_id}",
                        "platform": "tg",
                        "week_start": _iso(r.week_start),
                        "rank": r.rank,
                        "channel": r.channel,
                        "channel_ref": f"@{r.username}",
                        "lang": r.lang,
                        "metric": r.metric,
                        "z_score": round(float(r.value), 2),
                        "observed": round(float(r.observed), 2),
                        "expected": round(float(r.expected), 2),
                        "scored_at": _iso(r.scored_at),
                        "link": post_link(r.channel_id, r.msg_id, r.username),
                        "excerpt": " ".join((r.excerpt or "").split()),
                    }
                )

    if src.youtube:
        target_week = week_date or await session.scalar(
            text("SELECT max(week_start) FROM yt_weekly_lists")
        )
        if target_week is not None:
            filters = ["l.week_start = :week", f"c.{_YT_PUBLIC_CLAUSE}"]
            params = {"week": target_week, "limit": lim}
            if ln is not Lang.ALL:
                filters.append("l.route::text = :lang")
                params["lang"] = ln.value
            rows = await session.execute(
                text(
                    f"""
                    SELECT l.week_start, l.route::text AS lang, e.rank,
                           e.channel_id, e.video_id, e.metric::text,
                           e.value, e.expected, e.scored_at,
                           {_YT_WEEKLY_OBSERVED} AS observed,
                           COALESCE(rc.payload #>> '{{snippet,title}}', e.channel_id) AS channel,
                           v.payload #>> '{{snippet,title}}' AS title
                      FROM yt_weekly_entries e
                      JOIN yt_weekly_lists l ON l.id = e.list_id
                      JOIN yt_channels c ON c.channel_id = e.channel_id
                      LEFT JOIN yt_raw_channels rc ON rc.channel_id = e.channel_id
                      LEFT JOIN yt_raw_videos v ON v.video_id = e.video_id
                      LEFT JOIN yt_raw_video_stats s
                        ON s.video_id = e.video_id AND s.observed_at = e.scored_at
                     WHERE {" AND ".join(filters)}
                     ORDER BY l.route::text, e.rank ASC
                     LIMIT :limit
                    """
                ),
                params,
            )
            for r in rows:
                items.append(
                    {
                        "ref": f"yt:{r.video_id}",
                        "platform": "yt",
                        "week_start": _iso(r.week_start),
                        "rank": r.rank,
                        "channel": r.channel,
                        "channel_ref": f"yt:{r.channel_id}",
                        "lang": r.lang,
                        "metric": r.metric,
                        "z_score": round(float(r.value), 2),
                        "observed": (
                            round(float(r.observed), 2)
                            if r.observed is not None
                            else None
                        ),
                        "expected": round(float(r.expected), 2),
                        "scored_at": _iso(r.scored_at),
                        "link": video_link(r.video_id),
                        "title": r.title,
                    }
                )

    chain = (
        [{"tool": "get_item", "args": {"ref": items[0]["ref"]}}]
        if items
        else []
    )
    return {"count": len(items), "items": items[:lim]}, chain


async def _public_family_members(
    session: AsyncSession, *, platform: str, channel_id: str
) -> list[dict[str, Any]]:
    fam_key = await session.scalar(
        text(
            "SELECT family_key FROM channel_families "
            "WHERE platform = :p AND channel_id = :cid"
        ),
        {"p": platform, "cid": channel_id},
    )
    if fam_key is None:
        return []
    members = (
        await session.execute(
            text(
                "SELECT platform, channel_id FROM channel_families "
                "WHERE family_key = :fk ORDER BY platform, channel_id"
            ),
            {"fk": fam_key},
        )
    ).all()
    tg_ids = [int(m.channel_id) for m in members if m.platform == "tg"]
    yt_ids = [str(m.channel_id) for m in members if m.platform == "yt"]
    out: list[dict[str, Any]] = []
    if tg_ids:
        rows = await session.execute(
            text(
                f"SELECT tg_id, username, title, lang::text, kind::text "
                f"FROM tg_channels WHERE tg_id = ANY(:ids) AND {_TG_PUBLIC_CLAUSE}"
            ),
            {"ids": tg_ids},
        )
        for r in rows:
            out.append(
                {
                    "platform": "tg",
                    "channel_ref": f"@{r.username}",
                    "title": r.title or r.username,
                    "lang": r.lang,
                    "kind": r.kind,
                    "link": f"https://t.me/{r.username}",
                }
            )
    if yt_ids:
        rows = await session.execute(
            text(
                f"""
                SELECT c.channel_id, c.lang::text, c.kind::text,
                       COALESCE(rc.payload #>> '{{snippet,title}}', c.channel_id) AS title,
                       rc.payload #>> '{{snippet,customUrl}}' AS handle
                  FROM yt_channels c
                  LEFT JOIN yt_raw_channels rc ON rc.channel_id = c.channel_id
                 WHERE c.channel_id = ANY(:ids) AND c.{_YT_PUBLIC_CLAUSE}
                """
            ),
            {"ids": yt_ids},
        )
        for r in rows:
            out.append(
                {
                    "platform": "yt",
                    "channel_ref": f"yt:{r.channel_id}",
                    "title": r.title,
                    "handle": r.handle,
                    "lang": r.lang,
                    "kind": r.kind,
                    "link": f"https://www.youtube.com/channel/{r.channel_id}",
                }
            )
    return out


async def get_channel(
    session: AsyncSession, *, ref: str
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 9: ``get_channel`` (profile, baselines, family, alerts, citations)."""
    try:
        parsed: ChannelRef = parse_channel_ref(ref)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc

    if parsed.platform == "tg":
        if parsed.channel_id is not None:
            row = (
                await session.execute(
                    text(
                        f"SELECT tg_id, username, title, kind::text, lang::text "
                        f"FROM tg_channels WHERE tg_id = :cid AND {_TG_PUBLIC_CLAUSE}"
                    ),
                    {"cid": parsed.channel_id},
                )
            ).one_or_none()
        else:
            row = (
                await session.execute(
                    text(
                        f"SELECT tg_id, username, title, kind::text, lang::text "
                        f"FROM tg_channels WHERE lower(username) = :u AND {_TG_PUBLIC_CLAUSE}"
                    ),
                    {"u": parsed.username},
                )
            ).one_or_none()
        if row is None:
            raise ItemNotFound(f"Public Telegram channel {ref!r} not found")
        cid = int(row.tg_id)
        baselines = (
            await session.execute(
                text(
                    """
                    SELECT metric::text, median, samples
                      FROM tg_channel_baselines
                     WHERE channel_id = :cid
                       AND run_id = (
                           SELECT max(id) FROM tg_baseline_runs
                            WHERE completed_at IS NOT NULL
                       )
                    """
                ),
                {"cid": cid},
            )
        ).all()
        recent_alerts = (
            await session.execute(
                text(
                    """
                    SELECT msg_id, kind::text AS signal, band, value, observed,
                           expected, raised_at
                      FROM tg_alerts
                     WHERE channel_id = :cid AND folded_into IS NULL
                     ORDER BY raised_at DESC LIMIT 5
                    """
                ),
                {"cid": cid},
            )
        ).all()
        outgoing = (
            await session.execute(
                text(
                    f"""
                    SELECT d.tg_id, d.username, COALESCE(d.title, d.username) AS title,
                           count(*) AS edges
                      FROM tg_edges e
                      JOIN tg_channels d ON d.tg_id = e.dst_channel_id
                     WHERE e.src_channel_id = :cid AND {_tg_public("d")}
                     GROUP BY d.tg_id, d.username, d.title
                     ORDER BY edges DESC LIMIT 5
                    """
                ),
                {"cid": cid},
            )
        ).all()
        incoming = (
            await session.execute(
                text(
                    f"""
                    SELECT s.tg_id, s.username, COALESCE(s.title, s.username) AS title,
                           count(*) AS edges
                      FROM tg_edges e
                      JOIN tg_channels s ON s.tg_id = e.src_channel_id
                     WHERE e.dst_channel_id = :cid AND {_tg_public("s")}
                     GROUP BY s.tg_id, s.username, s.title
                     ORDER BY edges DESC LIMIT 5
                    """
                ),
                {"cid": cid},
            )
        ).all()
        family = await _public_family_members(
            session, platform="tg", channel_id=str(cid)
        )
        ch_ref = f"@{row.username}"
        data: dict[str, Any] = {
            "platform": "tg",
            "channel_ref": ch_ref,
            "title": row.title or row.username,
            "kind": row.kind,
            "lang": row.lang,
            "link": f"https://t.me/{row.username}",
            "baseline_medians": {
                r.metric: round(float(r.median), 2) for r in baselines
            },
            "family_members": family,
            "recent_outliers": [
                {"ref": f"tg:{cid}:{a.msg_id}", **_alert_of(a)}
                for a in recent_alerts
            ],
            "top_outgoing_citations": [
                {
                    "channel_ref": f"@{r.username}",
                    "title": r.title,
                    "count": r.edges,
                }
                for r in outgoing
            ],
            "top_incoming_citations": [
                {
                    "channel_ref": f"@{r.username}",
                    "title": r.title,
                    "count": r.edges,
                }
                for r in incoming
            ],
        }
        # No search is suggested: it would need a query, and a chain
        # entry is a call made as it stands.
        chain = (
            [
                {
                    "tool": "get_item",
                    "args": {"ref": f"tg:{cid}:{recent_alerts[0].msg_id}"},
                }
            ]
            if recent_alerts
            else []
        )
        return data, chain

    # YouTube channel lookup
    if parsed.yt_channel_id is not None:
        row = (
            await session.execute(
                text(
                    f"""
                    SELECT c.channel_id, c.kind::text, c.lang::text,
                           COALESCE(rc.payload #>> '{{snippet,title}}', c.channel_id) AS title,
                           rc.payload #>> '{{snippet,customUrl}}' AS handle
                      FROM yt_channels c
                      LEFT JOIN yt_raw_channels rc ON rc.channel_id = c.channel_id
                     WHERE c.channel_id = :cid AND c.{_YT_PUBLIC_CLAUSE}
                    """
                ),
                {"cid": parsed.yt_channel_id},
            )
        ).one_or_none()
    else:
        row = (
            await session.execute(
                text(
                    f"""
                    SELECT c.channel_id, c.kind::text, c.lang::text,
                           COALESCE(rc.payload #>> '{{snippet,title}}', c.channel_id) AS title,
                           rc.payload #>> '{{snippet,customUrl}}' AS handle
                      FROM yt_channels c
                      JOIN yt_raw_channels rc ON rc.channel_id = c.channel_id
                     WHERE lower(ltrim(COALESCE(rc.payload #>> '{{snippet,customUrl}}', ''), '@')) = :handle
                       AND c.{_YT_PUBLIC_CLAUSE}
                    """
                ),
                {"handle": parsed.yt_handle},
            )
        ).one_or_none()
    if row is None:
        raise ItemNotFound(f"Public YouTube channel {ref!r} not found")
    yt_cid = str(row.channel_id)
    baselines = (
        await session.execute(
            text(
                """
                SELECT format::text, metric::text, median
                  FROM yt_channel_baselines
                 WHERE channel_id = :cid
                   AND run_id = (
                       SELECT max(id) FROM yt_baseline_runs
                        WHERE completed_at IS NOT NULL
                   )
                """
            ),
            {"cid": yt_cid},
        )
    ).all()
    recent_alerts = (
        await session.execute(
            text(
                f"""
                SELECT a.video_id, a.kind::text AS signal, a.band, a.value,
                       a.expected, a.raised_at,
                       {_YT_ALERT_OBSERVED} AS observed,
                       v.payload #>> '{{snippet,title}}' AS title
                  FROM yt_alerts a
                  JOIN yt_raw_videos v ON v.video_id = a.video_id
                  LEFT JOIN yt_raw_video_stats s
                    ON s.video_id = a.video_id AND s.observed_at = a.scored_at
                 WHERE v.channel_id = :cid AND a.folded_into IS NULL
                 ORDER BY a.raised_at DESC LIMIT 5
                """
            ),
            {"cid": yt_cid},
        )
    ).all()
    family = await _public_family_members(
        session, platform="yt", channel_id=yt_cid
    )
    ch_ref = f"yt:{yt_cid}"
    data = {
        "platform": "yt",
        "channel_ref": ch_ref,
        "title": row.title,
        "handle": row.handle,
        "kind": row.kind,
        "lang": row.lang,
        "link": f"https://www.youtube.com/channel/{yt_cid}",
        "baseline_medians": {
            f"{r.format}:{r.metric}": round(float(r.median), 2)
            for r in baselines
        },
        "family_members": family,
        "recent_outliers": [
            {"ref": f"yt:{a.video_id}", "title": a.title, **_alert_of(a)}
            for a in recent_alerts
        ],
    }
    chain = (
        [
            {
                "tool": "get_item",
                "args": {"ref": f"yt:{recent_alerts[0].video_id}"},
            }
        ]
        if recent_alerts
        else []
    )
    return data, chain


async def search_channels(
    session: AsyncSession,
    *,
    query: str | None = None,
    source: str = "all",
    lang: str = "all",
    kind: str | None = None,
    has_family: bool | None = None,
    limit: int = 10,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tool 10: ``search_channels`` across public ``seed`` TG and YT channels.

    Each platform is asked for one row more than the limit, so a cut is
    known and said; the two lists are then interleaved, where one platform
    before the other cut the second out of every small ``limit``.
    """
    src = _parse_source(source)
    ln = _parse_lang(lang)
    k = _parse_kind(kind)
    lim = _check_limit(limit)
    q = query.strip() if query else None
    pattern = f"%{q}%" if q else None

    tg_results: list[dict[str, Any]] = []
    yt_results: list[dict[str, Any]] = []
    if src.telegram:
        clauses = [
            f"c.status = '{ChannelStatus.SEED.value}'",
            f"c.kind IS DISTINCT FROM '{ChannelKind.VACANCIES.value}'",
            "c.username IS NOT NULL",
        ]
        params: dict[str, Any] = {"limit": lim + 1}
        if ln is not Lang.ALL:
            clauses.append("c.lang::text = :lang")
            params["lang"] = ln.value
        if k is not None:
            clauses.append("c.kind::text = :kind")
            params["kind"] = k
        if pattern is not None:
            clauses.append(
                "(COALESCE(c.title, '') ILIKE :q OR c.username ILIKE :q)"
            )
            params["q"] = pattern
        if has_family is True:
            clauses.append("f.family_key IS NOT NULL")
        elif has_family is False:
            clauses.append("f.family_key IS NULL")
        rows = await session.execute(
            text(
                f"""
                SELECT c.tg_id, c.username, COALESCE(c.title, c.username) AS title,
                       c.kind::text, c.lang::text,
                       (f.family_key IS NOT NULL) AS in_family
                  FROM tg_channels c
                  LEFT JOIN tg_channel_families f ON f.channel_id = c.tg_id
                 WHERE {" AND ".join(clauses)}
                 ORDER BY (f.family_key IS NOT NULL) DESC, c.username ASC
                 LIMIT :limit
                """
            ),
            params,
        )
        for r in rows:
            tg_results.append(
                {
                    "platform": "tg",
                    "channel_ref": f"@{r.username}",
                    "title": r.title,
                    "kind": r.kind,
                    "lang": r.lang,
                    "has_family": bool(r.in_family),
                    "link": f"https://t.me/{r.username}",
                }
            )

    if src.youtube:
        clauses = [f"c.{_YT_PUBLIC_CLAUSE}"]
        params = {"limit": lim + 1}
        if ln is not Lang.ALL:
            clauses.append("c.lang::text = :lang")
            params["lang"] = ln.value
        if k is not None:
            clauses.append("c.kind::text = :kind")
            params["kind"] = k
        if pattern is not None:
            clauses.append(
                "(COALESCE(rc.payload #>> '{snippet,title}', '') ILIKE :q "
                "OR COALESCE(rc.payload #>> '{snippet,customUrl}', '') ILIKE :q)"
            )
            params["q"] = pattern
        if has_family is True:
            clauses.append("f.family_key IS NOT NULL")
        elif has_family is False:
            clauses.append("f.family_key IS NULL")
        rows = await session.execute(
            text(
                f"""
                SELECT c.channel_id, c.kind::text, c.lang::text,
                       COALESCE(rc.payload #>> '{{snippet,title}}', c.channel_id) AS title,
                       rc.payload #>> '{{snippet,customUrl}}' AS handle,
                       (f.family_key IS NOT NULL) AS in_family
                  FROM yt_channels c
                  LEFT JOIN yt_raw_channels rc ON rc.channel_id = c.channel_id
                  LEFT JOIN yt_channel_families f ON f.channel_id = c.channel_id
                 WHERE {" AND ".join(clauses)}
                 ORDER BY (f.family_key IS NOT NULL) DESC, title ASC
                 LIMIT :limit
                """
            ),
            params,
        )
        for r in rows:
            yt_results.append(
                {
                    "platform": "yt",
                    "channel_ref": f"yt:{r.channel_id}",
                    "title": r.title,
                    "handle": r.handle,
                    "kind": r.kind,
                    "lang": r.lang,
                    "has_family": bool(r.in_family),
                    "link": f"https://www.youtube.com/channel/{r.channel_id}",
                }
            )

    truncated = len(tg_results) > lim or len(yt_results) > lim
    pairs = zip_longest(tg_results[:lim], yt_results[:lim], fillvalue=None)
    selected = [
        channel for pair in pairs for channel in pair if channel is not None
    ][:lim]
    chain: list[dict[str, Any]] = (
        [{"tool": "get_channel", "args": {"ref": selected[0]["channel_ref"]}}]
        if selected
        else []
    )
    return (
        {"count": len(selected), "truncated": truncated, "channels": selected},
        chain,
    )
