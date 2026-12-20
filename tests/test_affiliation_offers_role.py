"""The affiliation offers' revisions, on a database the migrations built.

The bot sends a pair as a card, records the decision pressed on it, sends
a candidate's card and records its decision, and retires a card that lost
its question. What is under test here is what the revisions grant for
that: under its role the bot reads what a card shows — the name a shared
token sat in among it — and writes only the offer table's own columns;
and it writes no candidate's decision, removes no pair, writes no family
and no channel's review, which the detection pass and the family commands
write under the owner's role.

A database of its own, for the reasons `test_alert_roles` gives. Ids are
small and patterned: no real channel has them.
"""

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime

import pytest
from conftest import alembic, as_role, run_as, scalar_at
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.db import tg_affiliation_offers as tg_families
from itgraph.db import yt_affiliation_offers as yt_families
from itgraph.db.models import (
    AboutDirection,
    AffiliationDecision,
    ChannelKind,
    ChannelStatus,
    TokenField,
    YtAlertRoute,
    YtChannelKind,
    YtLang,
    YtTokenField,
)

BOT = "itgraph_bot"
READER = "itgraph_reader"
# The head before the offers: one step down takes both tables.
BEFORE = "c7d38e697506"
# The head before the shared token's evidence: one step down takes its
# columns.
BEFORE_TOKENS = "4486245a0bf3"
# The moment the bot would record one.
AT = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)

# Four channels of each platform and four pairs. Between the first and
# each of the others: one pair whose card is sent and awaits its decision,
# one confirmed — a family, so the families view has rows to read — with
# its candidate awaiting review, and one raised that the bot has not sent.
# And one pair rejected from the terminal under a card still undecided,
# which the bot retires. On YouTube the fourth channel is a seed of the
# Russian topic, so that each topic claims a card of its own.
SEED = """
INSERT INTO tg_channels (tg_id, username, title, status, discovered_via, resolved_at)
VALUES (2000000001, 'fake_family_a', 'Fake A', 'seed', 'manual', now()),
       (2000000002, 'fake_family_b', 'Fake B', 'candidate', 'forward', now()),
       (2000000003, 'fake_family_c', 'Fake C', 'candidate', 'forward', now()),
       (2000000004, 'fake_family_d', 'Fake D', 'candidate', 'forward', now());
INSERT INTO tg_affiliation_candidates
    (channel_a, channel_b, score, about_direction, shared_token,
     shared_token_channels, shared_token_field, shared_token_shared,
     shared_token_coverage, handle_token, handle_token_channels, out_share,
     out_share_edges, out_share_src, edges_a_to_b, edges_b_to_a)
VALUES (2000000001, 2000000002, 0.5, 'mutual', 'fake', 2, 'username', 2, 0.36,
        'fake', 2, 0.6, 5, 2000000001, 3, 2),
       (2000000001, 2000000004, 0.3, 'a_to_b', 'fake', 2, 'username', 2, 0.36,
        NULL, NULL, NULL, NULL, NULL, NULL, NULL);
INSERT INTO tg_affiliation_candidates (channel_a, channel_b, score, decision, decided_at)
VALUES (2000000001, 2000000003, 0.4, 'confirmed', now()),
       (2000000002, 2000000004, 0.2, 'rejected', now());
INSERT INTO tg_affiliation_offers
    (channel_a, channel_b, score, delivered_at, message_id, decision, decided_at,
     review_channel_id)
VALUES (2000000001, 2000000002, 0.5, now(), 5, NULL, NULL, NULL),
       (2000000001, 2000000003, 0.4, now(), 6, 'confirmed', now(), 2000000003),
       (2000000001, 2000000004, 0.3, NULL, NULL, NULL, NULL, NULL),
       (2000000002, 2000000004, 0.2, now(), 7, NULL, NULL, NULL);
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('UCfakeFamilyA00000000000', 'seed', 'personal', 'en', 'manual'),
       ('UCfakeFamilyB00000000000', 'candidate', NULL, NULL, 'manual'),
       ('UCfakeFamilyC00000000000', 'candidate', NULL, NULL, 'manual'),
       ('UCfakeFamilyD00000000000', 'seed', 'personal', 'ru', 'manual');
INSERT INTO yt_raw_channels (channel_id, payload, fetched_at)
VALUES ('UCfakeFamilyA00000000000',
        '{"snippet": {"title": "Fake A", "customUrl": "@fake_family_a"}}', now()),
       ('UCfakeFamilyB00000000000',
        '{"snippet": {"title": "Fake B", "defaultLanguage": "en"}}', now());
INSERT INTO yt_affiliation_candidates
    (channel_a, channel_b, score, ref_direction, shared_token, shared_token_channels,
     shared_token_field, shared_token_shared, shared_token_coverage,
     corroborated_token, corroborated_token_channels)
VALUES ('UCfakeFamilyA00000000000', 'UCfakeFamilyB00000000000', 0.5, 'a_to_b',
        'fake', 2, 'title', 1, 0.8, 'fake', 2),
       ('UCfakeFamilyA00000000000', 'UCfakeFamilyD00000000000', 0.3, NULL,
        NULL, NULL, NULL, NULL, NULL, NULL, NULL);
INSERT INTO yt_affiliation_candidates (channel_a, channel_b, score, decision, decided_at)
VALUES ('UCfakeFamilyA00000000000', 'UCfakeFamilyC00000000000', 0.4, 'confirmed', now()),
       ('UCfakeFamilyB00000000000', 'UCfakeFamilyD00000000000', 0.2, 'rejected', now());
INSERT INTO yt_affiliation_offers
    (channel_a, channel_b, score, delivered_at, message_id, decision, decided_at,
     review_channel_id)
VALUES ('UCfakeFamilyA00000000000', 'UCfakeFamilyB00000000000', 0.5, now(), 5,
        NULL, NULL, NULL),
       ('UCfakeFamilyA00000000000', 'UCfakeFamilyC00000000000', 0.4, now(), 6,
        'confirmed', now(), 'UCfakeFamilyC00000000000'),
       ('UCfakeFamilyA00000000000', 'UCfakeFamilyD00000000000', 0.3, NULL, NULL,
        NULL, NULL, NULL),
       ('UCfakeFamilyB00000000000', 'UCfakeFamilyD00000000000', 0.2, now(), 7,
        NULL, NULL, NULL);
"""

