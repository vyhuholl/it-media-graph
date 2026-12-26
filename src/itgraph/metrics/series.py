"""What the project tells the shared monitoring, read from what is recorded.

Every series is worked out at scrape time, from the database or from
settings, and none from a counter inside another process. That is the
point of the whole module: a collector that stopped, or that is stuck
holding everything it should and using none of it, cannot report its own
absence, and the table it stopped writing to can.

Nothing here reads `tg_raw_messages` or `tg_message_metrics`, which would cost a
scan per scrape; the poll queue says the same thing cheaply. And nothing
here reads what YouTube said about a channel or a video. Label values are
this module's own constants and the enums', never a table's data, so no
channel, video or person can reach the store.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.config import settings
from itgraph.db import yt_alerts
from itgraph.db.mcp import McpBucket, msk_day
from itgraph.db.models import (
    BackfillState,
    BaselineRun,
    Channel,
    FloodEvent,
    McpToken,
    McpUsageDay,
    Platform,
    PollState,
    RisingOffer,
    RisingOfferDay,
    WeeklyList,
    YtAlertRoute,
    YtBaselineRun,
    YtLookupRun,
    YtPassOutcome,
    YtQuotaBucket,
    YtQuotaDay,
    YtQuotaExhausted,
    YtQuotaPool,
    YtRadarDelivery,
    YtRawChannel,
    YtRefreshRun,
    YtSubtitleRun,
    YtSubtitleRunOutcome,
    YtSummaryRun,
    YtSummaryRunOutcome,
    YtWatchPass,
    YtWeeklyList,
)
from itgraph.db.models import (
    YtRisingOffer as YtOffer,
)
from itgraph.db.models import (
    YtRisingOfferDay as YtOfferDay,
)
from itgraph.db.tg_alerts import failing_alerts, outstanding_alerts
from itgraph.db.tg_backfill import awaiting_walk
from itgraph.db.tg_poll import queue_lag
from itgraph.db.tg_rising import resolutions_since
from itgraph.db.yt_quota import pool_cap
from itgraph.derive.tg_rising import RESOLVING_COMMANDS
from itgraph.schedule import in_quiet_hours
from itgraph.yt_quota import day_start, quota_day

__all__ = ["Family", "read_families", "render"]

type Labels = Mapping[str, str]


@dataclass(frozen=True, slots=True)
class Family:
    """One series, with its samples: one for each label set it has."""

    name: str
    help: str
    samples: Sequence[tuple[Labels, float]]


def _gauge(name: str, help_text: str, value: float) -> Family:
    return Family(name, help_text, [({}, value)])


def _timestamp(moment: datetime | None) -> float:
    """Seconds since the epoch, 0 for what never happened."""
    return moment.timestamp() if moment is not None else 0.0


async def _telegram(session: AsyncSession, now: datetime) -> list[Family]:
    last_poll = await session.scalar(
        select(func.max(PollState.last_polled_at))
    )
    failing = await session.scalar(
        select(func.count())
        .select_from(PollState)
        .where(PollState.consecutive_failures > 0)
    )
    lag = await queue_lag(session, now=now)
    overdue = (
        (now - lag.oldest_due_at).total_seconds()
        if lag.oldest_due_at is not None
        else 0.0
    )
    last_flood = await session.scalar(select(func.max(FloodEvent.occurred_at)))
    # The seeds the poll loop still has to walk, by the loop's own
    # predicate, and when the earliest of them was marked: its wait began
    # then, not when it was first seen.
    awaiting, earliest = (
        await session.execute(
            select(func.count(), func.min(Channel.reviewed_at))
            .select_from(Channel)
            .outerjoin(
                BackfillState, BackfillState.channel_id == Channel.tg_id
            )
            .where(*awaiting_walk())
        )
    ).one()
    waited = (now - earliest).total_seconds() if earliest is not None else 0.0
    # The journal's rolling day, by the command that resolved: the loop's
    # own count past the cap is a leak, the operator's is a choice.
    resolutions = await resolutions_since(session, now - timedelta(hours=24))
    return [
        _gauge(
            "itgraph_telegram_last_poll_timestamp_seconds",
            "When the collector last finished polling a channel.",
            _timestamp(last_poll),
        ),
        _gauge(
            "itgraph_telegram_oldest_overdue_seconds",
            "How late the poll queue's oldest due channel is.",
            overdue,
        ),
        _gauge(
            "itgraph_telegram_failing_channels",
            "Channels whose last poll failed.",
            float(failing or 0),
        ),
        _gauge(
            "itgraph_telegram_quiet_hours",
            "1 inside the collector's quiet hours, when it polls nothing.",
            1.0 if in_quiet_hours(now) else 0.0,
        ),
        _gauge(
            "itgraph_telegram_last_flood_timestamp_seconds",
            "When a rate limit was last recorded.",
            _timestamp(last_flood),
        ),
        _gauge(
            "itgraph_telegram_seeds_awaiting_history",
            "Seeds in scope whose history walk is not complete.",
            float(awaiting or 0),
        ),
        _gauge(
            "itgraph_telegram_oldest_awaiting_history_seconds",
            "How long ago the earliest seed awaiting its walk was marked.",
            max(waited, 0.0),
        ),
        Family(
            "itgraph_telegram_resolutions_24h",
            "Resolutions in the last 24 hours, by the command that made them.",
            [
                (
                    {"command": command.value},
                    float(resolutions.get(command, 0)),
                )
                for command in RESOLVING_COMMANDS
            ],
        ),
    ]


async def _ended_runs(
    session: AsyncSession, runs: Any
) -> tuple[dict[Any, datetime], Any]:
    """A pass's runs, by how they ended: the newest end of each outcome,
    and the newest run of all — its outcome and whether it was resumed.

    A run that stopped and was not resumed keeps every later run from
    asking for anything, while the schedule still fires and records: so
    the newest run's outcome is the one series that says whether anything
    is being read.
    """
    newest: dict[Any, datetime] = {}
    for outcome, ended in (
        await session.execute(
            select(runs.outcome, func.max(runs.finished_at)).group_by(
                runs.outcome
            )
        )
    ).all():
        newest[outcome] = ended
    latest = (
        await session.execute(
            select(runs.outcome, runs.resumed_at).order_by(
                runs.finished_at.desc()
            )
        )
    ).first()
    return newest, latest


def _stopped(latest: Any, halted: Any) -> float:
    """1 while the newest run stopped on what only a person mends and has
    not been resumed, else 0."""
    stopped = (
        latest is not None
        and latest.outcome == halted
        and latest.resumed_at is None
    )
    return 1.0 if stopped else 0.0


async def _youtube(session: AsyncSession, now: datetime) -> list[Family]:
    day = quota_day(now)
    spent = {
        pool: units
        for pool, units in await session.execute(
            select(YtQuotaDay.pool, YtQuotaDay.spent).where(
                YtQuotaDay.day == day
            )
        )
    }
    exhausted = set(
        await session.scalars(
            select(YtQuotaExhausted.bucket).where(YtQuotaExhausted.day == day)
        )
    )
    last_pass = await session.scalar(
        select(func.max(YtWatchPass.finished_at)).where(
            YtWatchPass.outcome == YtPassOutcome.COMPLETE
        )
    )
    # The quota day's passes, by how they ended and how many put work off:
    # ran ahead of pace, and deferred a daily check or the reading of a
    # video older than a week. A pass is a quarter of an hour. The passes
    # are counted, not what they deferred — one ahead of pace counts the
    # same overdue check again every time.
    since = day_start(now)
    passes = {
        outcome: count
        for outcome, count in await session.execute(
            select(YtWatchPass.outcome, func.count())
            .where(YtWatchPass.started_at >= since)
            .group_by(YtWatchPass.outcome)
        )
    }
    deferring = await session.scalar(
        select(func.count())
        .select_from(YtWatchPass)
        .where(
            YtWatchPass.started_at >= since,
            or_(
                YtWatchPass.deferred_checks > 0,
                YtWatchPass.deferred_readings > 0,
            ),
        )
    )
    # The daily refresh: a run that stopped for quota part way through its
    # late readings fails nothing a cluster sees, so its own record says
    # whether it did all that was due.
    last_refresh = await session.scalar(
        select(func.max(YtRefreshRun.finished_at)).where(
            YtRefreshRun.outcome == YtPassOutcome.COMPLETE
        )
    )
    # The refresh reads every channel again before the refresh age, so the
    # oldest channel payload's age is how far behind it is. Only channels:
    # an old video, lookup or search run is old by design.
    oldest_channel = await session.scalar(
        select(func.min(YtRawChannel.fetched_at))
    )
    ages: list[tuple[Labels, float]] = []
    if oldest_channel is not None:
        ages.append(
            ({"kind": "channel"}, (now - oldest_channel).total_seconds())
        )
    # The scheduled lookup pass's newest end — the age the shared
    # monitoring alerts on.
    lookups_at = await session.scalar(
        select(func.max(YtLookupRun.finished_at))
    )
    # The subtitles pass and the summaries pass, each by how its runs
    # ended. A subtitles run that stopped — on YouTube's bot check, or on
    # videos refused in a row from three channels — and was not resumed
    # keeps every later run from asking for anything, while the schedule
    # still fires and records: so the newest run's outcome is the one
    # series that says whether anything is being read. So with a summaries
    # run that stopped on a refused key or on a code that names the
    # account, its plan or its key; one a 429 ended is an outcome of its
    # own, so that a pass waiting on the provider is told from one that
    # fails.
    subtitles, newest_subtitles = await _ended_runs(session, YtSubtitleRun)
    summaries, newest_summaries = await _ended_runs(session, YtSummaryRun)

    return [
        Family(
            "itgraph_youtube_quota_spent_units",
            "Units booked in this quota day, by pool.",
            [
                ({"pool": pool.value}, float(spent.get(pool, 0)))
                for pool in YtQuotaPool
            ],
        ),
        Family(
            "itgraph_youtube_quota_cap_units",
            "What a pool may book in one quota day.",
            [
                ({"pool": pool.value}, float(pool_cap(pool)))
                for pool in YtQuotaPool
            ],
        ),
        Family(
            "itgraph_youtube_quota_exhausted",
            "1 when YouTube declared this quota day over for the bucket.",
            [
                ({"bucket": bucket.value}, 1.0 if bucket in exhausted else 0.0)
                for bucket in YtQuotaBucket
            ],
        ),
        Family(
            "itgraph_youtube_watch_passes",
            "Passes of the poll loop that started in this quota day, by "
            "outcome.",
            [
                ({"outcome": outcome.value}, float(passes.get(outcome, 0)))
                for outcome in YtPassOutcome
            ],
        ),
        _gauge(
            "itgraph_youtube_watch_deferred_passes",
            "Passes of the poll loop that started in this quota day and "
            "deferred a daily check of a channel or the reading of a video "
            "older than a week.",
            float(deferring or 0),
        ),
        _gauge(
            "itgraph_youtube_last_complete_pass_timestamp_seconds",
            "When a pass of the poll loop last completed.",
            _timestamp(last_pass),
        ),
        _gauge(
            "itgraph_youtube_last_complete_refresh_timestamp_seconds",
            "When a run of the refresh last completed.",
            _timestamp(last_refresh),
        ),
        Family(
            "itgraph_youtube_oldest_payload_age_seconds",
            "How long ago the oldest stored channel payload was read.",
            ages,
        ),
        _gauge(
            "itgraph_youtube_rising_lookups_timestamp_seconds",
            "When the newest scheduled lookup pass ended, 0 when none.",
            _timestamp(lookups_at),
        ),
        Family(
            "itgraph_youtube_subtitles_last_run_timestamp_seconds",
            "When the newest subtitles run that ended with that outcome "
            "ended, 0 when none.",
            [
                (
                    {"outcome": outcome.value},
                    _timestamp(subtitles.get(outcome)),
                )
                for outcome in YtSubtitleRunOutcome
            ],
        ),
        _gauge(
            "itgraph_youtube_subtitles_halted",
            "1 while the newest subtitles run stopped on a bot check or on "
            "refusals from three channels in a row and has not been resumed, "
            "else 0.",
            _stopped(
                newest_subtitles,
                YtSubtitleRunOutcome.HALTED,
            ),
        ),
        Family(
            "itgraph_youtube_summaries_last_run_timestamp_seconds",
            "When the newest summaries run that ended with that outcome "
            "ended, 0 when none.",
            [
                (
                    {"outcome": outcome.value},
                    _timestamp(summaries.get(outcome)),
                )
                for outcome in YtSummaryRunOutcome
            ],
        ),
        _gauge(
            "itgraph_youtube_summaries_halted",
            "1 while the newest summaries run stopped on a refused key or on "
            "a code that names the account, its plan or its key and has not "
            "been resumed, else 0.",
            _stopped(newest_summaries, YtSummaryRunOutcome.HALTED),
        ),
    ]


async def _alerts(session: AsyncSession, now: datetime) -> list[Family]:
    """Each queue by its platform: what waits longest, and what fails.

    Held alerts count as waiting — a digest that never goes out is what
    the series exists to catch — and excluded ones do not, since nothing
    was meant to send them.
    """
    attempts = settings.alert_failure_report_after
    queues = {
        Platform.TELEGRAM: (
            await outstanding_alerts(session),
            await failing_alerts(session, attempts=attempts),
        ),
        Platform.YOUTUBE: (
            await yt_alerts.outstanding(session),
            await yt_alerts.failing(session, attempts=attempts),
        ),
    }
    return [
        Family(
            "itgraph_alerts_oldest_undelivered_seconds",
            "How long the oldest alert not delivered has waited, by platform.",
            [
                (
                    {"platform": platform.value},
                    (now - waiting.oldest_raised_at).total_seconds()
                    if waiting.oldest_raised_at is not None
                    else 0.0,
                )
                for platform, (waiting, _) in queues.items()
            ],
        ),
        Family(
            "itgraph_alerts_failing",
            "Undelivered alerts past the attempts that get reported, "
            "by platform.",
            [
                ({"platform": platform.value}, float(failing))
                for platform, (_, failing) in queues.items()
            ],
        ),
    ]


async def _radar(session: AsyncSession, now: datetime) -> list[Family]:
    """The radar's copies: what waits longest, and what fails.

    A copy closed unsent has a delivery moment, so it counts in neither;
    one still waiting counts as waiting however often it failed.
    """
    attempts = settings.alert_failure_report_after
    oldest = await session.scalar(
        select(func.min(YtRadarDelivery.passed_at)).where(
            YtRadarDelivery.delivered_at.is_(None)
        )
    )
    failing = await session.scalar(
        select(func.count())
        .select_from(YtRadarDelivery)
        .where(
            YtRadarDelivery.delivered_at.is_(None),
            YtRadarDelivery.attempts >= attempts,
        )
    )
    return [
        _gauge(
            "itgraph_radar_alerts_oldest_undelivered_seconds",
            "How long the oldest radar alert not delivered has waited.",
            (now - oldest).total_seconds() if oldest is not None else 0.0,
        ),
        _gauge(
            "itgraph_radar_alerts_failing",
            "Radar alerts not delivered past the attempts that get reported.",
            float(failing or 0),
        ),
    ]


async def _baselines(session: AsyncSession) -> list[Family]:
    """Each platform's newest completed baseline run: when, and how many.

    A scoring pass that succeeds on baselines days old raises nothing a
    failed-job alert would see; the moment of the newest run is what does.
    Read from the run row alone — no reference, curve or factor, which the
    exporter's role cannot read.
    """
    runs = {}
    for platform, table in (
        (Platform.TELEGRAM, BaselineRun),
        (Platform.YOUTUBE, YtBaselineRun),
    ):
        runs[platform] = (
            await session.execute(
                select(
                    table.completed_at,
                    table.channels_in_scope,
                    table.channels_with_baseline,
                )
                .where(table.completed_at.is_not(None))
                .order_by(table.completed_at.desc())
                .limit(1)
            )
        ).first()
    return [
        Family(
            "itgraph_baselines_completed_timestamp_seconds",
            "When the newest completed baseline run finished, by platform; "
            "0 when none.",
            [
                (
                    {"platform": platform.value},
                    _timestamp(run[0]) if run is not None else 0.0,
                )
                for platform, run in runs.items()
            ],
        ),
        Family(
            "itgraph_baselines_channels",
            "Channels of the newest completed baseline run, in scope and "
            "with a baseline, by platform.",
            [
                (
                    {"platform": platform.value, "state": state},
                    float(run[index]) if run is not None else 0.0,
                )
                for platform, run in runs.items()
                for state, index in (("in_scope", 1), ("with_baseline", 2))
            ],
        ),
    ]


async def _weekly_lists(session: AsyncSession) -> list[Family]:
    """Per language, when the newest weekly list was computed, and when the
    newest delivered one went out.

    A list that was computed and not sent, or never computed, shows as
    the gap between the two or as their age; a failed pass is already the
    shared monitoring's, as a failed job. From the list rows' language and
    moments alone — the exporter's role reads nothing else of them.
    """
    # Comprehensions, not `dict()`: a result has `keys()`, and `dict()`
    # would take it for a mapping.
    computed = {
        route: moment
        for route, moment in await session.execute(
            select(
                YtWeeklyList.route, func.max(YtWeeklyList.computed_at)
            ).group_by(YtWeeklyList.route)
        )
    }
    delivered = {
        route: moment
        for route, moment in await session.execute(
            select(YtWeeklyList.route, func.max(YtWeeklyList.delivered_at))
            .where(YtWeeklyList.delivered_at.is_not(None))
            .group_by(YtWeeklyList.route)
        )
    }
    return [
        Family(
            name,
            help_text,
            [
                (
                    {"route": route.value},
                    _timestamp(found[route]) if route in found else 0.0,
                )
                for route in YtAlertRoute
            ],
        )
        for name, help_text, found in (
            (
                "itgraph_youtube_weekly_list_computed_timestamp_seconds",
                (
                    "When the newest weekly list of a language was "
                    "computed; 0 when none."
                ),
                computed,
            ),
            (
                "itgraph_youtube_weekly_list_delivered_timestamp_seconds",
                (
                    "When the newest delivered weekly list of a language "
                    "went out; 0 when none."
                ),
                delivered,
            ),
        )
    ]


async def _telegram_weekly_list(session: AsyncSession) -> list[Family]:
    """When Telegram's newest weekly list was computed, and when the newest
    delivered one went out; YouTube's pair, with no language. From the
    list rows' moments alone, which is all the exporter's role reads of
    them."""
    computed = await session.scalar(select(func.max(WeeklyList.computed_at)))
    delivered = await session.scalar(select(func.max(WeeklyList.delivered_at)))
    return [
        _gauge(
            "itgraph_telegram_weekly_list_computed_timestamp_seconds",
            "When Telegram's newest weekly list was computed; 0 when none.",
            _timestamp(computed),
        ),
        _gauge(
            "itgraph_telegram_weekly_list_delivered_timestamp_seconds",
            (
                "When Telegram's newest delivered weekly list went out; 0 "
                "when none."
            ),
            _timestamp(delivered),
        ),
    ]


async def _rising_offers(session: AsyncSession, now: datetime) -> list[Family]:
    """Telegram's rising selection and its decisions, from moments alone:
    when a day was last computed, how long the oldest offer has waited to
    be sent, and how long the oldest decision has waited to be applied."""
    computed = await session.scalar(
        select(func.max(RisingOfferDay.computed_at))
    )
    undelivered = await session.scalar(
        select(func.min(RisingOffer.offered_at)).where(
            RisingOffer.delivered_at.is_(None)
        )
    )
    unapplied = await session.scalar(
        select(func.min(RisingOffer.decided_at)).where(
            RisingOffer.decided_at.is_not(None),
            RisingOffer.applied_at.is_(None),
        )
    )

    def waited(since: datetime | None) -> float:
        return max((now - since).total_seconds(), 0.0) if since else 0.0

    return [
        _gauge(
            "itgraph_telegram_rising_offers_computed_timestamp_seconds",
            (
                "When the newest day's selection of rising channels was "
                "computed, an empty one included; 0 when none."
            ),
            _timestamp(computed),
        ),
        _gauge(
            "itgraph_telegram_rising_offers_oldest_undelivered_seconds",
            (
                "How long the oldest rising offer not yet delivered has "
                "waited since it was offered; 0 when none."
            ),
            waited(undelivered),
        ),
        _gauge(
            "itgraph_telegram_rising_decisions_oldest_unapplied_seconds",
            (
                "How long the oldest decision on a rising offer has waited "
                "to be applied since it was taken; 0 when none."
            ),
            waited(unapplied),
        ),
    ]


async def _yt_rising_offers(
    session: AsyncSession, now: datetime
) -> list[Family]:
    """YouTube's rising selection and its decisions, from moments alone:
    Telegram's three, over YouTube's tables — the exporter's role reads
    the same four moments of them and nothing else."""
    computed = await session.scalar(select(func.max(YtOfferDay.computed_at)))
    undelivered = await session.scalar(
        select(func.min(YtOffer.offered_at)).where(
            YtOffer.delivered_at.is_(None)
        )
    )
    unapplied = await session.scalar(
        select(func.min(YtOffer.decided_at)).where(
            YtOffer.decided_at.is_not(None),
            YtOffer.applied_at.is_(None),
        )
    )

    def waited(since: datetime | None) -> float:
        return max((now - since).total_seconds(), 0.0) if since else 0.0

    return [
        _gauge(
            "itgraph_youtube_rising_offers_computed_timestamp_seconds",
            (
                "When the newest day's selection of YouTube's rising "
                "channels was computed, an empty one included; 0 when none."
            ),
            _timestamp(computed),
        ),
        _gauge(
            "itgraph_youtube_rising_offers_oldest_undelivered_seconds",
            (
                "How long the oldest YouTube rising offer not yet "
                "delivered has waited since it was offered; 0 when none."
            ),
            waited(undelivered),
        ),
        _gauge(
            "itgraph_youtube_rising_decisions_oldest_unapplied_seconds",
            (
                "How long the oldest decision on a YouTube rising offer "
                "has waited to be applied since it was taken; 0 when none."
            ),
            waited(unapplied),
        ),
    ]


async def _mcp(session: AsyncSession, now: datetime) -> list[Family]:
    """Durable MCP token and daily usage aggregates (no hashes or queries)."""
    active_tokens = await session.scalar(
        text(
            "SELECT count(*) FROM mcp_active_token_states "
            "WHERE token_revoked_at IS NULL "
            "  AND subscriber_revoked_at IS NULL "
            "  AND (subscriber_expires_at IS NULL OR subscriber_expires_at > :now)"
        ),
        {"now": now},
    )
    last_call = await session.scalar(select(func.max(McpToken.last_used_at)))
    today = msk_day(now)
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(McpUsageDay.vector_calls), 0),
                func.coalesce(func.sum(McpUsageDay.transcript_calls), 0),
                func.coalesce(func.sum(McpUsageDay.read_calls), 0),
                func.coalesce(func.sum(McpUsageDay.vector_refusals), 0),
                func.coalesce(func.sum(McpUsageDay.transcript_refusals), 0),
                func.coalesce(func.sum(McpUsageDay.read_refusals), 0),
                func.coalesce(func.sum(McpUsageDay.busy_refusals), 0),
            ).where(McpUsageDay.day == today)
        )
    ).one()
    calls = (
        ({"bucket": McpBucket.VECTOR.value}, float(row[0])),
        ({"bucket": McpBucket.TRANSCRIPT.value}, float(row[1])),
        ({"bucket": McpBucket.READ.value}, float(row[2])),
    )
    refusals = (
        ({"bucket": McpBucket.VECTOR.value}, float(row[3])),
        ({"bucket": McpBucket.TRANSCRIPT.value}, float(row[4])),
        ({"bucket": McpBucket.READ.value}, float(row[5])),
    )
    return [
        _gauge(
            "itgraph_mcp_active_tokens",
            "Unrevoked MCP tokens linked to currently active subscribers.",
            float(active_tokens or 0),
        ),
        Family(
            "itgraph_mcp_calls_today",
            "MCP tool calls spent on the current Moscow day, by bucket.",
            calls,
        ),
        Family(
            "itgraph_mcp_quota_refusals_today",
            "MCP daily-quota refusals on the current Moscow day, by bucket.",
            refusals,
        ),
        _gauge(
            "itgraph_mcp_busy_refusals_today",
            "MCP vector-concurrency busy refusals on the current Moscow day.",
            float(row[6]),
        ),
        _gauge(
            "itgraph_mcp_last_call_timestamp_seconds",
            "When the newest MCP token call occurred; 0 when none.",
            _timestamp(last_call),
        ),
    ]


async def read_families(
    session: AsyncSession, *, now: datetime
) -> list[Family]:
    """Every series, as of ``now``. Reads and changes nothing else."""
    return [
        *await _telegram(session, now),
        *await _youtube(session, now),
        *await _alerts(session, now),
        *await _radar(session, now),
        *await _baselines(session),
        *await _weekly_lists(session),
        *await _telegram_weekly_list(session),
        *await _rising_offers(session, now),
        *await _yt_rising_offers(session, now),
        *await _mcp(session, now),
    ]


def render(families: Sequence[Family]) -> str:
    """Prometheus's text format. Every series here is a gauge.

    Nothing is escaped, because no label value can need it: they are the
    constants above and the enums' values.
    """
    lines: list[str] = []
    for family in families:
        lines.append(f"# HELP {family.name} {family.help}")
        lines.append(f"# TYPE {family.name} gauge")
        for labels, value in family.samples:
            if labels:
                inner = ",".join(f'{k}="{v}"' for k, v in labels.items())
                lines.append(f"{family.name}{{{inner}}} {value}")
            else:
                lines.append(f"{family.name} {value}")
    return "\n".join(lines) + "\n"
