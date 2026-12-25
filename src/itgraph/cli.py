"""Typer entrypoint. Commands parse arguments and delegate; no logic here.

Imports of anything that reads the environment stay inside the command
bodies, so `itgraph --help` works on a machine with no `.env` yet.
"""

import asyncio
import enum
import logging
import re
from collections.abc import Coroutine, Mapping, Sequence
from contextlib import suppress
from dataclasses import fields, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any

import typer

if TYPE_CHECKING:
    # Known to typeshed alone: a dataclass's instance, whatever dataclass.
    from _typeshed import DataclassInstance
    from sqlalchemy.ext.asyncio import AsyncSession

    # Under `TYPE_CHECKING` because importing it for real would pull in
    # `settings`, and `itgraph --help` has to work before there is a
    # `.env` to read.
    from itgraph.db.affiliation import CandidateRow as CrossCandidateRow
    from itgraph.db.tg_affiliation import CandidateRow
    from itgraph.db.yt_affiliation import CandidateRow as YtCandidateRow
    from itgraph.tg.affiliation.run import DetectionSummary
    from itgraph.tg.backfill import FloodWaitTooLong
    from itgraph.yt.affiliation.run import (
        DetectionSummary as YtDetectionSummary,
    )
    from itgraph.yt.lookup_pass import LookupSummary
    from itgraph.yt.rising_lookups import RisingLookupsSummary

# At the top, where the other embedding imports stay inside the
# commands: this module reads no environment, and an option's choices
# are needed to describe the option.
from itgraph.affiliation.signals import (
    DEFAULT_THRESHOLDS as CROSS_DEFAULT_THRESHOLDS,
)
from itgraph.affiliation.signals import (
    DEFAULT_WEIGHTS as CROSS_DEFAULT_WEIGHTS,
)
from itgraph.db.models import (
    BackfillState,
    Channel,
    ChannelKind,
    ChannelStatus,
    EdgeKind,
    RejectReason,
    YtChannel,
    YtChannelKind,
    YtLang,
    YtRejectReason,
    YtSearchType,
)
from itgraph.embed.search import Lang, Source
from itgraph.tg.affiliation.signals import DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS
from itgraph.yt.affiliation.signals import (
    DEFAULT_THRESHOLDS as YT_DEFAULT_THRESHOLDS,
)
from itgraph.yt.affiliation.signals import (
    DEFAULT_WEIGHTS as YT_DEFAULT_WEIGHTS,
)
from itgraph.yt_entries import CHANNEL_ID as CHANNEL_ID_SHAPE


class AffiliationSource(enum.StrEnum):
    """What a command over affiliation is asked about: a platform's pairs,
    the pairs across the platforms, or every one of them.

    Not the search's ``Source``: that says where a search looks, and the
    two are kept apart so that a value only affiliation's reports read is
    never one a search can be given.
    """

    TG = "tg"
    YT = "yt"
    CROSS = "cross"
    ALL = "all"

    @property
    def telegram(self) -> bool:
        return self in (AffiliationSource.TG, AffiliationSource.ALL)

    @property
    def youtube(self) -> bool:
        return self in (AffiliationSource.YT, AffiliationSource.ALL)

    @property
    def across(self) -> bool:
        return self in (AffiliationSource.CROSS, AffiliationSource.ALL)

    @property
    def reports(self) -> tuple[AffiliationSource, ...]:
        """The reports asked for: one of them, or all three — never
        ``ALL`` itself.
        """
        if self is AffiliationSource.ALL:
            return (
                AffiliationSource.TG,
                AffiliationSource.YT,
                AffiliationSource.CROSS,
            )
        return (self,)


app = typer.Typer(
    no_args_is_help=True,
    help="Collect and store the IT-media graph.",
)


def _run(body: Coroutine[Any, Any, None]) -> None:
    """Run a command body, turning an expected failure into exit 1.

    ``SessionBusyError`` belongs here rather than in each command: a
    collector already running is an ordinary thing to discover, and the
    operator needs the sentence, not a traceback ending in a Postgres
    function nobody asked about.
    """
    from itgraph.db.tg_channels import ChannelLookupError
    from itgraph.db.tg_session_lease import LeaseLostError, SessionBusyError

    # `family` names channels of both platforms, so a channel YouTube's
    # inventory does not hold fails here like one Telegram's does not.
    from itgraph.db.yt_channels import YtChannelLookupError

    # From `tg.errors`, not `tg.client`: every command runs through this
    # wrapper, and `tg.client` imports Telethon, which announces itself
    # on import. A pass that goes nowhere near Telegram must not print a
    # line implying it did.
    from itgraph.tg.errors import NotAuthorizedError, WatchStalled

    try:
        asyncio.run(body)
    except (
        ChannelLookupError,
        NotAuthorizedError,
        SessionBusyError,
        LeaseLostError,
        WatchStalled,
        YtChannelLookupError,
    ) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc


def _report_halt(halt: FloodWaitTooLong | None) -> None:
    """Report a rate-limit halt and fail the command.

    The summary printed just before this is real work that was committed,
    so it is not an error — but the run did not finish, and a scheduled
    one must not be able to pass for a clean one. Hence: the counts on
    stdout, the reason on stderr, exit 1.

    Re-running after the reported time picks up from the stored cursor;
    there is nothing else for the operator to do.
    """
    if halt is None:
        return
    typer.secho(str(halt), fg=typer.colors.RED, err=True)
    raise typer.Exit(1)


@app.callback()
def main(
    verbose: Annotated[
        bool, typer.Option("--verbose", "-v", help="Debug-level logging.")
    ] = False,
) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)-8s %(name)s %(message)s",
    )
    # aiogram announces every update no handler took, at INFO. For a bot
    # with two handlers that is nearly every update there is — group
    # chatter, being added to a chat, strangers who found the username —
    # all of it unhandled by design rather than by accident. At roughly
    # one alert a day the line would be the whole log.
    #
    # `--verbose` restores it rather than merely declining to silence it,
    # and the difference is the point: it is the right diagnostic when a
    # handler has stopped matching — a wrong chat id looks exactly like
    # this and nothing else reports it — so debugging has to be able to
    # turn it back on, not just avoid turning it off.
    logging.getLogger("aiogram.event").setLevel(
        logging.NOTSET if verbose else logging.WARNING
    )


# --- Telegram ----------------------------------------------------------
#
# A sub-app of its own, as YouTube's below: `itgraph --help` lists what
# belongs to neither platform and the two groups, `itgraph tg --help`
# Telegram's commands and `itgraph yt --help` YouTube's.

tg_app = typer.Typer(
    no_args_is_help=True,
    help="Telegram's session, inventory and poll loop.",
)
app.add_typer(tg_app, name="tg")


@tg_app.command()
def login(
    qr: Annotated[
        bool,
        typer.Option(
            "--qr",
            help="Confirm by QR code on a signed-in device, not by code.",
        ),
    ] = False,
) -> None:
    """Authorize the MTProto session (asks for phone number and code)."""
    from getpass import getpass

    from itgraph.db.tg_session_lease import session_lease
    from itgraph.tg.auth import authorize_qr
    from itgraph.tg.client import build_client

    # The one networked command that does not go through `connected` —
    # it exists to create the authorized session the others require, so
    # it cannot ask for one. It still writes the session file, which is
    # the resource the lease protects, so it takes the lease by hand.
    async def run() -> None:
        async with session_lease("login"):
            client = build_client()
            try:
                if qr:
                    await client.connect()
                    if not await client.is_user_authorized():
                        await authorize_qr(
                            client,
                            show=typer.echo,
                            ask_password=lambda: getpass("2FA password: "),
                        )
                else:
                    await client.start()
                me = await client.get_me()
                typer.echo(
                    f"Authorized as {getattr(me, 'username', None) or me}"
                )
            finally:
                await client.disconnect()

    _run(run())


@tg_app.command("dump-dialogs")
def dump_dialogs() -> None:
    """Import the public channels and groups the account is subscribed to."""
    from itgraph.db.session import Database
    from itgraph.tg.client import connected
    from itgraph.tg.dialogs import import_dialogs

    async def run() -> None:
        database = Database()
        try:
            async with (
                connected("dump-dialogs") as client,
                database.session() as session,
            ):
                counts = await import_dialogs(client, session)
        finally:
            await database.dispose()
        typer.echo(
            f"inserted {counts.inserted}, updated {counts.updated}, "
            f"skipped {counts.skipped} private",
        )

    _run(run())


@tg_app.command()
def add(
    usernames: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="[USERNAME]...",
            help="Channels to add: @name, name, or a t.me link.",
        ),
    ] = None,
    from_file: Annotated[
        Path | None,
        typer.Option(
            "--from-file",
            exists=True,
            dir_okay=False,
            readable=True,
            help="Read usernames from a file, one per line.",
        ),
    ] = None,
    seed: Annotated[
        bool,
        typer.Option("--seed", help="Mark what is added as in scope."),
    ] = False,
    kind: Annotated[
        ChannelKind | None,
        typer.Option("--kind", help="What the channels are. With --seed."),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit", min=1, help="Make at most this many requests."
        ),
    ] = None,
    delay: Annotated[
        float | None,
        typer.Option("--delay", help="Seconds between requests."),
    ] = None,
    failures_out: Annotated[
        Path | None,
        typer.Option(
            "--failures-out",
            dir_okay=False,
            writable=True,
            help="Write the usernames that failed, as the next run's input.",
        ),
    ] = None,
) -> None:
    """Add channels to the inventory by username, without subscribing.

    Resolves each name and records it. Nothing is joined and no dialog
    list is read — which is the point: subscribing from a client and
    re-importing would spend the same `contacts.resolveUsername` and add
    a `channels.joinChannel` on top of it.

    That lookup is rationed by the day and cannot be batched, so a name
    already in the inventory costs no request: re-run the same file and
    the work continues where it stopped. `--limit` counts requests, not
    lines.

    `--seed` is refused with `--from-file`. A list nobody has re-read is
    where a typo gets accepted into scope unseen; run `itgraph tg channels
    --status candidate` and `itgraph tg mark` instead.
    """
    from itgraph.db.session import Database
    from itgraph.tg.client import connected
    from itgraph.tg.manual import Review, add_channels
    from itgraph.usernames import EntryError, parse_entries, read_entries

    if bool(usernames) == bool(from_file):
        raise typer.BadParameter(
            "give usernames or --from-file, not both and not neither"
        )
    if from_file is not None and (seed or kind is not None):
        raise typer.BadParameter(
            "--seed and --kind only apply to usernames given as arguments; "
            "review a list with `itgraph tg channels --status candidate` and "
            "`itgraph tg mark` once you have seen what it resolved to"
        )
    if kind is not None and not seed:
        raise typer.BadParameter("--kind needs --seed")

    try:
        names = (
            read_entries(from_file)
            if from_file is not None
            else parse_entries(usernames or [])
        )
    except EntryError as exc:
        raise typer.BadParameter(str(exc)) from exc

    if not names:
        typer.echo("Nothing to add.")
        return

    review = (
        Review(
            status=ChannelStatus.SEED,
            # `personal` is the explicit default, the same way `mark`
            # spells it: an empty kind has to keep meaning "not looked at".
            kind=kind or ChannelKind.PERSONAL,
        )
        if seed
        else None
    )

    async def run() -> None:
        database = Database()
        try:
            async with connected("add") as client:
                summary = await add_channels(
                    client,
                    database,
                    usernames=names,
                    review=review,
                    delay=delay,
                    limit=limit,
                )
        finally:
            await database.dispose()

        typer.echo(summary.line())
        for username, reason in summary.failures:
            typer.echo(f"  @{username}: {reason}")
        if failures_out is not None and summary.failures:
            failures_out.write_text(
                "".join(
                    f"{username}  # {reason}\n"
                    for username, reason in summary.failures
                ),
                encoding="utf-8",
            )
            typer.echo(f"failures written to {failures_out}")
        _report_halt(summary.halt)

    _run(run())


def _channel_ref(value: str) -> int | str:
    """Route the argument: a bare number is an id, the rest a username.

    ``@`` is optional, so a username pasted from Telegram works either
    way. A username can never be all digits, so nothing is ambiguous.
    """
    text = value.removeprefix("@")
    return int(text) if text.lstrip("-").isdigit() else text


@tg_app.command()
def mark(
    channel_ref: Annotated[
        str,
        typer.Argument(
            metavar="CHANNEL",
            help="Telegram id or @username of the channel to review.",
        ),
    ],
    seed: Annotated[
        bool, typer.Option("--seed", help="In scope: collect from it.")
    ] = False,
    maybe: Annotated[
        bool, typer.Option("--maybe", help="Undecided; look again later.")
    ] = False,
    reject: Annotated[
        bool, typer.Option("--reject", help="Out of scope.")
    ] = False,
    kind: Annotated[
        ChannelKind | None,
        typer.Option("--kind", help="What the channel is. With --seed."),
    ] = None,
    reason: Annotated[
        RejectReason | None,
        typer.Option("--reason", help="Required with --reject."),
    ] = None,
    note: Annotated[
        str | None,
        typer.Option("--note", help="Free text beside the reason."),
    ] = None,
) -> None:
    """Record the review outcome for one channel."""
    from itgraph.db.session import Database
    from itgraph.db.tg_channels import mark_channel

    if sum((seed, maybe, reject)) != 1:
        raise typer.BadParameter(
            "give exactly one of --seed, --maybe, --reject"
        )
    if reject and reason is None:
        raise typer.BadParameter("--reject needs --reason")
    if reason is not None and not reject:
        raise typer.BadParameter("--reason only goes with --reject")

    if seed:
        # `personal` is the explicit default: an empty kind has to keep
        # meaning "not looked at yet".
        status, kind = ChannelStatus.SEED, kind or ChannelKind.PERSONAL
    elif maybe:
        status = ChannelStatus.MAYBE
    else:
        status = ChannelStatus.REJECTED

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                channel = await mark_channel(
                    session,
                    _channel_ref(channel_ref),
                    status=status,
                    kind=kind,
                    reject_reason=reason,
                    reject_note=note,
                )
                typer.echo(f"{channel.tg_id} -> {channel.status.value}")
        finally:
            await database.dispose()

    _run(run())


@tg_app.command()
def backfill(
    since: Annotated[
        datetime,
        typer.Option(
            "--since",
            formats=["%Y-%m-%d"],
            help="Fetch history no older than this date (YYYY-MM-DD).",
        ),
    ],
    limit: Annotated[
        int | None,
        typer.Option("--limit", help="Process at most this many channels."),
    ] = None,
    delay: Annotated[
        float | None,
        typer.Option("--delay", help="Seconds between requests."),
    ] = None,
    batch_size: Annotated[
        int | None,
        typer.Option("--batch-size", help="Messages per request."),
    ] = None,
    max_messages: Annotated[
        int | None,
        typer.Option(
            "--max-messages",
            # A negative would read as "no ceiling": the opposite of a ceiling.
            min=0,
            help=(
                "Never collect more than this many messages from one "
                "channel, ever (0 for no ceiling)."
            ),
        ),
    ] = None,
) -> None:
    """Fetch channel history into the raw layer. Resumable, and slow.

    A first run over the whole inventory is hours of requests. Start with
    `--limit` on a few channels and watch what happens before letting it
    loose on everything.

    Descriptions and linked chats are not touched here — see
    `itgraph tg metadata`, which spends the quota-bearing request they cost.
    """
    from itgraph.db.session import Database
    from itgraph.tg.backfill import backfill_channels
    from itgraph.tg.client import connected

    # Typer hands back a naive datetime; the column is timezone-aware and
    # comparing the two raises rather than silently guessing an offset.
    cutoff = since.replace(tzinfo=UTC)

    async def run() -> None:
        database = Database()
        try:
            async with (
                connected("backfill") as client,
                database.session() as session,
            ):
                summary = await backfill_channels(
                    client,
                    session,
                    cutoff=cutoff,
                    limit=limit,
                    batch_size=batch_size,
                    request_delay=delay,
                    max_messages=max_messages,
                    database=database,
                )
        finally:
            await database.dispose()
        typer.echo(summary.line())
        _report_halt(summary.halt)

    _run(run())


@tg_app.command()
def metadata(
    limit: Annotated[
        int | None,
        typer.Option("--limit", help="Fetch at most this many channels."),
    ] = None,
    delay: Annotated[
        float | None,
        typer.Option("--delay", help="Seconds between requests."),
    ] = None,
    refresh: Annotated[
        bool,
        typer.Option(
            "--refresh",
            help=(
                "Re-fetch every in-scope channel, even ones whose stored "
                "information is still fresh."
            ),
        ),
    ] = False,
) -> None:
    """Fetch channel descriptions and linked discussion chats.

    Split off from `backfill` because it is expensive in a way history is
    not: `channels.getFullChannel` carries a per-day quota, and a
    description changes on the order of months. Run it about monthly, and
    use `--limit` to spread a first pass over several sittings — a halt
    here costs nothing but the rest of this queue.

    Channels the session file has no peer for are skipped rather than
    resolved: `itgraph tg resolve` is the one command allowed to spend that.
    """
    from itgraph.db.session import Database
    from itgraph.tg.client import connected
    from itgraph.tg.metadata import refresh_metadata

    async def run() -> None:
        database = Database()
        try:
            async with connected("metadata") as client:
                summary = await refresh_metadata(
                    client,
                    database,
                    limit=limit,
                    delay=delay,
                    refresh=refresh,
                )
        finally:
            await database.dispose()
        typer.echo(summary.line())
        _report_halt(summary.halt)

    _run(run())


@tg_app.command()
def watch(
    cycles: Annotated[
        int | None,
        typer.Option(
            "--cycles",
            help="Stop after this many passes over the queue (default: never).",
        ),
    ] = None,
) -> None:
    """Poll seed channels for new posts and refreshed engagement counters.

    Runs until stopped. Unlike every other command here it holds the
    Telegram session for as long as it lives, so a `backfill`, `resolve`
    or `metadata` run started alongside it will refuse: stop the loop
    first.

    Each poll is one `messages.getHistory` and answers two questions at
    once — whether the channel published anything, and what its recent
    posts' counters are now. Nothing is derived; run `itgraph tg derive`
    over the collected messages as usual.

    A reading missed while this was not running is skipped rather than
    taken late. A snapshot due at post-age 30 minutes and taken at eight
    hours is a different measurement, not a late one.

    Rate limits and a lost connection are absorbed: the loop waits,
    reconnects, and carries on. It exits non-zero for two reasons only —
    it can no longer confirm it holds the session, or it has had
    channels due and concluded no poll at all for long enough that
    something is wrong that it cannot name. Both are worth a restart,
    and under systemd they get one.
    """
    import signal

    from itgraph.db.session import Database
    from itgraph.tg.client import connected_with_lease
    from itgraph.tg.watch import watch as watch_loop

    async def run() -> None:
        database = Database()
        stop = asyncio.Event()
        try:
            async with connected_with_lease("watch") as (client, lease):
                loop = asyncio.get_running_loop()
                # So that Ctrl-C and a supervisor's TERM both finish the
                # poll in flight and release the lease, rather than
                # leaving a half-written transaction and a lock to time
                # out. `add_signal_handler` is Unix-only; on anything
                # else the default handler still stops the process, just
                # less politely.
                for received in (signal.SIGINT, signal.SIGTERM):
                    with suppress(NotImplementedError):
                        loop.add_signal_handler(received, stop.set)
                stats = await watch_loop(
                    client, database, lease=lease, stop=stop, max_cycles=cycles
                )
        finally:
            await database.dispose()
        typer.echo(stats.line())

    _run(run())


@tg_app.command("watch-status")
def watch_status() -> None:
    """Report what the poll loop has been doing, without disturbing it.

    Takes no session lease, deliberately: a status command that could not
    be run while the loop is running would be reporting on the one state
    nobody can observe.
    """
    from itgraph.config import settings
    from itgraph.db.session import Database
    from itgraph.db.tg_metrics import count_snapshots
    from itgraph.db.tg_poll import queue_lag
    from itgraph.schedule import quiet_until

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                now = datetime.now(UTC)
                lag = await queue_lag(session, now=now)
                day = await count_snapshots(
                    session, since=now - timedelta(days=1)
                )
                hour = await count_snapshots(
                    session, since=now - timedelta(hours=1)
                )
                total = await count_snapshots(session)
        finally:
            await database.dispose()

        typer.echo(
            f"{lag.tracked} channel(s) scheduled, {lag.overdue} due now"
        )
        if lag.oldest_due_at is not None:
            typer.echo(f"oldest overdue by {now - lag.oldest_due_at}")

        # A paused loop and a stuck one produce the same two lines above
        # — "2 due now, oldest overdue by 5h" is exactly what the quiet
        # window looks like from outside. Saying which one this is, is
        # the entire job of a status command here.
        release = quiet_until(
            now,
            start=settings.watch_quiet_from_hour,
            end=settings.watch_quiet_to_hour,
            zone=settings.watch_timezone,
        )
        if release is not None:
            typer.echo(
                f"quiet hours until {release:%H:%M} {release.tzname()} "
                "— not polling; the queue catches up afterwards"
            )
        typer.echo(
            f"snapshots: {hour} in the last hour, {day} in the last day, "
            f"{total} in all"
        )

    _run(run())


@tg_app.command()
def alerts() -> None:
    """Find posts being carried by several unaffiliated channels.

    Reads the derived edges and writes alerts; issues no Telegram request
    and takes no session lease, so it runs beside a collector. Safe to
    put on a short schedule — a second pass over unchanged edges writes
    nothing.

    Its evidence is only as fresh as `itgraph tg derive`, and the summary
    says how stale that is. That line matters: an alerting system's
    healthy state is silence, so "nothing travelled" and "nothing was
    derived" have to be distinguishable.

    Expect about one alert a day: measured by early August 2026, over
    sixty days of dense collection, and not measured again since — at
    the only threshold that is not noise.
    """
    from itgraph.db.session import Database
    from itgraph.tg.alerts.run import run_cascades

    async def run() -> None:
        database = Database()
        try:
            summary = await run_cascades(database)
        finally:
            await database.dispose()
        typer.echo(summary.line())

    _run(run())


