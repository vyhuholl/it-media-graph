"""The cross offers' revision, on a database the migrations built.

`test_affiliation_offers_role.py` for a pair across the platforms. The bot
sends a pair as one card, records the decision pressed on it, sends the
candidate's card — of either platform — and records its decision, and
retires a card that lost its question. Under its role the bot reads what a
card shows and writes only the offer table's own columns; it writes no
candidate's decision, removes no pair, writes no family and no channel's
review, which the detection pass and the family commands write under the
owner's role.

A database of its own, for the reasons `test_alert_roles` gives. Ids are
small and patterned: no real channel has them.
"""

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from conftest import alembic, as_role, run_as, scalar_at
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db import affiliation_offers as cross
from itgraph.db.models import (
    AffiliationDecision,
    ChannelKind,
    ChannelStatus,
    DescriptionDirection,
    LinkPlace,
    TokenField,
    YtChannelKind,
    YtLang,
)

BOT = "itgraph_bot"
READER = "itgraph_reader"
# The head before the pairs across the platforms: one step down takes the
# three tables and the one family view.
BEFORE = "e33ea1b208af"
# The moment the bot would record one.
AT = datetime(2026, 12, 9, 12, 0, tzinfo=UTC)

TG_A, TG_B, TG_C = 2000000001, 2000000002, 2000000003
YT_A, YT_B, YT_C = (
    "UCfakeFamilyA00000000000",
    "UCfakeFamilyB00000000000",
    "UCfakeFamilyC00000000000",
)
# A channel the inventory does not hold: nothing makes its record.
YT_OUTSIDE = "UCfakeOutside00000000000"

# Three Telegram channels and three YouTube ones, and six pairs among
# them. Between the first and each of the others: one pair whose card is
# sent and awaits its decision, one confirmed — a family, so the families
# view has rows to read — with its YouTube candidate awaiting review, one
# raised that the bot has not sent. And one confirmed with its Telegram
# candidate's review not started, one with that review started, and one
# naming a channel the inventory does not hold, rejected from the terminal
# under a card still undecided, which the bot retires.
SEED = f"""
INSERT INTO tg_channels (tg_id, username, title, status, discovered_via, resolved_at)
VALUES ({TG_A}, 'fake_family_a', 'Fake A', 'seed', 'manual', now()),
       ({TG_B}, 'fake_family_b', 'Fake B', 'candidate', 'forward', now()),
       ({TG_C}, 'fake_family_c', 'Fake C', 'candidate', 'forward', now());
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('{YT_A}', 'seed', 'personal', 'en', 'manual'),
       ('{YT_B}', 'candidate', NULL, NULL, 'manual'),
       ('{YT_C}', 'candidate', NULL, NULL, 'manual');
INSERT INTO yt_raw_channels (channel_id, payload, fetched_at)
VALUES ('{YT_A}',
        '{{"snippet": {{"title": "Fake A", "customUrl": "@fake_family_a"}}}}', now()),
       ('{YT_C}',
        '{{"snippet": {{"title": "Fake C", "defaultLanguage": "en"}}}}', now());
INSERT INTO affiliation_candidates
    (tg_channel_id, yt_channel_id, score, description_direction,
     youtube_link_place, same_handle,
     shared_token, shared_token_field, shared_token_shared, shared_token_coverage,
     shared_token_tg_channels, shared_token_yt_channels,
     link_posts, link_days, link_share, video_count, video_chat_count,
     decision, decided_at)
VALUES ({TG_A}, '{YT_B}', 0.5, 'yt_to_tg', 'both', true,
        'fake', 'username', 2, 0.6, 2, 1, 12, 10, 0.8, 5, 2, 'pending', NULL),
       ({TG_A}, '{YT_C}', 0.4, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
        NULL, NULL, NULL, NULL, NULL, 'confirmed', now()),
       ({TG_A}, '{YT_A}', 0.3, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
        NULL, NULL, NULL, NULL, NULL, 'pending', NULL),
       ({TG_B}, '{YT_OUTSIDE}', 0.2, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
        NULL, NULL, NULL, NULL, NULL, NULL, 'rejected', now()),
       ({TG_B}, '{YT_A}', 0.2, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
        NULL, NULL, NULL, NULL, NULL, 'confirmed', now()),
       ({TG_C}, '{YT_A}', 0.1, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL,
        NULL, NULL, NULL, NULL, NULL, 'confirmed', now());
INSERT INTO affiliation_offers
    (id, tg_channel_id, yt_channel_id, score, delivered_at, message_id,
     decision, decided_at, review_tg_channel_id, review_yt_channel_id)
VALUES (1, {TG_A}, '{YT_B}', 0.5, now(), 5, NULL, NULL, NULL, NULL),
       (2, {TG_A}, '{YT_C}', 0.4, now(), 6, 'confirmed', now(), NULL, '{YT_C}'),
       (3, {TG_A}, '{YT_A}', 0.3, NULL, NULL, NULL, NULL, NULL, NULL),
       (4, {TG_B}, '{YT_OUTSIDE}', 0.2, now(), 7, NULL, NULL, NULL, NULL),
       (5, {TG_B}, '{YT_A}', 0.2, now(), 8, 'confirmed', now(), NULL, NULL),
       (6, {TG_C}, '{YT_A}', 0.1, now(), 9, 'confirmed', now(), {TG_C}, NULL);
"""