# What a card reads of a pair: its channels, the signals that proposed it
# and whether it still awaits review.
EVIDENCE = {
    "tg_affiliation_candidates": (
        "channel_a",
        "channel_b",
        "score",
        "about_direction",
        "shared_token",
        "shared_token_channels",
        "shared_token_field",
        "shared_token_shared",
        "shared_token_coverage",
        "handle_token",
        "handle_token_channels",
        "out_share",
        "out_share_edges",
        "out_share_src",
        "edges_a_to_b",
        "edges_b_to_a",
        "decision",
    ),
    "yt_affiliation_candidates": (
        "channel_a",
        "channel_b",
        "score",
        "ref_direction",
        "shared_token",
        "shared_token_channels",
        "shared_token_field",
        "shared_token_shared",
        "shared_token_coverage",
        "corroborated_token",
        "corroborated_token_channels",
        "decision",
    ),
}
# Of that, what the shared token's evidence's revision added: its
# downgrade drops the columns, and a grant on what is gone is nothing to
# take back.
TOKEN_EVIDENCE = (
    "shared_token_field",
    "shared_token_shared",
    "shared_token_coverage",
)
# What the candidates table holds beside that: the operator's note, and
# when and by which run the pair was measured.
UNSHOWN = "decision_note, run_id, decided_at, detected_at, origin"
FAMILIES = {
    "tg_affiliation_candidates": "tg_channel_families",
    "yt_affiliation_candidates": "yt_channel_families",
}
# The candidate of the confirmed pair, whose review the bot records.
CANDIDATE = {
    "tg_affiliation_candidates": "2000000003",
    "yt_affiliation_candidates": "'UCfakeFamilyC00000000000'",
}
CHANNELS = {
    "tg_affiliation_candidates": "tg_channels",
    "yt_affiliation_candidates": "yt_channels",
}


@dataclass(frozen=True, slots=True)
class Side:
    """One platform's tables, and what a card reads of them."""

    offers: str
    candidates: str
    # A card's channels: their identity and review — on Telegram with what
    # the resolution queue asks of them, on YouTube from the stored payload.
    channels: str
    # What a seed's review carries beside its kind: a language on YouTube.
    seed_language: str = ""
    # Telegram's families view was the bot's from its role's own revision;
    # YouTube's this revision grants.
    families_granted_here: bool = False

    @property
    def candidate(self) -> str:
        return CANDIDATE[self.candidates]

    def evidence(self) -> str:
        """A pair's channels, signals and decision, as a card reads them."""
        columns = ", ".join(EVIDENCE[self.candidates])
        return f"SELECT {columns} FROM {self.candidates}"

    def families(self) -> str:
        return (
            f"SELECT channel_id, family_key FROM {FAMILIES[self.candidates]}"
        )

    def reads(self) -> list[str]:
        """Every read a card's way makes, as the bot makes them."""
        return [
            f"SELECT * FROM {self.offers}",
            self.evidence(),
            self.channels,
            self.families(),
        ]

    def taken_back(self) -> list[str]:
        """The reads this revision grants on tables that stay, which its
        downgrade takes back."""
        staying = [
            column
            for column in EVIDENCE[self.candidates]
            if column not in TOKEN_EVIDENCE
        ]
        return [f"SELECT {', '.join(staying)} FROM {self.candidates}"] + (
            [self.families()] if self.families_granted_here else []
        )


