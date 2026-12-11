"""The reader of the links a channel's page lists: one bounded run.

A run asks for the page of each channel that is due — one request a
channel, through the engine and the exit the subtitles pass uses — and
keeps what the page listed. Each reading is committed before the reader
goes on. Four things stop it before the list is done:

- the limit, or the month's budget of the exit spent — complete, and what
  is left stays due;
- a failure that is not YouTube's answer, or a page that is not the
  channel's — failed, the channel still due and nothing marked by it but
  a count of the runs that ended so on its page; the third shelves it,
  out of the due and counted in every run's line until a person deletes
  its row;
- a halt — YouTube's bot check, a 429, a 403, or pages in a row that
  YouTube would not serve — recorded where the pass records its own, and
  no later run of either reader makes a request until
  ``itgraph yt subtitles --resume``.

A refusal — a page YouTube will not serve, a channel gone — is recorded
with YouTube's reason and the run reads on.

Nothing else of a run is recorded among the pass's runs: a row of its
own there would be read by the exporter as the pass's. The bytes its
readings transfer are the exit's budget, stored with each reading. The
line a run prints counts what the pages named and names no channel; its
logs carry ids and counts alone.
"""

import asyncio
import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from itgraph.config import settings
from itgraph.db.models import YtSubtitleRunOutcome
from itgraph.db.session import Database
from itgraph.db.yt_channel_links import (
    TelegramInventory,
    count_failure,
    due_channels,
    store_links,
    store_refusal,
    stored_descriptions,
    telegram_inventory,
)
from itgraph.db.yt_subtitles import (
    bytes_in_last_month,
    open_halt,
    record_run,
)
from itgraph.derive.tg_references import (
    Reference,
    extract_text_links,
    parse_tme_link,
    telegram_segments,
)
from itgraph.yt import subtitles
from itgraph.yt.backfill import Clock
from itgraph.yt.client import Sleep
from itgraph.yt.subtitles import (
    REFUSING_CHANNELS,
    BotCheck,
    Failure,
    Halt,
    NoRoute,
    Refusal,
    SubtitlesError,
)

__all__ = [
    "LinksSummary",
    "ReadingCounts",
    "counts_of",
    "parse_page",
    "read_page",
    "run_channel_links",
]

logger = logging.getLogger(__name__)

# A page past this is not read as a channel's page. The one measured was
# under 2 MB.
PAGE_BYTES = 16 * 1024 * 1024

# How much of an error is kept with a halt.
ERROR_CHARS = 200

# What a halt met by the reader says in the record of the pass: the
# newest row of `yt_subtitle_runs` then says which of the two readers
# met it.
PREFIX = "channel links: "

# Where the page's initial data begins, and the key an entry of the list
# is found by wherever it sits on the page.
_INITIAL = re.compile(r"ytInitialData\s*=\s*")
_LINK = "channelExternalLinkViewModel"


class RefusedPages(Halt):
    """Channel pages in a row that YouTube would not serve, each of another
    channel: for the reader what ``RefusedChannels`` is for the pass."""

    def __init__(self, channel_ids: Sequence[str], channels: int) -> None:
        super().__init__(
            f"pages of {channels} channels in a row would not be served "
            f"({', '.join(channel_ids)}): the route or the page may have changed"
        )


def _now() -> datetime:
    return datetime.now(UTC)


def page_address(channel_id: str) -> str:
    """Where a channel's «about» view, the one that lists its links, is
    asked for."""
    return f"https://www.youtube.com/channel/{channel_id}/about?hl=en"


def _status_in(error: BaseException) -> int | None:
    """The HTTP status the engine's wrappers carry, where one does: the
    status sits on the network error an extractor error keeps as its
    cause."""
    seen = 0
    wrapped: BaseException | None = error
    while wrapped is not None and seen < 10:
        status = getattr(wrapped, "status", None)
        if isinstance(status, int):
            return status
        info = getattr(wrapped, "exc_info", None)
        wrapped = info[1] if info and info[0] else None
        seen += 1
    return None


def _classified(error: BaseException, channel_id: str) -> SubtitlesError:
    """What an error from the engine is, by the pass's reading of one —
    and a 404 a refusal besides, read by its status: a channel that is
    gone is a page YouTube will not serve."""
    said = subtitles.classify(error, channel_id)
    if isinstance(said, Failure) and _status_in(error) == 404:
        return Refusal("YouTube answered 404")
    return said