# What a card reads of a pair: its channels, the signals that proposed it
# and whether it still awaits review.
EVIDENCE = (
    "tg_channel_id",
    "yt_channel_id",
    "score",
    "description_direction",
    "youtube_link_place",
    "same_handle",
    "same_title",
    "shared_token",
    "shared_token_field",
    "shared_token_shared",
    "shared_token_coverage",
    "shared_token_tg_channels",
    "shared_token_yt_channels",
    "link_posts",
    "link_days",
    "link_share",
    "video_count",
    "video_chat_count",
    "decision",
)
# What the candidates table holds beside that: the operator's note, and
# when and by which run the pair was measured.
UNSHOWN = "decision_note, run_id, decided_at, detected_at, origin"
TABLES = (
    "affiliation_runs",
    "affiliation_candidates",
    "affiliation_offers",
    "channel_families",
)


def reads() -> list[str]:
    """Every read a card's way makes, as the bot makes them."""
    return [
        "SELECT * FROM affiliation_offers",
        f"SELECT {', '.join(EVIDENCE)} FROM affiliation_candidates",
        (
            "SELECT tg_id, username, title, status, resolved_at, "
            "resolve_attempts FROM tg_channels"
        ),
        (
            "SELECT channel_id, status, lang FROM yt_channels; "
            "SELECT channel_id, payload FROM yt_raw_channels"
        ),
        "SELECT platform, channel_id, family_key FROM channel_families",
    ]


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("cross_offers", SEED)


