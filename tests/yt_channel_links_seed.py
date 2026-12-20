"""Synthetic channels for the channel-links tests, the fake engine and
the pages it answers with.

Every value is made up and looks it: channel ids are `UC` and
twenty-two characters of `fake…`, usernames and titles say they are
fakes, and the page under `tests/fixtures/` was written for the tests —
in the shape of a real one, holding nothing a real channel says.
"""

from datetime import UTC, datetime
from typing import Any

from conftest import FIXTURES
from ytfakes import channel_id, channel_resource

from itgraph.db.models import (
    ChannelStatus,
    DiscoverySource,
    YtChannel,
    YtChannelKind,
    YtDiscoverySource,
    YtLang,
    YtRawChannel,
    YtRawChannelLink,
    YtRejectReason,
)
from itgraph.db.session import Database
from itgraph.db.tg_channels import DiscoveredChannel, upsert_channels
from itgraph.yt import subtitles

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

# The page of channel 1, as the site would give it.
PAGE = (FIXTURES / "channel_about.html").read_text()

# What a page costs the fake engine: one request, and this many bytes.
PAGE_COST = 1900

# The links the saved page lists, as the reader keeps them: in the
# page's order, the address as the page gave it.
LINKS = [
    {"title": "Fake Notes (Telegram)", "address": "t.me/fake_notes"},
    {"title": "Fake Chat (Telegram)", "address": "t.me/+fakeinvite00000000aa"},
    {"title": "Fake Nobody (Telegram)", "address": "telegram.me/fake_nobody"},
    {
        "title": "Fake Hub on Habr",
        "address": "habr.com/ru/company/fake/blog",
    },
    {
        "title": "Fake Organisation on GitHub",
        "address": "github.com/fake-organisation",
    },
    {"title": "Fake Group on VK", "address": "vk.com/fake_group"},
    {
        "title": "Fake Channel on RuTube",
        "address": "rutube.ru/channel/12345678/",
    },
]

# What no real title, link or password is: written for the tests.
TITLE = "Fake Notes (Telegram)"
LINK = "telegram.me/fake_nobody"


def page(number: int) -> str:
    """The saved page, as the page of the channel of the number given."""
    return PAGE.replace(channel_id(1), channel_id(number))


def blank(channel: str) -> str:
    """A page of the channel that is the channel's and lists nothing."""
    return (
        "<script>var ytInitialData = "
        '{"metadata": {"channelMetadataRenderer": '
        f'{{"externalId": "{channel}"}}}}}};</script>'
    )


def listing(channel: str, *addresses: str) -> str:
    """A page of the channel that lists the addresses given, in order,
    each under a title saying it is a fake."""
    entries = ", ".join(
        '{"channelExternalLinkViewModel": '
        f'{{"title": {{"content": "Fake Link"}}, '
        f'"link": {{"content": "{address}"}}}}}}'
        for address in addresses
    )
    return (
        '<script>var ytInitialData = {"metadata": '
        f'{{"channelMetadataRenderer": {{"externalId": "{channel}"}}}}, '
        f'"onResponseReceivedEndpoints": [{{"links": [{entries}]}}]}};'
        "</script>"
    )


async def read_already(database: Database, channel: str) -> None:
    """A reading of no links stored for the channel, which is seeded: not
    due, and there for a row of another table to hang on."""
    async with database.session() as session:
        session.add(
            YtRawChannelLink(
                channel_id=channel, links=[], bytes=0, fetched_at=NOW
            )
        )


def gone() -> str:
    """The page YouTube answers for a channel that is not there — an alert,
    and no channel — in the shape of the answer a real one got on
    2026-12-11, with text written for the tests."""
    return (
        '<script>var ytInitialData = {"alerts": [{"alertRenderer": '
        '{"type": "ERROR", "text": {"simpleText": '
        '"This fake channel does not exist."}}}], "header": '
        '{"c4TabbedHeaderRenderer": {}}, "responseContext": {}};</script>'
    )


# The consent wall's shape: no initial data, and YouTube's own words of
# its interstitial. Written for the tests.
CONSENT = (
    '<html><head><base href="https://consent.youtube.com/"></head>'
    "<body>Before you continue to a fake page</body></html>"
)

# YouTube's bot check as a page: the phrase the pass reads the engine's
# error by, with the apostrophe YouTube writes it with, in a body with no
# channel.
BOT_PAGE = "<html><body>Sign in to confirm you’re not a bot</body></html>"


class FakeEngine:
    """Stands where ``build_engine`` puts the real one.

    ``pages`` maps a channel id to what the site answers its page with:
    the page, or an error to raise. A channel not in it has a page that
    lists nothing. Each page asked for costs one request and ``cost``
    bytes — the real engine's requests are the run's, and the fake's are
    too — and ``asked`` holds the channels asked for, in order.
    """

    def __init__(self) -> None:
        self.pages: dict[str, Any] = {}
        self.asked: list[str] = []
        self.spent = subtitles.Spent()
        self.cost = PAGE_COST
        self.closed = False

    def close(self) -> None:
        self.closed = True


def read_page(engine: Any, channel_id: str) -> str:
    """The seam's stand-in: the engine is never run."""
    engine.spent.requests += 1
    engine.spent.bytes += engine.cost
    engine.asked.append(channel_id)
    answer = engine.pages.get(channel_id)
    if isinstance(answer, BaseException):
        raise answer
    return answer if answer is not None else blank(channel_id)


class Pace:
    """A clock that stands still until moved, and a sleep that only
    counts."""

    def __init__(self) -> None:
        self.now = NOW
        self.slept: list[float] = []

    def clock(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


async def seed_channel(
    database: Database,
    number: int,
    *,
    status: ChannelStatus = ChannelStatus.SEED,
    description: str | None = None,
    reject_reason: YtRejectReason | None = None,
) -> str:
    """A channel of the number given, a seed unless told otherwise — the
    reviewer's judgement, as the table keeps it, a rejected one with its
    reason — and its payload stored where a description is given."""
    resource = channel_resource(number)
    if description is not None:
        resource["snippet"]["description"] = description
    async with database.session() as session:
        session.add(
            YtChannel(
                channel_id=channel_id(number),
                status=status,
                kind=(
                    YtChannelKind.PERSONAL
                    if status is ChannelStatus.SEED
                    else None
                ),
                reject_reason=reject_reason,
                lang=YtLang.EN,
                discovered_via=YtDiscoverySource.MANUAL,
            )
        )
        if description is not None:
            session.add(
                YtRawChannel(
                    channel_id=channel_id(number),
                    payload=resource,
                    fetched_at=NOW,
                )
            )
    return channel_id(number)


async def seed_telegram(
    database: Database, number: int, *, username: str | None = None
) -> int:
    """A Telegram channel of the number given, with the username given or
    one of its number, put into the inventory as an import puts one."""
    async with database.session() as session:
        await upsert_channels(
            session,
            [
                DiscoveredChannel(
                    tg_id=number,
                    username=(
                        username
                        if username is not None
                        else f"fake_name{number}"
                    ),
                    title=f"Fake Telegram {number}",
                    is_chat=False,
                )
            ],
            discovered_via=DiscoverySource.OWN_SUBSCRIPTIONS,
        )
    return number


async def reading(database: Database, channel: str) -> YtRawChannelLink | None:
    """The channel's stored reading, or ``None`` where none is stored."""
    async with database.session() as session:
        return await session.get(YtRawChannelLink, channel)