TELEGRAM = Side(
    offers="tg_affiliation_offers",
    candidates="tg_affiliation_candidates",
    channels=(
        "SELECT tg_id, username, title, status, resolved_at, resolve_attempts "
        "FROM tg_channels"
    ),
)
YOUTUBE = Side(
    offers="yt_affiliation_offers",
    candidates="yt_affiliation_candidates",
    channels=(
        "SELECT channel_id, status, lang FROM yt_channels; "
        "SELECT channel_id, payload FROM yt_raw_channels"
    ),
    seed_language=", review_language = 'en'",
    families_granted_here=True,
)
SIDES = pytest.mark.parametrize(
    "side", [TELEGRAM, YOUTUBE], ids=["telegram", "youtube"]
)


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("affiliation_offers", SEED)


@pytest.fixture(scope="module")
def as_sown(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    """The seed on a database no other test here writes to: a whole way is
    read off the cards' ids, and the tests between decide on them."""
    yield migrated_database("affiliation_offers_as_sown", SEED)


@SIDES
def test_the_bot_reads_what_a_card_shows(migrated: URL, side: Side) -> None:
    for statement in side.reads():
        asyncio.run(run_as(migrated, statement, role=BOT))


# Each on the row the seed left for it: the first offer is sent and
# undecided, the second confirmed with its candidate's review open.
WRITES = [
    (
        "UPDATE {offers} SET delivered_at = now(), message_id = 7, "
        "last_error = NULL WHERE review_channel_id IS NULL"
    ),
    "UPDATE {offers} SET attempts = attempts + 1, last_error = 'fake'",
    "UPDATE {offers} SET lost_at = now()",
    (
        "UPDATE {offers} SET decision = 'confirmed', decided_at = now() "
        "WHERE review_channel_id IS NULL"
    ),
    (
        "UPDATE {offers} SET decision = 'rejected', decided_at = now() "
        "WHERE review_channel_id IS NULL"
    ),
    (
        "UPDATE {offers} SET review_channel_id = {candidate} "
        "WHERE decision = 'confirmed' AND review_channel_id IS NULL"
    ),
    (
        "UPDATE {offers} SET review_delivered_at = now(), "
        "review_message_id = 8, review_last_error = NULL"
    ),
    (
        "UPDATE {offers} SET review_attempts = review_attempts + 1, "
        "review_last_error = 'fake'"
    ),
    (
        "UPDATE {offers} SET review_decision = 'seed', review_kind = 'media'"
        "{language}, review_decided_at = now() "
        "WHERE review_channel_id IS NOT NULL"
    ),
    (
        "UPDATE {offers} SET review_decision = 'maybe', "
        "review_decided_at = now() WHERE review_channel_id IS NOT NULL"
    ),
    (
        "UPDATE {offers} SET review_decision = 'rejected', "
        "review_reject_reason = 'crypto', review_decided_at = now() "
        "WHERE review_channel_id IS NOT NULL"
    ),
]


@SIDES
@pytest.mark.parametrize("statement", WRITES)
def test_the_bot_records_each_card_and_each_decision(
    migrated: URL, side: Side, statement: str
) -> None:
    asyncio.run(
        run_as(
            migrated,
            statement.format(
                offers=side.offers,
                candidate=side.candidate,
                language=side.seed_language,
            ),
            role=BOT,
        )
    )


# The bot's pass and the presses, by the code's own statements and in the
# order it makes them, on offers 1 to 4 as the seed left them: what each
# returned under the role. The statements written out above could name
# another column than the code does; these cannot.


# Offer 1 before any press: its pair's card sent, live, nothing decided.
# A platform's state carries what its review does beside, as keywords.
def _undecided[State](state: type[State], **language: YtLang | None) -> State:
    return state(
        sent=True,
        withdrawn=False,
        decision=None,
        review_sent=False,
        review_decision=None,
        review_kind=None,
        **language,
        review_reason=None,
    )


async def _telegram_pass(session: AsyncSession) -> tuple[object, ...]:
    claimed = await tg_families.claim_cards(session)
    await tg_families.mark_card_sent(
        session, claimed[0].id, at=AT, message_id=8
    )
    await tg_families.mark_card_failed(session, claimed[0].id, error="fake")
    pressed = await tg_families.offer_state(session, 1)
    drawn = await tg_families.card(session, 1)
    recorded = await tg_families.record_decision(
        session, 1, decision=AffiliationDecision.CONFIRMED
    )
    taken = await tg_families.record_decision(
        session, 1, decision=AffiliationDecision.REJECTED
    )
    started = await tg_families.start_review(session, 1, channel_id=2000000002)
    reviews = await tg_families.claim_reviews(session)
    await tg_families.mark_review_sent(session, 1, at=AT, message_id=9)
    await tg_families.mark_review_failed(session, 1, error="fake")
    reviewed = await tg_families.record_review(
        session, 1, status=ChannelStatus.SEED, kind=ChannelKind.MEDIA
    )
    stale = await tg_families.stale_cards(session)
    await tg_families.mark_card_lost(session, stale[0].id, at=AT)
    return (
        [one.id for one in claimed],
        pressed,
        # The card as the bot draws it: which name the shared token sat in.
        (
            (
                drawn.id,
                drawn.decision,
                drawn.evidence.about_direction,
                drawn.evidence.shared_token,
                drawn.evidence.shared_token_field,
                drawn.evidence.shared_token_shared,
            )
            if drawn
            else None
        ),
        recorded,
        taken,
        started,
        [(one.id, one.review_channel_id) for one in reviews],
        reviewed,
        [one.id for one in stale],
    )


async def _youtube_pass(session: AsyncSession) -> tuple[object, ...]:
    english = await yt_families.claim_cards(session, YtAlertRoute.EN)
    russian = await yt_families.claim_cards(session, YtAlertRoute.RU)
    await yt_families.mark_card_sent(
        session, russian[0].id, at=AT, message_id=8
    )
    await yt_families.mark_card_failed(session, russian[0].id, error="fake")
    pressed = await yt_families.offer_state(session, 1)
    drawn = await yt_families.card(session, 1)
    recorded = await yt_families.record_decision(
        session, 1, decision=AffiliationDecision.CONFIRMED
    )
    taken = await yt_families.record_decision(
        session, 1, decision=AffiliationDecision.REJECTED
    )
    started = await yt_families.start_review(
        session, 1, channel_id="UCfakeFamilyB00000000000"
    )
    pressing = await yt_families.offer_state(session, 1)
    reviews = await yt_families.claim_reviews(session, YtAlertRoute.EN)
    await yt_families.mark_review_sent(session, 1, at=AT, message_id=9)
    await yt_families.mark_review_failed(session, 1, error="fake")
    reviewed = await yt_families.record_review(
        session,
        1,
        status=ChannelStatus.SEED,
        kind=YtChannelKind.PERSONAL,
        language=YtLang.RU,
    )
    stale_english = await yt_families.stale_cards(session, YtAlertRoute.EN)
    stale_russian = await yt_families.stale_cards(session, YtAlertRoute.RU)
    await yt_families.mark_card_lost(session, stale_russian[0].id, at=AT)
    return (
        [one.id for one in english],
        [one.id for one in russian],
        pressed,
        # The card as the bot draws it: which name the shared token sat in.
        (
            (
                drawn.id,
                drawn.decision,
                drawn.a.payload,
                drawn.evidence.shared_token,
                drawn.evidence.shared_token_field,
                drawn.evidence.shared_token_shared,
            )
            if drawn
            else None
        ),
        recorded,
        taken,
        started,
        pressing,
        [(one.id, one.review_channel_id) for one in reviews],
        reviewed,
        [one.id for one in stale_english],
        [one.id for one in stale_russian],
    )


def test_the_bot_makes_telegram_s_whole_way(as_sown: URL) -> None:
    assert asyncio.run(as_role(as_sown, BOT, _telegram_pass)) == (
        [3],
        _undecided(tg_families.OfferState),
        (
            1,
            AffiliationDecision.PENDING,
            AboutDirection.MUTUAL,
            "fake",
            TokenField.USERNAME,
            2,
        ),
        True,
        False,
        True,
        # The older review first.
        [(2, 2000000003), (1, 2000000002)],
        True,
        [4],
    )


def test_the_bot_makes_youtube_s_whole_way(as_sown: URL) -> None:
    assert asyncio.run(as_role(as_sown, BOT, _youtube_pass)) == (
        [],
        [3],
        _undecided(yt_families.OfferState, review_language=None),
        (
            1,
            AffiliationDecision.PENDING,
            {"snippet": {"title": "Fake A", "customUrl": "@fake_family_a"}},
            "fake",
            YtTokenField.TITLE,
            1,
        ),
        True,
        False,
        True,
        # With the review begun: the candidate's stored language, as a
        # seed press asks by it.
        replace(
            _undecided(
                yt_families.OfferState,
                review_language=None,
                known_language=YtLang.EN,
            ),
            decision=AffiliationDecision.CONFIRMED,
        ),
        [(2, "UCfakeFamilyC00000000000"), (1, "UCfakeFamilyB00000000000")],
        True,
        [],
        [4],
    )


@SIDES
@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO {offers} DEFAULT VALUES",
        "DELETE FROM {offers}",
        # Raised by the detection, withdrawn by a family command, applied by
        # the detection pass: none of it is the bot's to write.
        "UPDATE {offers} SET score = 9",
        "UPDATE {offers} SET raised_at = now()",
        "UPDATE {offers} SET withdrawn_at = now()",
        "UPDATE {offers} SET applied_at = now(), applied = true",
        "UPDATE {offers} SET review_applied_at = now(), review_applied = true",
    ],
)
def test_the_bot_writes_no_other_column_of_an_offer(
    migrated: URL, side: Side, statement: str
) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(migrated, statement.format(offers=side.offers), role=BOT)
        )


