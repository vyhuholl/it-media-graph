"""The single source of environment configuration.

Import ``settings`` from here; no other module reads ``os.environ``.
"""

import re
import shutil
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Self

from pydantic import (
    AwareDatetime,
    Field,
    HttpUrl,
    PostgresDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from itgraph.db.models import Metric, YtMetric
from itgraph.yt_quota import general_cap, search_cap

__all__ = ["ProxyType", "Settings", "settings"]

# Backups hold the operator's own subscriptions and review decisions, so
# they live outside the repository where no `git add .` can reach them.
DEFAULT_BACKUP_DIR = Path.home() / "itgraph-backups"


def _codes(value: str) -> frozenset[str]:
    """A setting's codes, comma-separated, without the blanks around them."""
    return frozenset(code.strip() for code in value.split(",") if code.strip())


# What Telegram accepts as a webhook's secret token: 1 to 256 characters
# of letters, digits, `_` and `-`, and nothing else.
_WEBHOOK_SECRET = re.compile(r"[A-Za-z0-9_-]{1,256}")

# The bot's key for the hash a stranger's trial count is kept under: 20 to
# 64 characters of letters and digits. The length is blake2b's own bound
# — it takes a key of 64 bytes at most — and twenty is below what would
# be worth calling a secret.
_SEARCH_KEY = re.compile(r"[A-Za-z0-9]{20,64}")


class ProxyType(StrEnum):
    """The proxy protocols the collector speaks.

    An enum rather than a free string so an unsupported value is a
    ``ValidationError`` when settings load, not a ``ValueError`` raised
    from inside Telethon at the first connection — on the machine
    nobody is watching, hours into a run.

    These two because they are what the vendors of shared exits sell,
    and what Telethon reaches through ``python-socks``. MTProxy is
    deliberately absent: it is Telegram's own protocol, a different
    connection class, and not a shared residential address.
    """

    SOCKS5 = "socks5"
    HTTP = "http"


class Settings(BaseSettings):
    """Values read from the environment and ``.env``, validated on import."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # A `ValidationError` from a model validator carries the input
        # it was given — which here is every environment value at once,
        # api hash and proxy password included, printed to a terminal or
        # a log the moment a setting is wrong. The `SecretStr` fields
        # protect `repr(settings)`, not this path.
        hide_input_in_errors=True,
    )

    database_url: PostgresDsn

    # Optional, because each workload holds only its own secrets: the
    # bot, the exporter and the analysis passes never build a Telegram
    # client, so they are not handed what one needs. `build_client`
    # refuses without them, naming both, before anything connects.
    telegram_api_id: int | None = None
    telegram_api_hash: SecretStr | None = None

    # A session file is full account access: keep it out of the repo.
    telegram_session: Path = Path("itgraph.session")

    # Reported to Telegram on connect. Telethon's defaults advertise a
    # library, not a client, which is one of the cheaper bot signals to
    # avoid; override these to match the device the account really uses.
    device_model: str = "Desktop"
    system_version: str = "Windows 10"
    app_version: str = "5.3.1 x64"

    # How the MTProto client reaches Telegram. Unset means directly,
    # which is what a laptop wants and what every test uses. Set, it is
    # used for every MTProto connection, with no fallback of any kind:
    # a proxy that cannot be reached stops the command, because a proxy
    # that fails open leaves the operator believing an address is hidden
    # while it is not — a safety feature whose failure mode is appearing
    # to have worked is worse than not having it. The alert bot is Bot
    # API over ordinary HTTPS, carries no ban risk, and is never
    # proxied.
    proxy_type: ProxyType | None = None
    proxy_host: str | None = None
    proxy_port: int | None = Field(default=None, ge=1, le=65535)
    # Optional: a proxy may take no authentication at all. The password
    # is a `SecretStr` on the same footing as the api hash — it is never
    # committed and never logged.
    proxy_username: str | None = None
    proxy_password: SecretStr | None = None

    # Telethon sleeps through a FloodWait shorter than this on its own;
    # longer ones surface as an exception the collector waits out and
    # logs. Neither path uses another session or account — that is what
    # escalates a rate limit into a ban.
    flood_sleep_threshold: int = 60

    # How long one request may take before it is abandoned. Bounds the
    # request alone — a FloodWait is waited out outside it, without
    # limit, which is the distinction that keeps this from cancelling
    # the one kind of waiting the project has decided to do.
    #
    # It exists because a request can also wait forever by accident.
    # Telethon accepts a request while it is reconnecting, queues it,
    # and — if the reconnect then fails for good — fails only the
    # requests it had already sent. One still in the send queue is
    # never failed and never sent, and awaiting it blocks the caller
    # until the process is killed. That is not hypothetical: it stopped
    # collection for 67 hours on 13 August 2026 while the loop sat in
    # `await`, and no supervisor could see it because the process was
    # alive.
    request_timeout_seconds: float = Field(default=180.0, gt=0)

    # Above this the collector stops the run instead of sleeping it off.
    # Sits above `flood_sleep_threshold`, so a wait under a minute never
    # reaches the decision, and well below the day-long waits that read as
    # a per-method daily quota rather than a burst: those are answered by
    # calling the method less, not by holding a connection open until the
    # counter rolls over. Half an hour of waiting is tolerable; a day is
    # also fragile, because the machine will likely suspend first.
    flood_abort_threshold: float = 1800.0

    # Deliberately slow. History arrives 100 messages per request, so a
    # first pass over 200 channels is a few thousand requests: hours at
    # this pacing, which is the point. Raise it only with a reason.
    backfill_request_delay: float = 4.0
    backfill_batch_size: int = 100

    # The gap before a request is drawn from a band around the delay
    # rather than being the delay exactly. Relative, not absolute: at the
    # default delay this is [2, 6] seconds, and it stays sane for a delay
    # of 1 or of 30, which a fixed ±2 would not. This changes no request
    # count and so cannot affect a daily quota — it is cheap camouflage
    # against pattern detection nobody outside Telegram can confirm
    # exists, not the part of the pacing that protects the account.
    # Below 1, or a band reaching zero would let a gap vanish entirely.
    pacing_jitter: float = Field(default=0.5, ge=0.0, lt=1.0)
    # A small fraction of gaps come from a much longer range instead —
    # not in addition, so the rule reads in one sentence. At these
    # defaults it adds about 0.8s to a mean gap of 4.
    pacing_long_pause_chance: float = Field(default=0.02, ge=0.0, le=1.0)
    pacing_long_pause_min: float = Field(default=20.0, ge=0.0)
    pacing_long_pause_max: float = Field(default=60.0, ge=0.0)

    # Between one channel and the next, where the per-channel requests
    # that carry daily quotas cluster, and — before this existed — the one
    # boundary in the walk with no gap at all. Over 200 channels this is
    # roughly 80 minutes on a run that already takes hours.
    backfill_channel_pause_min: float = Field(default=10.0, ge=0.0)
    backfill_channel_pause_max: float = Field(default=40.0, ge=0.0)

    # How long a stored `GetFullChannelRequest` payload stays good. A
    # description and a linked discussion chat change on the order of
    # months, and re-reading them every run spends the least cacheable
    # request in the walk — roughly 200 of them per pass over the
    # inventory — to learn nothing.
    channel_metadata_max_age_days: int = 30
    # How many messages one channel may ever contribute to the corpus.
    # Without it a handful of news aggregators posting dozens of times a
    # day would be most of the database — and they are the least
    # informative nodes in the graph, reposting everyone and being
    # reposted by nobody. Reaching it ends that channel for good, not
    # just for this run. 0 means no ceiling.
    backfill_max_messages: int = 2000
    # How deep the poll loop walks a new seed's history: the date every
    # seed of the first inventory was walked to, so a new seed's graph
    # covers the same period as everyone else's. A fixed date, not "a year
    # back": the common window is the point. `itgraph tg backfill` takes its
    # own `--since` and is not bound by this.
    history_walk_since: AwareDatetime = datetime(2025, 7, 24, tzinfo=UTC)

    # --- rising candidates -------------------------------------------
    #
    # A channel or a pending name is rising when seeds of at least
    # `rising_min_families` distinct families referred to it within the
    # trailing `rising_window_days`. Families, not seeds: one author's
    # channels naming one another is one opinion.
    rising_window_days: int = Field(default=14, ge=1)
    rising_min_families: int = Field(default=2, ge=1)
    # How many resolutions the account spends in a rolling 24 hours before
    # the poll loop stops resolving: every command's — `resolve`, `add` and
    # the loop's own — counted from the journal. It never stops the
    # operator's commands. 0 keeps the loop from resolving at all.
    resolution_cap: int = Field(default=10, ge=0)
    # The least time between two of the loop's resolutions, read from the
    # journal's newest `watch` row, so a restart does not reset it.
    rising_resolve_gap_minutes: float = Field(default=20.0, ge=0)
    # How many rising channels a day's selection offers for review in the
    # bot; the rest wait for the next day's, which ranks again.
    rising_offers_per_day: int = Field(default=5, ge=1)

    # Messages read per partition when deriving edges. Derivation touches
    # no network, so this is a memory/round-trip trade, not a pacing one:
    # large enough that the batch write amortizes, small enough that a run
    # holds a bounded slice of the raw layer in memory at once.
    derive_batch_size: int = 1000

    # --- the watch loop ---------------------------------------------
    #
    # Everything below governs a process that runs indefinitely, which is
    # what makes these different in kind from the backfill settings above.
    # A backfill spends its budget and stops; the loop spends a little,
    # forever. So the numbers are chosen for a sustained rate that is
    # lower than the backfill's, not for a burst that is survivable.

    # When a post is read, in minutes after it was published. Dense early,
    # where a spike separates from an ordinary post, and thin later,
    # because forwards and comments accrue for far longer than views do.
    # A sample missed while the loop was down is dropped rather than taken
    # late — see `itgraph.schedule` for why that is not a compromise.
    watch_sample_offsets: tuple[float, ...] = (
        15,
        30,
        60,
        120,
        240,
        480,
        1440,
        2880,
    )

    # Past this age a post is no longer read at all. It must sit strictly
    # past the last sample, and the extra hour is not slack for its own
    # sake: a horizon equal to the last offset makes that last sample
    # unreachable, because a post old enough to be due for it is already
    # too old to be read. The validator below refuses that arrangement
    # rather than letting a configured sample quietly never happen.
    watch_horizon_hours: float = Field(default=49.0, gt=0)

    # Late readings (`add-late-readings`): a post past the horizon is still
    # in the window a poll fetches for as long as the channel's next posts
    # leave it there — a median of 17 days over the seeds — and its views
    # are still moving (a median ×1.12 between 24 and 48 hours). So its
    # counters are kept at these ages, in days, from whatever poll comes
    # first past each, and not past the late horizon. They make no poll
    # due and widen no window: a post the window does not reach is not
    # read. Roughly geometric, starting a day past the last sample above.
    # Empty turns late readings off.
    watch_late_offsets_days: tuple[float, ...] = (3, 4, 5, 7, 10, 14, 21, 30)
    # Past the last age by room for an idle channel's poll, which can be
    # days apart, to take the last reading.
    watch_late_horizon_days: float = Field(default=35.0, gt=0)

    # Comments (`add-top-comments`): a post's thread is read twice, 48
    # hours and 7 days after publication — measured, 96% of a post's
    # comments at a month are there by 48 hours and 99.5% by the week —
    # and never again. The loop takes them when no channel is due.
    comments_first_age_hours: int = Field(default=48, ge=1)
    comments_second_age_days: int = Field(default=7, ge=1)
    # The backfill of older threads, off until it is switched on: one
    # bounded seeding page of the raw layer an idle turn, and no more
    # than this many thread reads a day, so a backfill never crowds a
    # poll.
    comments_backfill_enabled: bool = False
    comments_backfill_daily_reads: int = Field(default=2_000, ge=1)
    # How many comments the worked-out top holds: a share of the item's
    # own comment count, clamped into these. On YouTube the share is of
    # the thread count, and what is collected reaches the cap and no
    # further — 100 is the API's page.
    comments_share: float = Field(default=0.25, gt=0.0, le=1.0)
    comments_floor: int = Field(default=10, ge=1)
    comments_cap: int = Field(default=50, ge=1, le=100)

    # A channel with nothing live is checked on an interval derived from
    # its own posting rate — the mean gap between its posts, divided by
    # this. Above 1 so a channel is checked several times per expected
    # post rather than once, which is what bounds how old a post can be
    # before anything notices it.
    watch_idle_divisor: float = Field(default=4.0, ge=1.0)
    # ...and then clamped. The floor stops a prolific channel from being
    # polled every few minutes on the idle path; the ceiling stops a
    # channel that posts twice a year from being forgotten. Measured
    # against this inventory: ~400 channels have nothing live at any
    # moment, and at these bounds they cost roughly 800 requests a day
    # between them.
    watch_idle_min_minutes: float = Field(default=30.0, gt=0)
    watch_idle_max_minutes: float = Field(default=720.0, gt=0)

    # No channel is polled twice inside this, whatever the schedule says.
    # A channel publishing an album or a burst of five posts would
    # otherwise have five samples due within a minute of each other.
    watch_min_gap_minutes: float = Field(default=10.0, ge=0)

    # How many messages one poll asks for: the channel's posting rate over
    # the horizon, inside these bounds. The ceiling is what keeps a poll
    # to a single request — a channel needing more than 100 would have to
    # post over 50 times a day, which this inventory does not contain.
    watch_window_min: int = Field(default=10, ge=1)
    watch_window_max: int = Field(default=100, ge=1)

    # A channel that keeps coming back empty, and one that keeps failing,
    # are both backed off — the first mildly, the second hard. Neither is
    # a reason to stop checking, so both are capped rather than allowed to
    # grow without bound.
    watch_empty_backoff: float = Field(default=1.5, ge=1.0)
    watch_empty_backoff_cap: int = Field(default=4, ge=0)
    watch_failure_backoff: float = Field(default=2.0, ge=1.0)
    watch_failure_backoff_cap: int = Field(default=6, ge=0)
    watch_failure_max_minutes: float = Field(default=1440.0, gt=0)

    # The gap before each of the loop's requests. Larger than the
    # backfill's, because nothing here is in a hurry: the whole inventory
    # produces ~576 posts a day, and the loop has all day.
    watch_request_delay: float = 6.0

    # How long to wait when nothing is due. The floor on how promptly the
    # loop notices its own queue, and it costs no request.
    watch_tick_seconds: float = Field(default=60.0, gt=0)

    # How long a cached posting rate stays good. It is an input to a
    # schedule, not a number anyone reads, and recomputing it per tick
    # would cost more in queries than the polling costs in requests.
    watch_rate_max_age_hours: float = Field(default=24.0, gt=0)

    # Local hours between which the loop does not poll. Real accounts
    # sleep, it removes a large share of the daily request count, and
    # nothing here needs minute-level latency at 04:00. Equal values mean
    # no quiet window at all. The zone is explicit because a naive local
    # time is wrong the moment this runs anywhere but one laptop.
    watch_quiet_from_hour: int = Field(default=2, ge=0, le=23)
    watch_quiet_to_hour: int = Field(default=7, ge=0, le=23)
    watch_timezone: str = "Europe/Moscow"

    # How often a running loop re-confirms it still holds the session
    # lease. Losing it is fatal, so this is how long two collectors could
    # in principle overlap before one of them notices and stops.
    watch_lease_check_seconds: float = Field(default=300.0, gt=0)

    # The gap between reconnect attempts after the client has given up
    # on its connection. On top of the retries Telethon already makes
    # inside a single `connect()`, so one attempt here is several on the
    # wire.
    watch_reconnect_delay_seconds: float = Field(default=30.0, gt=0)

    # The longest the loop may go without concluding a single poll while
    # channels are due, before it stops and lets a supervisor restart it.
    # Deliberately a blunt instrument: it does not know why the loop is
    # stuck, which is the only reason it would have caught the failure it
    # was written for.
    watch_stall_minutes: float = Field(default=30.0, gt=0)

    # --- alerting -----------------------------------------------------
    #
    # The bands are measured rather than chosen. Over the densely
    # collected last 30 and 60 days, with intra-family reposts excluded,
    # a post reaching this many distinct families within the window:
    #
    #     1 family  → ~19 alerts/day   "somebody reposted this" — noise
    #     2         → ~1.1
    #     3         → ~0.35            one every three days
    #     4+        → ~0               one case in two months
    #
    # There is almost no band between noise and silence, which is why
    # this stops at three: a fourth would never fire and would mislead
    # whoever read it next.
    alert_cascade_bands: tuple[int, ...] = (2, 3)

    # How long after publication a repost still counts toward a cascade.
    # Not a correctness filter — a post picked up after three days did
    # travel — but what makes this "moving now" rather than "has moved".
    # Measured: six hours catches 73% of what twenty-four does, and the
    # median crossing is at 4h37m, so most of what a longer window adds
    # arrives late enough to belong in a weekly summary.
    alert_cascade_window_hours: float = Field(default=6.0, gt=0)

    # Past this, the pass says its evidence is stale. Derivation is not
    # continuous and a full pass takes seconds, so anything approaching
    # an hour means nothing is running it.
    alert_stale_edges_hours: float = Field(default=2.0, gt=0)

    # How many alerts may be sent directly per day. What exceeds it is
    # held for the digest, never dropped. At the measured ~1.1/day this
    # will not bind for weeks; it exists now because it is cheap now and
    # because the scoring change is what will load it.
    alert_daily_cap: int = Field(default=20, ge=1)

    # When the summary of everything held goes out, in `watch_timezone`.
    alert_digest_hour: int = Field(default=9, ge=0, le=23)

    # The bot's own quiet window. Separate from the collector's because
    # they mean different things — one is about not making requests, the
    # other about not making noise — and equal by default because today
    # both are the operator's night.
    alert_quiet_from_hour: int = Field(default=2, ge=0, le=23)
    alert_quiet_to_hour: int = Field(default=7, ge=0, le=23)

    # How often the bot looks for work regardless of any notification.
    # This is the correctness mechanism: `NOTIFY` is not durable, so a
    # bot that was down when one fired learns about the alert here or
    # not at all.
    alert_poll_seconds: float = Field(default=60.0, gt=0)

    # How many failed sends before an alert is reported as stuck rather
    # than quietly retried forever.
    alert_failure_report_after: int = Field(default=3, ge=1)

    # --- virality scoring ---------------------------------------------
    #
    # The threshold a post's highest-scoring metric must cross. Measured
    # rather than chosen, and **re-priced twice** — each time the number
    # moved without the intent behind it moving.
    #
    # It began at 3.0, from a distribution whose noise floor sat near z 2
    # and which flattened above 2.5. Correcting the reference then
    # rescaled z underneath it: bounding the mature window dropped the
    # median channel's baseline by 8% (275 of 381 channels went down),
    # and fitting the curve where the readings actually are narrowed the
    # personal/views spread from 0.389 to 0.321. Both are improvements
    # and both push z up — a post that scored 3.0 on the old scale scores
    # about 3.9 on this one.
    #
    # So 3.3, measured by replaying the same week the original 3.0 was
    # measured on and taking the threshold that reproduces the same
    # volume: 40 alerts over 7 days, 5.7 a day. Leaving 3.0 in place
    # would have raised the volume by half without anyone deciding to.
    #
    # Then 3.7, when channels began to be measured against their own
    # newest posts. Most of what the spreads had called post-to-post noise
    # was channels sitting off a frozen reference; without it the views
    # spread at eight hours fell from 0.395 to 0.183 (personal), 0.230 to
    # 0.178 (aggregator), 0.355 to 0.144 (community). Replaying the same
    # 14 days, with each post scored against the reference its day's
    # refresh would have stored, messages a day after folding:
    #
    #   z      3.3   3.5   3.7   3.9   4.1   4.3   4.5   4.9   5.5
    #   /day  10.3   9.0   7.8   7.1   6.2   5.3   4.9   4.2   3.5
    #
    # against 8.0 a day from the code it replaced at 3.3. The volume is
    # the same; what fills it is not — the channels a stale median had
    # biased upward drop out, and posts that really jumped on their own
    # channel take their place.
    #
    # One threshold across all metrics, not one each. Per-metric
    # thresholds would equalise the volumes and thereby stop meaning
    # anything: the spreads already differ (0.38 for views against 1.01
    # for comments), so a z is comparable across metrics *because* it is
    # divided by its own spread, and tuning it back per metric would undo
    # exactly that.
    alert_spike_z: float = Field(default=3.7, gt=0)

    # Which metrics may raise an alert. A subset of what is *measured* —
    # baselines are computed for all four regardless, so enabling one is
    # configuration rather than a re-fit.
    #
    # Comments alert since they are scored as counts (`scoring/counts.py`).
    # The logarithm every other metric is scored by cannot describe a
    # counter that is zero in half its readings: replayed over the 30 days
    # to 2026-11-07 it raised 0.1 comment messages a day at the shared
    # threshold. As a negative binomial with a dispersion per kind, the
    # same z 3.7 and the minimum below give 0.75 a day after folding —
    # replayed on this code over the last 16 days, baselines refreshed
    # each day in order — and of the twenty strongest the operator found
    # seventeen to be natural reactions to news.
    #
    # Typed as the enum, for the reason `ProxyType` is an enum: a typo
    # here would otherwise disable a metric silently, and under-alerting
    # is the failure this system cannot notice about itself.
    alert_spike_metrics: tuple[Metric, ...] = (
        Metric.VIEWS,
        Metric.REACTIONS,
        Metric.FORWARDS,
        Metric.COMMENTS,
    )

    # The fewest comments that may raise a comment alert, however
    # improbable fewer would be. A channel that almost never gets a comment
    # makes five improbable, and five is not a discussion anyone would want
    # a message about. Replayed on the same 16 days: 1.19 messages a day
    # at no minimum, 1.06 at five, 0.75 at ten. Kept at ten by the
    # operator, under the one or two a day first asked for, rather than
    # let five comments on a quiet channel through; twenty would drop
    # discussions of seventeen to nineteen the operator found real.
    alert_spike_comments_min: int = Field(default=10, ge=0)

    # How long after a channel's first spike its later spikes are folded
    # into it rather than sent. When a whole channel's audience grows at
    # once — an ad, a broadcast, bought views — every post younger than
    # the scoring window crosses together, and one message per post tells
    # one event many times: 81 of 196 spike alerts over 14 days arrived in
    # same-channel series. Measured, gaps between one channel's crossings:
    #
    #     0–15 min   54     the series itself
    #   15 min–3 h   15     same event, staggered
    #        3–6 h    7     same event (late boosts at 3.0 h, 5.5 h)
    #      6–9.5 h    6     distinct posts on one busy day
    #      12–24 h   19     the next day's boost, or distinct posts
    #
    # Six hours covers the widest gap inside one event. Twenty-four would
    # fold genuinely different posts into yesterday's alert, and would
    # hide the stale-median noise that is a separate fix's to remove.
    alert_spike_fold_hours: float = Field(default=6.0, gt=0)

    # Telegram's weekly list (`add-telegram-weekly-list`): at most this many
    # channels, each by its best post of the week at or above the alerts'
    # threshold — which is the list's floor too, with no setting of its
    # own, so the two cannot drift apart. Measured over five weeks from
    # 2026-10-12, 29 to 41 channels a week reached it: ten is full.
    weekly_list_size: int = Field(default=10, ge=1)

    # The second wind section (`add-second-wind`): older posts whose views
    # sped up this week. In the shadow until calibrated: computed, stored
    # and previewed with every list, and sent only with a list computed
    # while this is on. A post qualifies when this week's views a day are
    # at least `acceleration` times the last week's — or it did not grow
    # then — and a week at that pace is at least `norm_share` times its
    # channel's eight-hour views. Provisional, YouTube's numbers: nothing
    # of Telegram's late growth could be measured yet. Replaced, with the
    # switch, by a release after calibration from the list of 2026-11-30.
    weekly_second_wind_enabled: bool = False
    weekly_second_wind_acceleration: float = Field(default=3.0, gt=0)
    weekly_second_wind_norm_share: float = Field(default=0.5, gt=0)
    weekly_second_wind_size: int = Field(default=5, ge=1)

    # Consecutive messages of one channel closer than this are one post,
    # scored under the first — the "text, then each video" way of
    # publishing, which the album collapse does not see because nothing
    # groups the messages. Measured over 60 days, gaps per second of
    # interval: 87 under 5 s, 24 at 5–15 s, 9.3 at 15–30 s, 3.6 at
    # 30–60 s, then the 2.5–3 background of separate posts from a minute
    # on. Zero turns it off.
    scoring_burst_seconds: float = Field(default=60.0, ge=0)

    # How far back a scoring pass looks for posts. Just past the last age
    # band's upper edge (9h), so every band a post can be scored in is
    # reachable — the same reachability check `watch_horizon_hours` gets,
    # and for the same reason: a window equal to the last band would make
    # that band unscoreable and nothing would say so.
    scoring_window_hours: float = Field(default=9.5, gt=0)

    # How much snapshot history a baseline refresh fits its curves from.
    # Long enough that a quiet week does not thin a band below its
    # minimum; short enough that a channel's changing audience is
    # followed rather than averaged over a quarter.
    baseline_window_days: float = Field(default=14.0, gt=0)

    # How settled a post must be to count toward a channel's median, and
    # how stale it may be before it stops counting. Both measured per row
    # as `fetched_at - date`, never against one cutoff.
    #
    # **The upper bound and the post minimum are one decision.** Without
    # an upper bound the median covered a channel's whole history and a
    # grown channel was scored against its former self; bounding it costs
    # coverage, and lowering the minimum is what buys the coverage back.
    # Measured over the channels that could be measured:
    #
    #   window / min posts   channels   bias spread   p95 |bias|
    #   unbounded / 30            465          1.05        3.23
    #   28–180d   / 30            384          0.82        2.66
    #   28–120d   / 30            332          0.78        2.39
    #   28–120d   / 20            382          0.78        2.39
    #
    # 28–120d/20 and 28–180d/30 cost the same coverage and differ in
    # bias, so: 120 days, minimum 20. Changing one of the two without the
    # other lands on neither row of that table.
    baseline_mature_days: int = Field(default=28, ge=1)
    baseline_mature_max_days: int = Field(default=120, ge=2)
    baseline_min_channel_posts: int = Field(default=20, ge=1)

    # A channel's own reference: the median eight-hour value of its newest
    # this-many posts, needing at least the minimum, none older than the
    # cap. The mature median above is only the fallback for a channel too
    # quiet to fill it — it froze at the July backfill, because the raw
    # layer keeps the first fetch and the watch loop fetches at age zero.
    #
    # Rolling out of sample over 28 days, daily refresh, bias of an
    # ordinary post per channel:
    #
    #   reference               channels   bias MAD   |bias| > 1z    p95
    #   frozen mature median         229       0.81            72  +1.17
    #   90 days, at least 15         215       0.21             5  +0.75
    #   newest 10                    231       0.14             2  +0.45
    #   newest 20, at least 10       231       0.15             3  +0.54
    #   newest 50                    215       0.17             5  +0.74
    #
    # Counting posts rather than days follows a fast-growing channel (+3.8
    # z against a 90-day window, +1.3 against its newest twenty). Twenty
    # over ten because a median of ten is one day of a prolific channel,
    # so one boosted day would *be* its reference; the minimum of ten
    # keeps the coverage ten would have had. Ninety days caps how stale a
    # slow channel's reference may be.
    baseline_recent_posts: int = Field(default=20, ge=1)
    baseline_recent_min_posts: int = Field(default=10, ge=1)
    baseline_recent_max_days: int = Field(default=90, ge=1)

    # The minimum observations behind one age band of one curve. A band
    # under it is omitted, which means posts of that age are not scored —
    # a gap, and better than a fraction fitted on four readings.
    baseline_min_band_samples: int = Field(default=20, ge=1)

    # The distinct posts behind a band's own spread; under it the band is
    # divided by the pooled spread. Readings overstate a band — a post is
    # read several times inside one — and a spread from few posts is
    # biased *low*, the over-alerting direction: on 18 October 20
    # readings gave the event kind's 150m band 0.104 against a pooled
    # 0.345, and ×1.41 of the expectation scored z 6.86. Bootstrapped over
    # the 137 bands with 400+ posts, the estimate from k posts over the
    # full one, 5th percentile:
    #
    #     k = 10 → 0.34   20 → 0.52   40 → 0.65   60 → 0.72   100 → 0.78
    #
    # 100 is where that tail matches the pooled fallback's own worst
    # error (0.74, at the earliest band), so the rule never trades a
    # ruler for a worse one.
    baseline_min_band_spread_posts: int = Field(default=100, ge=1)

    # Past this, the pass says its baselines are stale. A recent reference
    # is only as fresh as the last refresh, and the refresh now runs daily
    # — measured, daily against weekly narrows the bias MAD from 0.19 to
    # 0.15 for a minute of database time — so two days tolerates one
    # missed run and reports the second.
    baseline_refresh_days: float = Field(default=2.0, gt=0)

    # How far back `--replay` reasons by default. Long enough to cover
    # everything collected since the snapshot layer started, so a
    # threshold can be argued about against real history rather than
    # against a day of it.
    scoring_replay_days: float = Field(default=7.0, gt=0)

    # The bot's credentials and its one recipient. The token is the
    # credential most likely to end up on a machine the operator does not
    # own; it is never committed, and the bot's database role is what
    # bounds the damage if it leaks.
    telegram_bot_token: SecretStr | None = None
    alert_chat_id: int | None = None

    # The single bot admin's private chat ID. Given by the deploy role and
    # held by the bot's pod alone; manual-review cards, early-access
    # applications, `/status`, and the admin menu are restricted to it.
    bot_admin_id: int | None = Field(default=None, gt=0)

    # Legacy bootstrap seed of private chat IDs, read once at startup to
    # populate `bot_subscribers` with unlimited terms for rows missing
    # `chat_id` or missing entirely. Runtime membership lives in Postgres.
    bot_subscriber_ids: tuple[int, ...] = ()

    # The secret the bot hashes a stranger's chat id with, to count the
    # trial searches under (`bot-search`): blake2b keyed with it, where
    # `bot_subscribers` keeps the same hash unkeyed. Twenty to sixty-four
    # letters and digits, given by the deploy role and held by the bot's
    # pod alone; `itgraph bot` refuses to start without it. A `SecretStr`
    # on the bot token's footing — never committed, never logged. Lost, it
    # costs the counts and the early-access markers and nothing else.
    bot_search_hash_key: SecretStr | None = None
    # How many searches a private chat not listed as a subscriber may run
    # in its life, never reset. Printed in the bot's copy from here.
    bot_search_trial_queries: int = Field(default=10, ge=1)

    # The search's translation (`bot-search`): a reader's query is sent to
    # the language model the summaries use, to be written in the other
    # language, so that each language's channels rank by their own
    # phrasing. One request a search, five seconds, and nothing stored
    # (`bot/translation.py`). The three are the bot's own — each workload
    # holds only its own — and the key is a `SecretStr` on the bot token's
    # footing: whoever holds it spends the account's quota or money.
    # Without a key no translator is built and nothing is sent.
    bot_translation_api_key: SecretStr | None = None
    # Where the model is asked, and which model answers. Either unset is
    # the summarizer's own; the end-to-end suite points the address at a
    # stand-in in the cluster.
    bot_translation_base_url: HttpUrl | None = None
    bot_translation_model: str | None = Field(default=None, min_length=1)

    # The one alert chat is a forum with a topic per audience —
    # Telegram's beside YouTube's English and Russian ones — and the chat
    # and all three topics are set together or not at all. Unset means no
    # alert is sent anywhere. The topics are made by the operator and
    # named here; the bot is no administrator and creates none, so a
    # leaked token cannot rename, close or delete them.
    telegram_alert_topic: int | None = None
    youtube_alert_topic_en: int | None = None
    youtube_alert_topic_ru: int | None = None

    # YouTube's account, kept by each of its topics on its own — a topic's
    # cap, quiet window and digest — and set once for both, since their
    # readers are one group in one zone. The cap is a guard rather than a
    # measurement: the volume is the scoring's to price, and Telegram's
    # readers live with about ten messages a day in one chat.
    youtube_alert_daily_cap: int = Field(default=10, ge=1)
    youtube_alert_quiet_from_hour: int = Field(default=2, ge=0, le=23)
    youtube_alert_quiet_to_hour: int = Field(default=7, ge=0, le=23)
    youtube_alert_digest_hour: int = Field(default=9, ge=0, le=23)
    youtube_alert_timezone: str = "Europe/Moscow"

    # The topic radar's own numbers: what it compares a video with, how
    # much coverage still passes, and how long a candidate waits for its
    # summary. The blend and the thresholds were measured by the operator
    # on real pairs; they are inputs, so they move without a release, and
    # `yt radar --replay` shows what each candidate matched. The two
    # thresholds are the embedding model's scale — under arctic a post on
    # the video's own subject reads 0.47–0.51 against its texts, and the
    # first post merely related counts from 0.57 — so a change of the
    # model derives them again. A fallback threshold below the threshold
    # is refused at load: it would make the title alone count as closer
    # than the summary.
    youtube_radar_window_days: int = Field(default=14, ge=1)
    youtube_radar_max_families: int = Field(default=1, ge=0)
    youtube_radar_threshold: float = Field(default=0.6, gt=0.0, le=1.0)
    youtube_radar_fallback_threshold: float = Field(
        default=0.63, gt=0.0, le=1.0
    )
    youtube_radar_max_age_hours: float = Field(default=48.0, gt=0)
    youtube_radar_replay_days: float = Field(default=30.0, gt=0)
    # Its quiet hours, as a topic's: equal hours switch them off.
    youtube_radar_quiet_from_hour: int = Field(default=2, ge=0, le=23)
    youtube_radar_quiet_to_hour: int = Field(default=7, ge=0, le=23)
    youtube_radar_timezone: str = "Europe/Moscow"

    # Where the bot finds the Bot API. Unset is Telegram's own, which is
    # the only address a deployed bot is ever given; the end-to-end suite
    # points it at a stub in the cluster, so that nothing it checks
    # depends on Telegram.
    telegram_bot_api_url: HttpUrl | None = None

    # How the bot is handed updates. Set, Telegram pushes each one to the
    # bot's `POST /webhook`, naming the request with this token in a
    # header — and a request without it is refused. Unset or blank, the
    # bot asks for updates by long polling: what an environment does that
    # gives the bot no public address. The token is a `SecretStr` on the
    # bot token's footing, since whoever holds it can forge an update.
    # `setWebhook` takes it from one alphabet alone, so one outside it is
    # refused when settings load rather than by Telegram, on the run that
    # first registers the webhook.
    telegram_webhook_secret: SecretStr | None = None

    # --- MCP server ---------------------------------------------------
    #
    # Standalone Streamable HTTP MCP service (`itgraph mcp`). Limits are
    # per active subscriber and reset at 00:00 Europe/Moscow.
    mcp_bind_host: str = "0.0.0.0"
    mcp_port: int = Field(default=8080, ge=1, le=65535)
    mcp_public_url: str = ""
    mcp_daily_vector_limit: int = Field(default=50, ge=1)
    mcp_daily_transcript_limit: int = Field(default=60, ge=1)
    mcp_daily_read_limit: int = Field(default=300, ge=1)
    mcp_rate_per_minute: int = Field(default=20, ge=1)
    mcp_vector_rate_per_minute: int = Field(default=6, ge=1)
    mcp_max_concurrent_vector: int = Field(default=2, ge=1)
    mcp_vector_wait_seconds: float = Field(default=3.0, gt=0)
    mcp_statement_timeout_ms: int = Field(default=30_000, ge=1000)
    mcp_transcript_default_chars: int = Field(default=12_000, ge=100)
    mcp_transcript_max_chars: int = Field(default=16_000, ge=100)

    # --- YouTube ------------------------------------------------------
    #
    # Everything YouTube is read with one API key against one daily
    # quota. A leaked key is therefore not a nuisance but someone else
    # spending the only quota there is.

    # Optional, unlike the api hash: required, it would fail settings on
    # every machine without it, and take every Telegram command and the
    # bot down with them. A YouTube command that needs it says so before
    # its first request. A `SecretStr` on the api hash's footing — never
    # committed, never logged — and sent in a header rather than in the
    # URL, because httpx logs every URL it requests.
    youtube_api_key: SecretStr | None = None

    # Google's default allocation for a project, in units. Every pool
    # below is carved out of it.
    youtube_daily_quota: int = Field(default=10_000, ge=1)
    # Held back from every pool. The ledger counts what itgraph booked;
    # the console counts what Google charged, and the two can disagree —
    # a timeout Google never counted, a retry it did. A tenth keeps the
    # disagreement on our side of the line.
    youtube_quota_margin: float = Field(default=0.10, ge=0.0, lt=1.0)
    # The poll loop's share, which no other command may spend, and the
    # only one the loop may. About 3 units a channel a day, most of it
    # discovery — fifty channels to a call, ninety-six passes: measured
    # at 2,760–2,925 for 894 channels, where the 3,000 set for 500 ended
    # each quota day at 92–97% of the pool. 4,000 holds to about 1,250
    # channels; past it the loop paces itself, then stands idle.
    youtube_watch_reserve: int = Field(default=4_000, ge=0)
    # Google's default allocation of `search.list` calls a day, a bucket
    # of its own outside `youtube_daily_quota` since 2026-06-01. The
    # search pool is this less the same margin: 90 by default.
    youtube_search_daily_quota: int = Field(default=100, ge=1)
    # How old a channel's payload may grow before the refresh asks for it
    # again. The same age decides when a past upload is read again.
    youtube_refresh_after_days: int = Field(default=25, ge=1)
    # How old a seed's newest featured reading may grow before its
    # sections are read again — their own age, shorter than the
    # refresh's: an appearance is dated by its reading, and a fortnight's
    # rising window wants a channel that appears to be caught within a
    # week of the change. ~130 units a day from the idle general pool.
    # The reading still counts as evidence for
    # `youtube_answers_fresh_days`, which is longer.
    youtube_sections_after_days: int = Field(default=7, ge=1)
    # The scheduled lookup pass (`yt rising-lookups`) stops each of its
    # two passes after this many requests: first the names the Telegram
    # seeds link, then the ones the seeds' videos reference — most
    # evidence first, as each pass orders itself, one answer committed
    # before the next request. About 0.3% of the daily quota each at the
    # defaults. 0 keeps a pass from asking anything; the manual
    # `tg-lookup` and `mention-lookup` are bounded by their own --limit
    # and never by these.
    youtube_tg_lookup_daily_requests: int = Field(default=10, ge=0)
    youtube_mention_lookup_daily_requests: int = Field(default=10, ge=0)
    # How long an answer from YouTube that decides what to ask next
    # counts as current: a lookup of a linked name, a seed's featured
    # list, a search run and its results. Past it the answer is no longer
    # read, and the question is asked again.
    youtube_answers_fresh_days: int = Field(default=30, ge=1)
    # The rising review's daily size: how many channels of the link
    # ranking a day's selection offers, none offered before. The overflow
    # waits for the next day's selection, which ranks again.
    youtube_rising_link_offers_per_day: int = Field(default=3, ge=1)
    # One request. The API answers in well under a second; this bounds
    # only the request that never answers.
    youtube_request_timeout_seconds: float = Field(default=30.0, gt=0)

    # --- the YouTube poll loop -----------------------------------------
    #
    # Telegram's rule with YouTube's numbers. A video is read at these
    # ages, in minutes after its publication or its broadcast's start —
    # dense in the first day, when a channel's subscribers are told, and
    # thin after, because a YouTube view count keeps moving for weeks
    # where a Telegram post's settles in hours. A reading missed is
    # dropped, never taken late; see `itgraph.schedule`.
    youtube_watch_sample_offsets: tuple[float, ...] = (
        60,
        120,
        240,
        480,
        720,
        1080,
        1440,
        2160,
        2880,
        4320,
        5760,
        7200,
        10080,
        14400,
        20160,
        30240,
        40320,
    )
    # Past this age the poll loop reads a video no more; the refresh of
    # past uploads takes over. Strictly past the last offset, or that
    # reading could never be taken.
    youtube_watch_horizon_days: float = Field(default=29.0, gt=0)
    # How often every watched channel's uploads are listed whatever its
    # video count says. The count is a cheap trigger, not the truth; this
    # is what bounds a video it missed to a day.
    youtube_watch_check_hours: float = Field(default=24.0, gt=0)
    # When spending runs ahead of the day's pace, the daily check and the
    # readings of videos older than this wait — the work whose lateness
    # costs least.
    youtube_watch_defer_older_than_days: float = Field(default=7.0, gt=0)
    # How far ahead of an even spread across the quota day the loop may
    # run before it starts deferring, as a share of its pool.
    youtube_watch_pace_margin: float = Field(default=0.10, ge=0.0, le=1.0)
    # How long after its scheduled start a broadcast that never started
    # is still checked.
    youtube_watch_upcoming_give_up_days: float = Field(default=7.0, gt=0)

    # --- the YouTube history walk ----------------------------------------
    #
    # Off, nothing walks unattended and the refresh reads no past upload
    # again; a walk run by hand still stores what it finds. On, a daily
    # job walks every seed not yet walked, and the refresh keeps the year
    # current.
    youtube_backfill_enabled: bool = False
    # How far back a walk reaches, counted from the moment each channel's
    # walk begins. The refresh reads again what is younger than this; an
    # older video stays as it was last read, so the year rolls forward
    # without walking again.
    youtube_backfill_days: int = Field(default=365, ge=1)
    # The most videos one walk stores for one channel. Measured, the
    # busiest seed publishes about 590 a year, so this binds nothing today
    # and caps a future high-volume one at about forty units. Zero lifts it.
    youtube_backfill_max_videos: int = Field(default=1_000, ge=0)
    # What a walk leaves of the general pool for `add`, `refresh` and
    # discovery. A courtesy on top of the pool's cap, which stays the hard
    # limit.
    youtube_backfill_general_floor: int = Field(default=2_000, ge=0)

    # Late readings (`add-late-readings`): while the walk is enabled, the
    # refresh ends by reading the counts of every past upload it keeps —
    # daily up to this age, then every so many days up to the walk's
    # depth — so a video that takes off weeks or months after it was
    # published is seen within days, not at the next 25-day refresh. A
    # unit per fifty videos, from the general pool: about 400 a day at
    # 2026-11's stock. 120 days is the settled window's upper edge.
    youtube_late_daily_until_days: int = Field(default=120, ge=1)
    youtube_late_weekly_interval_days: int = Field(default=7, ge=1)

    # A video's comments (`add-top-comments`) are read by the daily
    # refresh, 7 and 28 days after publication — measured, ~95% of a
    # video's comments at a month are there by day 14 — one request a
    # video, at most `comments_cap` threads, from the general pool under
    # this ceiling: the watch reserve has no room, and what the ceiling
    # leaves waits for the next day.
    youtube_comments_first_age_days: int = Field(default=7, ge=1)
    youtube_comments_second_age_days: int = Field(default=28, ge=1)
    youtube_comments_daily_units: int = Field(default=3_000, ge=1)

    # --- video subtitles (`add-youtube-subtitles`) -----------------------
    #
    # Read from YouTube's site, not its API: no quota bounds the reading
    # and no contract documents it, so the pass paces itself and the first
    # sign that YouTube objects ends collection until a person resumes it
    # (AGENTS.md, Architecture invariants). A video is read 48 hours after
    # publication and checked at 28 days; both are the operator's to move.
    youtube_subtitles_first_age_hours: int = Field(default=48, ge=1)
    youtube_subtitles_second_age_days: int = Field(default=28, ge=1)
    # What one run may read, what a day may, and what thirty days may
    # transfer. A run of 150 at four requests every three and a half
    # seconds is about 35 minutes, inside its deadline; twenty-four of
    # them are above the ceiling agreed for the backfill. The day's and
    # the month's are the role's to set, and the day's is zero by
    # default: a fresh deployment reads nothing until the operator says
    # how much.
    youtube_subtitles_run_videos: int = Field(default=150, ge=0)
    youtube_subtitles_daily_videos: int = Field(default=0, ge=0)
    youtube_subtitles_monthly_gigabytes: int = Field(default=250, ge=1)
    # The wait between any two requests. Under a second is no gap.
    youtube_subtitles_gap_seconds: float = Field(default=3.0, ge=1.0)
    # The backfill of videos past the poll loop's horizon, off until the
    # role switches it on: the first days' readings are read first.
    youtube_subtitles_backfill_enabled: bool = False

    # --- video summaries (`summarize-youtube-subtitles`) -----------------
    #
    # A video's track, with its title and description, goes to a chat model
    # over an OpenAI-compatible API, and the answer is stored as the video's
    # summary. The provider is three settings — the address, the key and the
    # model — so another one is a change of inputs and not of code. Only
    # this pass reads the key: settings load without it, and the pass
    # refuses without it, before any request.
    youtube_summaries_api_key: SecretStr | None = None
    # Over TLS only: the request carries the key and what was collected.
    # A blank address is refused rather than swapped for the default
    # provider's, which would carry another provider's key to it.
    youtube_summaries_base_url: str = Field(
        default="https://api.z.ai/api/paas/v4", min_length=1
    )
    youtube_summaries_model: str = Field(default="glm-4.7-flash", min_length=1)
    # A JSON object added to every request's body, for a switch of the
    # provider's own. The role's default turns the default provider's
    # thinking off: reasoning is output tokens — time at a concurrency of
    # one, money on a paid model — that the summary does not use.
    youtube_summaries_request_extra: dict[str, Any] = Field(
        default_factory=dict
    )
    # What a stored summary may be: the words the request asks for — an
    # answer is stored as it came up to three times that — and the
    # characters a track may have to be sent at all. The model's 200K
    # tokens at three characters a token, the densest measured for Russian;
    # 13 of 6,576 tracks were past it on 2026-12-06.
    youtube_summaries_max_words: int = Field(default=120, ge=1)
    youtube_summaries_max_chars: int = Field(default=600_000, ge=1)
    # What one run may ask for and how long it may run, what a day may, and
    # what thirty days may spend in tokens. A video took 28 to 164 seconds
    # at a concurrency of one on the pass's first day, so the minutes are
    # what end a run and the count is its outer bound. The day's and the
    # month's are the role's to set, and both are zero by default: nothing
    # is asked until the operator says how much.
    youtube_summaries_run_videos: int = Field(default=150, ge=0)
    # How long a run started without a `--limit` asks for videos, from its
    # start: the video in hand is finished, and the run is recorded
    # complete. The role sets it and ends its Job fifteen minutes later,
    # for that video. A run by hand is bounded by its limit alone.
    youtube_summaries_run_minutes: int = Field(default=40, ge=1)
    youtube_summaries_daily_videos: int = Field(default=0, ge=0)
    youtube_summaries_monthly_tokens: int = Field(default=0, ge=0)
    # The wait between the end of one request and the start of the next.
    youtube_summaries_gap_seconds: float = Field(default=1.0, ge=1.0)
    # How long a run ended by the provider's 429 is waited out, unless its
    # `Retry-After` names a later moment. With an hourly schedule, thirty
    # minutes skips one run.
    youtube_summaries_retry_minutes: int = Field(default=30, ge=1)
    # The provider's error codes, comma-separated, that name an overload —
    # a moment, which a short wait mends where a cap is not. Of a video such
    # an answer is asked again inside the run; outlasted, it leaves the
    # video due and the run reads on.
    youtube_summaries_overload_codes: str = "1305"
    # How many times an overload is asked again: at most three and a half
    # minutes with nine pauses of twenty seconds. The free tier's overload
    # came on 12 of 20 requests on the pilot's night: at three retries it
    # outlasts one video in eight, at nine one in 165. On its first morning
    # it came on 78 to 100 of 100: at 78 %, one video in twelve.
    youtube_summaries_overload_retries: int = Field(default=9, ge=0)
    # The pause before each asking-again, after an overload or a 5xx, and
    # once more before the run reads on past an outlasted overload. For an
    # overload a `Retry-After` that is later, and no later than all the
    # pauses together, is waited instead; a longer one ends the run at once.
    # Under a second is no pause.
    youtube_summaries_overload_seconds: float = Field(default=20.0, ge=1.0)
    # How many times a video is asked again after an answer of 5xx — the
    # provider's own failure, which it asks to have tried again. Two and no
    # more: a 500 took about three minutes to arrive on the pilot's day,
    # where an overload takes a second. A timeout and a connection that
    # fails are not asked again: the request may have been answered and
    # paid for.
    youtube_summaries_failure_retries: int = Field(default=2, ge=0)
    # The provider's error codes, comma-separated, that mean waiting will
    # not mend it: 1113 no balance, 1309 a coding plan expired, 1311 a plan
    # without the model, 1313 an account flagged, 1314 an enterprise package
    # expired, 1315 a key for enterprise coding only. The run halts until
    # `--resume`. Read before the overload codes, so a code in both lists
    # halts.
    youtube_summaries_halting_codes: str = "1113,1309,1311,1313,1314,1315"
    # Summaries of videos past the poll loop's horizon, off until the role
    # switches it on: the videos the loop still tracks come first.
    youtube_summaries_backfill_enabled: bool = False

    # --- YouTube scoring ---------------------------------------------
    #
    # YouTube's own, apart from Telegram's: views accrue over days rather
    # than hours, a third of the uploads are Shorts, and none of Telegram's
    # numbers carried over (`add-youtube-virality-scoring`). One threshold
    # for both languages: a z is comparable across channels because each is
    # divided by its own spread, and a threshold per language would undo it.

    # Priced by `yt score --replay --late-settled` over 2026-11-02 to
    # 2026-11-12, with 221 of 669 channels scored, most on their settled
    # videos. Messages a day after folding, English / Russian:
    #
    #     z 2.6  4.5 / 0.7     z 3.0  2.8 / 0.4     z 3.7  1.2 / 0.1
    #     z 2.8  3.5 / 0.5     z 3.3  2.1 / 0.2     z 4.5  0.6 / 0
    #
    # 3.0 sits inside the 2-5 a day asked for in English, and 30 of the 31
    # crossings old enough to tell still stood at twice their norm or more
    # three days on. Russian stays under its 1-2 because few Russian
    # channels are scored yet, which more data mends and a lower threshold
    # would not. Re-priced once channels move to references of their own:
    # narrower spreads raise the same video's z, as they did on Telegram.
    youtube_alert_spike_z: float = Field(default=3.0, gt=0)
    youtube_alert_spike_metrics: tuple[YtMetric, ...] = (
        YtMetric.VIEWS,
        YtMetric.LIKES,
        YtMetric.COMMENTS,
    )
    # Telegram's minimum. Not priced yet: over the same days no comment
    # crossed at a minimum of 5, 10 or 20, since comments are scored only
    # on channels with a reference of their own, and few have one so far.
    youtube_alert_spike_comments_min: int = Field(default=10, ge=0)
    # A day, not Telegram's six hours: readings are hours to days apart, so
    # one channel-wide event's videos cross at different scheduled ages.
    youtube_alert_spike_fold_hours: float = Field(default=24.0, gt=0)
    # The longest a short-form video runs: YouTube's limit for a Short since
    # October 2024. Measured, videos of 61–180 s read like those of a
    # minute, not like long-form ones.
    youtube_scoring_short_max_seconds: int = Field(default=180, ge=1)
    youtube_scoring_replay_days: float = Field(default=14.0, gt=0)
    # How much reading history the curves are fitted from.
    youtube_baseline_window_days: int = Field(default=28, ge=1)
    # A channel's settled videos, its fallback reference: one reading each,
    # the latest taken inside this window of age, and at least this many.
    youtube_baseline_mature_days: int = Field(default=29, ge=1)
    youtube_baseline_mature_max_days: int = Field(default=120, ge=2)
    youtube_baseline_min_channel_videos: int = Field(default=10, ge=1)
    # A channel's own reference: its newest videos of a format at a day old.
    youtube_baseline_recent_videos: int = Field(default=20, ge=1)
    youtube_baseline_recent_min_videos: int = Field(default=10, ge=1)
    youtube_baseline_recent_max_days: int = Field(default=180, ge=1)
    youtube_baseline_min_band_samples: int = Field(default=20, ge=1)
    youtube_baseline_min_band_spread_posts: int = Field(default=100, ge=1)
    # Baselines older than this are named stale by the scoring pass.
    youtube_baseline_refresh_days: float = Field(default=2.0, gt=0)

    # The weekly list (`add-youtube-weekly-list`): per language, the
    # channels whose best video of the week reached this z, best first, at
    # most this many. Below the alerts' 3.0 on purpose: in the replayed
    # week of 2026-11-05 to 11, Russian had three or four channels a week
    # at 3.0 and about six to ten at 2.0, where 7% of the crossings old
    # enough to tell had faded against 3% at 3.0. The signals and the
    # comment minimum are the alerts'.
    youtube_weekly_list_z: float = Field(default=2.0, gt=0)
    youtube_weekly_list_size: int = Field(default=10, ge=1)

    # The second wind section (`add-second-wind`): older long-form videos
    # whose views sped up this week, in the shadow as Telegram's is. Long-
    # form videos of 7 to 28 days that sped up three times or more were 6
    # of 505 in the week of 2026-11-09, and half a day of a new video is a
    # floor of size that leaves the slow-burn channels out. Provisional;
    # replaced, with the switch, by a release after calibration from the
    # list of 2026-11-30.
    youtube_weekly_second_wind_enabled: bool = False
    youtube_weekly_second_wind_acceleration: float = Field(default=3.0, gt=0)
    youtube_weekly_second_wind_norm_share: float = Field(default=0.5, gt=0)
    youtube_weekly_second_wind_size: int = Field(default=5, ge=1)

    # --- embeddings ----------------------------------------------------
    #
    # Where the arctic ONNX weights the embedder loads live —
    # `Snowflake/snowflake-arctic-embed-m-v2.0`, its int8 export. The
    # image bakes them at build into this path; a developer machine
    # fetches them once with huggingface-hub — the two files the
    # Dockerfile names, at its revision — and points this at the fetch.
    # The default is the image's path, so a bare machine fails by naming
    # the directory it expected — the code never downloads at runtime,
    # which the embed job's database-only egress makes a hard guarantee.
    embed_model_dir: Path = Path("/app/models/snowflake-arctic-embed-m-v2.0")

    backup_dir: Path = DEFAULT_BACKUP_DIR

    # Where the PostgreSQL tools run. The Mac keeps Postgres in a
    # Compose container, addressed by the fixed name docker-compose.yaml
    # gives it, and `pg_dump` runs inside through `docker exec`. The
    # collection host runs Postgres as a workload of its own and the
    # tools come from the application image, where they run as local
    # processes — which is what the empty value means.
    postgres_container: str | None = "itgraph-postgres"
    # An absolute path, because launchd starts jobs with a bare PATH that
    # does not include /usr/local/bin — a bare `docker` works from a
    # shell and fails from the backup agent.
    #
    # Resolved from PATH when there is one, so the same code works on a
    # Mac (Docker Desktop, /usr/local/bin) and on Ubuntu (/usr/bin)
    # without either being written into the source. The fallback is the
    # macOS location precisely because the case it covers is launchd,
    # where PATH is too bare to answer. A deployment should still set
    # DOCKER_BINARY explicitly rather than rely on this.
    docker_binary: Path = Path(
        shutil.which("docker") or "/usr/local/bin/docker"
    )

    # The inventory is small and irreplaceable, so it is kept deep. Full
    # dumps carry the raw layer, which is large and — expensively —
    # re-fetchable, so fewer are kept: every one from the last four
    # weeks, and never fewer than four. By days and not by count,
    # because the tier also holds every full dump taken by hand, and a
    # few of those in a day would push the weekly ones out.
    backup_keep_inventory: int = 30
    backup_keep_full: int = 4
    backup_keep_full_days: int = 28
    # The dump each migration takes first is a tier of its own, kept by
    # count alone: migrations come in bursts, and a bound by age would
    # hold as many as a burst brought. At least one, because pruning
    # keeps the newest `keep` — zero would delete the dump just taken.
    backup_keep_premigration: int = Field(default=5, ge=1)
    # Under 24 so a daily rhythm cannot drift later each run until it
    # slips past midnight and skips a day.
    backup_inventory_interval_hours: int = 20
    backup_full_interval_days: int = 7

    # --- off-site copies ----------------------------------------------
    #
    # None of these set — the operator's machine — means no off-site
    # pass at all. All three set — the collection host — means every
    # verified inventory and full dump is encrypted with `age` to
    # `backup_age_recipient` and copied to the Backblaze B2 bucket the
    # key itself names, on a key that can add and list but never delete
    # or read back. The dump a migration takes first stays on the host.
    #
    # The application key is a `SecretStr` on the api hash's footing:
    # whoever holds it can fill the store the account pays for.

    b2_key_id: str | None = None
    b2_application_key: SecretStr | None = None
    # An `age` public key (starts `age1`): safe to commit, unlike the
    # identity it pairs with, which lives only in the operator's
    # password manager and nowhere on the collection host.
    backup_age_recipient: str | None = None

    @model_validator(mode="after")
    def _pause_ranges_are_ordered(self) -> Self:
        """Refuse an inverted pause range at import rather than at hour three.

        A minimum above its maximum reaches the random draw as an empty
        interval, and what comes back is a gap outside the band — possibly
        a negative one. That surfaces mid-run, on a command that is
        expensive to restart, and looks like a pacing bug rather than a
        typo in `.env`.
        """
        ranges = {
            "pacing_long_pause": (
                self.pacing_long_pause_min,
                self.pacing_long_pause_max,
            ),
            "backfill_channel_pause": (
                self.backfill_channel_pause_min,
                self.backfill_channel_pause_max,
            ),
        }
        for name, (low, high) in ranges.items():
            if low > high:
                raise ValueError(
                    f"{name}_min ({low}) is above {name}_max ({high})"
                )
        return self

    @model_validator(mode="after")
    def _proxy_is_complete_or_absent(self) -> Self:
        """Refuse a half-configured proxy at import.

        Same reasoning as the pause ranges: a value that is wrong is
        otherwise discovered on the machine nobody is watching, at the
        moment something first connects, and reads as a bug in the
        collector rather than as a typo in `.env`.

        It matters more here than elsewhere, because the two ways this
        can be wrong are not symmetric. A host without a port fails
        loudly. A port without a host — an operator who set every
        setting but the one that names the proxy — connects directly and
        looks exactly like success.
        """
        parts: tuple[tuple[str, object | None], ...] = (
            ("proxy_type", self.proxy_type),
            ("proxy_port", self.proxy_port),
            ("proxy_username", self.proxy_username),
            ("proxy_password", self.proxy_password),
        )
        if self.proxy_host is None:
            stray = [name for name, value in parts if value is not None]
            if stray:
                raise ValueError(
                    f"{', '.join(stray)} set without proxy_host: nothing "
                    "would be proxied, and the connection would be made "
                    "directly while looking configured"
                )
            return self

        missing = [
            name
            for name, value in parts[:2]  # type and port; credentials are not
            if value is None
        ]
        if missing:
            raise ValueError(
                f"proxy_host is set without {' and '.join(missing)}: a proxy "
                "needs a type and a port before anything can connect through "
                "it"
            )
        return self

    @model_validator(mode="after")
    def _offsite_is_complete_or_absent(self) -> Self:
        """Refuse a half-configured off-site pass at import.

        The reasoning is the proxy's, with a quieter failure at stake: a
        setting that is wrong is otherwise discovered on the machine
        nobody is watching, and here the symptom of a key or a recipient
        left out is not an error — it is a backup run that skips its
        off-site pass and reports success, for as long as nobody looks
        at the bucket.
        """
        parts = (
            ("b2_key_id", self.b2_key_id),
            ("b2_application_key", self.b2_application_key),
            ("backup_age_recipient", self.backup_age_recipient),
        )
        present = [name for name, value in parts if value is not None]
        if not present:
            return self
        missing = [name for name, value in parts if value is None]
        if missing:
            raise ValueError(
                f"{', '.join(missing)} not set with {', '.join(present)}: "
                "the off-site pass needs b2_key_id, b2_application_key and "
                "backup_age_recipient all set — or all unset, meaning no "
                "off-site pass"
            )
        return self

    # A blank line means unset, everywhere: `.env.example` and the role's
    # templates write optional settings with nothing after the `=`. Taken
    # literally each blank fails in its own way — an id that is not an
    # integer, a key that 400s after a request was booked, a container a
    # host without Docker has none of — and one validator answers for
    # them all, before any per-field validation.
    @field_validator(
        "telegram_api_id",
        "telegram_api_hash",
        "telegram_webhook_secret",
        "youtube_api_key",
        "youtube_summaries_api_key",
        "bot_search_hash_key",
        "bot_translation_api_key",
        "bot_translation_base_url",
        "bot_translation_model",
        "postgres_container",
        "alert_chat_id",
        "telegram_alert_topic",
        "youtube_alert_topic_en",
        "youtube_alert_topic_ru",
        mode="before",
    )
    @classmethod
    def _a_blank_value_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @model_validator(mode="after")
    def _telegram_is_complete_or_absent(self) -> Self:
        """Refuse half a pair, the way the proxy and the off-site do.

        Absent is a deliberate state of a workload that never connects.
        One of the two is a mistake in its configuration, and the place
        to say so is here rather than in the first command to connect.
        """
        if (self.telegram_api_id is None) != (self.telegram_api_hash is None):
            raise ValueError(
                "telegram_api_id and telegram_api_hash are needed together "
                "— set both, or neither on a workload that never connects"
            )
        return self

    @model_validator(mode="after")
    def _request_timeout_clears_the_flood_sleep(self) -> Self:
        """Refuse a deadline that would cancel a wait we chose to take.

        Telethon sleeps a FloodWait shorter than `flood_sleep_threshold`
        *inside* the request, so from the caller's side a rate-limited
        request simply takes a minute. A deadline at or below the
        threshold would abandon it — turning the project's stated policy
        on rate limits ("both paths wait") into "we wait unless the wait
        works", which is the behaviour that gets accounts banned.

        Ordered rather than merely distinct, and stated here rather than
        left as a comment on the default, because the two settings are
        in different sections and nothing else would notice them being
        moved into contradiction.
        """
        if self.request_timeout_seconds <= self.flood_sleep_threshold:
            raise ValueError(
                f"request_timeout_seconds ({self.request_timeout_seconds}) is "
                f"not above flood_sleep_threshold ({self.flood_sleep_threshold}"
                "): a rate limit slept off inside the request would hit the "
                "deadline and be abandoned rather than waited out"
            )
        return self

    @model_validator(mode="after")
    def _watch_bounds_are_ordered(self) -> Self:
        """Refuse a schedule that cannot produce a valid interval.

        Same reasoning as the pause ranges: an inverted clamp surfaces
        hours into a run that is meant never to end, and it looks like a
        scheduling bug rather than a typo in `.env`.
        """
        if self.watch_idle_min_minutes > self.watch_idle_max_minutes:
            raise ValueError(
                f"watch_idle_min_minutes ({self.watch_idle_min_minutes}) is "
                f"above watch_idle_max_minutes ({self.watch_idle_max_minutes})"
            )
        if self.watch_window_min > self.watch_window_max:
            raise ValueError(
                f"watch_window_min ({self.watch_window_min}) is above "
                f"watch_window_max ({self.watch_window_max})"
            )
        if not self.watch_sample_offsets:
            raise ValueError(
                "watch_sample_offsets is empty: a post would be stored and "
                "then never read, which is not a lighter schedule but a "
                "different feature"
            )
        if list(self.watch_sample_offsets) != sorted(
            self.watch_sample_offsets
        ):
            raise ValueError(
                "watch_sample_offsets must be in ascending order; the "
                "schedule takes the first offset past a post's age and an "
                "unsorted list would skip samples silently"
            )
        last = self.watch_sample_offsets[-1]
        if last >= self.watch_horizon_hours * 60:
            raise ValueError(
                f"the last watch_sample_offsets entry ({last} min) is not "
                f"inside watch_horizon_hours ({self.watch_horizon_hours} h): "
                "a post old enough for that sample would already be past the "
                "horizon, so the sample could never be taken"
            )
        return self

    @model_validator(mode="after")
    def _late_ages_can_be_reached(self) -> Self:
        """Refuse late ages that could never be taken, or never in order.

        The rule is the one `watch_sample_offsets` follows: a misordered
        list or an age past its own horizon would skip readings silently,
        and a first age inside the tracking horizon would read a post the
        schedule is already reading.
        """
        offsets = self.watch_late_offsets_days
        if not offsets:
            return self
        if list(offsets) != sorted(offsets):
            raise ValueError(
                "watch_late_offsets_days must be in ascending order; a "
                "post is read at the largest age it has passed, and an "
                "unsorted list would skip readings silently"
            )
        if offsets[0] * 24 <= self.watch_horizon_hours:
            raise ValueError(
                f"the first watch_late_offsets_days entry ({offsets[0]} d) "
                f"is not past watch_horizon_hours ({self.watch_horizon_hours}"
                " h): the schedule still reads a post that young"
            )
        if offsets[-1] >= self.watch_late_horizon_days:
            raise ValueError(
                f"the last watch_late_offsets_days entry ({offsets[-1]} d) "
                "is not inside watch_late_horizon_days "
                f"({self.watch_late_horizon_days} d): a post old enough for "
                "that reading would already be past the late horizon"
            )
        return self

    @model_validator(mode="after")
    def _digest_is_not_inside_quiet_hours(self) -> Self:
        """Refuse a digest hour the bot would never be allowed to speak at.

        The digest is what makes quiet hours a delay rather than a drop,
        so scheduling it inside them would hold every alert and then
        never deliver the summary — silence that looks exactly like
        having nothing to report.

        Checked here rather than re-checked at send time on purpose. A
        second guard in the delivery path would turn a bad configuration
        into a bot that runs correctly and says nothing, which is the one
        failure this whole feature is least able to notice.

        Each platform's digest against its own window.
        """
        for prefix in ("alert", "youtube_alert"):
            start: int = getattr(self, f"{prefix}_quiet_from_hour")
            end: int = getattr(self, f"{prefix}_quiet_to_hour")
            hour: int = getattr(self, f"{prefix}_digest_hour")
            if start == end:
                continue
            inside = (
                start <= hour < end
                if start < end
                else hour >= start or hour < end
            )
            if inside:
                raise ValueError(
                    f"{prefix}_digest_hour ({hour}) falls inside the bot's "
                    f"quiet window ({start}:00–{end}:00): the digest would be "
                    "held by the same rule it exists to compensate for, and "
                    "nothing held would ever be delivered"
                )
        return self

    @model_validator(mode="after")
    def _the_radar_fallback_threshold_is_not_lower(self) -> Self:
        """Refuse a title-alone threshold below the blended one.

        The title with description is weaker evidence than the blend, so its
        threshold is the stricter by design. Below the other, a post the
        blend would reject could count when the summary is missing, and the
        two verdicts would mean the opposite of what they are named.
        """
        if (
            self.youtube_radar_fallback_threshold
            < self.youtube_radar_threshold
        ):
            raise ValueError(
                "youtube_radar_fallback_threshold "
                f"({self.youtube_radar_fallback_threshold}) is below "
                f"youtube_radar_threshold ({self.youtube_radar_threshold}): "
                "the title alone is weaker evidence and must not count more "
                "easily than the blend"
            )
        return self

    @field_validator("history_walk_since", mode="after")
    @classmethod
    def _the_walk_reaches_into_the_past(cls, value: datetime) -> datetime:
        """A cutoff in the future would walk nothing and record the walk
        complete, so every new seed would be closed with no history."""
        if value > datetime.now(UTC):
            raise ValueError(
                f"history_walk_since ({value.isoformat()}) is in the future: "
                "a walk to it would end at once and be recorded complete"
            )
        return value

    @model_validator(mode="after")
    def _alert_chat_comes_with_its_topics(self) -> Self:
        """Refuse the chat without all its topics, or a topic alone.

        The old YouTube-only validator's reasoning, widened to the one
        chat: half of its topics would strand one audience's messages —
        Telegram's, or one language's — with nowhere to go, and a topic
        without the chat names a topic of nothing. Either is a mistake in
        the configuration, and the moment to say so is when it loads, not
        at the first alert.
        """
        parts = {
            "alert_chat_id": self.alert_chat_id,
            "telegram_alert_topic": self.telegram_alert_topic,
            "youtube_alert_topic_en": self.youtube_alert_topic_en,
            "youtube_alert_topic_ru": self.youtube_alert_topic_ru,
        }
        missing = [name for name, value in parts.items() if value is None]
        if missing and len(missing) < len(parts):
            raise ValueError(
                f"{', '.join(missing)} not set with the other alert chat "
                "settings: alerts need the one chat and its three topics — "
                "Telegram's, English and Russian — or none of the four, "
                "meaning no alerts"
            )
        return self

    @field_validator("telegram_webhook_secret", mode="after")
    @classmethod
    def _the_webhook_secret_is_in_telegram_s_alphabet(
        cls, value: SecretStr | None
    ) -> SecretStr | None:
        """Refuse a token `setWebhook` would refuse.

        The alphabet is Telegram's own for it. Said here, where the
        message names the setting and not the token, rather than on the
        run that first registers the webhook.
        """
        if value is not None and not _WEBHOOK_SECRET.fullmatch(
            value.get_secret_value()
        ):
            raise ValueError(
                "telegram_webhook_secret must be 1 to 256 characters of "
                "letters, digits, `_` and `-`, and nothing else: what "
                "Telegram accepts as a webhook's secret token"
            )
        return value

    @field_validator("bot_search_hash_key", mode="after")
    @classmethod
    def _the_search_key_is_letters_and_digits(
        cls, value: SecretStr | None
    ) -> SecretStr | None:
        """Refuse a key the trial counts could not be hashed with.

        blake2b takes a key of sixty-four bytes at most, and a shorter one
        than twenty would not be worth keeping secret. Said here, naming
        the setting and never the key, rather than by the bot's first
        search.
        """
        if value is not None and not _SEARCH_KEY.fullmatch(
            value.get_secret_value()
        ):
            raise ValueError(
                "bot_search_hash_key must be 20 to 64 characters of "
                "letters and digits, and nothing else: the key of the hash "
                "a stranger's trial searches are counted under"
            )
        return value

    @model_validator(mode="after")
    def _scoring_window_reaches_the_last_band(self) -> Self:
        """Refuse a window that makes the oldest age band unscoreable.

        The same class of error `watch_sample_offsets` is checked for,
        and the one already made once in this project: a horizon equal to
        the last offset means the last sample is never taken, and nothing
        reports a sample that was never due. Here it would mean posts in
        the 8h band are simply never scored, which reads exactly like
        nothing unusual having happened at eight hours.
        """
        from itgraph.scoring.curves import AGE_BANDS

        edge = AGE_BANDS[-1][1].total_seconds() / 3600
        if self.scoring_window_hours < edge:
            raise ValueError(
                f"scoring_window_hours ({self.scoring_window_hours} h) does "
                f"not reach the last age band's upper edge ({edge} h): posts "
                "old enough for that band would fall outside the window, so "
                "the band could never be scored"
            )
        return self

    @model_validator(mode="after")
    def _the_mature_window_is_not_empty(self) -> Self:
        """Refuse a window with no posts in it.

        An upper bound at or below the lower one selects nothing, so
        every channel loses its baseline at once — and the pass reports
        that as "no channel has enough history", which is exactly what a
        genuinely thin inventory looks like. The one moment the two are
        distinguishable is here.
        """
        if self.baseline_mature_max_days <= self.baseline_mature_days:
            raise ValueError(
                f"baseline_mature_max_days "
                f"({self.baseline_mature_max_days}) is not above "
                f"baseline_mature_days ({self.baseline_mature_days}): the "
                "mature window would be empty and every channel would lose "
                "its baseline, which reads exactly like an inventory with "
                "no history"
            )
        return self

    @model_validator(mode="after")
    def _youtube_schedule_is_reachable(self) -> Self:
        """Refuse a reading schedule with a reading that cannot happen.

        Telegram's three checks, for the same reasons: an empty schedule
        stores videos and never reads them, an unsorted one skips
        readings silently, and a horizon at or before the last offset
        makes that reading unreachable — a video old enough for it is
        already too old to be read.
        """
        offsets = self.youtube_watch_sample_offsets
        if not offsets:
            raise ValueError(
                "youtube_watch_sample_offsets is empty: a video would be "
                "tracked and then never read"
            )
        if list(offsets) != sorted(offsets):
            raise ValueError(
                "youtube_watch_sample_offsets must be in ascending order; "
                "the schedule takes the first offset past a video's age and "
                "an unsorted list would skip readings silently"
            )
        if offsets[-1] >= self.youtube_watch_horizon_days * 24 * 60:
            raise ValueError(
                f"the last youtube_watch_sample_offsets entry ({offsets[-1]} "
                "min) is not inside youtube_watch_horizon_days "
                f"({self.youtube_watch_horizon_days} d): a video old enough "
                "for that reading would already be past the horizon"
            )
        return self

    @model_validator(mode="after")
    def _youtube_general_pool_is_not_empty(self) -> Self:
        """Refuse caps that leave the general pool nothing to spend.

        Every YouTube command but the poll loop spends from it, so an
        empty one would refuse every request with "the pool is spent" —
        true, and indistinguishable from a day that really used it up.
        """
        general = general_cap(
            self.youtube_daily_quota,
            self.youtube_quota_margin,
            self.youtube_watch_reserve,
        )
        if general < 1:
            raise ValueError(
                f"youtube_quota_margin ({self.youtube_quota_margin}) and "
                f"youtube_watch_reserve ({self.youtube_watch_reserve}) "
                f"leave nothing of youtube_daily_quota "
                f"({self.youtube_daily_quota}) for any other command"
            )
        return self

    @model_validator(mode="after")
    def _youtube_search_pool_is_not_empty(self) -> Self:
        """Refuse a margin that leaves search nothing of its bucket."""
        if (
            search_cap(
                self.youtube_search_daily_quota, self.youtube_quota_margin
            )
            < 1
        ):
            raise ValueError(
                f"youtube_quota_margin ({self.youtube_quota_margin}) leaves "
                "nothing of youtube_search_daily_quota "
                f"({self.youtube_search_daily_quota}) for search"
            )
        return self

    @model_validator(mode="after")
    def _youtube_backfill_reaches_past_the_horizon(self) -> Self:
        """Refuse a walk depth that the poll loop's horizon covers.

        A walk leaves everything inside the horizon to the loop, so a
        depth at or short of it would walk every channel and store
        nothing — a run that spends quota and looks complete.
        """
        if self.youtube_backfill_days <= self.youtube_watch_horizon_days:
            raise ValueError(
                f"youtube_backfill_days ({self.youtube_backfill_days}) does "
                "not lie past youtube_watch_horizon_days "
                f"({self.youtube_watch_horizon_days}): every video a walk "
                "could store belongs to the poll loop"
            )
        return self

    @model_validator(mode="after")
    def _youtube_late_daily_tier_reaches_past_the_horizon(self) -> Self:
        """Refuse a daily tier the poll loop's horizon covers.

        Late readings start where the loop stops, so a daily tier ending
        at or before the horizon would read every past upload weekly from
        its first day out of the loop — the opposite of what was set.
        """
        if (
            self.youtube_late_daily_until_days
            <= self.youtube_watch_horizon_days
        ):
            raise ValueError(
                "youtube_late_daily_until_days "
                f"({self.youtube_late_daily_until_days}) does not lie past "
                "youtube_watch_horizon_days "
                f"({self.youtube_watch_horizon_days}): no past upload would "
                "be read daily"
            )
        return self

    @model_validator(mode="after")
    def _telegram_comments_second_age_follows_the_first(self) -> Self:
        """Refuse a second comment reading before the first could happen.

        A reading taken before its age is an extra request for what the
        first reading was to hold, and one the schedule would then never
        take again.
        """
        if self.comments_second_age_days * 24 <= self.comments_first_age_hours:
            raise ValueError(
                "comments_second_age_days "
                f"({self.comments_second_age_days}) does not lie past "
                "comments_first_age_hours "
                f"({self.comments_first_age_hours}): the second reading "
                "would be taken before the first"
            )
        return self

    @model_validator(mode="after")
    def _youtube_comments_second_age_follows_the_first(self) -> Self:
        """Refuse a second comment reading at or before the first.

        Two readings of the same video at the same age are one request
        spent twice; the whole point of the second is the comments that
        arrive after the first.
        """
        if (
            self.youtube_comments_second_age_days
            <= self.youtube_comments_first_age_days
        ):
            raise ValueError(
                "youtube_comments_second_age_days "
                f"({self.youtube_comments_second_age_days}) does not lie "
                "past youtube_comments_first_age_days "
                f"({self.youtube_comments_first_age_days}): the second "
                "reading would be taken before the first"
            )
        return self

    @model_validator(mode="after")
    def _youtube_subtitles_second_age_follows_the_first(self) -> Self:
        """Refuse a subtitle check at or before the first reading.

        The second reading exists for a track that appeared after the
        first — a late transcript, one written by hand — and one taken at
        the first reading's age asks for the same answer twice.
        """
        if (
            self.youtube_subtitles_second_age_days * 24
            <= self.youtube_subtitles_first_age_hours
        ):
            raise ValueError(
                "youtube_subtitles_second_age_days "
                f"({self.youtube_subtitles_second_age_days}) does not lie "
                "past youtube_subtitles_first_age_hours "
                f"({self.youtube_subtitles_first_age_hours}): the second "
                "reading would be taken before the first"
            )
        return self

    @model_validator(mode="after")
    def _comments_floor_fits_under_the_cap(self) -> Self:
        """Refuse a floor the cap can never reach.

        The top is the count clamped into the floor and the cap; a floor
        above the cap clamps every count past the cap down to the cap and
        back up to the floor, and no thread ever shows its floor.
        """
        if self.comments_floor > self.comments_cap:
            raise ValueError(
                f"comments_floor ({self.comments_floor}) is above "
                f"comments_cap ({self.comments_cap}): no top could reach "
                "its floor"
            )
        return self

    @model_validator(mode="after")
    def _youtube_backfill_floor_leaves_room(self) -> Self:
        """Refuse a floor that leaves a walk nothing to spend.

        The floor is what a walk must leave of the general pool, so one
        at or above the pool's cap would stop every walk before its
        first request, every day, as if the pool had been spent.
        """
        general = general_cap(
            self.youtube_daily_quota,
            self.youtube_quota_margin,
            self.youtube_watch_reserve,
        )
        if self.youtube_backfill_general_floor >= general:
            raise ValueError(
                f"youtube_backfill_general_floor "
                f"({self.youtube_backfill_general_floor}) is not below the "
                f"general pool's cap ({general}, from youtube_daily_quota, "
                "youtube_quota_margin and youtube_watch_reserve): a walk "
                "could never make a request"
            )
        return self

    @model_validator(mode="after")
    def _something_can_alert(self) -> Self:
        """Refuse an empty alerting set rather than run silently.

        An alerting system's healthy state is silence, so "nothing is
        configured to alert" and "nothing unusual happened" are
        indistinguishable from the outside. This is the only moment they
        are distinguishable at all.
        """
        if not self.alert_spike_metrics:
            raise ValueError(
                "alert_spike_metrics is empty: the scoring pass would run, "
                "compute every baseline and raise nothing, which is "
                "indistinguishable from a quiet day"
            )
        if not self.youtube_alert_spike_metrics:
            raise ValueError(
                "youtube_alert_spike_metrics is empty: the YouTube scoring "
                "pass would raise nothing, which is indistinguishable from a "
                "quiet day"
            )
        return self

    @model_validator(mode="after")
    def _youtube_references_can_be_taken(self) -> Self:
        """Refuse windows that select nothing, and a minimum past the count.

        Either would leave every channel without a reference at once, and
        the pass would report it as an inventory with no history — the one
        thing it cannot be told apart from anywhere but here.
        """
        if (
            self.youtube_baseline_mature_max_days
            <= self.youtube_baseline_mature_days
        ):
            raise ValueError(
                "youtube_baseline_mature_max_days "
                f"({self.youtube_baseline_mature_max_days}) is not above "
                "youtube_baseline_mature_days "
                f"({self.youtube_baseline_mature_days}): the settled window "
                "would be empty"
            )
        if (
            self.youtube_baseline_recent_min_videos
            > self.youtube_baseline_recent_videos
        ):
            raise ValueError(
                "youtube_baseline_recent_min_videos "
                f"({self.youtube_baseline_recent_min_videos}) is not above "
                "youtube_baseline_recent_videos "
                f"({self.youtube_baseline_recent_videos}): no channel could "
                "take a reference of its own"
            )
        return self

    @field_validator("youtube_summaries_base_url", mode="after")
    @classmethod
    def _the_summaries_address_is_encrypted(cls, value: str) -> str:
        """Refuse an address that is not HTTPS.

        The request carries the key and what was collected; any other
        scheme sends both in clear. A trailing slash is dropped, since
        the client joins the path on with one of its own.
        """
        value = value.rstrip("/")
        if not value.startswith("https://"):
            raise ValueError(
                "youtube_summaries_base_url must start with https://: the "
                "request carries the key and what was collected"
            )
        return value

    @property
    def summaries_halting_codes(self) -> frozenset[str]:
        """The codes that halt the pass, as the provider spells them."""
        return _codes(self.youtube_summaries_halting_codes)

    @property
    def summaries_overload_codes(self) -> frozenset[str]:
        """The codes that name an overload, as the provider spells them."""
        return _codes(self.youtube_summaries_overload_codes)

    @model_validator(mode="after")
    def _the_summaries_extra_leaves_the_request_alone(self) -> Self:
        """Refuse an extra body that names the model or the messages.

        Both are the pass's own: the model's name is what a summary is
        recorded under, and the messages are what ask for a summary. An
        extra body that replaced either would make the record lie.
        """
        taken = {
            "model",
            "messages",
        } & self.youtube_summaries_request_extra.keys()
        if taken:
            raise ValueError(
                "youtube_summaries_request_extra names "
                f"{', '.join(sorted(taken))}: the model and the messages "
                "are the pass's own, and are set by youtube_summaries_model "
                "and by the pass"
            )
        return self

    @model_validator(mode="after")
    def _mcp_bounds_are_consistent(self) -> Self:
        """Keep MCP transcript and rate defaults mutually coherent."""
        if self.mcp_transcript_default_chars > self.mcp_transcript_max_chars:
            raise ValueError(
                f"mcp_transcript_default_chars "
                f"({self.mcp_transcript_default_chars}) exceeds "
                f"mcp_transcript_max_chars ({self.mcp_transcript_max_chars})"
            )
        if self.mcp_vector_rate_per_minute > self.mcp_rate_per_minute:
            raise ValueError(
                f"mcp_vector_rate_per_minute "
                f"({self.mcp_vector_rate_per_minute}) exceeds "
                f"mcp_rate_per_minute ({self.mcp_rate_per_minute})"
            )
        return self


settings = Settings()