def read_page(engine: Any, channel_id: str) -> str:
    """The channel's page, in one request.

    Blocking: the engine is, and the reader calls this in a thread. The
    extractor is initialized first, as the engine initializes one that
    ``extract_info`` is about to use — there it sets itself the consent
    and preference cookies, without which the address answers the
    consent interstitial. Whatever the engine raises is classified, and
    YouTube's bot check, which comes as a page, is read as the pass reads
    the engine's error for one. Nothing is retried here, and nothing
    raised names the channel: the run does.
    """
    extractor = engine.get_info_extractor("YoutubeTab")
    extractor.initialize()
    try:
        html: str = extractor._download_webpage(
            page_address(channel_id), channel_id
        )
    except Exception as error:
        raise _classified(error, channel_id) from error
    if subtitles.BOT_CHECK in html or subtitles.ENGINE_BLOCKED in html:
        raise BotCheck(subtitles.BOT_CHECK)
    return html


def parse_page(html: str, channel_id: str) -> list[dict[str, str]]:
    """The links the channel's page lists, each with its title and its
    address as the page gave them — without a scheme — in the page's
    order.

    The page counts as the channel's only where its initial data names
    that channel's id. A page YouTube answers for a channel that is not
    there — an alert, and no channel — is a ``Refusal`` carrying the
    alert's text. Anything else the address answers — the consent wall,
    another channel's page, a body with no initial data — is a
    ``Failure``, and nothing of it is stored.
    """
    found = _INITIAL.search(html)
    if found is None:
        raise Failure("the page carries no initial data")
    try:
        data, _ = json.JSONDecoder().raw_decode(html[found.end() :])
    except ValueError as error:
        raise Failure("the page's data cannot be read") from error
    metadata = data.get("metadata") if isinstance(data, dict) else None
    said = (
        metadata.get("channelMetadataRenderer")
        if isinstance(metadata, dict)
        else None
    )
    if isinstance(said, dict) and said.get("externalId") == channel_id:
        return _links_in(data)
    alert = _alert_in(data)
    if alert is not None:
        raise Refusal(alert)
    raise Failure("the page is not the channel's")


def _alert_in(data: Any) -> str | None:
    """The text of the error alert a page carries, where it carries one:
    what YouTube says of a channel that is not there — an alert, and no
    channel of the id asked for."""
    alerts = data.get("alerts") if isinstance(data, dict) else None
    if not isinstance(alerts, list):
        return None
    for item in alerts:
        renderer = (
            item.get("alertRenderer") if isinstance(item, dict) else None
        )
        if not isinstance(renderer, dict) or renderer.get("type") != "ERROR":
            continue
        text = renderer.get("text")
        simple = text.get("simpleText") if isinstance(text, dict) else None
        if isinstance(simple, str) and simple:
            return simple[: subtitles.REASON_CHARS]
    return None


def _links_in(data: Any) -> list[dict[str, str]]:
    """Every entry of the list in the page's order, found by its key
    wherever it sits."""
    links: list[dict[str, str]] = []
    pending = [data]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            entry = node.get(_LINK)
            if isinstance(entry, dict):
                link = _link_of(entry)
                if link is not None:
                    links.append(link)
            pending.extend(node[key] for key in reversed(node))
        elif isinstance(node, list):
            pending.extend(reversed(node))
    return links


def _link_of(entry: Mapping[str, Any]) -> dict[str, str] | None:
    """An entry as it is kept — its title and its address — or ``None``
    where the page gave neither as text."""
    title = entry.get("title")
    address = entry.get("link")
    if not (isinstance(title, dict) and isinstance(address, dict)):
        return None
    name = title.get("content")
    target = address.get("content")
    if not (isinstance(name, str) and isinstance(target, str)):
        return None
    return {"title": name, "address": target}


@dataclass(frozen=True, slots=True)
class ReadingCounts:
    """What one reading's links say, each true or false: the counts of a
    run's line are how many of its readings say each.

    ``known`` — a link names a channel of the Telegram inventory.
    ``new`` — of those, one the channel's own stored description does not
    name. ``unknown`` — a link names a username the inventory does not
    hold. ``invites`` — a link is an invite to a chat, which names no
    channel.
    """

    linked: bool
    telegram: bool
    known: bool
    new: bool
    unknown: bool
    invites: bool


def _target(reference: Reference, inventory: TelegramInventory) -> int | None:
    """The channel of the inventory a reference names, by its id or by its
    username, as the description signal resolves one."""
    if reference.channel_id is not None:
        return (
            reference.channel_id
            if reference.channel_id in inventory.ids
            else None
        )
    if reference.username is None:
        return None
    return inventory.usernames.get(reference.username)


