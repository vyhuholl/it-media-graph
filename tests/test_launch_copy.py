"""The launch copy says what MCP access is and keeps (`bot-subscriptions`: Launch Copy And Legal
Updates). The About screen tells a subscriber the access is theirs and how to start, and a stranger
that it comes with the subscription. The Terms and the Privacy Policy, in each of their two languages,
say that the access is a subscriber's, that the database holds a hash of the token and never the token,
and daily counters and never query text; the two languages of a page are updated on one day; and the
Terms call the three daily categories what the bot's MCP screen calls them.
"""

import re
from pathlib import Path

import pytest

from itgraph.bot.copy import (
    STATUS_SUBSCRIBER,
    about_text,
    mcp_menu_text,
    status_non_subscriber,
)

DOCS = Path(__file__).parent.parent / "docs"
PAGES = ["terms.html", "privacy.html"]
# What each language says of the four facts, as a pattern over the page's text in lower case.
FACTS = {
    "en": {
        "the access is a subscriber's": r"active subscriber",
        "a hash of the token is kept": r"sha-256 hash",
        "counters, by day": r"\b(?:daily|day)\b.*count\w+|count\w+.*\b(?:daily|day)\b",
        "never query text": r"no query text",
    },
    "ru": {
        "the access is a subscriber's": r"активн\w+ подписчик",
        "a hash of the token is kept": r"хеш sha-256",
        "counters, by day": r"счётчики за день",
        "never query text": r"без текстов запросов",
    },
}
MONTHS = {
    "january": "января",
    "february": "февраля",
    "march": "марта",
    "april": "апреля",
    "may": "мая",
    "june": "июня",
    "july": "июля",
    "august": "августа",
    "september": "сентября",
    "october": "октября",
    "november": "ноября",
    "december": "декабря",
}


def mains(name: str) -> dict[str, str]:
    """A page's two versions, by the language of the element holding each."""
    page = (DOCS / name).read_text()
    return {
        "en": page[
            page.index('<main data-lang="en">') : page.index(
                '<main data-lang="ru">'
            )
        ],
        "ru": page[page.index('<main data-lang="ru">') :],
    }


def said(text: str) -> str:
    """What a version says, with its tags gone and in lower case."""
    return re.sub(r"<[^>]+>", " ", text).lower()


def mcp_bullet(text: str) -> str:
    """The About screen's line about MCP."""
    return text.split("• <code>🤖 MCP</code>")[1].split("\n")[0]


def test_about_tells_a_subscriber_the_access_is_theirs_and_how_to_start() -> (
    None
):
    bullet = mcp_bullet(
        about_text(status_line=STATUS_SUBSCRIBER, is_subscriber=True)
    )
    assert "нажми кнопку внизу" in bullet
    assert "личный токен" in bullet
    assert "подписке" not in bullet


def test_about_tells_a_stranger_the_access_comes_with_the_subscription() -> (
    None
):
    bullet = mcp_bullet(
        about_text(
            status_line=status_non_subscriber(6, 10), is_subscriber=False
        )
    )
    assert "по подписке)" in bullet
    assert "нажми" not in bullet


@pytest.mark.parametrize(
    "is_subscriber", [True, False], ids=["subscriber", "stranger"]
)
def test_about_says_what_is_kept_of_the_token_and_the_requests(
    is_subscriber: bool,
) -> None:
    text = about_text(
        status_line=STATUS_SUBSCRIBER, is_subscriber=is_subscriber
    )
    assert "только его хэш" in text
    assert "счётчики за день, без текстов запросов" in text


@pytest.mark.parametrize("name", PAGES)
@pytest.mark.parametrize("lang", ["en", "ru"])
def test_each_page_says_the_four_facts_in_each_language(
    name: str, lang: str
) -> None:
    text = said(mains(name)[lang])
    for fact, pattern in FACTS[lang].items():
        assert re.search(pattern, text), f"{name} ({lang}) does not say {fact}"


@pytest.mark.parametrize("name", PAGES)
def test_both_languages_of_a_page_are_updated_on_one_day(name: str) -> None:
    versions = mains(name)
    day, month, year = re.search(
        r"last updated: (\d+) (\w+) (\d{4})", said(versions["en"])
    ).groups()
    updated = re.search(
        r"обновлено: (\d+) (\w+) (\d{4})", said(versions["ru"])
    ).groups()
    assert updated == (day, MONTHS[month], year)


def test_the_terms_call_the_daily_categories_what_the_bot_calls_them() -> None:
    terms = said(mains("terms.html")["ru"])
    screen = mcp_menu_text(
        endpoint_url="https://example.com/itgraph-mcp/mcp",
        created_label=None,
        last_used_label=None,
        meaning_used=1,
        meaning_limit=50,
        transcript_used=2,
        transcript_limit=60,
        read_used=3,
        read_limit=300,
    ).lower()
    for category in [
        "поиск по смыслу",
        "фрагменты субтитров",
        "остальные запросы",
    ]:
        assert category in screen, category
        assert category in terms, category