# Reasoning from a past moment, for comparing two versions of the scoring on
# one restored copy. Hidden: it is a tool for that comparison, not an
# operator's everyday option.
NowOption = Annotated[
    str | None,
    typer.Option(
        "--now",
        hidden=True,
        help="Reason from this moment, ISO 8601 with its offset.",
    ),
]


def _moment(value: str | None) -> datetime | None:
    """`--now` as a moment, or ``None`` for the present.

    The offset is required: a naive moment would be read in whatever zone
    the process runs in, and the two versions being compared need not
    agree on that.
    """
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise typer.BadParameter(
            f"--now is not an ISO 8601 moment: {value}"
        ) from None
    if moment.tzinfo is None:
        raise typer.BadParameter(
            "--now needs its offset, e.g. 2026-11-20T04:30:00+03:00"
        )
    return moment


@tg_app.command()
def baselines(now: NowOption = None) -> None:
    """Recompute what a normal post looks like on every channel.

    Reads the raw layer and the snapshots, writes baselines, and touches
    nothing else — no Telegram request, no session lease. Run it before
    `itgraph tg score`, which has nothing to compare against otherwise, and
    then about weekly: a channel that has doubled its audience is being
    scored against the channel it used to be.

    A refresh replaces the previous one rather than adding to it, and
    only becomes visible once it has completed. Interrupting it is
    therefore safe — the previous baselines stay in use.
    """
    from itgraph.db.session import Database
    from itgraph.scoring.tg_refresh import refresh_baselines

    moment = _moment(now)

    async def run() -> None:
        database = Database()
        try:
            summary = await refresh_baselines(database, now=moment)
        finally:
            await database.dispose()
        typer.echo(summary.line())

    _run(run())


@tg_app.command()
def score(
    threshold: Annotated[
        float | None,
        typer.Option(
            "--threshold",
            help="Alert past this z instead of the configured one.",
        ),
    ] = None,
    replay: Annotated[
        bool,
        typer.Option(
            "--replay",
            help="Report what would have fired. Writes and sends nothing.",
        ),
    ] = False,
    since: Annotated[
        float | None,
        typer.Option(
            "--since",
            help="Replay from this many days back instead of the default.",
        ),
    ] = None,
    now: NowOption = None,
) -> None:
    """Find posts doing unusually well for their channel and their age.

    Reads the snapshots and the baselines, writes alerts; issues no
    Telegram request and takes no session lease, so it runs beside a
    collector. Safe on a short schedule — a post raises at most one alert
    per metric, ever, and a second pass over unchanged snapshots writes
    nothing.

    `--replay` answers "what would this have said" over history, writing
    no alert and sending nothing. With `--threshold` it is how a
    threshold is chosen in minutes rather than one experiment per day.

    Spikes of one channel inside `alert_spike_fold_hours` of its first
    are one event: the first is raised, the rest are folded into it and
    told inside its message. The listing marks each fold and its head.
    """
    from itgraph.config import settings
    from itgraph.db.session import Database
    from itgraph.scoring.score import COUNTED
    from itgraph.scoring.tg_run import run_scoring

    if since is not None and not replay:
        # --since bounds a replay's history. On a live pass the window is
        # the last few hours by design, and widening it would raise
        # alerts about posts that settled days ago.
        raise typer.BadParameter("--since is only meaningful with --replay")
    moment = _moment(now) or datetime.now(UTC)

    async def run() -> None:
        span = since if since is not None else settings.scoring_replay_days
        window = timedelta(days=span) if replay else None
        database = Database()
        try:
            summary = await run_scoring(
                database,
                now=moment,
                since=moment - window if window is not None else None,
                threshold=threshold,
                dry_run=replay,
            )
        finally:
            await database.dispose()

        typer.echo(summary.line())
        heads = {
            entry.spike.post_key: entry.into.post_key
            for entry in summary.placed
            if entry.into is not None
        }
        for spike in summary.spikes:
            channel, msg = spike.post_key
            line = (
                f"  z {spike.score.z:5.1f}  {spike.score.metric:<9} "
                f"{channel}/{msg}  "
                f"{spike.score.observed:.0f} vs "
                f"{spike.score.expected:.{1 if spike.score.metric in COUNTED else 0}f} "
                f"expected at {_hours(spike.score.age)}"
            )
            head = heads.get(spike.post_key)
            if head is not None:
                line += f"  ↳ folded into {head[0]}/{head[1]}"
            typer.echo(line)

    _run(run())


@tg_app.command()
def weekly(
    week: Annotated[
        str | None,
        typer.Option(
            "--week",
            help=(
                "The Monday of the week to list, YYYY-MM-DD, instead of the "
                "last one that has ended."
            ),
        ),
    ] = None,
    preview: Annotated[
        bool,
        typer.Option(
            "--preview",
            help="Print the list by ids and scores, and write nothing.",
        ),
    ] = False,
    now: NowOption = None,
) -> None:
    """List the Telegram channels whose posts took off in a week.

    A week is Monday to Monday, Moscow time, by publication. Each reading
    is scored against the baseline run that was newest when it was taken,
    as the live pass scored it; a channel is listed once, by its best post
    at or above the alerts' threshold, best first. Writes the week's list
    for the bot to send, once: a week that has one is left as it is. Makes
    no Telegram request and takes no session lease. Runs on Mondays on the
    host.
    """
    from itgraph.db.session import Database
    from itgraph.scoring.tg_weekly import run_weekly
    from itgraph.scoring.weeks import WeekRefused

    moment = _moment(now)
    start: date | None = None
    if week is not None:
        try:
            start = date.fromisoformat(week)
        except ValueError:
            raise typer.BadParameter(f"--week is not a date: {week}") from None

    async def run() -> None:
        database = Database()
        try:
            summary = await run_weekly(
                database, week=start, now=moment, preview=preview
            )
        except WeekRefused as exc:
            raise typer.BadParameter(f"--week: {exc}") from None
        finally:
            await database.dispose()
        typer.echo(summary.line())
        if preview:
            for line in summary.preview():
                typer.echo(line)

    _run(run())