@pytest.fixture(scope="module")
def as_sown(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    """The seed on a database no other test here writes to: a whole way is
    read off the cards' ids, and the tests between decide on them."""
    yield migrated_database("cross_offers_as_sown", SEED)


def test_the_bot_reads_what_a_card_shows(migrated: URL) -> None:
    for statement in reads():
        asyncio.run(run_as(migrated, statement, role=BOT))


# The pair's card and its decision, on the offers the seed left: 3 is
# raised and unsent, 1 sent and undecided, 5 confirmed with no review
# started.
WRITES = [
    (
        "UPDATE affiliation_offers SET delivered_at = now(), "
        "message_id = 10, last_error = NULL WHERE id = 3"
    ),
    "UPDATE affiliation_offers SET attempts = attempts + 1, last_error = 'fake'",
    "UPDATE affiliation_offers SET lost_at = now()",
    (
        "UPDATE affiliation_offers SET decision = 'confirmed', "
        "decided_at = now() WHERE id = 1"
    ),
    (
        "UPDATE affiliation_offers SET decision = 'rejected', "
        "decided_at = now() WHERE id = 1"
    ),
    f"UPDATE affiliation_offers SET review_tg_channel_id = {TG_B} WHERE id = 5",
    f"UPDATE affiliation_offers SET review_yt_channel_id = '{YT_A}' WHERE id = 5",
]
# Each review group's card and decision, on the offer whose review of that
# platform the seed started — 6 on Telegram, 2 on YouTube.
for _platform in ("tg", "yt"):
    _p = f"review_{_platform}_"
    _started = f"WHERE {_p}channel_id IS NOT NULL"
    _language = ", review_yt_language = 'ru'" if _platform == "yt" else ""
    WRITES += [
        (
            f"UPDATE affiliation_offers SET {_p}delivered_at = now(), "
            f"{_p}message_id = 11, {_p}last_error = NULL {_started}"
        ),
        (
            f"UPDATE affiliation_offers SET {_p}attempts = {_p}attempts + 1, "
            f"{_p}last_error = 'fake' {_started}"
        ),
        (
            f"UPDATE affiliation_offers SET {_p}decision = 'seed', "
            f"{_p}kind = 'media'{_language}, {_p}decided_at = now() {_started}"
        ),
        (
            f"UPDATE affiliation_offers SET {_p}decision = 'maybe', "
            f"{_p}decided_at = now() {_started}"
        ),
        (
            f"UPDATE affiliation_offers SET {_p}decision = 'rejected', "
            f"{_p}reject_reason = 'crypto', {_p}decided_at = now() {_started}"
        ),
    ]


@pytest.mark.parametrize("statement", WRITES)
def test_the_bot_records_each_card_and_each_decision(
    migrated: URL, statement: str
) -> None:
    asyncio.run(run_as(migrated, statement, role=BOT))


# The bot's pass and the presses, by the code's own statements and in the
# order it makes them, on offers 1 to 6 as the seed left them: what each
# returned under the role. The statements written out above could name
# another column than the code does; these cannot.


# Offer 1 before any press: its pair's card sent, live, nothing decided,
# no review asked.
UNDECIDED = cross.OfferState(
    sent=True,
    withdrawn=False,
    decision=None,
    review_platform=None,
    review_sent=False,
    review_decision=None,
    review_kind=None,
    review_reason=None,
    review_yt_kind=None,
    review_language=None,
    review_yt_reason=None,
    known_language=None,
)


def _reviewed(
    platform: cross.Platform, **known: YtLang | None
) -> cross.OfferState:
    """A confirmed offer whose candidate's card of ``platform`` is asked
    for and not sent: its decision on the card, the review open."""
    return cross.OfferState(
        sent=True,
        withdrawn=False,
        decision=AffiliationDecision.CONFIRMED,
        review_platform=platform,
        review_sent=False,
        review_decision=None,
        **{
            name: None
            for name in (
                "review_kind",
                "review_reason",
                "review_yt_kind",
                "review_language",
                "review_yt_reason",
            )
        },
        **known,
    )


async def _pass(session: AsyncSession) -> tuple[object, ...]:
    claimed = await cross.claim_cards(session)
    await cross.mark_card_sent(session, claimed[0].id, at=AT, message_id=10)
    await cross.mark_card_failed(session, claimed[0].id, error="fake")
    pressed = await cross.offer_state(session, 1)
    drawn = await cross.card(session, 1)
    recorded = await cross.record_decision(
        session, 1, decision=AffiliationDecision.CONFIRMED
    )
    taken = await cross.record_decision(
        session, 1, decision=AffiliationDecision.REJECTED
    )
    started = await cross.start_review(
        session, 1, platform="yt", channel_id=YT_B
    )
    begun = await cross.offer_state(session, 1)
    youtube = await cross.offer_state(session, 2)
    reviews = await cross.claim_reviews(session)
    await cross.mark_review_sent(
        session, 1, platform="yt", at=AT, message_id=11
    )
    await cross.mark_review_failed(session, 1, platform="yt", error="fake")
    reviewed = await cross.record_youtube_review(
        session,
        1,
        status=ChannelStatus.SEED,
        kind=YtChannelKind.PERSONAL,
        language=YtLang.RU,
    )
    telegram_started = await cross.start_review(
        session, 5, platform="tg", channel_id=TG_B
    )
    asked = await cross.claim_reviews(session)
    await cross.mark_review_sent(
        session, 6, platform="tg", at=AT, message_id=12
    )
    telegram_reviewed = await cross.record_telegram_review(
        session, 6, status=ChannelStatus.SEED, kind=ChannelKind.MEDIA
    )
    still_open = await cross.claim_reviews(session)
    stale = await cross.stale_cards(session)
    await cross.mark_card_lost(session, stale[0].id, at=AT)
    return (
        [one.id for one in claimed],
        pressed,
        # The card as the bot draws it: what each signal measured, and the
        # Telegram channel's family over both platforms.
        (
            drawn.id,
            drawn.decision,
            drawn.telegram.username,
            drawn.youtube.status,
            drawn.family_tg,
            drawn.family_yt,
            drawn.evidence.description_direction,
            drawn.evidence.youtube_link_place,
            drawn.evidence.same_handle,
            drawn.evidence.shared_token,
            drawn.evidence.shared_token_field,
            drawn.evidence.shared_token_shared,
            drawn.evidence.link_posts,
            drawn.evidence.video_chat_count,
        ),
        recorded,
        taken,
        started,
        begun,
        # The review begun on the seed's rows: the candidate's stored
        # language, as a seed press asks by it.
        youtube,
        [
            (
                one.id,
                one.platform,
                one.review_channel_id,
                one.other_channel_id,
                one.message_id,
            )
            for one in reviews
        ],
        reviewed,
        telegram_started,
        [(one.id, one.platform, one.review_channel_id) for one in asked],
        telegram_reviewed,
        [(one.id, one.platform) for one in still_open],
        [
            (
                one.id,
                one.yt_channel_id,
                one.decision,
                one.one_family,
                one.youtube.status,
            )
            for one in stale
        ],
    )


def test_the_bot_makes_the_whole_way(as_sown: URL) -> None:
    assert asyncio.run(as_role(as_sown, BOT, _pass)) == (
        [3],
        UNDECIDED,
        (
            1,
            AffiliationDecision.PENDING,
            "fake_family_a",
            ChannelStatus.CANDIDATE,
            f"tg:{TG_A}",
            None,
            DescriptionDirection.YT_TO_TG,
            LinkPlace.BOTH,
            True,
            "fake",
            TokenField.USERNAME,
            2,
            12,
            2,
        ),
        True,
        False,
        True,
        _reviewed("yt"),
        _reviewed("yt", known_language=YtLang.EN),
        # The older reviews first.
        [
            (2, "yt", YT_C, TG_A, 6),
            (6, "tg", TG_C, YT_A, 9),
            (1, "yt", YT_B, TG_A, 5),
        ],
        True,
        True,
        # Offer 5's pair was decided with the seed's, before offer 1's.
        [(2, "yt", YT_C), (5, "tg", TG_B), (6, "tg", TG_C)],
        True,
        # Offer 5's candidate's card was asked for and not sent yet.
        [(2, "yt"), (5, "tg")],
        # A card under a pair rejected from the terminal, naming a channel
        # the inventory does not hold.
        [(4, YT_OUTSIDE, AffiliationDecision.REJECTED, False, None)],
    )


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO affiliation_offers DEFAULT VALUES",
        "DELETE FROM affiliation_offers",
        # Raised by the detection, withdrawn by a family command, applied by
        # the detection pass: none of it is the bot's to write.
        "UPDATE affiliation_offers SET score = 9",
        "UPDATE affiliation_offers SET raised_at = now()",
        "UPDATE affiliation_offers SET withdrawn_at = now()",
        "UPDATE affiliation_offers SET applied_at = now(), applied = true",
        (
            "UPDATE affiliation_offers SET review_tg_applied_at = now(), "
            "review_tg_applied = true"
        ),
        (
            "UPDATE affiliation_offers SET review_yt_applied_at = now(), "
            "review_yt_applied = true"
        ),
    ],
)
def test_the_bot_writes_no_other_column_of_an_offer(
    migrated: URL, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=BOT))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE affiliation_candidates SET decision = 'confirmed', decided_at = now()",
        "UPDATE affiliation_candidates SET decision = 'rejected', decided_at = now()",
        "UPDATE affiliation_candidates SET decision = 'pending', decided_at = NULL",
        # Raised by the detection, and taken back by it when no signal
        # proposes the pair: none of it is the bot's to write.
        "DELETE FROM affiliation_candidates",
        f"SELECT {UNSHOWN} FROM affiliation_candidates",
        "SELECT * FROM affiliation_runs",
    ],
)
def test_the_bot_cannot_decide_a_pair(migrated: URL, statement: str) -> None:
    """The write a leaked token must not have: what makes a family, what
    removes a pair's question, and what the operator wrote beside it."""
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(run_as(migrated, statement, role=BOT))


@pytest.mark.parametrize(
    "table", ["tg_channels", "yt_channels"], ids=["telegram", "youtube"]
)
def test_the_bot_cannot_review_a_channel(migrated: URL, table: str) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(
                migrated,
                f"UPDATE {table} SET status = 'maybe'",
                role=BOT,
            )
        )


@pytest.mark.parametrize("table", TABLES)
def test_the_reader_selects_the_tables(migrated: URL, table: str) -> None:
    asyncio.run(run_as(migrated, f"SELECT * FROM {table}", role=READER))


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    """Last: the three tables go with their rows, and the one family view
    with them; the two platforms' views are their own again, and the bot
    still reads them — as it reads everything again at head."""

    def tables() -> list[object]:
        return [
            asyncio.run(scalar_at(migrated, f"SELECT to_regclass('{table}')"))
            for table in TABLES
        ]

    assert tables() == list(TABLES)

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert tables() == [None, None, None, None]
    for view in ("tg_channel_families", "yt_channel_families"):
        asyncio.run(
            run_as(
                migrated,
                f"SELECT channel_id, family_key FROM {view}",
                role=BOT,
            )
        )

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert tables() == list(TABLES)
    for statement in reads():
        asyncio.run(run_as(migrated, statement, role=BOT))