@SIDES
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE {candidates} SET decision = 'confirmed', decided_at = now()",
        "UPDATE {candidates} SET decision = 'rejected', decided_at = now()",
        "UPDATE {candidates} SET decision = 'pending', decided_at = NULL",
        # Raised by the detection, and taken back by it when no signal
        # proposes the pair: none of it is the bot's to write.
        "DELETE FROM {candidates}",
        f"SELECT {UNSHOWN} FROM {{candidates}}",
    ],
)
def test_the_bot_cannot_decide_a_pair(
    migrated: URL, side: Side, statement: str
) -> None:
    """The write a leaked token must not have: what makes a family, what
    removes a pair's question, and what the operator wrote beside it."""
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(
                migrated,
                statement.format(candidates=side.candidates),
                role=BOT,
            )
        )


@SIDES
def test_the_bot_cannot_review_a_channel(migrated: URL, side: Side) -> None:
    table = CHANNELS[side.candidates]
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(migrated, f"UPDATE {table} SET status = 'maybe'", role=BOT)
        )


@SIDES
def test_the_reader_selects_the_offers(migrated: URL, side: Side) -> None:
    asyncio.run(run_as(migrated, f"SELECT * FROM {side.offers}", role=READER))


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    def offers() -> list[object]:
        return [
            asyncio.run(scalar_at(migrated, f"SELECT to_regclass('{table}')"))
            for table in ("tg_affiliation_offers", "yt_affiliation_offers")
        ]

    # What was granted on tables that stay, and goes with the downgrade.
    taken_back = [
        statement
        for side in (TELEGRAM, YOUTUBE)
        for statement in side.taken_back()
    ]

    assert offers() == ["tg_affiliation_offers", "yt_affiliation_offers"]

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert offers() == [None, None]
    for statement in taken_back:
        with pytest.raises(DBAPIError, match="permission denied"):
            asyncio.run(run_as(migrated, statement, role=BOT))

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert offers() == ["tg_affiliation_offers", "yt_affiliation_offers"]
    for side in (TELEGRAM, YOUTUBE):
        for statement in side.reads():
            asyncio.run(run_as(migrated, statement, role=BOT))


def test_the_token_s_evidence_goes_down_and_up_again(migrated: URL) -> None:
    """One step: the columns go, and with them what the bot was granted
    on them; back at head, the bot reads each of the three again."""
    evidence = [
        f"SELECT {column} FROM {side.candidates}"
        for side in (TELEGRAM, YOUTUBE)
        for column in TOKEN_EVIDENCE
    ]
    minimums = [
        f"SELECT min_token_coverage FROM {runs}"
        for runs in ("tg_affiliation_runs", "yt_affiliation_runs")
    ]

    down = alembic(migrated, "downgrade", BEFORE_TOKENS)
    assert down.returncode == 0, down.stdout + down.stderr
    for statement in evidence + minimums:
        with pytest.raises(DBAPIError, match="does not exist"):
            asyncio.run(run_as(migrated, statement))

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    for statement in evidence:
        asyncio.run(run_as(migrated, statement, role=BOT))
    for statement in minimums:
        asyncio.run(run_as(migrated, statement))