def _hours(age: timedelta) -> str:
    """A post's age, as the replay listing prints it."""
    minutes = max(int(age.total_seconds()) // 60, 0)
    if minutes < 60:
        return f"{minutes}m"
    return f"{minutes // 60}h{minutes % 60:02d}m"


@app.command()
def bot() -> None:
    """Deliver alerts to the configured chats: Telegram's, and YouTube's.

    Talks to the Bot API, holds no Telethon session and takes no session
    lease, so it runs while collection runs. Point it at the database
    with the restricted `itgraph_bot` role rather than the collector's
    credentials — see the bot section of src/itgraph/README.md.

    Listens on port 8080 for the cluster's health check. Where a webhook
    secret is configured, Telegram pushes updates to that listener too
    and nothing is polled; where none is, the handlers are fed by long
    polling.
    """
    import signal

    from itgraph.bot.app import BotStats, run_bot, supervise
    from itgraph.bot.applications import Applications
    from itgraph.bot.destinations import (
        admin_destination,
        telegram_destination,
        youtube_destinations,
    )
    from itgraph.bot.handlers import (
        BotSender,
        ChatUnreachableError,
        build_bot,
        build_dispatcher,
        check_chats,
    )
    from itgraph.bot.searching import Searcher
    from itgraph.bot.translation import search_translator
    from itgraph.bot.webhook import serve_bot

    # Inside the body, like every other import that reads the
    # environment: `itgraph --help` has to work on a machine that has no
    # `.env` yet, and a module-level `settings` would make it exit 1.
    from itgraph.config import settings
    from itgraph.db.bot_subscriptions import bootstrap_subscribers
    from itgraph.db.session import Database

    if settings.telegram_bot_token is None or settings.alert_chat_id is None:
        typer.secho(
            "TELEGRAM_BOT_TOKEN and ALERT_CHAT_ID must both be set; see the "
            "bot section of src/itgraph/README.md.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)
    # The key of the hash a stranger's trial searches are counted under:
    # said here, before anything connects to Telegram, as the token is.
    if settings.bot_search_hash_key is None:
        typer.secho(
            "BOT_SEARCH_HASH_KEY must be set: it keys the hash the bot "
            "counts a stranger's searches under; see the bot section of "
            "src/itgraph/README.md.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)
    if settings.bot_admin_id is None:
        typer.secho(
            "BOT_ADMIN_ID must be set: manual-review cards, early-access "
            "applications, /status, and the admin menu are restricted to it; "
            "see the bot section of src/itgraph/README.md.",
            fg=typer.colors.RED,
            err=True,
        )
        raise typer.Exit(1)

    token = settings.telegram_bot_token.get_secret_value()
    telegram_chat = telegram_destination(settings)
    admin_chat = admin_destination(settings)
    assert telegram_chat is not None  # checked above
    assert admin_chat is not None  # checked above
    destinations = [telegram_chat, *youtube_destinations(settings).values()]

    # Which role the bot connects as is its workload's to say: the role
    # gives the bot a DATABASE_URL of its own, under `itgraph_bot`. Said
    # at start, so a pod handed another role's does not look the same.
    from sqlalchemy.engine import make_url

    url = str(settings.database_url)
    logging.getLogger("itgraph.bot").info(
        "connecting to the database as %r", make_url(url).username
    )

    async def run() -> None:
        database = Database(url)
        telegram = build_bot(token)
        sender = BotSender(telegram)
        stats = BotStats()
        # Without a key for the model, no translator is built and a
        # search is as it is without a translation.
        searcher = Searcher(url, stats=stats, translator=search_translator())
        applications = Applications(database, sender, admin_chat, stats=stats)
        stop = asyncio.Event()
        dispatcher = build_dispatcher(
            database,
            destinations,
            searcher=searcher,
            applications=applications,
            stats=stats,
            admin_id=admin_chat.chat_id,
        )
        try:
            if settings.bot_subscriber_ids:
                async with database.session() as session:
                    seeded = await bootstrap_subscribers(
                        session,
                        settings.bot_subscriber_ids,
                        at=datetime.now(UTC),
                    )
                if seeded:
                    logging.getLogger("itgraph.bot").info(
                        "bootstrapped %d legacy subscriber(s) into bot_subscribers",
                        seeded,
                    )
            # Before anything is delivered, listened for or polled: a chat
            # the bot cannot reach is refused now, by the setting an
            # operator changes, rather than at the first alert for it.
            try:
                await check_chats(telegram, destinations)
            except ChatUnreachableError as exc:
                typer.secho(
                    f"refusing to start: {exc}", fg=typer.colors.RED, err=True
                )
                raise typer.Exit(1) from exc

            loop = asyncio.get_running_loop()
            for received in (signal.SIGINT, signal.SIGTERM):
                with suppress(NotImplementedError):
                    loop.add_signal_handler(received, stop.set)

            # Delivery, the listener, the applications worker and the
            # handlers are separate concerns on one connection: none may
            # stall another, so they run as siblings rather than in
            # sequence. A webhook secret makes the listener the handlers'
            # way in; without one they are fed by polling.
            secret = (
                settings.telegram_webhook_secret.get_secret_value()
                if settings.telegram_webhook_secret is not None
                else None
            )
            delivery = asyncio.create_task(
                run_bot(database, sender, stop=stop, stats=stats)
            )
            listening = asyncio.create_task(
                serve_bot(dispatcher, telegram, secret=secret, stop=stop)
            )
            app_worker = asyncio.create_task(applications.run(stop=stop))
            siblings = [delivery, listening, app_worker]
            polling: asyncio.Task[None] | None = None
            if secret is None:
                polling = asyncio.create_task(
                    dispatcher.start_polling(telegram, handle_signals=False)
                )
                siblings.append(polling)

            # Whichever of them ends first ends the bot. Waiting only on
            # `stop` here let a dead sibling go unnoticed for hours: see
            # `bot.app.supervise` for what that looked like from the
            # outside.
            await supervise(siblings, stop=stop)

            # A poller that ended the bot itself is not asked to stop:
            # aiogram refuses once its runner has exited, and its refusal
            # would be the error the process dies of — a symptom in place
            # of whatever killed the poller, which is read below.
            if polling is not None and not polling.done():
                await dispatcher.stop_polling()
                with suppress(asyncio.CancelledError):
                    polling.cancel()
                    await polling

            # Asked rather than discarded. Each await re-raises what
            # killed that task, so the process exits non-zero and
            # `Restart=always` gets something to act on — with the
            # traceback in the journal instead of silence.
            await listening
            await app_worker
            if (
                polling is not None
                and polling.done()
                and not polling.cancelled()
            ):
                polling.result()
            stats = await delivery
        finally:
            searcher.stop()
            await telegram.session.close()
            await database.dispose()
        typer.echo(stats.line())

    _run(run())


_TG_LINK = re.compile(r"^(?:https?://)?t\.me/(?:c/)?([A-Za-z0-9_]+)/(-?\d+)$")
# A bare video id is a link's short form: eleven characters is the shape
# the reference states, and no Telegram name can be mistaken for it.
_YT_LINK = re.compile(
    r"^(?:https?://)?(?:www\.)?"
    r"(?:youtube\.com/watch\?v=|youtu\.be/)?"
    r"([0-9A-Za-z_-]{11})$"
)


def _parse_ref(ref: str) -> tuple[str, str, int]:
    """A t.me link or a YouTube link or bare video id, as the kind names it."""
    youtube = _YT_LINK.fullmatch(ref.strip())
    if youtube:
        return "youtube", youtube.group(1), 0
    telegram = _TG_LINK.fullmatch(ref.strip())
    if telegram:
        channel, msg_id = telegram.groups()
        return "telegram", channel, int(msg_id)
    raise typer.BadParameter(
        "name a post by its t.me link or a video by its YouTube link or id"
    )


def _short(moment: str | datetime | None) -> str:
    if moment is None:
        return "?"
    if isinstance(moment, datetime):
        return moment.strftime("%Y-%m-%d")
    return str(moment)[:10]


def _when(moment: datetime | None) -> str:
    return moment.strftime("%Y-%m-%d %H:%M UTC") if moment else "?"


@app.command()
def comments(
    ref: Annotated[
        str,
        typer.Argument(help="A t.me link, or a YouTube link or video id."),
    ],
    limit: Annotated[
        int | None,
        typer.Option(
            min=1,
            help="How many comments to print, instead of the worked-out number.",
        ),
    ] = None,
) -> None:
    """Print a post's or a video's top comments, from the newest reading.

    The number is the rule's — a share of the item's own comment count,
    clamped — unless --limit says otherwise, and the order is Telegram's
    (reactions, then the older) or YouTube's own relevance. Reaches
    nothing beyond the database: no request to either platform, no unit,
    no lease. Says so where nothing has been read yet.
    """
    kind, channel_ref, msg_id = _parse_ref(ref)

    from itgraph.db.session import Database
    from itgraph.db.tg_comments import load_post_comments
    from itgraph.db.yt_comments import load_video_comments

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                if kind == "youtube":
                    yt_top = await load_video_comments(
                        session, video_id=channel_ref, limit=limit
                    )
                    if yt_top is None or yt_top.read_at is None:
                        typer.echo(
                            "nothing read yet: no comments of this video "
                            "have been read"
                        )
                        return
                    typer.echo(
                        f"{yt_top.channel} - {_short(yt_top.published_at)}"
                        f" - {yt_top.total} thread(s),"
                        f" read {_when(yt_top.read_at)}"
                    )
                    for thread in yt_top.threads:
                        mark = (
                            " [the video's channel]"
                            if thread.by_video_owner
                            else ""
                        )
                        typer.echo(
                            f"  {_short(thread.date)}  {thread.likes:>5}"
                            f"  {thread.text}{mark}"
                        )
                        for reply in thread.replies:
                            reply_mark = (
                                " [the video's channel]"
                                if reply.by_video_owner
                                else ""
                            )
                            typer.echo(
                                f"      {_short(reply.date)}"
                                f"  {reply.likes:>5}  {reply.text}{reply_mark}"
                            )
                else:
                    if channel_ref.isdigit():
                        channel_id = int(channel_ref)
                    else:
                        from sqlalchemy import select as sql_select

                        named = (
                            await session.execute(
                                sql_select(Channel.tg_id).where(
                                    Channel.username == channel_ref
                                )
                            )
                        ).scalar_one_or_none()
                        if named is None:
                            typer.echo(
                                f"no channel named {channel_ref} in the "
                                "inventory"
                            )
                            return
                        channel_id = named
                    tg_top = await load_post_comments(
                        session,
                        channel_id=channel_id,
                        msg_id=msg_id,
                        limit=limit,
                    )
                    if tg_top is None or tg_top.read_at is None:
                        typer.echo(
                            "nothing read yet: no comments of this post "
                            "have been read"
                        )
                        return
                    typer.echo(
                        f"{tg_top.channel} - {_short(tg_top.published_at)}"
                        f" - {tg_top.total} comment(s),"
                        f" read {_when(tg_top.read_at)}"
                    )
                    for line in tg_top.comments:
                        typer.echo(
                            f"  {_short(line.date)}  {line.reactions:>4}"
                            f"  {line.text}"
                        )
        finally:
            await database.dispose()

    _run(run())


@app.command()
def metrics() -> None:
    """Serve the series the shared monitoring reads, on a port of its own.

    Read-only, from what the database already records, so that a stopped
    collector is measured the same as a working one. Connect it with the
    `itgraph_metrics` role, which can read nothing else.
    """
    import signal

    from itgraph.db.session import Database
    from itgraph.metrics.serve import serve

    async def run() -> None:
        database = Database()
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for received in (signal.SIGINT, signal.SIGTERM):
            with suppress(NotImplementedError):
                loop.add_signal_handler(received, stop.set)
        try:
            await serve(database, stop=stop)
        finally:
            await database.dispose()

    _run(run())


@app.command()
def mcp() -> None:
    """Serve the subscriber-only Streamable HTTP MCP server.

    Authenticates personal Bearer tokens against ``mcp_tokens`` joined with
    active ``bot_subscribers``. Connect it with the ``itgraph_mcp`` role.
    """
    from itgraph.config import settings
    from itgraph.mcp.server import McpRuntime, serve_mcp

    async def run() -> None:
        runtime = McpRuntime(str(settings.database_url))
        try:
            await serve_mcp(
                runtime,
                host=settings.mcp_bind_host,
                port=settings.mcp_port,
            )
        finally:
            await runtime.dispose()

    _run(run())


@tg_app.command()
def derive(
    rebuild: Annotated[
        bool,
        typer.Option(
            "--rebuild",
            help="Empty the derived tables first, then rebuild from scratch.",
        ),
    ] = False,
    batch_size: Annotated[
        int | None,
        typer.Option("--batch-size", help="Messages read per batch."),
    ] = None,
) -> None:
    """Derive the edge graph from the raw layer.

    Reads stored messages and writes forward and mention edges. Touches no
    network and is safe to re-run at any time: a pass over unchanged raw
    data writes nothing. Mention edges to a not-yet-known channel appear
    only after `itgraph tg resolve` turns the username into a channel and
    this command runs again.
    """
    from itgraph.db.session import Database
    from itgraph.derive.tg_edges import derive_graph

    async def run() -> None:
        database = Database()
        try:
            summary = await derive_graph(
                database, batch_size=batch_size, rebuild=rebuild
            )
        finally:
            await database.dispose()
        typer.echo(summary.line())

    _run(run())


@tg_app.command()
def resolve(
    tg_id: Annotated[
        int | None,
        typer.Argument(
            metavar="[TG_ID]",
            help=(
                "Resolve only this channel, by the id the inventory "
                "stores — the one `itgraph tg channels` prints, without a "
                "`-100` prefix."
            ),
        ),
    ] = None,
    retry_failed: Annotated[
        bool,
        typer.Option(
            "--retry-failed",
            help="Also retry references a previous run could not resolve.",
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option("--limit", help="Make at most this many requests."),
    ] = None,
    delay: Annotated[
        float | None,
        typer.Option("--delay", help="Seconds between requests."),
    ] = None,
    min_sources: Annotated[
        int | None,
        typer.Option(
            "--min-sources",
            min=0,
            help=(
                "Only resolve usernames mentioned by at least this many "
                "different channels."
            ),
        ),
    ] = None,
) -> None:
    """Fill in username and title for channels discovered by reference.

    It obeys the same pacing and FloodWait rules as `backfill`. It
    resolves channels found by forward (by id) and usernames left pending
    by a mention. Run `derive` again afterwards to write the mention edges
    the newly resolved channels unblock.

    The username queue is worked most-mentioned first.
    `contacts.resolveUsername` — a couple of hundred a day, no batching —
    is spent here and by `add`, nowhere else, so `--min-sources 2` is how
    a day's budget goes to the references more than one channel thought
    worth making, rather than to whatever arrived first.

    Given a TG_ID, the run is that one channel: one request, and the
    username queue is not worked at all. The named channel still has to
    be in the resolution queue — one already resolved, or one a previous
    run failed on without `--retry-failed`, is refused before anything
    connects to Telegram.
    """
    from itgraph.db.session import Database
    from itgraph.db.tg_channels import channel_to_resolve
    from itgraph.tg.client import connected
    from itgraph.tg.resolve import resolve_inventory

    if tg_id is not None and limit is not None:
        raise typer.BadParameter("--limit means nothing beside one TG_ID")
    if tg_id is not None and min_sources is not None:
        raise typer.BadParameter(
            "--min-sources orders the username queue, which a run for one "
            "TG_ID does not work"
        )

    async def run() -> None:
        database = Database()
        try:
            if tg_id is not None:
                # Before `connected`, deliberately: the session is held
                # under an exclusive lease, and a run that will refuse
                # must not be the reason `itgraph tg watch` cannot start.
                async with database.session() as session:
                    await channel_to_resolve(
                        session, tg_id, retry_failed=retry_failed
                    )
            async with connected("resolve") as client:
                summary = await resolve_inventory(
                    client,
                    database,
                    retry_failed=retry_failed,
                    delay=delay,
                    limit=limit,
                    min_sources=min_sources,
                    tg_id=tg_id,
                )
        finally:
            await database.dispose()
        typer.echo(summary.line())
        _report_halt(summary.halt)

    _run(run())


@tg_app.command()
def rising() -> None:
    """Telegram's rising candidates: newly referred to by several seed
    families at once.

    Worked out from what is stored as it stands now, and nothing is
    written: the channels with a username in rank order, then how many
    await a resolution, how many were left out and why, and the
    resolutions of the last 24 hours against the poll loop's cap. A
    pending name is never printed — it may be a person's.

    Makes no request and takes no lease, so it runs beside the loop.
    Prints channel titles, so it is for a person at a terminal — never a
    scheduled job, whose output the cluster keeps.
    """
    from itgraph.config import settings
    from itgraph.db.session import Database
    from itgraph.db.tg_rising import load_rising_rows, resolutions_since
    from itgraph.derive.tg_rising import rank_rising, report

    async def run() -> None:
        database = Database()
        now = datetime.now(UTC)
        try:
            async with database.session() as session:
                rows = await load_rising_rows(session)
                journal = await resolutions_since(
                    session, now - timedelta(hours=24)
                )
        finally:
            await database.dispose()
        ranking = rank_rising(
            rows,
            now,
            window_days=settings.rising_window_days,
            min_families=settings.rising_min_families,
        )
        for line in report(
            ranking,
            journal,
            window_days=settings.rising_window_days,
            min_families=settings.rising_min_families,
            cap=settings.resolution_cap,
        ):
            typer.echo(line)

    _run(run())


@tg_app.command()
def offer(
    preview: Annotated[
        bool,
        typer.Option(
            "--preview",
            help="Print the day's offers by name, and write nothing.",
        ),
    ] = False,
    now: NowOption = None,
) -> None:
    """Select today's rising channels for review in the bot.

    The highest-ranked rising channels with a username never offered
    before, at most `rising_offers_per_day`, stored for the bot to send;
    an empty day is stored too. A day is selected once. Makes no request
    and takes no lease. Prints counts only, since the daily job's output
    is kept; `--preview` names the channels and is for a person at a
    terminal.
    """
    from itgraph.db.session import Database
    from itgraph.derive.tg_offers import run_offer

    moment = _moment(now)

    async def run() -> None:
        database = Database()
        try:
            summary = await run_offer(database, now=moment, preview=preview)
        finally:
            await database.dispose()
        typer.echo(summary.line())
        for line in summary.preview():
            typer.echo(line)

    _run(run())


@app.command("apply-reviews")
def apply_reviews() -> None:
    """Apply the decisions taken in the bot.

    On possible families first, each platform's: a pair's decision, as
    `itgraph family` would record it, to a pair that still awaits review
    and whose offer was not withdrawn; then the review of a candidate on
    its card. Then the same for the pairs across the platforms, a
    confirmation of which makes the record of a YouTube channel the
    inventory does not hold. Then the rising offers', both platforms'
    each once, oldest first, as `itgraph tg mark` and `itgraph yt mark`
    would apply them, to a channel still a candidate or a maybe. A pair
    or a channel decided some other way since keeps that decision. Run by
    the detection job every 15 minutes. Prints counts only.
    """
    from itgraph.db.session import Database
    from itgraph.derive.affiliation_offers import (
        CROSS_REVIEW_NOT_LANDED,
    )
    from itgraph.derive.affiliation_offers import (
        apply_cross as apply_cross_families,
    )
    from itgraph.derive.affiliation_offers import (
        apply_telegram as apply_telegram_families,
    )
    from itgraph.derive.affiliation_offers import (
        apply_youtube as apply_youtube_families,
    )
    from itgraph.derive.tg_offers import apply_reviews as run_apply
    from itgraph.derive.yt_offers import apply_reviews as run_yt_apply

    async def run() -> None:
        database = Database()
        try:
            telegram_families = await apply_telegram_families(database)
            youtube_families = await apply_youtube_families(database)
            cross_families = await apply_cross_families(database)
            telegram = await run_apply(database)
            youtube = await run_yt_apply(database)
        finally:
            await database.dispose()
        typer.echo(telegram_families.line("telegram"))
        typer.echo(youtube_families.line("youtube"))
        typer.echo(
            cross_families.line("cross", review_reason=CROSS_REVIEW_NOT_LANDED)
        )
        typer.echo(telegram.line())
        typer.echo(youtube.line())

    _run(run())


@app.command("offer-families")
def offer_families(
    source: Annotated[
        AffiliationSource,
        typer.Option(
            help=(
                "Which pairs to detect and offer the cards of: Telegram's, "
                "YouTube's, those across the platforms, or every one."
            )
        ),
    ] = AffiliationSource.ALL,
) -> None:
    """Offer the bot every pair that may be a family and awaits review.

    Runs the affiliation detection of the sources asked for — what
    `itgraph affiliates --source tg` and `itgraph affiliates --source yt`
    run with no parameters, and for `--source cross` the detection of the
    pairs across the platforms — and raises
    for the bot every pair left awaiting review with a seed on a side that
    was never offered, strongest first; the bot sends each as a card, once
    a pair whatever came of it. Makes no request to Telegram and takes no
    lease. Reaches YouTube only to title the cards raised. Says counts
    alone, since the job's output is kept. Run every 15 minutes.
    """
    from itgraph.db.session import Database
    from itgraph.derive.affiliation_offers import (
        run_cross,
        run_telegram,
        run_youtube,
    )

    async def run() -> None:
        database = Database()
        summaries = []
        try:
            if source.telegram:
                summaries.append(("telegram", await run_telegram(database)))
            if source.youtube:
                summaries.append(("youtube", await run_youtube(database)))
            if source.across:
                summaries.append(("cross", await run_cross(database)))
        finally:
            await database.dispose()
        for platform, summary in summaries:
            typer.echo(summary.line(platform))

    _run(run())


@app.command()
def backup(
    full: Annotated[
        bool,
        typer.Option("--full", help="Whole database, raw layer included."),
    ] = False,
    inventory: Annotated[
        bool,
        typer.Option("--inventory", help="Only the hand-reviewed tables."),
    ] = False,
) -> None:
    """Dump the database. With no options, takes whatever is due."""
    from itgraph.db.backup import (
        BackupError,
        full_kind,
        inventory_kind,
        run_backup,
    )
    from itgraph.db.offsite import OffsiteError, copy_new_dumps, is_configured

    if full and inventory:
        raise typer.BadParameter("give at most one of --full, --inventory")

    kinds = None
    if full:
        kinds = [full_kind()]
    elif inventory:
        kinds = [inventory_kind()]

    try:
        taken = run_backup(kinds=kinds)
    except BackupError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc

    if not taken:
        typer.echo("nothing due")
    for item in taken:
        typer.echo(
            f"{item.kind:<10} {item.path} "
            f"({item.size:,} bytes, {item.entries} entries)"
        )

    # After the local dumps and their pruning: a failed upload must not
    # cost a local backup, and the next run catches up what this one
    # could not send.
    if is_configured():
        try:
            copied = copy_new_dumps()
        except OffsiteError as exc:
            typer.secho(str(exc), fg=typer.colors.RED, err=True)
            raise typer.Exit(1) from exc
        for path in copied:
            typer.echo(f"{'off-site':<10} {path.name}")


def _side(username: str | None, title: str | None, tg_id: int) -> str:
    """One half of a candidate pair, as much of it as fits."""
    handle = f"@{username}" if username else str(tg_id)
    return f"{handle} {(title or '-')[:28]}"


def _evidence(row: CandidateRow) -> str:
    """Why this pair was proposed, in one column per signal that fired.

    Printed rather than summarised into the score, because the score
    alone is not reviewable: the operator is being asked whether these
    two channels share an author, and the answer depends entirely on
    which signal said so.
    """
    parts = []
    if row.about_direction is not None:
        parts.append(f"about:{row.about_direction}")
    if row.shared_token is not None:
        # The name the token sat in, where the run that measured the pair
        # said so; a pair measured before it was said keeps its old form.
        field = f"{row.shared_token_field}:" if row.shared_token_field else ""
        parts.append(
            f"token:{field}{row.shared_token}/{row.shared_token_channels}"
        )
    if row.handle_token is not None:
        parts.append(f"handle:{row.handle_token}/{row.handle_token_channels}")
    if row.out_share is not None:
        source = "a" if row.out_share_src == row.channel_a else "b"
        parts.append(
            f"share:{source}={row.out_share:.2f} of {row.out_share_edges}"
        )
    if row.edges_a_to_b is not None:
        parts.append(f"mutual:{row.edges_a_to_b}/{row.edges_b_to_a}")
    return "  ".join(parts)


def _candidate_row(row: CandidateRow) -> str:
    """One pair on one line: both sides, their statuses, and the why."""
    return (
        f"{row.score:>6.3f}  "
        f"{_side(row.username_a, row.title_a, row.channel_a):<40}"
        f"{row.status_a.value:<10} "
        f"{_side(row.username_b, row.title_b, row.channel_b):<40}"
        f"{row.status_b.value:<10} {_evidence(row)}"
    )


def _spelled(source: AffiliationSource, ref: int | str) -> str:
    """A channel as a command line names it: its platform, and ``@`` before
    a name — an id goes bare, as each platform's own lookup takes it.
    """
    if isinstance(ref, int) or CHANNEL_ID_SHAPE.match(ref):
        return f"{source.value}:{ref}"
    return f"{source.value}:@{ref}"


def _candidate_lines(summary: DetectionSummary) -> list[str]:
    """The review list, with the pairs one handle proposed kept together.

    A family of five channels is nine pairs and **one** decision, so the
    pairs a named handle proposed are printed as a block rather than
    scattered down a list ordered by score. The block sits where its
    highest-scoring pair sits, so nothing outranks it that did not
    outrank that pair.

    Grouping is presentation only. `--limit` still bounds *pairs*, which
    is why a truncated block says how many of its own are missing rather
    than quietly showing part of a family as if it were the whole one.
    """
    lines: list[str] = []
    emitted: set[str] = set()
    for row in summary.rows:
        token = row.handle_token
        if token is None:
            lines.append(_candidate_row(row))
            continue
        if token in emitted:
            # Pulled up into the block at its first appearance.
            continue
        emitted.add(token)
        group = summary.groups[token]
        shown = [
            other for other in summary.rows if other.handle_token == token
        ]
        # "2 of 4 channels" where a filter has narrowed the group, so a
        # heading beside evidence reading `handle:atom/4` cannot look
        # like a miscount. Bare when nothing was narrowed.
        channels = (
            f"{len(group.members)} channels"
            if len(group.members) == group.carriers
            else f"{len(group.members)} of {group.carriers} channels"
        )
        pairs = "pair" if group.pairs == 1 else "pairs"
        head = f"@{token} — {channels}, {group.pairs} {pairs}"
        hidden = group.pairs - len(shown)
        if hidden:
            head += f", {hidden} not shown"
        lines.append(head)
        lines.extend(f"  {_candidate_row(other)}" for other in shown)
        # The confirmation, ready to run: retyping five usernames is
        # where a decision of this shape gets made wrong.
        lines.append(
            "  itgraph family "
            + " ".join(
                _spelled(AffiliationSource.TG, _channel_ref(member))
                for member in group.members
            )
        )
    return lines


# What each option of `affiliates` reaches: the reports that read it, and
# the field of a report's parameters it fills. Said once here, and read by
# the refusal, by the help and by the filling alike.
_REPORT_OPTIONS: dict[str, dict[AffiliationSource, str]] = {
    "min_out_edges": {AffiliationSource.TG: "min_out_edges"},
    "max_share": {AffiliationSource.TG: "max_share_min"},
    "min_token_length": {
        AffiliationSource.TG: "min_token_length",
        AffiliationSource.YT: "min_token_length",
        AffiliationSource.CROSS: "min_token_length",
    },
    "max_token_channels": {
        AffiliationSource.TG: "max_token_channels",
        AffiliationSource.YT: "max_token_channels",
        AffiliationSource.CROSS: "max_token_channels",
    },
    "min_token_coverage": {
        AffiliationSource.TG: "min_token_coverage",
        AffiliationSource.YT: "min_token_coverage",
        AffiliationSource.CROSS: "min_token_coverage",
    },
    "min_mutual_edges": {AffiliationSource.TG: "min_mutual_edges"},
    "max_handle_token_channels": {
        AffiliationSource.TG: "max_handle_token_channels",
    },
    "weight_about": {AffiliationSource.TG: "about"},
    "weight_handle": {AffiliationSource.TG: "handle"},
    "weight_share": {AffiliationSource.TG: "share"},
    "weight_token": {
        AffiliationSource.TG: "token",
        AffiliationSource.YT: "token",
        AffiliationSource.CROSS: "token",
    },
    "weight_mutual": {AffiliationSource.TG: "mutual"},
    "max_corroborated_channels": {
        AffiliationSource.YT: "max_corroborated_channels",
    },
    "weight_reference": {AffiliationSource.YT: "reference"},
    "weight_group": {AffiliationSource.YT: "group"},
    "edge_kind": {AffiliationSource.TG: "edge_kinds"},
    "min_link_posts": {AffiliationSource.CROSS: "min_link_posts"},
    "min_link_days": {AffiliationSource.CROSS: "min_link_days"},
    "min_link_share": {AffiliationSource.CROSS: "min_link_share"},
    "min_videos": {AffiliationSource.CROSS: "min_videos"},
    "weight_description": {AffiliationSource.CROSS: "description"},
    "weight_same_handle": {AffiliationSource.CROSS: "same_handle"},
    "weight_title": {AffiliationSource.CROSS: "title"},
    "weight_links": {AffiliationSource.CROSS: "links"},
    "weight_videos": {AffiliationSource.CROSS: "videos"},
}


def _report(source: AffiliationSource) -> str:
    """A report, as a sentence names it."""
    if source is AffiliationSource.TG:
        return "the Telegram report"
    if source is AffiliationSource.YT:
        return "the YouTube report"
    return "the report of the pairs across the platforms"


def _read_by(readers: Mapping[AffiliationSource, str]) -> str:
    """The reports that read an option, named in the sources' order."""
    return " and ".join(
        _report(one) for one in AffiliationSource if one in readers
    )


def _readers_of(readers: Mapping[AffiliationSource, str]) -> str:
    """The sources to ask for to have an option read: its reports'."""
    return " or ".join(
        one.value for one in AffiliationSource if one in readers
    )


def _report_help(text: str, name: str) -> str:
    """An option's help, saying which reports alone read it where not all
    three do.
    """
    readers = _REPORT_OPTIONS[name]
    if not all(report in readers for report in AffiliationSource.ALL.reports):
        text += f" Read by {_read_by(readers)} alone."
    return text


def _given(value: Any) -> bool:
    """Whether an option holds what the operator typed: a value option
    given nothing is ``None``, and a list option nothing was added to is
    empty.
    """
    return value is not None and value != ()


def _under[Parameters: DataclassInstance](
    source: AffiliationSource, defaults: Parameters, given: Mapping[str, Any]
) -> Parameters:
    """A platform's defaults under the values given that its report reads."""
    names = {field.name for field in fields(defaults)}
    changes: dict[str, Any] = {}
    for name, readers in _REPORT_OPTIONS.items():
        field = readers.get(source)
        if field is not None and field in names and name in given:
            changes[field] = given[name]
    return replace(defaults, **changes)


def _print_report(
    coverage: Sequence[str], line: str, rows: Sequence[str]
) -> None:
    """One report: what its signals could read, its line, its list."""
    for text in coverage:
        typer.echo(text)
    typer.echo(line)
    if rows:
        typer.echo("")
        for text in rows:
            typer.echo(text)


# Where the YouTube channel wrote the link its pair's signal read, as the
# report's column names it. A pair measured before the place was stored has
# none: its link was read from a description alone.
_LINK_PLACES = {
    "description": "description",
    "listed": "links",
    "both": "description+links",
}


def _link_place(place: str | None) -> str:
    return _LINK_PLACES[place] if place is not None else "description"


def _cross_evidence(row: CrossCandidateRow) -> str:
    """Why a pair across the platforms was proposed, in one column per
    signal that fired, each with what it measured.

    The link signal's column says where the YouTube channel wrote its link
    — its description, the links its page lists, or both — as the card does.
    """
    parts = []
    if row.description_direction is not None:
        parts.append(
            f"{_link_place(row.youtube_link_place)}:{row.description_direction}"
        )
    if row.same_handle:
        parts.append("handle:same")
    if row.same_title:
        parts.append("title:same")
    if row.shared_token is not None:
        # The name the token sat in, and how much of each name it is.
        field = f"{row.shared_token_field}:" if row.shared_token_field else ""
        coverage = (
            f"{row.shared_token_coverage:.2f}"
            if row.shared_token_coverage is not None
            else "-"
        )
        parts.append(
            f"token:{field}{row.shared_token}/{row.shared_token_shared}={coverage}"
        )
    if row.link_posts is not None:
        share = f"{row.link_share:.2f}" if row.link_share is not None else "-"
        parts.append(
            f"links:{row.link_posts} posts/{row.link_days} days={share}"
        )
    if row.video_count is not None:
        through = (
            f", {row.video_chat_count} through a chat"
            if row.video_chat_count
            else ""
        )
        parts.append(f"videos:{row.video_count}{through}")
    return "  ".join(parts)


def _cross_row(row: CrossCandidateRow) -> list[str]:
    """One pair across the platforms on one line — the Telegram side, the
    YouTube one, the why — and under it the statement that would confirm
    it.
    """
    youtube = row.status_yt.value if row.status_yt is not None else "-"
    line = (
        f"{row.score:>6.3f}  "
        f"{_side(row.username_tg, row.title_tg, row.tg_channel_id):<40}"
        f"{row.status_tg.value:<10} "
        f"{_yt_side(row.title_yt, row.handle_yt, row.yt_channel_id):<40}"
        f"{youtube:<10} {_cross_evidence(row)}"
    )
    # A channel the inventory does not hold has no handle stored: its id
    # is how the command line can name it.
    handle = row.handle_yt if row.handle_yt is not None else row.yt_channel_id
    telegram = (
        row.username_tg
        if row.username_tg is not None
        else str(row.tg_channel_id)
    )
    return [
        line,
        "  itgraph family "
        + _spelled(AffiliationSource.TG, _channel_ref(telegram))
        + " "
        + _spelled(AffiliationSource.YT, handle),
    ]


@app.command("affiliates")
def affiliates(
    ctx: typer.Context,
    source: Annotated[
        AffiliationSource,
        typer.Option(
            help=(
                "Which report to print: a platform's, the pairs' across the "
                "platforms, or all three."
            )
        ),
    ] = AffiliationSource.ALL,
    min_out_edges: Annotated[
        int | None,
        typer.Option(
            "--min-out-edges",
            help=_report_help(
                "Ignore concentration for channels with fewer out-edges.",
                "min_out_edges",
            ),
        ),
    ] = None,
    max_share: Annotated[
        float | None,
        typer.Option(
            "--max-share",
            help=_report_help(
                "Share of one channel's out-edges to one target.", "max_share"
            ),
        ),
    ] = None,
    min_token_length: Annotated[
        int | None,
        typer.Option(
            "--min-token-length",
            help="Shortest token, in a username, a title or a handle.",
        ),
    ] = None,
    max_token_channels: Annotated[
        int | None,
        typer.Option(
            "--max-token-channels",
            help=(
                "A token on more channels than this is a subject, not an "
                "author."
            ),
        ),
    ] = None,
    min_token_coverage: Annotated[
        float | None,
        typer.Option(
            "--min-token-coverage",
            help=(
                "How much of each of the two names one shared token must "
                "be to propose a pair."
            ),
        ),
    ] = None,
    min_mutual_edges: Annotated[
        int | None,
        typer.Option(
            "--min-mutual-edges",
            help=_report_help(
                "Edges needed each way to count.", "min_mutual_edges"
            ),
        ),
    ] = None,
    max_handle_token_channels: Annotated[
        int | None,
        typer.Option(
            "--max-handle-token-channels",
            help=_report_help(
                "Most channels one signed handle may name.",
                "max_handle_token_channels",
            ),
        ),
    ] = None,
    weight_about: Annotated[
        float | None,
        typer.Option(
            "--weight-about",
            help=_report_help("Weight of a description.", "weight_about"),
        ),
    ] = None,
    weight_handle: Annotated[
        float | None,
        typer.Option(
            "--weight-handle",
            help=_report_help("Weight of a signed handle.", "weight_handle"),
        ),
    ] = None,
    weight_share: Annotated[
        float | None,
        typer.Option(
            "--weight-share",
            help=_report_help("Weight of concentration.", "weight_share"),
        ),
    ] = None,
    weight_token: Annotated[
        float | None, typer.Option("--weight-token", help="Weight of a token.")
    ] = None,
    weight_mutual: Annotated[
        float | None,
        typer.Option(
            "--weight-mutual",
            help=_report_help("Weight of mutuality.", "weight_mutual"),
        ),
    ] = None,
    max_corroborated_channels: Annotated[
        int | None,
        typer.Option(
            "--max-corroborated-channels",
            help=_report_help(
                (
                    "Most channels one corroborated token may be carried by. "
                    "Bounds the pairs it can propose, not its strength."
                ),
                "max_corroborated_channels",
            ),
        ),
    ] = None,
    weight_reference: Annotated[
        float | None,
        typer.Option(
            "--weight-reference",
            help=_report_help(
                "Weight of a description reference.", "weight_reference"
            ),
        ),
    ] = None,
    weight_group: Annotated[
        float | None,
        typer.Option(
            "--weight-group",
            help=_report_help(
                "Weight of a corroborated group.", "weight_group"
            ),
        ),
    ] = None,
    edge_kind: Annotated[
        list[EdgeKind] | None,
        typer.Option(
            "--edge-kind",
            help=_report_help("Count only these edge kinds.", "edge_kind"),
        ),
    ] = None,
    min_link_posts: Annotated[
        int | None,
        typer.Option(
            "--min-link-posts",
            help=_report_help(
                "A family's own posts that must link one YouTube channel.",
                "min_link_posts",
            ),
        ),
    ] = None,
    min_link_days: Annotated[
        int | None,
        typer.Option(
            "--min-link-days",
            help=_report_help(
                "Distinct days those posts must fall on.", "min_link_days"
            ),
        ),
    ] = None,
    min_link_share: Annotated[
        float | None,
        typer.Option(
            "--min-link-share",
            help=_report_help(
                (
                    "Share of the family's links to YouTube that must name "
                    "the channel."
                ),
                "min_link_share",
            ),
        ),
    ] = None,
    min_videos: Annotated[
        int | None,
        typer.Option(
            "--min-videos",
            help=_report_help(
                (
                    "Stored videos of one channel that must link one "
                    "Telegram channel."
                ),
                "min_videos",
            ),
        ),
    ] = None,
    weight_description: Annotated[
        float | None,
        typer.Option(
            "--weight-description",
            help=_report_help(
                "Weight of a description link, across the platforms.",
                "weight_description",
            ),
        ),
    ] = None,
    weight_same_handle: Annotated[
        float | None,
        typer.Option(
            "--weight-same-handle",
            help=_report_help(
                "Weight of the same handle on both platforms.",
                "weight_same_handle",
            ),
        ),
    ] = None,
    weight_title: Annotated[
        float | None,
        typer.Option(
            "--weight-title",
            help=_report_help(
                "Weight of the same title on both platforms.", "weight_title"
            ),
        ),
    ] = None,
    weight_links: Annotated[
        float | None,
        typer.Option(
            "--weight-links",
            help=_report_help(
                "Weight of a family's posts linking the channel.",
                "weight_links",
            ),
        ),
    ] = None,
    weight_videos: Annotated[
        float | None,
        typer.Option(
            "--weight-videos",
            help=_report_help(
                "Weight of a channel's videos linking the channel.",
                "weight_videos",
            ),
        ),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option("--limit", min=1, help="Show at most this many pairs."),
    ] = None,
    show_decided: Annotated[
        bool,
        typer.Option("--all", help="Include pairs already decided."),
    ] = False,
    any_status: Annotated[
        bool,
        typer.Option(
            "--any-status",
            help="Also show pairs in which neither channel is a seed.",
        ),
    ] = False,
) -> None:
    """Find channels that may share an author, and rank them for review.

    Reads the inventory, the derived edges and the descriptions stored by
    `itgraph tg metadata` on Telegram, and the inventory and the stored
    channel payloads on YouTube. Makes no network request and spends no
    quota, so it is free to re-run under different thresholds as often as
    you like — a re-run refreshes every score and evidence column and never
    touches a decision you have already made.

    It proposes and never decides: no run of this command writes a family
    link. Confirm a pair with `itgraph family`.

    `--source tg` prints Telegram's report, `--source yt` YouTube's,
    `--source cross` the report of the pairs across the platforms, and
    `all` every one, Telegram first and the pairs across the platforms
    last. A parameter every report reads is taken by each when given and
    by none when not, each then keeping its own documented default; one
    a single report reads is refused under a source that does not read
    it.

    On Telegram five signals, and they rarely agree with each other, so any
    one of them is enough to propose a pair and the weights mostly decide
    which list you read first. A shared token is read from the channels'
    usernames or from their titles, never one against the other, and
    proposes a pair when the two names share two tokens or when one is at
    least `--min-token-coverage` of each name. A channel's own discussion
    chat carries none. The pairs one signed handle proposed are printed as
    a block with the `itgraph family` line that would confirm them: an
    author's five channels are nine pairs and one decision.

    On YouTube three signals — tokens the titles or the handles share,
    gated by how much of the two names they are; description references;
    and token groups a reference between carriers corroborates — and any
    one of them is enough to propose a pair. The weights order the list you
    read; they are not calibration. A shared token proposes a pair when the
    two names share two tokens or when one is at least
    `--min-token-coverage` of each name. A corroborated group is printed as
    one block with the `itgraph family` line that would confirm it: an
    organisation's twenty-eight channels are three hundred and seventy-eight
    pairs and one decision. A noisy block is one `itgraph family
    --reject-token` away.

    Across the platforms six signals, and any one of them is enough to
    propose a pair: a description link, either way; the same handle; the
    same title; a shared token under the platforms' rule, its carriers
    counted on each platform apart; a Telegram family's own posts linking
    one YouTube channel, often — `--min-link-posts` posts on
    `--min-link-days` days and `--min-link-share` of its links; and a
    channel's stored videos linking one Telegram channel,
    `--min-videos` of them. Each pair is one row, with the
    `itgraph family` line that would confirm it.

    Only pairs with at least one seed in them are shown; the rest are still
    computed and stored while a signal proposes them, and `--any-status`
    shows them. A hidden pair no signal proposes any more is removed by the
    run that left it out: nothing shown depends on it. Nothing is lost by
    the default — edges and descriptions exist only for channels the
    collector walked, and it walks seeds, so three of Telegram's other four
    signals always have a seed on one side anyway; and on YouTube a channel
    accepted later turns a stored pair into a reviewable one without
    recomputation.
    """
    from itgraph.affiliation.detect import (
        InvalidParameterError as CrossInvalidParameterError,
    )
    from itgraph.affiliation.run import run_detection as run_cross_detection
    from itgraph.db.session import Database
    from itgraph.tg.affiliation.detect import InvalidParameterError
    from itgraph.tg.affiliation.run import run_detection
    from itgraph.yt.affiliation.detect import (
        InvalidParameterError as YtInvalidParameterError,
    )
    from itgraph.yt.affiliation.run import run_detection as run_yt_detection

    # The options that were given, by the names they are declared under.
    given = {
        name: value for name, value in ctx.params.items() if _given(value)
    }
    for name, readers in _REPORT_OPTIONS.items():
        if name in given and not any(
            report in readers for report in source.reports
        ):
            raise typer.BadParameter(
                f"--{name.replace('_', '-')} is read by "
                f"{_read_by(readers)} alone: ask for it with "
                f"--source {_readers_of(readers)} or all"
            )

    async def run() -> None:
        database = Database()
        try:
            if source.telegram:
                summary = await run_detection(
                    database,
                    thresholds=_under(
                        AffiliationSource.TG, DEFAULT_THRESHOLDS, given
                    ),
                    weights=_under(
                        AffiliationSource.TG, DEFAULT_WEIGHTS, given
                    ),
                    edge_kinds=list(edge_kind)
                    if edge_kind
                    else list(EdgeKind),
                    limit=limit,
                    include_decided=show_decided,
                    seeds_only=not any_status,
                )
                _print_report(
                    summary.coverage_lines(),
                    summary.line(),
                    _candidate_lines(summary),
                )
            if source.youtube:
                youtube = await run_yt_detection(
                    database,
                    thresholds=_under(
                        AffiliationSource.YT, YT_DEFAULT_THRESHOLDS, given
                    ),
                    weights=_under(
                        AffiliationSource.YT, YT_DEFAULT_WEIGHTS, given
                    ),
                    limit=limit,
                    include_decided=show_decided,
                    seeds_only=not any_status,
                )
                _print_report(
                    youtube.coverage_lines(),
                    youtube.line(),
                    _yt_candidate_lines(youtube),
                )
            if source.across:
                across = await run_cross_detection(
                    database,
                    thresholds=_under(
                        AffiliationSource.CROSS,
                        CROSS_DEFAULT_THRESHOLDS,
                        given,
                    ),
                    weights=_under(
                        AffiliationSource.CROSS, CROSS_DEFAULT_WEIGHTS, given
                    ),
                    limit=limit,
                    include_decided=show_decided,
                    seeds_only=not any_status,
                )
                _print_report(
                    [
                        *across.coverage_lines(),
                        *across.parameter_lines(),
                    ],
                    across.line(),
                    [text for row in across.rows for text in _cross_row(row)],
                )
        finally:
            await database.dispose()

    try:
        _run(run())
    except (
        InvalidParameterError,
        YtInvalidParameterError,
        CrossInvalidParameterError,
    ) as exc:
        raise typer.BadParameter(str(exc)) from exc


async def _named(
    session: AsyncSession, name: str
) -> tuple[AffiliationSource, int | str]:
    """The platform a statement's name is of, and the name as that
    platform's own functions take it.

    A prefixed name is its platform's, and an all-digit word is a
    Telegram id: the functions look it up when the statement is made, and
    fail with the platform's own message where nothing carries it. Any
    other word goes through both platforms' own lookups, each as it
    always took it, to learn which holds it: found on one, it is that
    channel's; found on both, the statement is refused until the name is
    spelled with its platform; found on neither, it is no channel. A
    channel's own ambiguity — two rows on one platform — keeps that
    platform's error.
    """
    from itgraph.db import tg_channels, yt_channels

    prefix, _, rest = name.partition(":")
    if prefix == "tg":
        return AffiliationSource.TG, _channel_ref(rest)
    if prefix == "yt":
        return AffiliationSource.YT, rest.removeprefix("@")

    word = name.removeprefix("@")
    if word.lstrip("-").isdigit():
        # A Telegram id, never looked for as a YouTube handle.
        return AffiliationSource.TG, int(word)
    telegram: Channel | None = None
    youtube: YtChannel | None = None
    with suppress(tg_channels.ChannelNotFoundError):
        telegram = await tg_channels.find_channel(session, word)
    with suppress(yt_channels.YtChannelNotFoundError):
        youtube = await yt_channels.find_channel(session, word)
    if telegram is not None and youtube is not None:
        raise ValueError(
            f"@{word} is carried by a Telegram channel and a YouTube one: "
            f"name it tg:@{word} or yt:@{word}"
        )
    if telegram is not None:
        return AffiliationSource.TG, word
    if youtube is not None:
        return AffiliationSource.YT, word
    raise ValueError(f"no channel @{word} in either inventory")


async def _across(
    session: AsyncSession,
    telegram: list[int | str],
    youtube: list[str],
    *,
    reject: bool,
    withdraw: bool,
    note: str | None,
) -> None:
    """A statement naming channels of both platforms, made in the caller's
    transaction.

    Every pair among the channels named is recorded, each in the table of
    its platforms: two of one platform as that platform's own command
    records them, a Telegram channel with a YouTube one as a pair across
    the platforms. A rejection and a withdrawal take one of each. The
    channels are looked up by their ids first — a pair across the
    platforms is kept by them — so one no inventory holds fails before
    anything is written.
    """
    from itgraph.db import affiliation, tg_channels, yt_channels
    from itgraph.db.affiliation import family_of_key, unified_family_keys

    telegram_ids = [
        (await tg_channels.find_channel(session, ref)).tg_id
        for ref in telegram
    ]
    youtube_ids = [
        (await yt_channels.find_channel(session, ref)).channel_id
        for ref in youtube
    ]
    pairs = [(tg_id, yt_id) for tg_id in telegram_ids for yt_id in youtube_ids]
    if reject or withdraw:
        [pair] = pairs
        if withdraw:
            await affiliation.withdraw_affiliation(session, pair)
            said = "decision withdrawn"
        else:
            await affiliation.reject_affiliation(session, pair, note=note)
            said = "not affiliated"
        typer.echo(f"tg:{pair[0]} and yt:{pair[1]}: {said}")
        return
    recorded = 0
    if len(telegram) > 1:
        group = await tg_channels.confirm_affiliation(
            session, telegram, note=note
        )
        recorded += group.pairs
    if len(youtube) > 1:
        joined = await yt_channels.confirm_affiliation(
            session, youtube, note=note
        )
        recorded += joined.pairs
    for pair in pairs:
        await affiliation.confirm_affiliation(session, pair, note=note)
    # What the statement made, over both platforms: said as a merge is, so
    # that joining two families by it is never silent.
    keys = await unified_family_keys(session)
    family = family_of_key(keys, f"tg:{telegram_ids[0]}")
    channels = sum(1 for key in keys.values() if key == family)
    typer.echo(
        f"{recorded + len(pairs)} pairs recorded; "
        f"family of {channels} channels"
    )


@app.command("family")
def family(
    channel_refs: Annotated[
        # Optional because `--reject-token` and `--reject-all` name no
        # channel: a bulk rejection is a statement about pairs, and the
        # token — or the whole review list — identifies them.
        list[str] | None,
        typer.Argument(
            metavar="CHANNEL...",
            help=(
                "The channels: tg:@name, yt:@handle, an id, or a name one "
                "inventory alone carries."
            ),
        ),
    ] = None,
    reject: Annotated[
        bool,
        typer.Option("--reject", help="Record that they are not affiliated."),
    ] = False,
    reject_all: Annotated[
        bool,
        typer.Option(
            "--reject-all",
            help=(
                "Reject every pending pair the review list shows, on "
                "Telegram, on YouTube and across the platforms alike, "
                "after one typed confirmation."
            ),
        ),
    ] = False,
    reject_token: Annotated[
        str | None,
        typer.Option(
            "--reject-token",
            metavar="TOKEN",
            help=(
                "Reject every pending pair this corroborated token "
                "proposed on YouTube, with a note naming it."
            ),
        ),
    ] = None,
    withdraw: Annotated[
        bool,
        typer.Option(
            "--withdraw", help="Undo a decision and reopen the pair."
        ),
    ] = False,
    note: Annotated[
        str | None,
        typer.Option(
            "--note", help="Free-text note stored with the decision."
        ),
    ] = None,
) -> None:
    """Record that channels share an author — or that two do not.

    This is the only command that records a family, on Telegram, on
    YouTube and across the two alike. `itgraph affiliates` proposes pairs
    and ranks them; nothing it finds becomes a fact until it is confirmed
    here.

    A family is a set with no main channel. Name two channels or twenty —
    the statement is the same, and every pair among them is recorded. The
    order does not matter, and neither does which pairs detection
    happened to find: confirming a pair that bridges two families merges
    them, which is what saying "these share an author" means.

    A channel is named with its platform — `tg:@name`, `yt:@handle`, or
    an id — or by a name that one inventory alone carries; a name both
    inventories hold is refused until it is spelled with its platform. A
    statement may name channels of both: every pair among them is
    recorded, a Telegram channel with a YouTube one as a pair across the
    platforms, which joins the two families.

    A rejection takes exactly two channels — it is a statement about a
    pair — and it is stored so that pair stops being proposed at every
    subsequent run. `--reject-token` declines every still-pending pair
    one corroborated token proposed on YouTube: a noisy block costs one
    review instead of one per pair, and a channel that later starts
    carrying the token asks its questions anew. `--reject-all` is that
    statement made about every pair the review list shows — on Telegram,
    on YouTube and across the platforms alike, whatever proposed it — for
    clearing a run whose noise outweighs its findings: it names no
    channel, asks for the word `yes` once, and leaves hidden pairs and
    past decisions alone. `--withdraw` undoes any of these, one pair at a
    time; a withdrawn pair splits its family only if nothing else was
    connecting the two sides.

    Channels no signal ever paired can be confirmed directly — you may
    simply know. Those pairs are recorded as having come from you rather
    than from a signal.
    """
    from itgraph.db import affiliation, tg_channels, yt_channels
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import reject_token as reject_token_pairs

    # The shape of the statement is checked before any session opens.
    names = list(channel_refs or [])
    if sum((reject, reject_all, withdraw, reject_token is not None)) > 1:
        raise typer.BadParameter(
            "give at most one of --reject, --reject-all, --reject-token, "
            "--withdraw"
        )
    if reject_token is not None or reject_all:
        if names:
            flag = (
                "--reject-token"
                if reject_token is not None
                else "--reject-all"
            )
            raise typer.BadParameter(f"{flag} takes no channels")
    elif len(names) < 2:
        raise typer.BadParameter("name at least two channels")
    if (reject or withdraw) and len(names) != 2:
        # Rejecting or withdrawing says something about one pair. A group
        # form would have to invent which pairs it meant.
        raise typer.BadParameter(
            "--reject and --withdraw take exactly two channels"
        )

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                if reject_all:
                    on_telegram = await tg_channels.count_shown_pending(
                        session
                    )
                    on_youtube = await yt_channels.count_shown_pending(session)
                    across = await affiliation.count_shown_pending(session)
                    if not on_telegram and not on_youtube and not across:
                        typer.echo("nothing awaits review")
                        return
                    typer.echo(
                        f"Telegram: {on_telegram} pairs await review; "
                        f"YouTube: {on_youtube}; across the platforms: "
                        f"{across}. Rejecting records them all as not "
                        "affiliated; undoing it afterwards is one pair at a "
                        "time."
                    )
                    # The exact word, not a y/n default: this is one
                    # statement retiring three lists, so consent is spelled
                    # out. EOF — a non-interactive context — declines like
                    # anything else that is not `yes`.
                    try:
                        answer = input("Type yes to continue: ")
                    except EOFError:
                        answer = ""
                    if answer != "yes":
                        typer.echo("nothing written")
                        raise typer.Exit(1)
                    # One session, so the one statement has one outcome: a
                    # refusal on a later list takes the earlier ones back.
                    rejected = await tg_channels.reject_all(session, note=note)
                    typer.echo(f"{rejected} Telegram pairs rejected")
                    rejected = await yt_channels.reject_all(session, note=note)
                    typer.echo(f"{rejected} YouTube pairs rejected")
                    rejected = await affiliation.reject_all(session, note=note)
                    typer.echo(
                        f"{rejected} pairs across the platforms rejected"
                    )
                elif reject_token is not None:
                    count = await reject_token_pairs(
                        session, reject_token, note=note
                    )
                    typer.echo(
                        f"{count} pairs rejected over token '{reject_token}'"
                    )
                else:
                    # Every name is placed on its platform, and a channel of
                    # both is looked up, before anything is written.
                    named = [await _named(session, name) for name in names]
                    telegram = [
                        ref
                        for platform, ref in named
                        if platform is AffiliationSource.TG
                    ]
                    # A YouTube name is always text: a handle or an id.
                    youtube = [
                        str(ref)
                        for platform, ref in named
                        if platform is AffiliationSource.YT
                    ]
                    if telegram and youtube:
                        await _across(
                            session,
                            telegram,
                            youtube,
                            reject=reject,
                            withdraw=withdraw,
                            note=note,
                        )
                    else:
                        source, refs, platform = (
                            (AffiliationSource.TG, telegram, tg_channels)
                            if telegram
                            else (AffiliationSource.YT, youtube, yt_channels)
                        )
                        # The platform's functions return the pair as ids; the
                        # line says which platform's ids they are.
                        prefix = f"{source.value}:"
                        if withdraw:
                            pair = await platform.withdraw_affiliation(
                                session, *refs
                            )
                            typer.echo(
                                f"{prefix}{pair[0]} and {prefix}{pair[1]}: "
                                "decision withdrawn"
                            )
                        elif reject:
                            pair = await platform.reject_affiliation(
                                session, *refs, note=note
                            )
                            typer.echo(
                                f"{prefix}{pair[0]} and {prefix}{pair[1]}: "
                                "not affiliated"
                            )
                        else:
                            group = await platform.confirm_affiliation(
                                session, refs, note=note
                            )
                            # The family can be larger than what was named,
                            # when a pair bridged two of them. Saying so is
                            # what keeps a merge from being silent.
                            typer.echo(
                                f"{group.pairs} pairs recorded; "
                                f"family of {group.channels} channels"
                            )
        finally:
            await database.dispose()

    try:
        _run(run())
    except ValueError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc


def _row(channel: Channel) -> str:
    """One inventory line: id, username, title, status, kind, language."""
    username = f"@{channel.username}" if channel.username else "-"
    title = (channel.title or "-")[:40]
    kind = channel.kind.value if channel.kind else "-"
    lang = channel.lang.value if channel.lang else "-"
    return (
        f"{channel.tg_id:<15} {username:<24} {title:<42} "
        f"{channel.status.value:<10} {kind:<10} {lang}"
    )


def _backfill_column(state: BackfillState | None) -> str:
    """How far the collector got, in one column.

    A run spans hours and several sittings, so the question "what is left
    to do" has to be answerable without opening psql.
    """
    if state is None:
        return "-"
    if state.failure_kind is not None:
        return f"{state.status.value}/{state.failure_kind.value}"
    if state.status.value == "complete" and state.cutoff_at is not None:
        return f"complete to {state.cutoff_at:%Y-%m-%d}"
    return state.status.value


@tg_app.command()
def channels(
    status: Annotated[
        ChannelStatus | None,
        typer.Option("--status", help="Show only this status."),
    ] = None,
    family_ref: Annotated[
        str | None,
        typer.Option(
            "--family",
            metavar="CHANNEL",
            help="Show one family: any channel in it, by id or @username.",
        ),
    ] = None,
    backfill_state: Annotated[
        bool,
        typer.Option("--backfill", help="Show how far collection got."),
    ] = False,
) -> None:
    """List the inventory, or summarise review progress.

    Each row ends with the channel's language, `-` where none is worked
    out; with `--backfill`, the state of its collection follows it.
    """
    from itgraph.db.session import Database
    from itgraph.db.tg_affiliation import family_keys, family_of
    from itgraph.db.tg_channels import (
        count_by_status,
        count_families,
        find_channel,
        list_channels,
    )

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                family_key: int | None = None
                if family_ref is not None:
                    named = await find_channel(
                        session, _channel_ref(family_ref)
                    )
                    # Any member names the family, and the answer is the
                    # same set whichever one is given — there is no main
                    # channel to have to know.
                    family_key = family_of(
                        await family_keys(session), named.tg_id
                    )

                if status is None and family_key is None:
                    counts = await count_by_status(session)
                    for name, total in counts.items():
                        typer.echo(f"{name.value:<10} {total}")
                    families = await count_families(session)
                    typer.echo(
                        f"{'families':<10} {families.families} "
                        f"({families.channels} channels)"
                    )
                    typer.echo("")

                for channel in await list_channels(
                    session, status=status, family=family_key
                ):
                    line = _row(channel)
                    if backfill_state:
                        state = await session.get(BackfillState, channel.tg_id)
                        line = f"{line:<100} {_backfill_column(state)}"
                    typer.echo(line)
        finally:
            await database.dispose()

    _run(run())


# --- YouTube ------------------------------------------------------------
#
# A sub-app of its own, as Telegram's above: `itgraph yt --help` lists YouTube's.

yt_app = typer.Typer(
    no_args_is_help=True,
    help="Inventory and review of YouTube channels, and the poll loop.",
)
app.add_typer(yt_app, name="yt")


def _run_yt(body: Coroutine[Any, Any, None]) -> None:
    """``_run`` for the YouTube commands: the command, and its expected
    failures as sentences on stderr and exit 1.

    A spent quota is an ordinary thing to discover, and so is a channel
    nobody has added yet, and a video nobody stored, named by a fetch;
    none deserves a traceback. Nor does a subtitles pass with no route
    configured, nor a summaries pass with no key: each refuses before any
    request.
    """
    from itgraph.db.yt_channels import YtChannelLookupError
    from itgraph.db.yt_quota import QuotaError
    from itgraph.db.yt_videos import YtVideoLookupError
    from itgraph.yt.errors import YtError
    from itgraph.yt.subtitles import NoRoute
    from itgraph.yt.summaries import NoKey
    from itgraph.yt_review import ReviewFileError, UnreadableReviewFile

    try:
        asyncio.run(body)
    except (
        QuotaError,
        YtError,
        YtChannelLookupError,
        YtVideoLookupError,
        ReviewFileError,
        UnreadableReviewFile,
        NoRoute,
        NoKey,
    ) as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc


@yt_app.command("quota")
def yt_quota() -> None:
    """Show today's YouTube quota: per pool, per command, and the reset.

    Makes no request. The day is Google's — the Pacific date — so the
    reset is printed in UTC and on this machine's clock.
    """
    from itgraph.db.models import YtQuotaBucket
    from itgraph.db.session import Database
    from itgraph.db.yt_quota import describe_reset, quota_report

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                report = await quota_report(session)
        finally:
            await database.dispose()

        typer.echo(
            f"quota day {report.day} (Pacific), next reset "
            f"{describe_reset(report.reset)}"
        )
        for use in report.pools:
            typer.echo(
                f"{use.pool.value:<10} {use.spent:>6} of {use.cap:>6} units, "
                f"{max(use.cap - use.spent, 0)} left"
            )
        for bucket in YtQuotaBucket:
            exhausted = report.exhausted.get(bucket)
            if exhausted is None:
                typer.echo(f"{bucket.value} bucket: not exhausted")
                continue
            typer.secho(
                f"{bucket.value} bucket: exhausted — YouTube answered "
                f"quotaExceeded at {exhausted.observed_at:%H:%M} UTC, during "
                f"`yt {exhausted.command.value}`; nothing is charged to it "
                "until the reset",
                fg=typer.colors.RED,
            )
        if not report.methods:
            typer.echo("No requests today.")
            return

        typer.echo("")
        typer.echo(
            f"{'command':<10} {'method':<16} {'requests':>8} {'units':>6} "
            f"{'unknown':>7}"
        )
        for method in report.methods:
            typer.echo(
                f"{method.command.value:<10} {method.method:<16} "
                f"{method.requests:>8} {method.units:>6} {method.unknown:>7}"
            )
        if any(method.unknown for method in report.methods):
            typer.echo(
                "\n`unknown` is a request booked and never answered — the "
                "process died or the\nconnection broke. Its units stay "
                "counted: YouTube may well have charged them."
            )

    _run_yt(run())


@yt_app.command("refresh")
def yt_refresh() -> None:
    """Fetch again the channel data that has grown stale.

    Anything older than the refresh age (25 days by default) is asked for
    again, fifty channels a unit, whatever the channel's status. A channel
    YouTube no longer returns loses its data and is marked gone; its
    record and review stay. Then the seeds' featured lists and, while the
    history walk is enabled, the year of past uploads, each read again
    with its counts. Last, the late readings: the counts alone of every
    past upload, daily up to 120 days of age and weekly after, fifty a
    unit. Each run is recorded. Runs daily from a timer on the host.
    """
    from itgraph.db.session import Database
    from itgraph.yt.refresh import run_refresh

    async def run() -> None:
        database = Database()
        try:
            summary = await run_refresh(database)
        finally:
            await database.dispose()

        if summary.attempted:
            typer.echo(summary.line())
        for channel_id in summary.gone:
            typer.echo(f"  gone: {channel_id}")
        for channel_id in summary.returned:
            typer.echo(f"  back: {channel_id}")
        if summary.stopped is not None:
            typer.secho(str(summary.stopped), fg=typer.colors.RED, err=True)
            raise typer.Exit(1)

    _run_yt(run())


# What `yt subtitles --skip` records with the video it is given.
SKIPPED_BY_OPERATOR = "skipped by the operator"


def _clock(milliseconds: Any) -> str:
    """A line's start as minutes and seconds, with hours where there are."""
    total = int(milliseconds) // 1000
    hours, rest = divmod(total, 3600)
    minutes, seconds = divmod(rest, 60)
    return (
        f"{hours}:{minutes:02d}:{seconds:02d}"
        if hours
        else f"{minutes}:{seconds:02d}"
    )


@yt_app.command("subtitles")
def yt_subtitles(
    ref: Annotated[
        str | None,
        typer.Argument(
            help="A YouTube link or video id: prints what is stored of it."
        ),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option(
            min=1,
            help=(
                "By hand: read at most this many videos, whatever the "
                "daily ceiling."
            ),
        ),
    ] = None,
    resume: Annotated[
        bool,
        typer.Option(
            "--resume",
            help="End the halt a bot check or a run of refusals left: the next run reads.",
        ),
    ] = False,
    skip: Annotated[
        bool,
        typer.Option(
            "--skip",
            help=(
                "Record the video as unplayable by hand; it is never "
                "asked for again."
            ),
        ),
    ] = False,
    fetch: Annotated[
        str | None,
        typer.Option(
            "--fetch",
            help=(
                "By hand: read one stored video now, whatever its age and "
                "the ceilings."
            ),
        ),
    ] = None,
) -> None:
    """Read the subtitles that are due, or print a video's.

    With no video named, the pass runs: every seed's video whose track is
    due — read 48 hours after publication, checked at 28 days — has its
    English track read from YouTube's site through the subtitles' own
    exit where YouTube has one — the video's own, or the captions of its
    English dub — and, where the video is Russian, the Russian original
    beside it, one video at a time under the day's ceiling and the
    month's budget. A video of the urgent queue is read first, whatever
    its age. A bot check, a 429, a 403, or videos
    refused in a row from three channels halts collection until
    --resume; a failure that is not YouTube's answer ends the run and
    leaves its video due, the error naming it. The first run that
    cannot say which track is a video's own ends the same way; from
    the second the video is shelved, asked again only at the second
    age, and the run reads on. Each run is recorded.
    Runs hourly from a timer on the host.

    Given a link or a video id, prints what is stored of that video —
    each track with its language, how it came to be and when it was
    read, and each line with its start — and reaches nothing beyond the
    database. Where no track is stored, it says what the newest reading
    found, and why YouTube will not serve the video where it will not.

    With --fetch and a link or a video id, one stored video is read now,
    whatever its age, the day's ceiling and the run's bound: the pass's
    own reading out of turn, through the same exit. An open halt and the
    month's budget hold it as they hold the pass, and a halt it meets
    holds every later run. Its reading spends no age — the video is read
    again at its first and its second — unless YouTube will not serve
    it. The run is recorded, and the command ends non-zero where nothing
    was read.
    """
    from itgraph.db.models import (
        YtRawVideo,
        YtSubtitleKind,
        YtSubtitleLang,
        YtSubtitleRunOutcome,
    )
    from itgraph.db.models import YtSubtitleReading as Reading
    from itgraph.db.session import Database
    from itgraph.db.yt_subtitles import load_subtitles, newest_reading
    from itgraph.db.yt_subtitles import resume as resume_halt
    from itgraph.db.yt_subtitles import skip as skip_video
    from itgraph.yt.subtitles_pass import fetch_video_subtitles, run_subtitles

    # How the read-back says which track is stored and how it came to be.
    which = {YtSubtitleLang.EN: "English", YtSubtitleLang.RU: "Russian"}
    how = {
        YtSubtitleKind.MANUAL: "written by hand",
        YtSubtitleKind.ASR: "generated",
        YtSubtitleKind.DUB: "the English dub's captions",
    }

    to_fetch: str | None = None
    if fetch is not None:
        kind, to_fetch, _ = _parse_ref(fetch)
        if kind != "youtube":
            raise typer.BadParameter(
                "--fetch names a video: give its YouTube link or id"
            )
        if ref is not None or limit is not None or resume or skip:
            raise typer.BadParameter(
                "--fetch goes alone: name the video after it"
            )

    video: str | None = None
    if ref is not None:
        kind, video, _ = _parse_ref(ref)
        assert kind == "youtube"
    if skip and video is None:
        raise typer.BadParameter("--skip names a video: give its link or id")
    if resume and (video is not None or limit is not None or skip):
        raise typer.BadParameter("--resume goes alone: it ends the halt")
    if limit is not None and video is not None:
        raise typer.BadParameter("--limit is for the pass, not for printing")

    if fetch is not None:
        assert to_fetch is not None
        fetched = to_fetch

        async def fetch_it() -> None:
            database = Database()
            try:
                summary = await fetch_video_subtitles(database, fetched)
            finally:
                await database.dispose()

            typer.echo(summary.line())
            if summary.outcome is YtSubtitleRunOutcome.HALTED:
                typer.secho(
                    f"halted: {summary.error}. Nothing more is asked until "
                    "`itgraph yt subtitles --resume` is run.",
                    fg=typer.colors.RED,
                    err=True,
                )
            elif summary.outcome is YtSubtitleRunOutcome.FAILED:
                typer.secho(
                    f"failed: {summary.error}", fg=typer.colors.RED, err=True
                )
            elif summary.read == 0:
                typer.secho(
                    summary.note or "nothing was read",
                    fg=typer.colors.RED,
                    err=True,
                )
            if summary.read != 1 or summary.outcome is not (
                YtSubtitleRunOutcome.COMPLETE
            ):
                raise typer.Exit(1)

        _run_yt(fetch_it())
        return

    if skip:
        assert video is not None

        async def skip_it() -> None:
            database = Database()
            try:
                async with database.session() as session:
                    done = await skip_video(
                        session,
                        video_id=video,
                        at=datetime.now(UTC),
                        reason=SKIPPED_BY_OPERATOR,
                    )
            finally:
                await database.dispose()
            if not done:
                typer.secho(
                    f"no video {video} is stored",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(1)
            typer.echo(
                f"{video}: {SKIPPED_BY_OPERATOR}; never asked for again"
            )

        _run_yt(skip_it())
        return

    if resume:

        async def end_halt() -> None:
            database = Database()
            try:
                async with database.session() as session:
                    ended = await resume_halt(session, at=datetime.now(UTC))
            finally:
                await database.dispose()
            if ended:
                typer.echo(
                    f"resumed: {ended} halted run(s), the next one reads"
                )
            else:
                typer.echo("nothing to resume: no run is halted")

        _run_yt(end_halt())
        return

    if video is not None:

        async def print_it() -> None:
            database = Database()
            try:
                async with database.session() as session:
                    stored = await load_subtitles(session, video_id=video)
                    last = await newest_reading(session, video_id=video)
                    known = await session.get(YtRawVideo, video) is not None
            finally:
                await database.dispose()
            if not stored:
                if not known:
                    typer.echo(f"{video}: no such video is stored")
                elif last is None:
                    typer.echo("no subtitles of this video have been read")
                elif last.outcome is Reading.NONE:
                    typer.echo(
                        "this video has no subtitle track on YouTube "
                        f"(read {_when(last.at)})"
                    )
                elif last.outcome is Reading.UNREADABLE:
                    typer.echo(f"this video will not be served: {last.reason}")
                else:
                    typer.echo("no subtitles of this video are stored")
                return
            # The English track first, as stored.
            for track in stored:
                typer.echo(
                    f"{video} - {which[track.lang]}, {track.language}, "
                    f"{how[track.kind]} - read {_when(track.fetched_at)}"
                    f" - {len(track.lines)} line(s)"
                )
                for line in track.lines:
                    typer.echo(f"[{_clock(line['start'])}] {line['text']}")

        _run_yt(print_it())
        return

    async def run() -> None:
        database = Database()
        try:
            summary = await run_subtitles(database, limit=limit)
        finally:
            await database.dispose()

        typer.echo(summary.line())
        if summary.outcome is YtSubtitleRunOutcome.HALTED:
            typer.secho(
                f"halted: {summary.error}. Nothing more is asked until "
                "`itgraph yt subtitles --resume` is run.",
                fg=typer.colors.RED,
                err=True,
            )
        elif summary.outcome is YtSubtitleRunOutcome.FAILED:
            typer.secho(
                f"failed: {summary.error}", fg=typer.colors.RED, err=True
            )

    _run_yt(run())


@yt_app.command("channel-links")
def yt_channel_links(
    ref: Annotated[
        str | None,
        typer.Argument(help="A channel id: prints the links stored of it."),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option(
            min=1,
            help="Read at most this many channels' pages. A run needs it.",
        ),
    ] = None,
) -> None:
    """Read the links a channel's page lists, or print a channel's.

    With --limit N, reads the pages of the N channels of the inventory
    that come first and have no reading — seeds before the rest, shelved
    ones never — and keeps what each listed: its Telegram, its chat, its
    siblings, which the Data API does not carry. One request a channel,
    from YouTube's site through the subtitles' own exit, under the month's
    budget. A bot check, a 429, a 403, or pages refused in a row from
    three channels halts collection on the exit until
    `itgraph yt subtitles --resume`; a failure that is not YouTube's
    answer ends the run and leaves its channel due, the error naming it,
    and the third such end shelves the channel. The run prints one line
    of counts and names no channel; only a halt is recorded, among the
    runs of the subtitles pass. A job runs it daily where a YouTube key
    is configured, under the limit the deploy gives it.

    Given a channel id, prints what is stored of the channel — each link
    with its title and its address — or YouTube's reason where it was
    refused, says where the channel is shelved, and reaches nothing
    beyond the database.
    """
    from itgraph.db.models import YtChannel, YtSubtitleRunOutcome
    from itgraph.db.session import Database
    from itgraph.db.yt_channel_links import load_reading, load_shelved
    from itgraph.yt.channel_links import run_channel_links

    if limit is not None and ref is not None:
        raise typer.BadParameter("--limit is for a run, not for printing")
    if limit is None and ref is None:
        raise typer.BadParameter(
            "name a channel to print its links, or --limit for a run"
        )

    if ref is not None:

        async def print_it() -> None:
            database = Database()
            try:
                async with database.session() as session:
                    row = await load_reading(session, channel_id=ref)
                    shelf = await load_shelved(session, channel_id=ref)
                    known = await session.get(YtChannel, ref) is not None
            finally:
                await database.dispose()
            if row is None:
                if shelf is not None:
                    typer.echo(
                        f"{ref}: shelved after {shelf.attempts} failed runs, "
                        f"the last on {_when(shelf.last_attempt_at)} saying: "
                        f"{shelf.last_error}. No run asks for it again while "
                        "its row is in yt_channel_link_failures."
                    )
                elif not known:
                    typer.echo(f"{ref}: no such channel is stored")
                else:
                    typer.echo(
                        f"{ref}: no links of this channel have been read"
                    )
                return
            if row.refused is not None:
                typer.echo(
                    f"{ref}: YouTube would not serve the page: {row.refused} "
                    f"(read {_when(row.fetched_at)})"
                )
                return
            if not row.links:
                typer.echo(
                    f"{ref}: this channel lists no links (read {_when(row.fetched_at)})"
                )
                return
            for link in row.links:
                typer.echo(f"{ref} - {link['title']}: {link['address']}")

        _run_yt(print_it())
        return

    assert limit is not None

    async def run() -> None:
        database = Database()
        try:
            summary = await run_channel_links(database, limit=limit)
        finally:
            await database.dispose()

        typer.echo(summary.line())
        if summary.outcome is YtSubtitleRunOutcome.HALTED:
            typer.secho(
                f"halted: {summary.error}. Nothing more is asked until "
                "`itgraph yt subtitles --resume` is run.",
                fg=typer.colors.RED,
                err=True,
            )
        elif summary.outcome is YtSubtitleRunOutcome.FAILED:
            typer.secho(
                f"failed: {summary.error}", fg=typer.colors.RED, err=True
            )
        if summary.outcome is not YtSubtitleRunOutcome.COMPLETE:
            raise typer.Exit(1)

    _run_yt(run())


@yt_app.command("summarize")
def yt_summarize(
    ref: Annotated[
        str | None,
        typer.Argument(
            help="A YouTube link or video id: prints what is stored of it."
        ),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option(
            min=1,
            help=(
                "By hand: ask for at most this many videos, whatever the "
                "day's ceiling, the month's budget and the run's minutes."
            ),
        ),
    ] = None,
    resume: Annotated[
        bool,
        typer.Option(
            "--resume",
            help=(
                "End the halt a refused key or a flagged account left: "
                "the next run asks."
            ),
        ),
    ] = False,
    retry: Annotated[
        str | None,
        typer.Option(
            "--retry",
            help=(
                "Ask again for a video the pass refused, by its link or "
                "id: its refusal and its failures are cleared."
            ),
        ),
    ] = None,
    fetch: Annotated[
        str | None,
        typer.Option(
            "--fetch",
            help=(
                "By hand: summarize one stored video now, whatever the "
                "ceilings, the budget and the run's minutes."
            ),
        ),
    ] = None,
) -> None:
    """Summarize the videos that are due, or print a video's summary.

    With no video named, the pass runs: every seed's video with a stored
    track that has no summary yet — its English track where one is
    stored, otherwise its Russian one — has that track, with the video's
    title and description, sent to a chat model over an API, and the
    answer stored as the video's summary: a few connected sentences in
    the track's language, for the search. A video of the urgent queue is
    asked for first, whatever its age. One video at a time under the
    day's ceiling and the month's budget, both zero until the operator
    sets them, and under the run's minutes, forty by default; while the
    backfill is off, only the videos the poll loop still tracks. A 429
    ends the run and is waited out; an overload by its code is asked
    again nine times first, and one that outlasts them leaves its video
    due, the run reading on until three in a row end it; a 5xx is asked
    again twice before a failure ends the run; a refused key, a 403 or a
    429 whose code names the account, its plan or its key halts the pass
    until --resume; a video the provider refuses, or whose answer cannot
    be stored, is refused and asked for no more until --retry. Each run
    is recorded, a run past its minutes as complete: a run by hand, with
    --limit, is bounded by its limit alone. Runs hourly from a timer on
    the host.

    Given a link or a video id, prints what is stored of that video — its
    summary with the track it was made from, the model that wrote it and
    its tokens, and the same in Russian where one is stored beside it —
    or its refusal and the reason — and reaches nothing beyond the
    database.

    With --fetch and a link or a video id, one stored video is
    summarized now, whatever the day's ceiling, the month's budget and
    the run's minutes. An open halt, a 429's wait and a summary or
    refusal already kept under the video's current track and model still
    hold it; a halt or wait it meets holds later runs. The run is
    recorded, and the command exits non-zero when halted, rate-limited
    or failed.
    """
    from itgraph.db.models import YtSubtitleLang, YtSummaryRunOutcome
    from itgraph.db.session import Database
    from itgraph.db.yt_summaries import Stored, stored
    from itgraph.db.yt_summaries import resume as end_the_halt
    from itgraph.db.yt_summaries import retry as retry_video
    from itgraph.yt.summaries_pass import run_summaries, summarize_video

    # How the read-back says which track a summary was made from.
    which = {YtSubtitleLang.EN: "English", YtSubtitleLang.RU: "Russian"}

    def echo_stored(video_id: str, found: Stored | None) -> None:
        if found is None:
            typer.echo(f"{video_id}: no such video is stored")
            return
        kept, read = found.summary, found.read
        if kept is not None:
            typer.echo(
                f"{video_id} - {which[kept.lang]} track read "
                f"{_when(kept.track_read_at)} - {kept.summarizer_key}"
                f" - {kept.input_tokens} + {kept.output_tokens} tokens"
                f" - summarized {_when(kept.summarized_at)}"
            )
            typer.echo(kept.text)
            if kept.text_ru is not None:
                typer.echo(f"In Russian: {kept.text_ru}")
        if read is not None and read.refused_at is not None:
            typer.echo(
                f"{video_id}: refused {_when(read.refused_at)} - {read.reason}"
            )
        if kept is None and (read is None or read.refused_at is None):
            typer.echo("no summary of this video is stored")

    to_fetch: str | None = None
    if fetch is not None:
        kind, to_fetch, _ = _parse_ref(fetch)
        if kind != "youtube":
            raise typer.BadParameter(
                "--fetch names a video: give its YouTube link or id"
            )
        if ref is not None or limit is not None or resume or retry is not None:
            raise typer.BadParameter(
                "--fetch goes alone: name the video after it"
            )

    video: str | None = None
    if ref is not None:
        kind, video, _ = _parse_ref(ref)
        assert kind == "youtube"
    if resume and (
        video is not None or limit is not None or retry is not None
    ):
        raise typer.BadParameter("--resume goes alone: it ends the halt")
    if retry is not None and (video is not None or limit is not None):
        raise typer.BadParameter("--retry goes alone: name the video after it")
    if limit is not None and video is not None:
        raise typer.BadParameter("--limit is for the pass, not for printing")

    if fetch is not None:
        assert to_fetch is not None
        fetched = to_fetch

        async def fetch_it() -> None:
            found: Stored | None = None
            database = Database()
            try:
                summary = await summarize_video(database, fetched)
                if summary.outcome is YtSummaryRunOutcome.COMPLETE:
                    async with database.session() as session:
                        found = await stored(session, video_id=fetched)
            finally:
                await database.dispose()

            typer.echo(summary.line())
            if summary.outcome is YtSummaryRunOutcome.HALTED:
                typer.secho(
                    f"halted: {summary.error}. Nothing more is asked until "
                    "`itgraph yt summarize --resume` is run.",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(1)
            if summary.outcome is YtSummaryRunOutcome.RATE_LIMITED:
                typer.secho(
                    f"rate-limited: {summary.error}",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(1)
            if summary.outcome is YtSummaryRunOutcome.FAILED:
                typer.secho(
                    f"failed: {summary.error}", fg=typer.colors.RED, err=True
                )
                raise typer.Exit(1)
            echo_stored(fetched, found)

        _run_yt(fetch_it())
        return

    if resume:

        async def end_halt() -> None:
            database = Database()
            try:
                async with database.session() as session:
                    ended = await end_the_halt(session, at=datetime.now(UTC))
            finally:
                await database.dispose()
            if ended:
                typer.echo(
                    f"resumed: {ended} halted run(s), the next one asks"
                )
            else:
                typer.echo("nothing to resume: no run is halted")

        _run_yt(end_halt())
        return

    if retry is not None:
        kind, retried, _ = _parse_ref(retry)
        assert kind == "youtube"

        async def ask_again() -> None:
            database = Database()
            try:
                async with database.session() as session:
                    done = await retry_video(
                        session, video_id=retried, at=datetime.now(UTC)
                    )
            finally:
                await database.dispose()
            if not done:
                typer.secho(
                    f"no video {retried} is stored",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(1)
            typer.echo(
                f"{retried}: no longer refused; the next run finds it due"
            )

        _run_yt(ask_again())
        return

    if video is not None:

        async def print_it() -> None:
            database = Database()
            try:
                async with database.session() as session:
                    found = await stored(session, video_id=video)
            finally:
                await database.dispose()
            echo_stored(video, found)

        _run_yt(print_it())
        return

    async def run() -> None:
        database = Database()
        try:
            summary = await run_summaries(database, limit=limit)
        finally:
            await database.dispose()

        typer.echo(summary.line())
        if summary.outcome is YtSummaryRunOutcome.HALTED:
            typer.secho(
                f"halted: {summary.error}. Nothing more is asked until "
                "`itgraph yt summarize --resume` is run.",
                fg=typer.colors.RED,
                err=True,
            )
        elif summary.outcome is YtSummaryRunOutcome.FAILED:
            typer.secho(
                f"failed: {summary.error}", fg=typer.colors.RED, err=True
            )

    _run_yt(run())


@yt_app.command("comments")
def yt_comments(
    ctx: typer.Context,
    fetch: Annotated[
        str | None,
        typer.Option(
            "--fetch",
            help=(
                "By hand: read one stored video's top comments now, whatever "
                "its age and the day's comment ceiling."
            ),
        ),
    ] = None,
) -> None:
    """Read one stored video's top comments out of turn, or show this help.

    With --fetch and a YouTube link or video id, the first relevance-
    ordered page of that stored video's comment threads is read now,
    whatever the video's age, the backfill switch and the day's comment
    ceiling: one request, booked under the `comments` command in the
    general quota pool, whose cap and a day YouTube declared over still
    hold it. The threads are stored, and the reading kept as an urgent one:
    before 7 days it spends no age, so the 7-day and 28-day readings still
    run; past one, it fills that age too. Comments YouTube withholds are
    recorded as an empty reading, and a video it no longer returns is
    removed.

    Without --fetch, prints this help and touches nothing: no request, no
    database, no key. `itgraph comments <ref>` prints what has been read.
    """
    if fetch is None:
        typer.echo(ctx.get_help())
        return

    kind, video, _ = _parse_ref(fetch)
    if kind != "youtube":
        raise typer.BadParameter(
            "--fetch names a video: give its YouTube link or id"
        )

    from itgraph.db.session import Database
    from itgraph.yt.comments import fetch_video_comments

    async def run() -> None:
        database = Database()
        try:
            summary = await fetch_video_comments(database, video)
        finally:
            await database.dispose()
        typer.echo(summary.line())

    _run_yt(run())


@yt_app.command("baselines")
def yt_baselines(now: NowOption = None) -> None:
    """Recompute what a normal video looks like on every YouTube channel.

    Reads the stored videos and readings, writes one baseline run, and
    touches nothing else: no request to YouTube, no quota, no API key. Per
    channel and format, its own newest videos at a day old where it has
    enough, its settled videos otherwise; per kind and format, the curves
    and spreads. Seeds labelled `en` or `ru` only. Runs daily on the host.
    """
    from itgraph.db.session import Database
    from itgraph.scoring.yt_refresh import refresh_yt_baselines

    moment = _moment(now)

    async def run() -> None:
        database = Database()
        try:
            summary = await refresh_yt_baselines(database, now=moment)
        finally:
            await database.dispose()
        typer.echo(summary.line())

    _run(run())


@yt_app.command("score")
def yt_score(
    thresholds: Annotated[
        list[float] | None,
        typer.Option(
            "--threshold",
            help=(
                "Alert past this z instead of the configured one. With "
                "--replay, give it several times to compare them."
            ),
        ),
    ] = None,
    replay: Annotated[
        bool,
        typer.Option(
            "--replay",
            help="Report what would have fired. Writes and sends nothing.",
        ),
    ] = False,
    since: Annotated[
        float | None,
        typer.Option(
            "--since",
            help="Replay this many days back instead of the default.",
        ),
    ] = None,
    comments_min: Annotated[
        int | None,
        typer.Option(
            "--comments-min",
            min=0,
            help="With --replay, the fewest comments that may alert.",
        ),
    ] = None,
    listing: Annotated[
        bool,
        typer.Option(
            "--list", help="With --replay, every head and its folds by id."
        ),
    ] = False,
    late_settled: Annotated[
        bool,
        typer.Option(
            "--late-settled",
            help=(
                "With --replay, let each day's fit take settled readings "
                "taken after it, up to the replay's end."
            ),
        ),
    ] = False,
    now: NowOption = None,
) -> None:
    """Find videos doing unusually well for their channel, format and age.

    Reads the stored readings and the newest YouTube baseline run, writes
    alerts; makes no request to YouTube and needs no API key. A video
    raises at most one alert per signal, and a channel's spikes within a
    day are one event, told once.

    `--replay` scores the last days as the passes would have, refitting
    the baselines as of each day's start, and writes nothing: it is how the
    threshold and the comment minimum are priced. Each crossing is followed
    to its newest reading: it held if, three days old or more, the video is
    still at least twice its channel's norm, and faded if not.

    `--late-settled` scores days before settled readings existed, by letting
    each day's fit take those read later: settled videos are a month old or
    more, never the ones scored.
    """
    from itgraph.config import settings
    from itgraph.db.session import Database
    from itgraph.scoring.yt_run import run_yt_scoring, sweep_yt_scoring

    if (
        since is not None
        or listing
        or comments_min is not None
        or late_settled
    ) and not replay:
        raise typer.BadParameter(
            "--since, --comments-min, --late-settled and --list need --replay"
        )
    if thresholds and len(thresholds) > 1 and not replay:
        raise typer.BadParameter("several --threshold need --replay")
    moment = _moment(now) or datetime.now(UTC)

    async def run() -> None:
        database = Database()
        try:
            if not replay:
                summary = await run_yt_scoring(
                    database,
                    now=moment,
                    threshold=thresholds[0] if thresholds else None,
                )
                typer.echo(summary.line())
                return
            found = await sweep_yt_scoring(
                database,
                days=since
                if since is not None
                else settings.youtube_scoring_replay_days,
                thresholds=thresholds or [settings.youtube_alert_spike_z],
                now=moment,
                comments_min=comments_min,
                late_settled=late_settled,
            )
        finally:
            await database.dispose()

        for replayed in found:
            lines = (
                replayed.lines()
                if len(found) == 1
                else replayed.summary_lines()
            )
            for line in lines:
                typer.echo(line)
            if not listing:
                continue
            for entry in replayed.placed:
                spike = entry.spike
                line = (
                    f"  z {spike.score.z:5.1f}  {spike.score.metric:<8} "
                    f"{replayed.formats[spike.post_key[1]]:<5} "
                    f"{spike.post_key[1]}  {spike.score.observed:.0f} vs "
                    f"{spike.score.expected:.1f} expected at "
                    f"{_hours(spike.score.age)}; {replayed.outcome(spike)}"
                )
                if entry.into is not None:
                    line += f"  ↳ folded into {entry.into.post_key[1]}"
                typer.echo(line)

    _run(run())


@yt_app.command("radar")
def yt_radar(
    replay: Annotated[
        bool,
        typer.Option(
            "--replay",
            help="Judge the period's alerts as they would be. Writes nothing.",
        ),
    ] = False,
    since: Annotated[
        float | None,
        typer.Option(
            "--since",
            help="With --replay, the days to judge instead of the default.",
        ),
    ] = None,
    thresholds: Annotated[
        list[float] | None,
        typer.Option(
            "--threshold",
            help=(
                "Close from this cosine instead of the configured one. With "
                "--replay, give it several times to compare them."
            ),
        ),
    ] = None,
    fallback_threshold: Annotated[
        float | None,
        typer.Option(
            "--fallback-threshold",
            help="With --replay, the threshold for a title judged alone.",
        ),
    ] = None,
    max_families: Annotated[
        int | None,
        typer.Option(
            "--max-families",
            min=0,
            help="With --replay, how many families may still pass.",
        ),
    ] = None,
    window_days: Annotated[
        int | None,
        typer.Option(
            "--window-days",
            min=1,
            help="With --replay, how many days of posts to compare with.",
        ),
    ] = None,
    listing: Annotated[
        bool,
        typer.Option(
            "--list", help="With --replay, every candidate and what it met."
        ),
    ] = False,
    now: NowOption = None,
) -> None:
    """Judge the radar's candidates and send what passed to subscribers.

    Each long English video that alerted is judged once, against the
    Russian Telegram of the last days: by the blend of its summary and
    title where a summary is stored, by its title with description alone
    otherwise. A video passes while few independent families covered the
    topic; a passed one is copied to every started subscriber, and the bot
    sends the copies.

    `--replay` judges the period's alerts as they would have been, with the
    window ending at each alert, writing nothing. It reports each
    threshold's counts, and `--list` prints what each candidate matched.
    """
    from itgraph.config import settings
    from itgraph.db.session import Database
    from itgraph.embed.model import EmbeddingModel
    from itgraph.yt.radar import replay_radar, run_radar

    if (
        since is not None
        or fallback_threshold is not None
        or max_families is not None
        or window_days is not None
        or listing
    ) and not replay:
        raise typer.BadParameter(
            "--since, --fallback-threshold, --max-families, --window-days "
            "and --list need --replay"
        )
    if thresholds and len(thresholds) > 1 and not replay:
        raise typer.BadParameter("several --threshold need --replay")
    moment = _moment(now) or datetime.now(UTC)

    async def run() -> None:
        database = Database()
        try:
            model = EmbeddingModel.load(settings.embed_model_dir)
            if not replay:
                summary = await run_radar(
                    database,
                    model,
                    now=moment,
                    window_days=settings.youtube_radar_window_days,
                    max_families=settings.youtube_radar_max_families,
                    threshold=(
                        thresholds[0]
                        if thresholds
                        else settings.youtube_radar_threshold
                    ),
                    fallback_threshold=(
                        settings.youtube_radar_fallback_threshold
                    ),
                    max_age=timedelta(
                        hours=settings.youtube_radar_max_age_hours
                    ),
                )
                typer.echo(summary.line())
                return
            found = await replay_radar(
                database,
                model,
                now=moment,
                days=(
                    since
                    if since is not None
                    else settings.youtube_radar_replay_days
                ),
                thresholds=thresholds or [settings.youtube_radar_threshold],
                fallback_threshold=(
                    fallback_threshold
                    if fallback_threshold is not None
                    else settings.youtube_radar_fallback_threshold
                ),
                max_families=(
                    max_families
                    if max_families is not None
                    else settings.youtube_radar_max_families
                ),
                window_days=(
                    window_days
                    if window_days is not None
                    else settings.youtube_radar_window_days
                ),
                short_max_seconds=settings.youtube_scoring_short_max_seconds,
            )
        finally:
            await database.dispose()
        for line in found.lines():
            typer.echo(line)
        if listing:
            for line in found.listing():
                typer.echo(line)

    _run(run())


@yt_app.command("radar-comments")
def yt_radar_comments() -> None:
    """Read the top comments of every video the radar passed.

    One request a video, booked as `yt comments --fetch` books it, for the
    passed videos whose comments have no stored reading yet. A video read
    before for any reason is left alone; an error ends the run, and the
    next reads what this one did not.
    """
    from itgraph.db.session import Database
    from itgraph.yt.radar import run_radar_comments

    async def run() -> None:
        database = Database()
        try:
            summary = await run_radar_comments(database)
        finally:
            await database.dispose()
        typer.echo(summary.line())

    _run_yt(run())


@yt_app.command("weekly")
def yt_weekly(
    week: Annotated[
        str | None,
        typer.Option(
            "--week",
            help=(
                "The Monday of the week to list, YYYY-MM-DD, instead of the "
                "last one that has ended."
            ),
        ),
    ] = None,
    preview: Annotated[
        bool,
        typer.Option(
            "--preview",
            help="Print the lists by ids and scores, and write nothing.",
        ),
    ] = False,
    now: NowOption = None,
) -> None:
    """List, per language, the channels whose videos took off in a week.

    A week is Monday to Monday, Moscow time, by publication. Each reading
    is scored against the baseline run that was newest when it was taken,
    as the live pass scored it; a channel is listed once, by its best video
    at or above the weekly floor, best first. Writes the week's lists for
    the bot to send, once: a week that has them is left as it is. Makes no
    request to YouTube and needs no API key. Runs on Mondays on the host.
    """
    from itgraph.db.session import Database
    from itgraph.scoring.yt_weekly import WeekRefused, run_weekly

    moment = _moment(now)
    start: date | None = None
    if week is not None:
        try:
            start = date.fromisoformat(week)
        except ValueError:
            raise typer.BadParameter(f"--week is not a date: {week}") from None

    async def run() -> None:
        database = Database()
        try:
            summary = await run_weekly(
                database, week=start, now=moment, preview=preview
            )
        except WeekRefused as exc:
            raise typer.BadParameter(f"--week: {exc}") from None
        finally:
            await database.dispose()
        typer.echo(summary.line())
        if preview:
            for line in summary.preview():
                typer.echo(line)

    _run(run())


@yt_app.command("watch")
def yt_watch() -> None:
    """One pass of the YouTube poll loop: new uploads, then due readings.

    Asks for every seed channel, fifty a unit; lists a channel's uploads
    when its video count has moved, and once a day regardless; reads every
    video whose moment has come, fifty a unit. Runs every fifteen minutes
    from a timer on the host.

    A spent pool, a day YouTube declared over, or another pass already
    running end it with status 0 and a sentence: those are expected, and
    the next pass carries on. Anything else is a failure.
    """
    from itgraph.db.models import YtPassOutcome
    from itgraph.db.session import Database
    from itgraph.db.yt_watch import WatchBusyError
    from itgraph.yt.watch import run_pass

    async def run() -> None:
        database = Database()
        try:
            record = await run_pass(database)
        except WatchBusyError as exc:
            typer.echo(str(exc))
            return
        finally:
            await database.dispose()

        typer.echo(record.line())
        if record.outcome is YtPassOutcome.FAILED:
            typer.secho(record.error or "-", fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        if record.error:
            typer.echo(record.error)

    _run_yt(run())


@yt_app.command("watch-status")
def yt_watch_status() -> None:
    """What the YouTube poll loop is tracking, and what its last pass did.

    Makes no request and takes no lock, so it answers while a pass runs.
    The week's discoveries by path are how often the video count misses
    an upload: what the daily check finds is what the count did not.
    """
    from itgraph.db.models import YtDiscoveryPath, YtQuotaPool
    from itgraph.db.session import Database
    from itgraph.db.yt_quota import pool_cap, pool_spent
    from itgraph.db.yt_videos import (
        count_due,
        count_tracked,
        discoveries_since,
        oldest_due,
    )
    from itgraph.db.yt_watch import failing_channels, last_pass
    from itgraph.yt_schedule import pace_allows

    async def run() -> None:
        now = datetime.now(UTC)
        database = Database()
        try:
            spent = await pool_spent(database, YtQuotaPool.WATCH, now=now)
            async with database.session() as session:
                tracked = await count_tracked(session)
                due = await count_due(session, now=now)
                oldest = await oldest_due(session, now=now)
                found = await discoveries_since(
                    session, since=now - timedelta(days=7)
                )
                failing = await failing_channels(session)
                latest = await last_pass(session)
        finally:
            await database.dispose()

        cap = pool_cap(YtQuotaPool.WATCH)
        typer.echo(f"{tracked} video(s) tracked, {due} due now")
        if oldest is not None:
            typer.echo(f"oldest overdue by {now - oldest}")
        pace = "on pace" if pace_allows(spent, cap, now) else "ahead of pace"
        typer.echo(f"watch pool: {spent} of {cap} units today, {pace}")
        typer.echo(
            "found in 7 days: "
            f"{found[YtDiscoveryPath.COUNT]} by the video count, "
            f"{found[YtDiscoveryPath.CHECK]} by the daily check, "
            f"{found[YtDiscoveryPath.FIRST]} by first listings"
        )
        if failing:
            typer.echo(f"{failing} channel(s) whose last listing failed")
        if latest is None:
            typer.echo("no pass has run yet")
            return
        typer.echo(
            f"last pass {latest.started_at:%Y-%m-%d %H:%M} UTC, "
            f"{latest.outcome.value}: listed {latest.listed}, "
            f"new {latest.new_videos}, readings {latest.readings}, "
            f"removed {latest.removed}"
        )
        if latest.deferred_checks or latest.deferred_readings:
            typer.echo(
                f"  deferred {latest.deferred_checks} checks and "
                f"{latest.deferred_readings} readings"
            )
        if latest.list_failures:
            typer.echo(f"  {latest.list_failures} listing(s) failed")
        if latest.error:
            typer.echo(f"  {latest.error}")

    _run_yt(run())


@yt_app.command("backfill")
def yt_backfill(
    channels: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="[CHANNEL]...",
            help="UC… ids or @handles of seeds to walk, walked or not. "
            "Without them, every seed not yet walked.",
        ),
    ] = None,
    whole: Annotated[
        bool,
        typer.Option(
            "--whole",
            help="List the named channels to the end of the playlist, "
            "storing only what the depth admits: how the newest-first "
            "order is checked.",
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option(min=1, help="Make at most this many requests."),
    ] = None,
) -> None:
    """Walk seeds' uploads back to the depth, a year by default.

    Stores payloads in `yt_raw_videos`, each with its counts as a
    reading; leaves the poll loop's horizon to it and hands it broadcasts
    yet to start. Spends the general pool
    and leaves it `youtube_backfill_general_floor` units for the others.

    Reaching the floor, the limit or a day YouTube declared over, or
    finding another walk running, ends it with status 0 and a sentence;
    the next run carries on. Anything else is a failure.
    """
    if whole and not channels:
        raise typer.BadParameter(
            "--whole needs the channels to walk to the end of their "
            "playlists; name them"
        )

    from itgraph.db.session import Database
    from itgraph.db.yt_backfill import BackfillBusyError
    from itgraph.db.yt_channels import find_channel
    from itgraph.yt.backfill import run_walk

    async def run() -> None:
        database = Database()
        try:
            named: list[str] | None = None
            if channels:
                named = []
                async with database.session() as session:
                    for ref in channels:
                        channel = await find_channel(session, ref)
                        if (
                            channel.status is not ChannelStatus.SEED
                            or channel.gone_at is not None
                        ):
                            state = (
                                "gone"
                                if channel.gone_at is not None
                                else channel.status.value
                            )
                            typer.secho(
                                f"{channel.channel_id} is {state}, not a "
                                "seed YouTube returns; only seeds are walked",
                                fg=typer.colors.RED,
                                err=True,
                            )
                            raise typer.Exit(1)
                        named.append(channel.channel_id)
            report = await run_walk(
                database, named=named, whole=whole, limit=limit
            )
        except BackfillBusyError as exc:
            typer.echo(str(exc))
            return
        finally:
            await database.dispose()

        typer.echo(report.line())
        if report.failed is not None:
            typer.secho(str(report.failed), fg=typer.colors.RED, err=True)
            raise typer.Exit(1)
        if report.stopped is not None:
            typer.echo(str(report.stopped))

    _run_yt(run())


@yt_app.command("backfill-status")
def yt_backfill_status() -> None:
    """Where the history walk stands: seeds walked, due, failing, capped.

    Makes no request and takes no lock. The counts of items out of order,
    undated and not returned are what the first walks are for: they say
    whether the listing's newest-first order holds and what the API does
    with videos it will not show.
    """
    from itgraph.config import settings
    from itgraph.db.models import YtQuotaPool
    from itgraph.db.session import Database
    from itgraph.db.yt_backfill import walk_summary
    from itgraph.db.yt_quota import pool_cap, pool_spent
    from itgraph.db.yt_videos import count_found_by_walks

    async def run() -> None:
        now = datetime.now(UTC)
        database = Database()
        try:
            spent = await pool_spent(database, YtQuotaPool.GENERAL, now=now)
            async with database.session() as session:
                summary = await walk_summary(session)
                found = await count_found_by_walks(session)
        finally:
            await database.dispose()

        if settings.youtube_backfill_enabled:
            typer.echo(
                "walk enabled: seeds are walked daily, past uploads kept fresh"
            )
        else:
            typer.echo(
                "walk disabled: nothing walks unattended, and the refresh "
                "keeps no past upload current"
            )
        typer.echo(
            f"{summary.seeds} seed(s): {summary.walked} walked, "
            f"{summary.due} due ({summary.interrupted} interrupted), "
            f"{summary.failing} failing, {summary.capped} capped"
        )
        typer.echo(
            f"listing: {summary.out_of_order} item(s) out of order, "
            f"{summary.undated} undated, {summary.unreturned} not returned"
        )
        typer.echo(f"{found} stored video(s) found by walks")
        cap = pool_cap(YtQuotaPool.GENERAL)
        floor = settings.youtube_backfill_general_floor
        typer.echo(
            f"general pool: {spent} of {cap} units today; a walk stops "
            f"with {floor} left"
        )

    _run_yt(run())


@yt_app.command("mentions")
def yt_mentions(
    min_seeds: Annotated[
        int,
        typer.Option(
            "--min-seeds",
            min=1,
            help="List only targets named by at least this many seeds.",
        ),
    ] = 1,
    limit: Annotated[
        int,
        typer.Option(min=0, help="Rows per list; 0 lists every one."),
    ] = 50,
) -> None:
    """What the seeds' videos link to and mention, and which seeds do.

    Read from the stored titles and descriptions as they stand now, and
    nothing is written: known channels, then the targets the lookup pass will
    ask YouTube for, most seeds first; then what was counted and not followed.
    no request and needs no key.

    Prints handles read from YouTube, so it is for a person at a
    terminal — never a scheduled job, whose output the cluster keeps.
    """
    from itgraph.db.session import Database
    from itgraph.db.yt_references import read_references
    from itgraph.derive.yt_references import report

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                references = await read_references(session)
        finally:
            await database.dispose()
        for line in report(references, min_seeds=min_seeds, limit=limit):
            typer.echo(line)

    _run_yt(run())


@yt_app.command("tg-lookup")
def yt_tg_lookup(
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit", min=1, help="Make at most this many requests."
        ),
    ] = None,
) -> None:
    """Ask YouTube whose the videos and handles the Telegram seeds link are.

    Reads the seeds' own posts already collected — no Telegram session,
    no Telegram request — and looks up every linked video, handle and
    legacy name no stored payload and no lookup in date answers: the
    channel id alone, fifty videos to a unit, a handle or a name a unit
    each, the names most families link first. Each answer is kept 30
    days and committed as it arrives, so `--limit` (which counts
    requests) or a spent pool only pauses it; run it again to go on.

    Spends the general pool with no floor. Prints counts, never names.
    Then `itgraph yt tg-candidates` ranks what was found.
    """
    from itgraph.db.models import YtCommand
    from itgraph.db.session import Database
    from itgraph.db.yt_quota import check_not_exhausted
    from itgraph.yt.client import youtube
    from itgraph.yt.tg_lookup import run_lookups

    async def run() -> None:
        database = Database()
        try:
            await check_not_exhausted(database)
            async with youtube(
                database, YtCommand.TG_LOOKUP, limit=limit
            ) as client:
                summary = await run_lookups(client, database)
        finally:
            await database.dispose()

        _say_looked_up(summary)

    _run_yt(run())


def _say_looked_up(summary: LookupSummary) -> None:
    """A lookup run's report, and why it stopped if it did."""
    for line in summary.lines():
        typer.echo(line)
    if summary.limited is not None:
        typer.echo(str(summary.limited))
    if summary.stopped is not None:
        typer.secho(str(summary.stopped), fg=typer.colors.RED, err=True)
        raise typer.Exit(1)


@yt_app.command("mention-lookup")
def yt_mention_lookup(
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit", min=1, help="Make at most this many requests."
        ),
    ] = None,
) -> None:
    """Ask YouTube whose the handles and videos the seeds' videos link are.

    Reads the mention graph out of the stored payloads and looks up every
    referenced handle, legacy name and video that no stored payload and
    no current lookup answers: the channel id alone, fifty videos to a
    unit, a handle or a name a unit each, the names most seeds reference
    first. A channel id needs no lookup. Each answer is stored in the
    same place as Telegram's, and committed as it arrives, so
    `--limit` (which counts requests) or a spent pool only pauses it; run
    it again to go on.

    Spends the general pool with no floor. Prints counts, never names.
    Then `itgraph yt mention-candidates` ranks what was found.
    """
    from itgraph.db.models import YtCommand
    from itgraph.db.session import Database
    from itgraph.db.yt_quota import check_not_exhausted
    from itgraph.yt.client import youtube
    from itgraph.yt.mention_lookup import run_mention_lookups

    async def run() -> None:
        database = Database()
        try:
            await check_not_exhausted(database)
            async with youtube(
                database, YtCommand.MENTION_LOOKUP, limit=limit
            ) as client:
                summary = await run_mention_lookups(client, database)
        finally:
            await database.dispose()

        _say_looked_up(summary)

    _run_yt(run())


@yt_app.command("rising-lookups")
def yt_rising_lookups() -> None:
    """Look up both queues' names, bounded by the day's settings.

    The scheduled counterpart of `tg-lookup` and `mention-lookup`: the
    same passes, each through its own code, most evidence first, the
    Telegram links first and the video references after — each stopped
    after `youtube_tg_lookup_daily_requests` and
    `youtube_mention_lookup_daily_requests` requests (10 each by
    default). Each answer is committed as it arrives, so a bounded or
    stopped run keeps what it learned and the next one goes on. Every
    run is recorded, an empty one included. Prints counts, never names.

    Runs daily from a timer on the host, after the refresh.
    """
    from itgraph.db.session import Database
    from itgraph.yt.rising_lookups import (
        run_rising_lookups,
    )

    async def run() -> None:
        database = Database()
        try:
            summary = await run_rising_lookups(database)
        finally:
            await database.dispose()

        _say_rising_lookups(summary)

    _run_yt(run())


def _say_rising_lookups(summary: RisingLookupsSummary) -> None:
    """A scheduled run's report: counts only, and why it stopped."""
    for name, part in (
        ("telegram links", summary.tg),
        ("mentions", summary.mention),
    ):
        typer.echo(name + ":")
        for line in part.lines() if part else ["not run"]:
            typer.echo(line)
    stopped = summary.stopped
    if stopped is None:
        for part in (summary.tg, summary.mention):
            if part is not None and part.stopped is not None:
                stopped = part.stopped
                break
    if stopped is not None:
        typer.secho(str(stopped), fg=typer.colors.RED, err=True)
        raise typer.Exit(1)


@yt_app.command("rising")
def yt_rising(
    top: Annotated[
        int,
        typer.Option("--top", min=0, help="Link-ranked rows shown."),
    ] = 30,
) -> None:
    """Which YouTube channels are rising: the link ranking.

    Channels outside the inventory referred to by at least
    `rising_min_families` distinct families, Telegram's and YouTube's
    both counting, within `rising_window_days`, evidence dated by its
    content. Then what could not be counted: references awaiting a
    lookup, looked up as none, seeds whose featured list is out of date.

    Ids, numbers and dates only: what a channel *is* is read in the
    review round, from the API. Makes no request, writes nothing, needs
    no API key.
    """
    from itgraph.config import settings
    from itgraph.db.session import Database
    from itgraph.db.yt_rising import load_yt_rising_rows
    from itgraph.derive.yt_rising import rank_yt_rising, report

    async def run() -> None:
        moment = datetime.now(UTC)
        database = Database()
        try:
            async with database.session() as session:
                rows = await load_yt_rising_rows(session, now=moment)
        finally:
            await database.dispose()

        ranked = rank_yt_rising(
            rows,
            moment,
            window_days=settings.rising_window_days,
            min_families=settings.rising_min_families,
            answers_fresh_days=settings.youtube_answers_fresh_days,
        )
        for line in report(
            ranked,
            top=top,
            window_days=settings.rising_window_days,
            min_families=settings.rising_min_families,
        ):
            typer.echo(line)

    _run_yt(run())


@yt_app.command("offer")
def yt_offer(
    preview: Annotated[
        bool,
        typer.Option(
            "--preview",
            help="Print the day's offers by id, and write nothing.",
        ),
    ] = False,
    now: NowOption = None,
) -> None:
    """Select today's rising YouTube channels for review in the bot.

    The ranking's head never offered before — at most
    `youtube_rising_link_offers_per_day` of the links — stored for the
    bot to send, each offered channel becoming a candidate record.
    Where a key is configured, one call buys their payloads with the
    day, so their cards are titled the day they are sent; where none
    is, the refresh fetches those. An empty day is stored too. A day is
    selected once. Takes no lease, and without a key makes no request,
    so it runs in every environment. Prints counts only, since the
    daily job's output is kept; `--preview` names the channels by id
    and is for a person at a terminal.
    """
    from itgraph.db.session import Database
    from itgraph.derive.yt_offers import run_offer

    moment = _moment(now)

    async def run() -> None:
        database = Database()
        try:
            summary = await run_offer(database, now=moment, preview=preview)
        finally:
            await database.dispose()
        typer.echo(summary.line())
        for line in summary.preview():
            typer.echo(line)

    _run_yt(run())


@yt_app.command("tg-candidates")
def yt_tg_candidates(
    top: Annotated[
        int,
        typer.Option(min=1, help="Rows shown, and records --add creates."),
    ] = 100,
    min_families: Annotated[
        int,
        typer.Option(
            "--min-families",
            min=1,
            help="Rank only channels linked by at least this many families.",
        ),
    ] = 2,
    add: Annotated[
        bool,
        typer.Option(
            "--add",
            help="Create the shown channels as candidates for review.",
        ),
    ] = False,
) -> None:
    """YouTube channels the Telegram seeds link to, most families first.

    Worked out from the seeds' own posts and the lookups as they stand,
    and nothing joined from the two is stored: channels outside the
    inventory, in any status, ranked by how many distinct seed families
    link them, then by the newest link. Shows no data read from YouTube.
    Makes no request and needs no key.

    With `--add`, the shown channels become candidates with discovery
    source `telegram`, unreviewed and without data; `itgraph yt refresh`
    fetches it, then `itgraph yt review-export` as usual. Refused while
    any link still awaits `itgraph yt tg-lookup`, because the cut would
    then be made on half the evidence.

    Prints what the operator's own subscriptions link to, so it is for a
    person at a terminal — never a scheduled job.
    """
    from itgraph.db.models import YtDiscoverySource
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import create_channels
    from itgraph.db.yt_telegram_links import read_telegram_links
    from itgraph.derive.tg_youtube import ranking, report

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                links = await read_telegram_links(session)
            inventory = links.known.inventory
            ranked = ranking(
                links.reading, inventory, min_families=min_families
            )
            for line in report(
                links.reading, ranked, top=top, inventory=inventory
            ):
                typer.echo(line)
            if not add:
                return
            if links.reading.awaiting:
                typer.secho(
                    f"not added: {len(links.reading.awaiting)} links still "
                    "await a lookup; run `itgraph yt tg-lookup` first",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(1)
            async with database.session() as session:
                created = await create_channels(
                    session,
                    [row.channel_id for row in ranked[:top]],
                    discovered_via=YtDiscoverySource.TELEGRAM,
                )
        finally:
            await database.dispose()

        _say_added(created)

    _run_yt(run())


def _say_added(created: list[str]) -> None:
    """What an `--add` created, and what the operator does next."""
    typer.echo(f"added {len(created)} candidates")
    for channel_id in created:
        typer.echo(f"  + {channel_id}")
    if created:
        typer.echo(
            "their data comes with `itgraph yt refresh`; then review "
            "them with `itgraph yt review-export`"
        )


@yt_app.command("mention-candidates")
def yt_mention_candidates(
    top: Annotated[
        int,
        typer.Option(min=1, help="Rows shown, and records --add creates."),
    ] = 100,
    min_seeds: Annotated[
        int,
        typer.Option(
            "--min-seeds",
            min=1,
            help="Rank only channels referenced by at least this many seeds.",
        ),
    ] = 2,
    add: Annotated[
        bool,
        typer.Option(
            "--add",
            help="Create the shown channels as candidates for review.",
        ),
    ] = False,
) -> None:
    """Channels the seeds' videos reference, most seeds first.

    Worked out from the stored payloads and the lookups as they stand,
    and nothing worked out is stored: each handle, name, id and video a
    seed's title or description links named as a channel, a reference
    to the seed's own channel dropped, then the channels outside the
    inventory, in any status, ranked by how many distinct seeds reference
    them, then by id. Featured lists are not counted here; they have
    `itgraph yt featured-candidates`. Shows channel ids and no other data
    read from YouTube. Makes no request and needs no key.

    With `--add`, the shown channels become candidates with discovery
    source `mention`. Refused while any reference still awaits `itgraph
    yt mention-lookup`, because the cut would then be made on half the
    evidence.
    """
    from itgraph.db.models import YtDiscoverySource
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import create_channels, inventory_ids
    from itgraph.db.yt_references import read_mention_queue
    from itgraph.derive.yt_mention_candidates import ranking, report

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                references, naming = await read_mention_queue(session)
                inventory = await inventory_ids(session)
            ranked = ranking(naming, inventory, min_seeds=min_seeds)
            for line in report(references, naming, ranked, top=top):
                typer.echo(line)
            if not add:
                return
            if naming.awaiting:
                typer.secho(
                    f"not added: {len(naming.awaiting)} references still "
                    "await a lookup; run `itgraph yt mention-lookup` first",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(1)
            async with database.session() as session:
                created = await create_channels(
                    session,
                    [row.channel_id for row in ranked[:top]],
                    discovered_via=YtDiscoverySource.MENTION,
                )
        finally:
            await database.dispose()

        _say_added(created)

    _run_yt(run())


@yt_app.command("featured-candidates")
def yt_featured_candidates(
    top: Annotated[
        int,
        typer.Option(min=1, help="Rows shown, and records --add creates."),
    ] = 100,
    min_seeds: Annotated[
        int,
        typer.Option(
            "--min-seeds",
            min=1,
            help="Rank only channels featured by at least this many seeds.",
        ),
    ] = 1,
    add: Annotated[
        bool,
        typer.Option(
            "--add",
            help="Create the shown channels as candidates for review.",
        ),
    ] = False,
) -> None:
    """Channels the seeds feature on their pages, most seeds first.

    Worked out from the seeds' featured lists as they stand — the channel
    ids their channel sections list, read by `itgraph yt refresh` — and
    nothing worked out is stored: channels outside the inventory, in any
    status, ranked by how many distinct seeds feature them, then by id.
    One seed is enough by default: featuring a channel is deliberate.
    Shows channel ids and no other data read from YouTube. Makes no
    request and needs no key.

    With `--add`, the shown channels become candidates with discovery
    source `featured`. Refused while any seed has no featured list in
    date, because the cut would then be made on part of the evidence.
    """
    from itgraph.db.models import YtDiscoverySource
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import create_channels, inventory_ids
    from itgraph.db.yt_sections import featured_lists, seeds_without_list
    from itgraph.derive.yt_featured import (
        evidence,
        featured_ids,
        ranking,
        report,
    )

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                lists = await featured_lists(session)
                missing = await seeds_without_list(session)
                inventory = await inventory_ids(session)
            ranked = ranking(
                evidence(
                    {seed: featured_ids(lst) for seed, lst in lists.items()}
                ),
                inventory,
                min_seeds=min_seeds,
            )
            for line in report(
                lists=len(lists), missing=missing, ranked=ranked, top=top
            ):
                typer.echo(line)
            if not add:
                return
            if missing:
                typer.secho(
                    f"not added: {missing} seeds have no featured list in "
                    "date; run `itgraph yt refresh` first",
                    fg=typer.colors.RED,
                    err=True,
                )
                raise typer.Exit(1)
            async with database.session() as session:
                created = await create_channels(
                    session,
                    [row.channel_id for row in ranked[:top]],
                    discovered_via=YtDiscoverySource.FEATURED,
                )
        finally:
            await database.dispose()

        _say_added(created)

    _run_yt(run())


def _read_input(source: str) -> str:
    """A file's text, or standard input's when the source is ``-``."""
    import sys

    if source == "-":
        return sys.stdin.read()
    path = Path(source)
    if not path.is_file():
        raise typer.BadParameter(f"no such file: {source}")
    return path.read_text(encoding="utf-8")


@yt_app.command("search")
def yt_search(
    queries: Annotated[
        list[str] | None,
        typer.Argument(metavar="[QUERY]...", help="What to search for."),
    ] = None,
    from_file: Annotated[
        str | None,
        typer.Option(
            "--from-file",
            metavar="PATH|-",
            help="Read queries from a file, one per line; - for stdin.",
        ),
    ] = None,
    kind: Annotated[
        YtSearchType,
        typer.Option(
            "--type",
            help="Recent uploads, or channels whose own data matches.",
        ),
    ] = YtSearchType.VIDEO,
    pages: Annotated[
        int,
        typer.Option(min=1, help="Pages of 50 results per query, at most."),
    ] = 1,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Ask a query again though a run of it is still in date.",
        ),
    ] = False,
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit", min=1, help="Make at most this many requests."
        ),
    ] = None,
) -> None:
    """Search YouTube for channels to review, with your own queries.

    One query a line in a file or on stdin, or as arguments; blank lines
    and lines beginning with `#` are skipped. A video search asks for
    uploads of the last `youtube_answers_fresh_days` (30 by default), so
    every channel it finds publishes now; `--type channel` asks for
    channels whose own data matches. English relevance, 50 results a
    page, one page unless `--pages`. Only each result's channel id is
    read.

    A query asked within that window, for the same type, is skipped and
    costs nothing; `--force` asks it again, for videos since that run.
    Spends the search pool alone — 90 calls a day, outside the daily
    units — and `--limit` counts requests. Prints counts; then `itgraph yt
    search-candidates` ranks what was found. Never scheduled.
    """
    from itgraph.db.models import YtCommand, YtQuotaBucket
    from itgraph.db.session import Database
    from itgraph.db.yt_quota import check_not_exhausted
    from itgraph.derive.yt_search import read_queries
    from itgraph.yt.client import youtube
    from itgraph.yt.search_pass import run_searches

    if bool(queries) == bool(from_file):
        raise typer.BadParameter(
            "give queries or --from-file, not both and not neither"
        )
    asked = read_queries(
        _read_input(from_file).splitlines()
        if from_file is not None
        else queries or []
    )
    if not asked:
        typer.echo("Nothing to search.")
        return

    async def run() -> None:
        database = Database()
        try:
            await check_not_exhausted(database, bucket=YtQuotaBucket.SEARCH)
            async with youtube(
                database, YtCommand.SEARCH, limit=limit
            ) as client:
                summary = await run_searches(
                    client, database, asked, kind, pages=pages, force=force
                )
        finally:
            await database.dispose()

        typer.echo(summary.line())
        if summary.limited is not None:
            typer.echo(str(summary.limited))
        if summary.stopped is not None:
            typer.secho(str(summary.stopped), fg=typer.colors.RED, err=True)
            raise typer.Exit(1)

    _run_yt(run())


@yt_app.command("search-candidates")
def yt_search_candidates(
    top: Annotated[
        int,
        typer.Option(min=1, help="Rows shown, and records --add creates."),
    ] = 100,
    add: Annotated[
        bool,
        typer.Option(
            "--add",
            help="Create the shown channels as candidates for review.",
        ),
    ] = False,
) -> None:
    """Channels your searches found, in YouTube's order, query by query.

    Worked out from the search results in date — the last
    `youtube_answers_fresh_days` — and nothing worked out is stored: each run's channels without a record,
    in any status, taken in turn — every run's first result, then every
    run's second — so no query crowds out the others. No count orders
    them. Shows channel ids and your queries, no other data read from
    YouTube. Makes no request and needs no key.

    With `--add`, the shown channels become candidates with discovery
    source `search`; `itgraph yt refresh` fetches their data, then
    `itgraph yt review-export` as usual.
    """
    from itgraph.db.models import YtDiscoverySource
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import create_channels, inventory_ids
    from itgraph.db.yt_search import runs_in_date
    from itgraph.derive.yt_search import Run, RunLine, ranking, report

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                runs = await runs_in_date(session)
                inventory = await inventory_ids(session)
            ranked = ranking(
                [Run(query=run.query, channels=run.channels) for run in runs],
                inventory,
            )
            lines = [
                RunLine(
                    query=run.query,
                    kind=run.kind.value,
                    asked=f"{run.asked_at:%Y-%m-%d %H:%M}",
                    results=run.results,
                    new=len(set(run.channels) - inventory),
                )
                for run in runs
            ]
            for line in report(lines, ranked, top=top):
                typer.echo(line)
            if not add:
                return
            async with database.session() as session:
                created = await create_channels(
                    session,
                    [row.channel_id for row in ranked[:top]],
                    discovered_via=YtDiscoverySource.SEARCH,
                )
        finally:
            await database.dispose()

        _say_added(created)

    _run_yt(run())


@yt_app.command("add")
def yt_add(
    entries: Annotated[
        list[str] | None,
        typer.Argument(
            metavar="[CHANNEL]...",
            help="@handle, handle, a channel link, or a UC… id.",
        ),
    ] = None,
    from_file: Annotated[
        str | None,
        typer.Option(
            "--from-file",
            metavar="PATH|-",
            help="Read channels from a file, one per line; - for stdin.",
        ),
    ] = None,
    limit: Annotated[
        int | None,
        typer.Option(
            "--limit", min=1, help="Make at most this many requests."
        ),
    ] = None,
    failures: Annotated[
        str | None,
        typer.Option(
            "--failures",
            metavar="PATH|-",
            help="Write the channels not found, as the next run's input; "
            "- for stdout.",
        ),
    ] = None,
) -> None:
    """Add YouTube channels to the inventory, resolving each through the API.

    Every entry becomes a channel id before a record exists; one YouTube
    returns nothing for creates nothing. Forms the API cannot look up — a
    /c/ link, a bare youtube.com/NAME, a video — are refused, all of them
    at once, before anything is spent.

    An entry the inventory already answers costs no request, so the same
    input continues a run that stopped. Ids go fifty to a unit, handles one
    each; `--limit` counts requests. Records are created unreviewed: review
    them with `itgraph yt review-export` once you have seen what each entry
    resolved to.

    With `--failures -` the failures go to stdout and the report to
    stderr, so the two can be separated over SSH.
    """
    from itgraph.db.models import YtCommand
    from itgraph.db.session import Database
    from itgraph.db.yt_quota import check_not_exhausted
    from itgraph.yt.add import add_channels
    from itgraph.yt.client import youtube
    from itgraph.yt_entries import EntryError, parse_entries, read_entries

    if bool(entries) == bool(from_file):
        raise typer.BadParameter(
            "give channels or --from-file, not both and not neither"
        )

    try:
        parsed = (
            read_entries(_read_input(from_file))
            if from_file is not None
            else parse_entries(entries or [])
        )
    except EntryError as exc:
        raise typer.BadParameter(str(exc)) from exc
    if not parsed:
        typer.echo("Nothing to add.")
        return

    # The report goes wherever the failures do not.
    report_to_stderr = failures == "-"

    def say(line: str) -> None:
        typer.echo(line, err=report_to_stderr)

    async def run() -> None:
        database = Database()
        try:
            await check_not_exhausted(database)
            async with youtube(database, YtCommand.ADD, limit=limit) as client:
                summary = await add_channels(client, database, parsed)
        finally:
            await database.dispose()

        say(summary.line())
        for entry, resource in summary.added:
            snippet = resource.get("snippet", {})
            say(
                f"  + {resource['id']}  {snippet.get('customUrl', '-')}  "
                f"{snippet.get('title', '-')}"
            )
        for entry, first in summary.same:
            say(
                f"  = {entry.where} {entry.text!r}: same channel as "
                f"{first.where} {first.text!r}"
            )
        for entry in summary.not_found:
            say(f"  ? {entry.where} {entry.text!r}: not found")
        if summary.unreached:
            say(f"{len(summary.unreached)} not reached")

        lost = summary.failures()
        if failures is not None and lost:
            text = "".join(
                f"{entry.text}  # {reason}\n" for entry, reason in lost
            )
            if failures == "-":
                typer.echo(text, nl=False)
            else:
                Path(failures).write_text(text, encoding="utf-8")
                say(f"failures written to {failures}")

        if summary.limited is not None:
            say(str(summary.limited))
        if summary.stopped is not None:
            typer.secho(str(summary.stopped), fg=typer.colors.RED, err=True)
            raise typer.Exit(1)

    _run_yt(run())


@yt_app.command("review-export")
def yt_review_export(
    status: Annotated[
        ChannelStatus | None,
        typer.Option(
            "--status",
            help="Export channels with this status instead of the "
            "unreviewed ones.",
        ),
    ] = None,
) -> None:
    """Write a review file: the channels awaiting review, one per line.

    Tab-separated, for a text editor: decision, kind, lang, reason and
    note to fill in, then the handle, title, subscribers and a link to
    look at. Makes no request. Delete the file once applied, and never
    commit it.

    From the operator's machine:
    `scripts/on-host.sh yt review-export > ~/itgraph-review/batch.review.tsv`
    """
    from itgraph.db.models import YtDiscoverySource
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import list_channels
    from itgraph.db.yt_search import first_queries
    from itgraph.yt_review import export_row, render_review

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                listed = await list_channels(
                    session, status=status, unreviewed=status is None
                )
                queries = await first_queries(session)
        finally:
            await database.dispose()

        text = render_review(
            (
                export_row(
                    item.channel,
                    item.payload,
                    query=(
                        queries.get(item.channel.channel_id)
                        if item.channel.discovered_via
                        is YtDiscoverySource.SEARCH
                        else None
                    ),
                )
                for item in listed
            ),
            exported_at=datetime.now(UTC),
        )
        typer.echo(text, nl=False)
        typer.echo(f"{len(listed)} channels exported", err=True)

    _run_yt(run())


@yt_app.command("review-apply")
def yt_review_apply(
    source: Annotated[
        str,
        typer.Argument(
            metavar="PATH|-", help="The edited review file; - for stdin."
        ),
    ],
) -> None:
    """Apply an edited review file, all of it or none of it.

    Every mistake — a seed without a kind or a language, a rejection
    without a reason, a misspelt value, an unknown channel, a channel
    listed twice — is reported at once with its line number, and nothing
    is written while any is left. A row left blank is skipped. A channel
    whose review changed after the file was exported is a conflict and is
    not written; change a decision already made with `itgraph yt mark`.
    Applying the same file twice changes nothing. Makes no request.
    """
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import apply_review
    from itgraph.yt_review import parse_review

    text = _read_input(source)

    async def run() -> None:
        parsed = parse_review(text)
        database = Database()
        try:
            async with database.session() as session:
                summary = await apply_review(session, parsed)
        finally:
            await database.dispose()

        typer.echo(summary.line())
        for decision in summary.conflicts:
            typer.echo(
                f"  ! {decision.where} {decision.channel_id}: reviewed since "
                "the export — not written; use `itgraph yt mark` to change it"
            )

    _run_yt(run())


@yt_app.command("mark")
def yt_mark(
    channel_ref: Annotated[
        str,
        typer.Argument(metavar="CHANNEL", help="UC… id or @handle."),
    ],
    seed: Annotated[
        bool, typer.Option("--seed", help="In scope: collect from it.")
    ] = False,
    maybe: Annotated[
        bool, typer.Option("--maybe", help="Undecided; look again later.")
    ] = False,
    reject: Annotated[
        bool, typer.Option("--reject", help="Out of scope.")
    ] = False,
    kind: Annotated[
        YtChannelKind | None,
        typer.Option(
            "--kind", help="What the channel is. Required with --seed."
        ),
    ] = None,
    lang: Annotated[
        YtLang | None,
        typer.Option("--lang", help="Its language. Required with --seed."),
    ] = None,
    reason: Annotated[
        YtRejectReason | None,
        typer.Option("--reason", help="Required with --reject."),
    ] = None,
    note: Annotated[
        str | None,
        typer.Option(
            "--note", help="Free text beside the kind or the reason."
        ),
    ] = None,
) -> None:
    """Record one review decision, replacing any made before.

    The way to change a decision already made: a review file never
    overwrites a decision it did not see. A kind, language or note left
    out keeps its current value; a rejection without --note has none.
    Makes no request.
    """
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import Review, mark_channel

    if sum((seed, maybe, reject)) != 1:
        raise typer.BadParameter(
            "give exactly one of --seed, --maybe, --reject"
        )
    if seed and (kind is None or lang is None):
        raise typer.BadParameter("--seed needs --kind and --lang")
    if reject and reason is None:
        raise typer.BadParameter("--reject needs --reason")
    if reason is not None and not reject:
        raise typer.BadParameter("--reason only goes with --reject")

    if seed:
        status = ChannelStatus.SEED
    elif maybe:
        status = ChannelStatus.MAYBE
    else:
        status = ChannelStatus.REJECTED
    review = Review(
        status=status, kind=kind, lang=lang, reason=reason, note=note
    )

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                channel = await mark_channel(session, channel_ref, review)
                typer.echo(f"{channel.channel_id} -> {channel.status.value}")
        finally:
            await database.dispose()

    _run_yt(run())


def _yt_row(channel: YtChannel, payload: Mapping[str, Any] | None) -> str:
    """One inventory line: id, handle, title, status, kind, language."""
    if payload is not None:
        snippet = payload.get("snippet") or {}
        handle = str(snippet.get("customUrl") or "-")
        title = str(snippet.get("title") or "-")[:40]
    else:
        # Said, not left blank: an empty title reads as a channel without
        # one, and these have one YouTube may no longer be asked about.
        handle = "(gone)" if channel.gone_at is not None else "(not fetched)"
        title = "-"
    kind = channel.kind.value if channel.kind else "-"
    lang = channel.lang.value if channel.lang else "-"
    return (
        f"{channel.channel_id:<25} {handle:<24} {title:<42} "
        f"{channel.status.value:<10} {kind:<10} {lang}"
    )


@yt_app.command("channels")
def yt_channels(
    status: Annotated[
        ChannelStatus | None,
        typer.Option("--status", help="Show only this status."),
    ] = None,
) -> None:
    """List the YouTube inventory, or summarise review progress.

    Without a filter, the counts come first: per status, seeds per
    language, and how many channels have data, have none fetched yet, or
    are no longer returned by YouTube. Makes no request.
    """
    from itgraph.db.session import Database
    from itgraph.db.yt_channels import inventory_summary, list_channels

    async def run() -> None:
        database = Database()
        try:
            async with database.session() as session:
                if status is None:
                    summary = await inventory_summary(session)
                    for name, total in summary.by_status.items():
                        typer.echo(f"{name.value:<10} {total}")
                    seeds = ", ".join(
                        f"{lang.value} {total}"
                        for lang, total in summary.seeds_by_lang.items()
                    )
                    typer.echo(f"{'seeds':<10} {seeds}")
                    typer.echo(
                        f"{'data':<10} current {summary.current}, not "
                        f"fetched {summary.unfetched}, gone {summary.gone}"
                    )
                    typer.echo("")
                for item in await list_channels(session, status=status):
                    typer.echo(_yt_row(item.channel, item.payload))
        finally:
            await database.dispose()

    _run_yt(run())


# --- YouTube affiliation ------------------------------------------------
#
# The YouTube half of `affiliates`'s review list, over the YouTube signals:
# printed the way Telegram's is — both sides, their statuses, the
# per-signal evidence — with corroborated groups as blocks carrying the
# ready `itgraph family` line. A family of twenty-eight channels is three
# hundred and seventy-eight pairs and one decision.


def _yt_side(title: str | None, handle: str | None, channel_id: str) -> str:
    """One half of a candidate pair, as much of it as fits.

    The handle where the stored payload carries one, the UC… id
    otherwise — a channel whose payload is gone is still nameable, and
    printing its id is what keeps the row reviewable.
    """
    name = f"@{handle}" if handle else channel_id
    return f"{name} {(title or '-')[:28]}"


def _yt_evidence(row: YtCandidateRow) -> str:
    """Why this pair was proposed, in one column per signal that fired.

    The same reason as Telegram's: the score alone is not reviewable,
    and the answer to "do these two share an owner" depends entirely on
    which signal said so.
    """
    parts = []
    if row.ref_direction is not None:
        parts.append(f"ref:{row.ref_direction}")
    if row.shared_token is not None:
        # The name the token sat in, where the run that measured the pair
        # said so; a pair measured before it was said keeps its old form.
        field = f"{row.shared_token_field}:" if row.shared_token_field else ""
        parts.append(
            f"token:{field}{row.shared_token}/{row.shared_token_channels}"
        )
    if row.corroborated_token is not None:
        parts.append(
            f"group:{row.corroborated_token}/{row.corroborated_token_channels}"
        )
    return "  ".join(parts)


def _yt_candidate_row(row: YtCandidateRow) -> str:
    """One pair on one line: both sides, their statuses, and the why."""
    return (
        f"{row.score:>6.3f}  "
        f"{_yt_side(row.title_a, row.handle_a, row.channel_a):<40}"
        f"{row.status_a.value:<10} "
        f"{_yt_side(row.title_b, row.handle_b, row.channel_b):<40}"
        f"{row.status_b.value:<10} {_yt_evidence(row)}"
    )


def _yt_confirm_line(members: Sequence[str]) -> list[str]:
    """The confirmation, ready to run — wrapped the way a shell reads it.

    Retyping twenty-eight handles is where a decision of this shape gets
    made wrong, and one unwrapped line of them is longer than any
    terminal an operator reads it on. The backslashes keep the wrapped
    command one command, so it is pastable as it stands.
    """
    words = [
        "itgraph",
        "family",
        *(_spelled(AffiliationSource.YT, member) for member in members),
    ]
    wrapped: list[list[str]] = [[]]
    for word in words:
        line = wrapped[-1]
        if line and len(" ".join([*line, word])) > 76:
            wrapped.append([word])
        else:
            line.append(word)
    return [
        "  " + " ".join(line) + (" \\" if index + 1 < len(wrapped) else "")
        for index, line in enumerate(wrapped)
    ]


def _yt_candidate_lines(summary: YtDetectionSummary) -> list[str]:
    """The review list, with the pairs one token proposed kept together.

    A corroborated group is one decision, so its pairs print as a block
    rather than scattered down a list ordered by score. The block sits
    where its highest-scoring pair sits, so nothing outranks it that did
    not outrank that pair.

    Grouping is presentation only. `--limit` still bounds *pairs*, which
    is why a truncated block says how many of its own are missing rather
    than quietly showing part of an organisation as if it were the whole
    one.
    """
    lines: list[str] = []
    emitted: set[str] = set()
    for row in summary.rows:
        token = row.corroborated_token
        if token is None:
            lines.append(_yt_candidate_row(row))
            continue
        if token in emitted:
            # Pulled up into the block at its first appearance.
            continue
        emitted.add(token)
        group = summary.groups[token]
        shown = [
            other
            for other in summary.rows
            if other.corroborated_token == token
        ]
        # "2 of 4 channels" where a filter has narrowed the group, so a
        # heading beside evidence reading `group:…/4` cannot look like a
        # miscount. Bare when nothing was narrowed.
        channels = (
            f"{len(group.members)} channels"
            if len(group.members) == group.carriers
            else f"{len(group.members)} of {group.carriers} channels"
        )
        pairs = "pair" if group.pairs == 1 else "pairs"
        head = f"token {group.token} — {channels}, {group.pairs} {pairs}"
        hidden = group.pairs - len(shown)
        if hidden:
            head += f", {hidden} not shown"
        lines.append(head)
        lines.extend(f"  {_yt_candidate_row(other)}" for other in shown)
        lines.extend(_yt_confirm_line(group.members))
    return lines


@app.command()
def embed(
    fetch: Annotated[
        str | None,
        typer.Option(
            "--fetch",
            help=(
                "By hand: embed one stored video's texts and track now, and "
                "nothing else."
            ),
        ),
    ] = None,
) -> None:
    """Embed the texts that are missing or stale, and nothing else.

    One vector per stored text — Telegram post texts, YouTube titles
    with descriptions — under the model the image carries, in batches,
    one commit each: the first run on a database is the backfill, an
    interrupted one is resumed by the next, and a model change re-embeds
    everything with no special mode. A YouTube text whose refreshed
    title or description changed is re-embedded; an unchanged one is
    left alone. A video's subtitles are embedded as chunks of its
    searchable track — the English one where one is stored, otherwise
    the Russian one — and chunked again when that track is replaced by
    a better one, when the English one arrives or when the model
    changes. A video's summary is embedded whole — its text, and the
    Russian text beside it where one is stored — and again when the
    summary is replaced or the model changes. Makes no network
    request of any kind and takes no session
    lease. Runs nightly on the host.

    Before the first batch, the run labels every Telegram channel with
    the language its stored post texts give it — Russian where at least
    half of the texts that have text hold Cyrillic, English otherwise —
    which `itgraph search` ranks within and the topic radar reads.
    `--fetch` labels nothing.

    With --fetch and a YouTube link or video id, only that stored
    video's missing or stale vectors are written: its title and
    description, its stored summary whole — its text, and the Russian
    text beside it where one is stored — and the chunks of its stored
    track.
    No other row of the corpus is read, and a video that is not stored is
    refused before anything is embedded.
    """
    from itgraph.config import settings
    from itgraph.db.embed import embed_video, run_embed
    from itgraph.db.session import Database
    from itgraph.db.yt_videos import YtVideoLookupError
    from itgraph.embed.model import EmbeddingModel

    to_fetch: str | None = None
    if fetch is not None:
        kind, to_fetch, _ = _parse_ref(fetch)
        if kind != "youtube":
            raise typer.BadParameter(
                "--fetch names a video: give its YouTube link or id"
            )

    async def run() -> None:
        model = EmbeddingModel.load(settings.embed_model_dir)
        database = Database()
        try:
            if to_fetch is not None:
                summary = await embed_video(database, model, video_id=to_fetch)
            else:
                summary = await run_embed(database, model)
        finally:
            await database.dispose()
        typer.echo(summary.line())

    if to_fetch is None:
        _run(run())
        return
    try:
        _run(run())
    except typer.Exit:
        raise
    except YtVideoLookupError as exc:
        typer.secho(str(exc), fg=typer.colors.RED, err=True)
        raise typer.Exit(1) from exc


def _day(value: str | None, option: str) -> date | None:
    """`--start` or `--end` as a day, or ``None`` where it is not given.

    A date or a moment, ISO 8601, read as `_moment` reads one and taken
    as the UTC day it falls in. A moment naming no zone of its own is
    UTC's: the day is UTC's, and one read in the process's zone would be
    another day for the same command run from another machine.
    """
    if value is None:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise typer.BadParameter(
            f"{option} is not a date or a moment, ISO 8601: {value}"
        ) from None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).date()


def _opened(day: date | None) -> datetime | None:
    """A day's first moment, UTC; ``None`` where that end is open."""
    return (
        None
        if day is None
        else datetime(day.year, day.month, day.day, tzinfo=UTC)
    )


# How a line names a language a search was asked for.
_IN_WORDS = {Lang.EN: "English", Lang.RU: "Russian"}


def _nothing_embedded(
    first: date | None, last: date | None, lang: Lang = Lang.ALL
) -> str:
    """The line for days that hold nothing embedded: which days, and the
    language where one was asked for."""
    in_language = "" if lang is Lang.ALL else f" in {_IN_WORDS[lang]}"
    if first is None and last is None:
        return f"nothing embedded{in_language}"
    if first is None:
        return f"nothing embedded{in_language} up to {last}"
    if last is None:
        return f"nothing embedded{in_language} from {first}"
    if first == last:
        return f"nothing embedded{in_language} on {first}"
    return f"nothing embedded{in_language} between {first} and {last}"


@app.command()
def search(
    query: Annotated[
        str, typer.Argument(help="What the texts should be about.")
    ],
    top: Annotated[
        int, typer.Option(min=1, help="How many results to print.")
    ] = 20,
    source: Annotated[
        Source,
        typer.Option(help="Where to look: Telegram, YouTube, or both."),
    ] = Source.ALL,
    days: Annotated[
        int | None,
        typer.Option(
            "-d",
            "--days",
            min=0,
            help=(
                "Search within today and this many days before it, by UTC "
                "date: 0 is today alone."
            ),
        ),
    ] = None,
    start: Annotated[
        str | None,
        typer.Option(
            help=(
                "The first day to search within, by UTC date: a date or a "
                "moment, ISO 8601, taken as the day it falls in."
            ),
        ),
    ] = None,
    end: Annotated[
        str | None,
        typer.Option(
            help="The last day to search within, inclusive: as --start."
        ),
    ] = None,
    lang: Annotated[
        Lang,
        typer.Option(
            help=(
                "The language of the channels to look in: English, "
                "Russian, or every channel's."
            ),
        ),
    ] = Lang.ALL,
    now: NowOption = None,
) -> None:
    """Find posts and videos by what they are about, not by their words.

    The query is embedded with the model the image carries, the texts of
    the sources asked for are ranked together by cosine — Telegram posts;
    YouTube videos by their title and description, by its summary,
    by the Russian text beside it or by a chunk of its subtitles —
    and the best matches print with their channel, date and a link: a
    Russian query finds English texts and the other way round. A video
    is listed once, by the best of its four vectors; found by a chunk
    of its subtitles, its line carries
    the chunk's time in the video and its link opens the video there. Says so and exits cleanly
    when nothing has been embedded yet. Reaches nothing beyond the
    database; run it through the console.

    Given days, only the texts published within them are ranked: today
    and the days before it with `--days`, or a first day and a last day
    with `--start` and `--end`, either of them optional. A day is UTC's —
    the date a line prints — and is given as a date or as a moment, taken
    as the day it falls in. Days that hold nothing embedded are named,
    and the command exits cleanly.

    Given a language, only the texts of the channels of that language
    are ranked: on Telegram a channel's language is worked out from its
    post texts — Russian where at least half of them hold Cyrillic — and
    on YouTube it is the label of its review. A video is found by
    whichever of its vectors ranks, whatever language that vector was
    made from. The language goes with the sources and with the days, and
    a language with nothing embedded in it is named as the days are.
    """
    if days is not None and (start is not None or end is not None):
        raise typer.BadParameter(
            "--days goes without --start and --end: it already names the "
            "first and the last day"
        )
    first: date | None
    last: date | None
    if days is not None:
        today = (_moment(now) or datetime.now(UTC)).astimezone(UTC).date()
        first, last = today - timedelta(days=days), today
    else:
        first, last = _day(start, "--start"), _day(end, "--end")
        if first is not None and last is not None and last < first:
            raise typer.BadParameter(f"--end {last} is before --start {first}")
    # The days as instants: a day opens at midnight UTC and ends at the
    # next day's.
    since = _opened(first)
    until = _opened(None if last is None else last + timedelta(days=1))

    from itgraph.config import settings
    from itgraph.db.session import Database
    from itgraph.embed.model import EmbeddingModel
    from itgraph.embed.search import search as run_search

    async def run() -> None:
        model = EmbeddingModel.load(settings.embed_model_dir)
        database = Database()
        try:
            hits = await run_search(
                database,
                model,
                query,
                top=top,
                source=source,
                since=since,
                until=until,
                lang=lang,
            )
        finally:
            await database.dispose()
        if not hits:
            # With neither days nor a language, an empty answer says no
            # text has been embedded; with either, it names what was asked.
            typer.echo(
                "nothing to search yet: no text has been embedded by the "
                "configured model"
                if lang is Lang.ALL and since is None and until is None
                else _nothing_embedded(first, last, lang)
            )
            return
        for place, hit in enumerate(hits, start=1):
            # A fragment's time follows its platform; nothing does for a
            # post, or for a video found by its title.
            where = f" {hit.at}" if hit.at else ""
            typer.echo(
                f"{place:>3}  {hit.score:.3f}  {hit.platform}{where}  "
                f"{hit.date}  {hit.channel}"
            )
            typer.echo(f"        {hit.body_head}")
            typer.echo(f"        {hit.link}")

    _run(run())