def counts_of(
    links: Sequence[Mapping[str, str]],
    *,
    inventory: TelegramInventory,
    description: str | None,
) -> ReadingCounts:
    """What a reading's links say, the page's addresses read as the
    description signal reads a link in a description. A channel with no
    stored description is one whose description names nothing."""
    named: set[int] = set()
    telegram = unknown = invites = False
    for link in links:
        segments = telegram_segments(link["address"])
        if segments is None:
            continue
        telegram = True
        if segments[0].startswith("+"):
            invites = True
            continue
        reference = parse_tme_link(link["address"])
        if reference is None:
            # A path Telegram reserves for an action, not a channel.
            continue
        target = _target(reference, inventory)
        if target is not None:
            named.add(target)
        elif reference.username is not None:
            unknown = True
    described: set[int] = set()
    if description:
        described = {
            target
            for reference in extract_text_links(description)
            if (target := _target(reference, inventory)) is not None
        }
    return ReadingCounts(
        linked=bool(links),
        telegram=telegram,
        known=bool(named),
        new=bool(named - described),
        unknown=unknown,
        invites=invites,
    )


@dataclass(frozen=True, slots=True)
class Reading:
    """One channel's reading as the run got it: its links — none where the
    page lists none — what the page cost, and whether YouTube refused it."""

    links: Sequence[Mapping[str, str]]
    bytes: int
    refused: bool = False


@dataclass(slots=True)
class LinksSummary:
    """What one run did, how it ended, and what else there is to say.

    ``shelved`` is how many channels stand shelved as the run ends, the
    one it shelved included. ``stored_bytes`` is what the run's readings
    hold; the rest of what it transferred is what a halted run's record
    keeps, the answer that ended it.
    """

    due: int = 0
    read: int = 0
    linked: int = 0
    telegram: int = 0
    known: int = 0
    new: int = 0
    unknown: int = 0
    invites: int = 0
    shelved: int = 0
    stored_bytes: int = 0
    spent: subtitles.Spent | None = None
    outcome: YtSubtitleRunOutcome = YtSubtitleRunOutcome.COMPLETE
    error: str | None = None
    note: str | None = None

    @property
    def requests(self) -> int:
        return self.spent.requests if self.spent else 0

    @property
    def bytes(self) -> int:
        return self.spent.bytes if self.spent else 0

    def line(self) -> str:
        line = (
            f"due {self.due}, read {self.read}, linked {self.linked}, "
            f"telegram {self.telegram}, known {self.known}, new {self.new}, "
            f"unknown {self.unknown}, invites {self.invites}, "
            f"shelved {self.shelved}, "
            f"requests {self.requests}, bytes {self.bytes}, "
            f"{self.outcome.value}"
        )
        if self.note:
            line += f"; {self.note}"
        return line


async def _read_channel(
    database: Database,
    channel_id: str,
    *,
    engine: Any,
    spent: subtitles.Spent,
    clock: Clock,
) -> Reading:
    """One channel's reading, committed before the reader goes on.

    A refusal is recorded with YouTube's reason and returned as refused.
    Everything else the engine or the page ended with is raised as it
    came, for the run to answer and to name the channel. A page past the
    ceiling is not read as the channel's.
    """
    before = spent.bytes
    try:
        html = await asyncio.to_thread(read_page, engine, channel_id)
        cost = spent.bytes - before
        if cost > PAGE_BYTES:
            raise Failure("the page is past 16 MiB")
        links = parse_page(html, channel_id)
    except Refusal as refusal:
        cost = spent.bytes - before
        async with database.session() as session:
            await store_refusal(
                session,
                channel_id=channel_id,
                reason=refusal.reason,
                bytes=cost,
                at=clock(),
            )
        logger.debug("links of %s: refused", channel_id)
        return Reading((), cost, refused=True)
    async with database.session() as session:
        await store_links(
            session,
            channel_id=channel_id,
            links=links,
            bytes=cost,
            at=clock(),
        )
    logger.debug("links of %s: %d", channel_id, len(links))
    return Reading(links, cost)


