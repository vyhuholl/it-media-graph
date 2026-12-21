"""HTML rendering tests for bot search pages and `🔎 Похожее`."""

import re
from datetime import UTC, datetime

from itgraph.bot.render import (
    ENTITIES_PER_MESSAGE,
    MESSAGE_LIMIT,
    entities,
    units,
)
from itgraph.bot.search_render import render_search_page, render_similar_page
from itgraph.embed.search import TELEGRAM, YOUTUBE, Hit

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
_JARGON = re.compile(
    r"\b(?:embeddings?|vectors?|z-score|chunks?|utc|cosine)\b",
    re.IGNORECASE,
)


def test_five_longest_items_fit_limits() -> None:
    hits = [
        Hit(
            platform=YOUTUBE,
            channel="C" * 120,
            date="2026-12-16",
            body_head="H" * 80,
            title="T" * 200,
            excerpt="E" * 200,
            link=f"https://www.youtube.com/watch?v=fakevideo{i:02d}&t=754s",
            score=0.9123,
            at="12:34",
            published_at=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
        )
        for i in range(5)
    ]
    page = render_search_page("q" * 120, hits, now=NOW, remaining=9, limit=10)
    assert units(page) <= MESSAGE_LIMIT
    assert entities(page) <= ENTITIES_PER_MESSAGE
    assert "0.9123" not in page
    assert _JARGON.search(page) is None


def test_html_escaping_moscow_dates_and_chunk_hit() -> None:
    hits = [
        Hit(
            platform=TELEGRAM,
            channel="A & B <Tech>",
            date="2026-12-16",
            body_head="ignored",
            excerpt="Post with <script> & quotes",
            link="https://t.me/fake_c/1",
            score=0.88,
            published_at=datetime(2026, 12, 16, 23, 30, tzinfo=UTC),
        ),
        Hit(
            platform=YOUTUBE,
            channel="Old Chan",
            date="2025-02-03",
            body_head="Old Title",
            title="Title <1> & 2",
            excerpt="Fragment <tag> excerpt",
            link="https://www.youtube.com/watch?v=fakevideo01&t=754s",
            score=0.87,
            at="12:34",
            published_at=datetime(2025, 2, 3, 12, 0, tzinfo=UTC),
        ),
    ]
    page = render_search_page(
        "<Rust> & Go", hits, now=NOW, remaining=9, limit=10
    )
    assert "🔍 <b>&lt;Rust&gt; &amp; Go</b>" in page
    assert "Осталось запросов: 9 из 10" in page
    assert "A &amp; B &lt;Tech&gt;" in page
    # 23:30 UTC on 16 Dec -> 02:30 MSK on 17 Dec.
    assert "17 дек" in page
    assert "3 фев 2025" in page
    assert "⏱ 12:34" in page
    assert "Смотреть с 12:34" in page
    assert "&amp;t=754s" in page
    assert "Title &lt;1&gt; &amp; 2" in page
    assert "Fragment &lt;tag&gt; excerpt" in page
    assert "0.88" not in page
    assert "UTC" not in page
    assert _JARGON.search(page) is None


def test_similar_page_empty_and_filled() -> None:
    assert "не нашлось" in render_similar_page([], now=NOW)
    hit = Hit(
        platform=YOUTUBE,
        channel="Chan",
        date="2026-12-16",
        body_head="T",
        title="Video",
        excerpt="Video",
        link="https://www.youtube.com/watch?v=fakevideo01",
        score=0.9,
        published_at=datetime(2026, 12, 16, 12, 0, tzinfo=UTC),
    )
    rendered = render_similar_page([hit], now=NOW)
    assert "🔎 <b>Похожее</b>" in rendered
    assert "Осталось запросов" not in rendered
