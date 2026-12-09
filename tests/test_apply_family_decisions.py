"""The decisions taken on family cards reaching the inventory, against a
`_test` database.

`itgraph apply-reviews` applies them — the `reviews` container of
`itgraph-detect`, within fifteen minutes of a press: each platform's
pairs, through the family commands' own functions, then the reviews of
the candidates on their cards, through a rising decision's rule. What is
read here is what the inventory holds afterwards, and what the offer
recorded of it.

Ids, usernames, handles and titles are fake and spelled so.
"""

import asyncio
from typing import Any

import pytest
from test_affiliation_offers_db import CONFIRMED, REJECTED, decide, review
from test_family_delivery import (
    BOTH,
    SEED,
    SEED_N,
    TELEGRAM,
    YOUTUBE,
    Platform,
    read,
)
from typer.testing import CliRunner
from xplat import offered, reviewed_on, telegram
from ytfakes import channel_id

from itgraph.cli import app
from itgraph.db import session as db_session
from itgraph.db import tg_affiliation, yt_affiliation
from itgraph.db.models import ChannelStatus
from itgraph.db.session import Database
from itgraph.derive.affiliation_offers import (
    ApplySummary,
    apply_telegram,
    apply_youtube,
)

runner = CliRunner()
MAYBE, REJECTED_CHANNEL = ChannelStatus.MAYBE, ChannelStatus.REJECTED
# The Telegram channel of the pair across the platforms `sown` stores.
CROSS_TG = 1001

# What an offer recorded of applying: the pair's decision and the review
# on the same row. `None` is a review never decided on the card.
PAIR_APPLIED = {
    "applied": True,
    "at": True,
    "review_applied": None,
    "review_at": False,
}
PAIR_NOT_APPLIED = {
    "applied": False,
    "at": True,
    "review_applied": None,
    "review_at": False,
}
BOTH_APPLIED = {
    "applied": True,
    "at": True,
    "review_applied": True,
    "review_at": True,
}
BOTH_NOT_APPLIED = {
    "applied": False,
    "at": True,
    "review_applied": False,
    "review_at": True,
}
REVIEW_NOT_APPLIED = {
    "applied": True,
    "at": True,
    "review_applied": False,
    "review_at": True,
}
PENDING = {"decision": "pending", "decided_at": None}


async def apply(database: Database, platform: Platform) -> ApplySummary:
    """`itgraph apply-reviews`' step for the platform."""
    if platform.youtube:
        return await apply_youtube(database)
    return await apply_telegram(database)


async def press(
    database: Database, platform: Platform, offer_id: int, decision: Any
) -> None:
    """«Да» or «Нет» on the pair's card, as the bot records it."""
    async with database.session() as session:
        assert await decide(session, platform, offer_id, decision)


async def press_review(
    database: Database,
    platform: Platform,
    offer_id: int,
    status: ChannelStatus,
    **choices: str,
) -> None:
    """A deciding press on the candidate's card, as the bot records it."""
    async with database.session() as session:
        assert await review(session, platform, offer_id, status, **choices)


async def the_pair(database: Database, platform: Platform) -> dict[str, Any]:
    """What the inventory holds of the pair."""
    (row,) = await read(
        database,
        f"SELECT decision::text, decided_at FROM {platform.candidates}",
    )
    return row


async def the_candidate(
    database: Database, platform: Platform
) -> dict[str, Any]:
    """What the inventory holds of the pair's candidate."""
    language = "lang::text, " if platform.youtube else ""
    (row,) = await read(
        database,
        "SELECT status::text, kind::text, reject_reason::text, "
        f"{language}reviewed_at IS NOT NULL AS reviewed "
        f"FROM {platform.inventory} "
        f"WHERE {platform.id_column} = '{platform.key(2)}'",
    )
    return row


async def recorded(
    database: Database, platform: Platform
) -> list[dict[str, Any]]:
    """What the offers recorded of applying, oldest row first."""
    return await read(
        database,
        "SELECT applied, applied_at IS NOT NULL AS at, review_applied, "
        "review_applied_at IS NOT NULL AS review_at "
        f"FROM {platform.offers} ORDER BY id",
    )


async def one_family(database: Database, platform: Platform) -> bool:
    """Whether the seed and its candidate are one family now, read as the
    inventory reads it: each one's family, or the channel itself where it
    is in none."""
    async with database.session() as session:
        families = yt_affiliation if platform.youtube else tg_affiliation
        keys = await families.family_keys(session)
    return families.family_of(
        keys, platform.key(SEED_N)
    ) == families.family_of(keys, platform.key(2))


