"""A channel's page as the reader reads it: what it lists, whose it is,
what the engine's errors are, and what a reading's links say.

Over a page saved under ``tests/fixtures/``, made up for the tests in the
shape of a real one. The engine itself is never run: a fake extractor
stands where ``read_page`` takes the page, raising what the real one does
— an error unmarked, with the network error it was handling kept as its
cause — for the answers the tests give it.
"""

from typing import Any

import pytest
from test_yt_subtitles_pass import route_down
from yt_channel_links_seed import (
    BOT_PAGE,
    CONSENT,
    LINKS,
    gone,
    page,
)
from yt_dlp.extractor.common import ExtractorError
from yt_dlp.networking.exceptions import TransportError
from ytfakes import channel_id

from itgraph.db.yt_channel_links import TelegramInventory
from itgraph.yt import channel_links
from itgraph.yt.channel_links import (
    ReadingCounts,
    counts_of,
    parse_page,
    read_page,
)
from itgraph.yt.subtitles import BOT_CHECK, BotCheck, Failure, Refusal

CHANNEL = channel_id(1)

# Ids no real channel has: small, and patterned.
NOTES = 101
PODCAST = 102

INVENTORY = TelegramInventory(
    usernames={"fake_notes": NOTES, "fake_podcast": PODCAST},
    ids=frozenset({NOTES, PODCAST}),
)
NO_INVENTORY = TelegramInventory(usernames={}, ids=frozenset())


def links(*addresses: str) -> list[dict[str, str]]:
    return [
        {"title": "Fake Link", "address": address} for address in addresses
    ]


def said(**true: bool) -> ReadingCounts:
    """A reading's counts, the ones not named false."""
    return ReadingCounts(
        linked=true.get("linked", False),
        telegram=true.get("telegram", False),
        known=true.get("known", False),
        new=true.get("new", False),
        unknown=true.get("unknown", False),
        invites=true.get("invites", False),
    )


# --- the page ----------------------------------------------------------------


def test_the_links_are_kept_as_the_page_listed_them() -> None:
    """Seven links, each with the title and the address the page gave —
    without a scheme — in the page's order."""
    assert parse_page(page(1), CHANNEL) == LINKS


def test_the_entries_are_found_by_their_key_wherever_they_sit() -> None:
    """Not under the «about» panel but anywhere else, and in order; an
    entry the page gave no address or no title is no link."""
    html = (
        '<script>var ytInitialData = {"metadata": {"channelMetadataRenderer": '
        f'{{"externalId": "{CHANNEL}"}}, "contents": ['
        '{"channelExternalLinkViewModel": '
        '{"title": {"content": "Fake A"}, "link": {"content": "t.me/fake_a"}}}, '
        '{"channelExternalLinkViewModel": '
        '{"title": {"content": "Fake B"}, "favicon": {}}}, '
        '{"channelExternalLinkViewModel": '
        '{"link": {"content": "t.me/fake_c"}}}, '
        '{"other": [{"channelExternalLinkViewModel": '
        '{"title": {"content": "Fake D"}, '
        '"link": {"content": "telegram.dog/fake_d/12"}}}]}]}};</script>'
    )

    links_found = parse_page(html, CHANNEL)

    assert links_found == [
        {"title": "Fake A", "address": "t.me/fake_a"},
        {"title": "Fake D", "address": "telegram.dog/fake_d/12"},
    ]


def test_a_page_with_no_list_is_a_reading_of_no_links() -> None:
    html = (
        '<script>var ytInitialData = {"metadata": '
        '{"channelMetadataRenderer": {"externalId": "'
        + CHANNEL
        + '", "title": "Fake Channel"}}};</script>'
    )

    assert parse_page(html, CHANNEL) == []


@pytest.mark.parametrize(
    "html",
    [
        pytest.param(page(2), id="another channel's page"),
        pytest.param(CONSENT, id="the consent wall"),
        pytest.param(
            "<script>var ytInitialData = {not data</script>",
            id="data that cannot be read",
        ),
        pytest.param(
            '<script>var ytInitialData = {"responseContext": {}};</script>',
            id="no channel in the data",
        ),
        pytest.param("", id="an empty body"),
    ],
)
def test_a_page_that_is_not_the_channel_s_is_a_failure(html: str) -> None:
    """Nothing of it is kept, and the failure names no title and no link:
    the run names the channel."""
    with pytest.raises(Failure) as failed:
        parse_page(html, CHANNEL)

    assert "Fake" not in str(failed.value) and "t.me" not in str(failed.value)


def test_a_channel_that_is_not_there_is_a_refusal_with_youtube_s_reason() -> (
    None
):
    """YouTube answers a channel that is gone with a page of its own: an
    error alert, and no channel."""
    with pytest.raises(Refusal) as refused:
        parse_page(gone(), CHANNEL)

    assert refused.value.reason == "This fake channel does not exist."


def test_an_alert_beside_the_channel_s_own_page_is_no_refusal() -> None:
    """A page that names the channel asked for is its page, whatever
    else it says."""
    html = (
        '<script>var ytInitialData = {"metadata": {"channelMetadataRenderer": '
        f'{{"externalId": "{CHANNEL}"}}}}, "alerts": [{{"alertRenderer": '
        '{"type": "WARNING", "text": {"simpleText": "A fake notice."}}}]}};'
        "</script>"
    )

    assert parse_page(html, CHANNEL) == []