async def _one_run(
    database: Database,
    summary: LinksSummary,
    *,
    limit: int,
    clock: Clock,
    sleep: Sleep,
) -> None:
    spent = summary.spent
    assert spent is not None
    started = clock()
    async with database.session() as session:
        halt = await open_halt(session)
    if halt is not None:
        summary.outcome = YtSubtitleRunOutcome.HALTED
        summary.error = (
            PREFIX
            + f"halted since {halt.finished_at.isoformat(timespec='seconds')}: "
            "not resumed"
        )
        return

    engine = subtitles.build_engine(logger, spent)
    try:
        async with database.session() as session:
            budget_spent = await bytes_in_last_month(session, now=started)
            due = await due_channels(session, limit=limit)
            summary.due, summary.shelved = due.total, due.shelved
            inventory = await telegram_inventory(session)
            descriptions = await stored_descriptions(
                session, channel_ids=due.channel_ids
            )
        # Each stays recorded with YouTube's reason, so a resumed run
        # moves past it; the third in a row is a page that has changed.
        refused: list[str] = []
        for position, channel_id in enumerate(due.channel_ids):
            if budget_spent + spent.bytes >= subtitles.budget_bytes():
                summary.note = "the month's budget is spent"
                break
            if position:
                # The gap before the next channel, as between any two
                # requests.
                await sleep(settings.youtube_subtitles_gap_seconds)
            try:
                reading = await _read_channel(
                    database,
                    channel_id,
                    engine=engine,
                    spent=spent,
                    clock=clock,
                )
            except Failure as error:
                # Counted for its channel, in a transaction of its own
                # before the run ends failed: a halt and a refusal are
                # YouTube's answer, and this is the reader's own not
                # reading. The third such end shelves the channel.
                async with database.session() as session:
                    shelved_now = await count_failure(
                        session,
                        channel_id=channel_id,
                        error=subtitles.scrub(str(error))[:ERROR_CHARS],
                        at=clock(),
                    )
                summary.shelved += int(shelved_now)
                raise Failure(f"{channel_id}: {error}") from error
            except SubtitlesError as error:
                raise type(error)(f"{channel_id}: {error}") from error
            summary.read += 1
            summary.stored_bytes += reading.bytes
            if reading.refused:
                refused.append(channel_id)
                if len(refused) >= REFUSING_CHANNELS:
                    raise RefusedPages(refused, REFUSING_CHANNELS)
                continue
            refused.clear()
            said = counts_of(
                reading.links,
                inventory=inventory,
                description=descriptions.get(channel_id),
            )
            summary.linked += int(said.linked)
            summary.telegram += int(said.telegram)
            summary.known += int(said.known)
            summary.new += int(said.new)
            summary.unknown += int(said.unknown)
            summary.invites += int(said.invites)
    finally:
        engine.close()


async def _record_halt(
    database: Database,
    summary: LinksSummary,
    *,
    started: datetime,
    finished: datetime,
) -> None:
    """The halt among the runs of the pass: what keeps every later run of
    either reader from the site, and what the exporter reads. No videos:
    the counts are the reader's, and its bytes are what its readings do
    not hold."""
    async with database.session() as session:
        await record_run(
            session,
            started_at=started,
            finished_at=finished,
            outcome=YtSubtitleRunOutcome.HALTED,
            videos_due=0,
            videos_read=0,
            found=0,
            none=0,
            unreadable=0,
            requests=summary.requests,
            bytes=summary.bytes - summary.stored_bytes,
            error=summary.error,
        )


async def run_channel_links(
    database: Database,
    *,
    limit: int,
    clock: Clock = _now,
    sleep: Sleep = asyncio.sleep,
) -> LinksSummary:
    """One run, under its limit — by its job, or by hand. Only a halt is
    recorded, among the runs of the subtitles pass.

    The open halt is read first: with one, the run says so and asks for
    nothing. Otherwise the channels due are read one at a time under the
    limit and the month's budget, the budget checked again before each
    page is asked for.

    ``NoRoute`` is raised and nothing recorded: with no proxy configured
    there is nothing to pace, and the command says so before any request.
    """
    started = clock()
    summary = LinksSummary(spent=subtitles.Spent())
    try:
        await _one_run(
            database, summary, limit=limit, clock=clock, sleep=sleep
        )
    except NoRoute:
        raise
    except Halt as error:
        summary.outcome = YtSubtitleRunOutcome.HALTED
        summary.error = PREFIX + subtitles.scrub(str(error))[:ERROR_CHARS]
        await _record_halt(
            database, summary, started=started, finished=clock()
        )
    except SubtitlesError as error:
        summary.outcome = YtSubtitleRunOutcome.FAILED
        summary.error = subtitles.scrub(str(error))[:ERROR_CHARS]

    logger.info("channel links run: %s", summary.line())
    if summary.error:
        logger.error("channel links run: %s", summary.error)
    return summary