# --- a pair's decision -----------------------------------------------------


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
@pytest.mark.parametrize(
    ("decision", "spelled"),
    [(CONFIRMED, "confirmed"), (REJECTED, "rejected")],
    ids=["yes", "no"],
)
async def test_a_pair_decided_in_the_bot_is_recorded(
    database: Database, platform: Platform, decision: Any, spelled: str
) -> None:
    """As a family command records the same decision, with when it was
    decided; and a confirmed pair makes its channels one family."""
    offer_id = await platform.offered(database)
    await press(database, platform, offer_id, decision)

    summary = await apply(database, platform)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (1, 0)
    pair = await the_pair(database, platform)
    assert (pair["decision"], pair["decided_at"] is not None) == (
        spelled,
        True,
    )
    assert await one_family(database, platform) is (decision is CONFIRMED)
    assert await recorded(database, platform) == [PAIR_APPLIED]


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_pair_decided_some_other_way_first_keeps_that_decision(
    database: Database, platform: Platform
) -> None:
    """«Да» pressed, and the pair rejected with a family command before
    the pass: it stays rejected, and the bot's decision is recorded as
    not applied."""
    offer_id = await platform.offered(database)
    await press(database, platform, offer_id, CONFIRMED)
    await platform.decide(database, SEED_N, 2, "rejected")

    summary = await apply(database, platform)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (0, 1)
    assert (await the_pair(database, platform))["decision"] == "rejected"
    assert await recorded(database, platform) == [PAIR_NOT_APPLIED]


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_pair_s_decision_is_applied_once(
    database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered(database)
    await press(database, platform, offer_id, CONFIRMED)
    await apply(database, platform)
    before = await the_pair(database, platform)

    again = await apply(database, platform)

    assert (again.pairs_applied, again.pairs_not_applied) == (0, 0)
    # Untouched: written again, it would carry a later moment.
    assert await the_pair(database, platform) == before


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_withdrawn_pair_s_decision_is_not_applied(
    database: Database, platform: Platform
) -> None:
    """«Да» pressed, and the pair's decision withdrawn by a family command
    before the pass: the offer no longer counts as an offer, so nothing is
    applied — and the row is settled as not applied, not left waiting."""
    offer_id = await platform.offered(database)
    await press(database, platform, offer_id, CONFIRMED)
    await platform.withdrawn(database)

    summary = await apply(database, platform)

    assert (summary.pairs_applied, summary.pairs_not_applied) == (0, 1)
    assert await the_pair(database, platform) == PENDING
    assert await recorded(database, platform) == [PAIR_NOT_APPLIED]


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_an_undecided_card_decides_nothing(
    database: Database, platform: Platform
) -> None:
    await platform.offered(database)

    summary = await apply(database, platform)

    assert (
        summary.pairs_applied,
        summary.pairs_not_applied,
        summary.reviews_applied,
        summary.reviews_not_applied,
    ) == (0, 0, 0, 0)
    assert await the_pair(database, platform) == PENDING


# --- the candidate's review ------------------------------------------------


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_seed_decided_on_a_candidate_s_card_is_recorded(
    database: Database, platform: Platform
) -> None:
    """As the platform's `mark` command records it: a seed of its kind,
    reviewed at that moment — on YouTube with its language."""
    offer_id = await platform.offered_for_review(database)
    await press_review(database, platform, offer_id, SEED, kind="media")

    summary = await apply(database, platform)

    assert (
        summary.pairs_applied,
        summary.reviews_applied,
        summary.reviews_not_applied,
    ) == (1, 1, 0)
    candidate = await the_candidate(database, platform)
    assert (candidate["status"], candidate["kind"], candidate["reviewed"]) == (
        "seed",
        "media",
        True,
    )
    if platform.youtube:
        assert candidate["lang"] == "ru"
    assert await recorded(database, platform) == [BOTH_APPLIED]


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_channel_reviewed_some_other_way_first_keeps_its_review(
    database: Database, platform: Platform
) -> None:
    """A rejection decided on a candidate's card, and the channel marked a
    seed with a `mark` command before the pass: it stays a seed, and the
    decision is recorded as not applied."""
    offer_id = await platform.offered_for_review(database)
    await press_review(
        database, platform, offer_id, REJECTED_CHANNEL, reason="crypto"
    )
    await platform.marked(database, 2, SEED)

    summary = await apply(database, platform)

    assert (summary.reviews_applied, summary.reviews_not_applied) == (0, 1)
    candidate = await the_candidate(database, platform)
    assert (candidate["status"], candidate["reject_reason"]) == ("seed", None)
    assert await recorded(database, platform) == [REVIEW_NOT_APPLIED]


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
@pytest.mark.parametrize(
    ("status", "spelled", "kind", "reason"),
    [
        (MAYBE, "maybe", None, None),
        (REJECTED_CHANNEL, "rejected", None, "crypto"),
    ],
    ids=["maybe", "rejected"],
)
async def test_a_maybe_and_a_rejection_land_as_marked(
    database: Database,
    platform: Platform,
    status: ChannelStatus,
    spelled: str,
    kind: None,
    reason: str | None,
) -> None:
    offer_id = await platform.offered_for_review(database)
    choices = {"reason": reason} if reason else {}
    await press_review(database, platform, offer_id, status, **choices)

    await apply(database, platform)

    candidate = await the_candidate(database, platform)
    assert (
        candidate["status"],
        candidate["kind"],
        candidate["reject_reason"],
    ) == (
        spelled,
        kind,
        reason,
    )


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_review_is_applied_once(
    database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)
    await press_review(database, platform, offer_id, MAYBE)
    await apply(database, platform)
    before = await the_candidate(database, platform)

    again = await apply(database, platform)

    assert (
        again.pairs_applied,
        again.pairs_not_applied,
        again.reviews_applied,
        again.reviews_not_applied,
    ) == (0, 0, 0, 0)
    assert await the_candidate(database, platform) == before


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_withdrawn_pair_s_review_is_not_applied(
    database: Database, platform: Platform
) -> None:
    """The review a withdrawn decision asked for goes with it: the channel
    is left a candidate, and the review is recorded as not applied."""
    offer_id = await platform.offered_for_review(database)
    await press_review(database, platform, offer_id, SEED)
    await platform.withdrawn(database)

    summary = await apply(database, platform)

    assert (
        summary.pairs_applied,
        summary.pairs_not_applied,
        summary.reviews_applied,
        summary.reviews_not_applied,
    ) == (0, 1, 0, 1)
    assert (await the_candidate(database, platform))["status"] == "candidate"
    assert await recorded(database, platform) == [BOTH_NOT_APPLIED]


# --- the command ----------------------------------------------------------


async def sown(database_url: str) -> None:
    """Telegram: a pair confirmed on its card and its candidate's review
    — both to land. YouTube: a pair confirmed on its card and rejected by
    a family command since, and its candidate's review on a channel marked
    a seed since — both not to land. Across the platforms: a pair
    confirmed on its card, naming a YouTube channel the inventory does not
    hold, and its review — both to land."""
    database = Database(database_url)
    try:
        offer_id = await TELEGRAM.offered_for_review(database)
        await press_review(database, TELEGRAM, offer_id, SEED)
        offer_id = await YOUTUBE.offered_for_review(database)
        await press_review(database, YOUTUBE, offer_id, SEED)
        await YOUTUBE.decide(database, SEED_N, 2, "rejected")
        await YOUTUBE.marked(database, 2, SEED)
        await telegram(database, (CROSS_TG, "fake_cross", "Fake Cross", SEED))
        offer_id = await offered(database, (CROSS_TG, channel_id(9)))
        await reviewed_on(database, offer_id, "yt", channel_id(9))
    finally:
        await database.dispose()


def test_the_command_s_lines_count_both_platforms_and_both_kinds(
    database_url: str, monkeypatch: Any
) -> None:
    asyncio.run(sown(database_url))
    original = db_session.Database
    monkeypatch.setattr(db_session, "Database", lambda: original(database_url))

    result = runner.invoke(app, ["apply-reviews"])

    assert result.exit_code == 0, result.output
    not_applied_pair = "not applied: the pair was decided some other way first"
    not_applied_review = (
        "not applied: the channel was reviewed some other way first"
    )
    telegram_line = (
        "telegram: 1 pair decision(s) applied, 0 "
        f"{not_applied_pair}; 1 review decision(s) applied, 0 "
        f"{not_applied_review}"
    )
    youtube_line = (
        "youtube: 0 pair decision(s) applied, 1 "
        f"{not_applied_pair}; 0 review decision(s) applied, 1 "
        f"{not_applied_review}"
    )
    # A review under a pair across the platforms goes unapplied for one
    # reason more: its pair's own decision did not land.
    cross_line = (
        "cross: 1 pair decision(s) applied, 0 "
        f"{not_applied_pair}; 1 review decision(s) applied, 0 "
        f"{not_applied_review}, or its pair's decision did not land"
    )
    assert result.output.splitlines() == [
        telegram_line,
        youtube_line,
        cross_line,
        # The rising offers' decisions, as before.
        f"0 decision(s) applied, 0 {not_applied_review}",
        f"youtube: 0 decision(s) applied, 0 {not_applied_review}",
    ]