# --- what the engine answers -------------------------------------------------


class Answered(TransportError):
    """A network error as the engine's HTTPError: with the status YouTube
    answered."""

    def __init__(self, status: int) -> None:
        super().__init__(f"HTTP Error {status}: Not Found")
        self.status = status


def _as_the_engine(error: BaseException, message: str) -> ExtractorError:
    """An extractor error as the engine raises one for a page it could
    not download: unmarked, and keeping the network error it was
    handling as its cause — which is what ``exc_info`` holds for an
    engine that raises inside its own handler."""
    said = ExtractorError(
        f"{CHANNEL}: {message}", cause=error, video_id=CHANNEL
    )
    said.exc_info = (type(error), error, None)
    return said


class Extractor:
    """Stands where ``read_page`` takes the page from."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.initialized = 0
        self.asked: list[str] = []

    def initialize(self) -> None:
        self.initialized += 1

    def _download_webpage(self, url: str, video_id: str) -> str:
        self.asked.append(url)
        if isinstance(self.answer, BaseException):
            raise self.answer
        return self.answer


class Engine:
    def __init__(self, extractor: Extractor) -> None:
        self.extractor = extractor

    def get_info_extractor(self, name: str) -> Extractor:
        assert name == "YoutubeTab"
        return self.extractor


def test_the_page_is_one_request_of_the_about_view_initialized_first() -> None:
    extractor = Extractor(page(1))

    html = read_page(Engine(extractor), CHANNEL)

    assert html == page(1)
    assert extractor.initialized == 1
    assert extractor.asked == [channel_links.page_address(CHANNEL)]


@pytest.mark.parametrize("status", [403, 429])
def test_a_403_or_a_429_is_a_bot_check(status: int) -> None:
    refused = _as_the_engine(
        Answered(status), f"Unable to download webpage: HTTP Error {status}"
    )

    with pytest.raises(BotCheck):
        read_page(Engine(Extractor(refused)), CHANNEL)


def test_a_404_is_a_refusal() -> None:
    """A page YouTube will not serve, where it says so by its status."""
    missing = _as_the_engine(
        Answered(404), "Unable to download webpage: HTTP Error 404"
    )

    with pytest.raises(Refusal) as refused:
        read_page(Engine(Extractor(missing)), CHANNEL)

    assert refused.value.reason == "YouTube answered 404"


def test_a_route_that_cannot_be_reached_is_a_failure() -> None:
    with pytest.raises(Failure):
        read_page(Engine(Extractor(route_down())), CHANNEL)


def test_a_bot_check_that_comes_as_a_page_is_a_bot_check() -> None:
    with pytest.raises(BotCheck) as halted:
        read_page(Engine(Extractor(BOT_PAGE)), CHANNEL)

    assert str(halted.value) == BOT_CHECK


# --- what a reading's links say ----------------------------------------------


@pytest.mark.parametrize(
    ("addresses", "description", "expected"),
    [
        pytest.param(
            ("t.me/fake_notes",),
            "Fake text; our Telegram is t.me/fake_notes",
            said(linked=True, telegram=True, known=True),
            id="a link the description names already",
        ),
        pytest.param(
            ("t.me/fake_notes",),
            "Fake text with no link at all",
            said(linked=True, telegram=True, known=True, new=True),
            id="a link only the page lists",
        ),
        pytest.param(
            ("t.me/fake_notes",),
            None,
            said(linked=True, telegram=True, known=True, new=True),
            id="no stored description",
        ),
        pytest.param(
            ("t.me/+fakeinvite00000000aa",),
            None,
            said(linked=True, telegram=True, invites=True),
            id="an invite link",
        ),
        pytest.param(
            ("t.me/fake_nobody",),
            None,
            said(linked=True, telegram=True, unknown=True),
            id="a link naming a channel the inventory does not hold",
        ),
        pytest.param(
            ("t.me/fake_notes", "t.me/fake_podcast", "t.me/fake_nobody"),
            None,
            said(
                linked=True, telegram=True, known=True, new=True, unknown=True
            ),
            id="several links, each read",
        ),
        pytest.param(
            ("t.me/c/101", "t.me/c/999"),
            None,
            said(linked=True, telegram=True, known=True, new=True),
            id="a bare id, held and not held",
        ),
        pytest.param(
            ("t.me/addstickers/fake_pack", "www.t.me/s/fake_notes"),
            None,
            said(linked=True, telegram=True, known=True, new=True),
            id="a service path and the web-preview form",
        ),
        pytest.param(
            ("habr.com/ru/company/fake/blog",),
            None,
            said(linked=True),
            id="another site alone",
        ),
        pytest.param((), None, said(), id="no links"),
    ],
)
def test_what_links_say(
    addresses: tuple[str, ...],
    description: str | None,
    expected: ReadingCounts,
) -> None:
    assert (
        counts_of(
            links(*addresses), inventory=INVENTORY, description=description
        )
        == expected
    )


def test_a_username_held_by_no_channel_is_unknown_without_an_inventory() -> (
    None
):
    assert counts_of(
        links("t.me/fake_notes"), inventory=NO_INVENTORY, description=None
    ) == said(linked=True, telegram=True, unknown=True)
