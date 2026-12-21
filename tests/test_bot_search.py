"""Pure bot search logic (`bot.search`): topic rule, callback data,
pagination, filter rows, in-memory record store, and keyed trial hash."""

from datetime import UTC, datetime, timedelta

from itgraph.bot.radar import subscriber_key
from itgraph.bot.search import (
    MAX_RECORDS,
    RECORD_TTL,
    RecordStore,
    SearchAction,
    SearchFilter,
    SearchRecord,
    apply_action,
    filter_rows,
    is_topic,
    lang_data,
    page_data,
    page_slice,
    parse_action,
    period_data,
    source_data,
    trial_key,
)
from itgraph.embed.rank import Lists, Period
from itgraph.embed.search import TELEGRAM, Hit, Lang, Source


def _hit(index: int) -> Hit:
    return Hit(
        platform=TELEGRAM,
        channel="Channel",
        date="2026-12-16",
        body_head=f"post {index}",
        link=f"https://t.me/fake_c/{index}",
        score=1.0 - index * 0.01,
    )


def test_topic_phrase_rule() -> None:
    assert not is_topic("привет")
    assert not is_topic("Docker")
    assert not is_topic("— ?")
    assert not is_topic("Rust —")
    assert is_topic("Rust вместо C++")
    assert is_topic("Python 3.14")


def test_callback_data_round_trips_within_64_bytes() -> None:
    for source in Source:
        raw = source_data(source)
        assert len(raw.encode()) <= 64
        assert parse_action(raw) == SearchAction(kind="source", value=source)
    for lang in Lang:
        raw = lang_data(lang)
        assert len(raw.encode()) <= 64
        assert parse_action(raw) == SearchAction(kind="lang", value=lang)
    for period in Period:
        raw = period_data(period)
        assert len(raw.encode()) <= 64
        assert parse_action(raw) == SearchAction(kind="period", value=period)
    raw = page_data(3)
    assert len(raw.encode()) <= 64
    assert parse_action(raw) == SearchAction(kind="page", value=3)
    assert parse_action("q:x") == SearchAction(kind="noop")
    assert parse_action("q:new") == SearchAction(kind="new")
    assert parse_action("q:n:0") is None
    assert parse_action("bad:data") is None

    selected = apply_action(
        SearchFilter(page=3), SearchAction(kind="source", value=Source.YT)
    )
    assert selected == SearchFilter(source=Source.YT, page=1)


def test_pagination_and_filter_rows() -> None:
    fourteen = [_hit(i) for i in range(14)]
    items, page, total = page_slice(fourteen, 1)
    assert (len(items), page, total) == (5, 1, 3)
    items2, page2, total2 = page_slice(fourteen, 2)
    assert (len(items2), page2, total2) == (5, 2, 3)
    assert items2[0].body_head == "post 5"

    rows = filter_rows(
        SearchFilter(source=Source.YT), total_pages=total, page=page
    )
    assert any("📄 1/3" == label for row in rows for label, _ in row)
    labels = [label for row in rows for label, _ in row]
    assert "✅ YouTube" in labels
    assert "♾ Всё" in labels
    assert "✅ Все языки" in labels
    assert "✅ Всё время" in labels
    assert "✅ Всё" not in labels

    # Inactive "everything" choices carry `♾` when another choice is active.
    picked = filter_rows(
        SearchFilter(source=Source.YT, lang=Lang.RU, period=Period.DAYS_7),
        total_pages=total,
        page=page,
    )
    picked_labels = [label for row in picked for label, _ in row]
    assert "♾ Всё" in picked_labels
    assert "♾ Все языки" in picked_labels
    assert "♾ Всё время" in picked_labels

    # Four results hide the pagination row.
    _, _, few_total = page_slice([_hit(i) for i in range(4)], 1)
    assert few_total == 1
    few_rows = filter_rows(SearchFilter(), total_pages=few_total, page=1)
    assert not any(
        label.startswith("📄 ") for row in few_rows for label, _ in row
    )


def test_record_store_evicts_oldest_and_expires_after_ttl() -> None:
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    clock = [now]
    store = RecordStore(clock=lambda: clock[0])
    empty_lists = Lists(posts={}, videos={})

    for message_id in range(1, MAX_RECORDS + 2):
        store.put(
            1,
            message_id,
            SearchRecord(
                query="two words", searched_at=now, lists=empty_lists
            ),
        )
    assert store.get(1, 1) is None
    assert store.get(1, MAX_RECORDS + 1) is not None

    clock[0] = now + RECORD_TTL + timedelta(seconds=1)
    assert store.get(1, MAX_RECORDS + 1) is None


def test_trial_key_differs_from_subscriber_key_and_across_secrets() -> None:
    chat_id = 123456
    first = trial_key(chat_id, secret="test-secret-key-one-0001")
    second = trial_key(chat_id, secret="test-secret-key-two-0002")
    assert first != second
    assert first != subscriber_key(chat_id)
    assert len(first) == 32
