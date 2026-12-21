"""The cards of the pairs across the platforms: sent by the bot's pass, and
pressed through the dispatcher.

The pass is the platforms' (`test_family_delivery.py`'s) with a third
source behind it: a cross pair's card goes to the admin DM, after
Telegram's own pairs' cards, and says over both platforms what confirming
the pair would join. A press on it goes as `test_bot_family_handlers`'
presses do on theirs. What is the pairs' own is a YouTube side the
inventory does not hold — named by its id, waiting for nothing, and
reviewed on the pair's card at once — and a candidate of either platform
reviewed under the buttons of its own. Ids, usernames, handles and titles
are fake and spelled so.
"""

import logging
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from test_bot_family_handlers import (
    PRESSER,
    REVIEW_MESSAGE,
    a_press,
    answered,
    datas,
    holds,
)
from test_bot_handlers import (
    ADMIN,
    ALL,
    CHAT,
    OfflineSession,
    Refusing,
    bot_on,
    calls,
    feed,
    labels,
)
from test_family_delivery import (
    CANDIDATE,
    NIGHT,
    NOW,
    SEED_N,
    TELEGRAM,
    TOPIC_TELEGRAM,
    Recorder,
    closing,
    configured,  # noqa: F401 - the autouse fixture, applied here too
    deliver,
    offers_of,
    read,
    scalar,
)
from xplat import (
    CONFIRMED,
    MESSAGE,
    OUTSIDE,
    SEED,
    X1,
    X2,
    X3,
    A,
    B,
    C,
    a_payload,
    marked_a_seed,
    offered,
    proposed,
    raising,
    store,
    telegram,
    youtube,
)

from itgraph.bot.app import configured_queues, send_family_review
from itgraph.bot.destinations import Destination, Platform
from itgraph.bot.family import (
    CROSS_TG_REVIEW,
    CROSS_YT_REVIEW,
    Offers,
    first_step,
    pair_step,
)
from itgraph.db import affiliation_offers as cross
from itgraph.db.affiliation import (
    confirm_affiliation,
    reject_affiliation,
    withdraw_affiliation,
)
from itgraph.db.models import YtChannel, YtLang
from itgraph.db.session import Database
from itgraph.db.tg_channels import confirm_affiliation as confirm_telegram
from itgraph.db.tg_channels import record_channel_resolved
from itgraph.db.yt_channels import confirm_affiliation as confirm_youtube

NOTES = (A, "fake_notes", "Fake Notes", SEED)
POD = (B, "fake_pod", "Fake Pod", CANDIDATE)
QUIET = (C, "fake_quiet", "Quiet Notes", SEED)
ONE = a_payload(1, handle="fake_one", title="Video One")
TWO = a_payload(2, handle="fake_two", title="Video Two", language="ru")
FAMILY, NOT_FAMILY = "✅ Семья", "❌ Не семья"

TG_NAMED = '<a href="https://t.me/fake_notes">@fake_notes</a>'
YT_NAMED = '<a href="https://www.youtube.com/@fake_one">«Video One»</a>'
# A YouTube channel as the candidate's card names it — the card a candidate
# gets on either platform, where the title goes bare.
YT_BARE = '<a href="https://www.youtube.com/@fake_one">Video One</a>'
HEAD = f"🌳 Возможно, семья: {TG_NAMED} и {YT_NAMED}"
# The card of the seed pair `sown` raises, as the bot draws and sends it.
CARD = f"{HEAD}\n\nСклеит: {TG_NAMED} и {YT_NAMED} — пока по одному."
# The message the candidate's card under a pair's goes as, as the offline
# Bot API answers a send.
SENT_MESSAGE = 2


def pair_text(
    telegram: str = "@fake_notes", youtube: str = "«Video One»"
) -> str:
    """A pair across the platforms' card as Telegram holds it, its links
    left out."""
    return (
        f"🌳 Возможно, семья: {telegram} и {youtube}\n\n"
        f"Склеит: {telegram} и {youtube} — пока по одному."
    )


async def sown(database: Database) -> None:
    """A Telegram seed and a YouTube one, its payload stored."""
    await telegram(database, NOTES)
    await youtube(database, (X1, SEED), payloads={X1: ONE})


async def offers(database: Database) -> list[dict[str, Any]]:
    """What the offers hold of their cards and of what was decided on
    them, oldest row first. A review sits in the group of the platform the
    reviewed channel is of: ``tg_…`` or ``yt_…``."""
    return await read(
        database,
        "SELECT id, delivered_at IS NOT NULL AS card_sent, message_id, "
        "lost_at IS NOT NULL AS retired, "
        "decision::text, decided_at IS NOT NULL AS decided, "
        "withdrawn_at IS NOT NULL AS withdrawn, "
        "review_tg_channel_id, review_yt_channel_id, "
        "review_tg_delivered_at IS NOT NULL AS tg_card_sent, "
        "review_tg_message_id, review_tg_attempts, "
        "review_tg_decision::text AS tg_review, "
        "review_tg_kind::text AS tg_kind, "
        "review_tg_reject_reason::text AS tg_reason, "
        "review_yt_delivered_at IS NOT NULL AS yt_card_sent, "
        "review_yt_message_id, review_yt_attempts, "
        "review_yt_decision::text AS yt_review, "
        "review_yt_kind::text AS yt_kind, "
        "review_yt_language::text AS yt_language, "
        "review_yt_reject_reason::text AS yt_reason "
        "FROM affiliation_offers ORDER BY id",
    )


async def press(
    database_url: str,
    data: str,
    *,
    message_id: int = MESSAGE,
    text: str | None = None,
    destinations: list[Destination] | None = None,
    bot: Bot | None = None,
) -> OfflineSession:
    """Drive one press through the dispatcher, on a card of a cross pair's
    as Telegram holds it — the pair's, or the candidate's under it, by
    ``message_id`` — with ``text`` what the chat holds where it is not the
    pair's card as it was sent."""
    _, session = await feed(
        database_url,
        a_press(
            data,
            message_id=message_id,
            text=pair_text()
            if text is None and message_id == MESSAGE
            else text or "",
        ),
        bot=bot,
        destinations=destinations,
    )
    return session


# --- the pass -------------------------------------------------------------


@pytest.mark.parametrize("language", ["ru", "en"])
async def test_a_cross_pair_s_card_goes_to_telegram_s_destination(
    database: Database, language: str
) -> None:
    """Whatever the language of the YouTube seed — which chooses the topic
    of a YouTube alert: a pair across the platforms goes to the admin DM,
    with no topic."""
    await sown(database)
    async with database.session() as session:
        record = await session.get(YtChannel, X1)
        assert record is not None
        record.lang = YtLang(language)
    offer_id = await offered(database, (A, X1), sent=False)
    sender = Recorder()

    stats = await deliver(database, sender)

    [card] = sender.sent
    assert card[1].platform is Platform.TELEGRAM
    assert card[1].chat_id == ADMIN
    assert card[1].topic_id is None
    assert card[0] == CARD
    # No link preview: a card of two links previews neither.
    assert card[2] is False
    assert card[3] == pair_step(offer_id, Offers.CROSS)
    assert card[4] is None
    assert stats.families == 1


async def test_nothing_goes_in_quiet_hours(database: Database) -> None:
    """Raised in the night: the card waits for Telegram's destination's
    quiet hours to end, and goes at the first pass after them."""
    await sown(database)
    await offered(database, (A, X1), sent=False)
    sender = Recorder()

    night = await deliver(database, sender, now=NIGHT)

    assert sender.sent == []
    assert night.families == 0
    assert not (await offers(database))[0]["card_sent"]

    await deliver(database, sender, now=NOW)

    assert len(sender.sent) == 1
    assert (await offers(database))[0]["card_sent"]


@pytest.mark.parametrize(
    ("families", "joins"),
    [
        ((), f"{TG_NAMED} и {YT_NAMED} — пока по одному."),
        (
            "telegram",
            (
                f"семью {TG_NAMED} (3 канала в Telegram) и семью "
                f"{YT_NAMED} (1 канал на YouTube)."
            ),
        ),
        (
            "youtube",
            (
                f"семью {TG_NAMED} (1 канал в Telegram) и семью "
                f"{YT_NAMED} (2 канала на YouTube)."
            ),
        ),
        (
            "telegram+youtube",
            (
                f"семью {TG_NAMED} (3 канала в Telegram) и семью "
                f"{YT_NAMED} (2 канала на YouTube)."
            ),
        ),
        (
            "across",
            (
                f"семью {TG_NAMED} (2 канала в Telegram, 1 на YouTube) "
                f"и семью {YT_NAMED} (1 канал на YouTube)."
            ),
        ),
    ],
    ids=[
        "two channels",
        "a Telegram family",
        "a YouTube family",
        "a family on each side",
        "a family already across the platforms",
    ],
)
async def test_a_card_says_what_confirming_the_pair_joins(
    database: Database, families: str, joins: str
) -> None:
    """Read as the pair stands when the card is drawn: on each side the
    channel alone or its family, with how many channels it holds on each
    platform — one of a family already joined across the platforms, its
    own platform first."""
    await telegram(database, NOTES, POD, QUIET)
    await youtube(
        database, (X1, SEED), (X2, SEED), (X3, SEED), payloads={X1: ONE}
    )
    async with database.session() as session:
        if "telegram" in families:
            await confirm_telegram(session, [A, B, C])
        if "youtube" in families:
            await confirm_youtube(session, [X1, X3])
        if families == "across":
            await confirm_telegram(session, [A, B])
            await confirm_affiliation(session, (B, X2))
    await offered(database, (A, X1), sent=False)
    sender = Recorder()

    await deliver(database, sender)

    [card] = sender.sent
    assert card[0].splitlines()[2] == f"Склеит: {joins}"


async def test_the_signals_a_pair_was_stored_with_reach_its_card(
    database: Database,
) -> None:
    """A sentence per signal that proposed the pair, each with what it
    measured, and no score."""
    await sown(database)
    await offered(
        database,
        (A, X1),
        0.87,
        sent=False,
        same_handle=True,
        video_count=6,
        video_chat_count=1,
    )
    sender = Recorder()

    await deliver(database, sender)

    assert [card[0] for card in sender.sent] == [
        (
            f"{CARD}\n\nОдинаковый юзернейм: {TG_NAMED}. Канал ссылается на "
            f"{TG_NAMED} в 6 видео, 1 из них — на чат."
        )
    ]


async def test_a_card_names_a_missing_youtube_channel_by_its_id_and_waits_for_nothing(
    database: Database,
) -> None:
    """No record and no payload: the card goes at the first pass outside
    quiet hours, naming the channel by its id, linked to the channel."""
    await telegram(database, NOTES)
    offer_id = await offered(database, (A, OUTSIDE), sent=False)
    sender = Recorder()

    stats = await deliver(database, sender)

    assert stats.families == 1
    [card] = sender.sent
    linked = (
        f'<a href="https://www.youtube.com/channel/{OUTSIDE}">{OUTSIDE}</a>'
    )
    assert card[0] == (
        f"🌳 Возможно, семья: {TG_NAMED} и {linked}"
        f"\n\nСклеит: {TG_NAMED} и {linked} — пока по одному."
    )
    assert card[3] == pair_step(offer_id, Offers.CROSS)


async def test_a_telegram_channel_with_no_username_is_named_by_its_title(
    database: Database,
) -> None:
    """Resolved to a title and no username: nothing to link, and an id
    alone nothing a person can open. The card names it by the title, and
    says its platform beside it where it stands next to the YouTube
    channel, which may carry the same title."""
    await telegram(database, (A, None, "Fake Notes", SEED))
    async with database.session() as session:
        await record_channel_resolved(
            session, A, username=None, title="Fake Notes", is_chat=False
        )
    await youtube(database, (X1, SEED), payloads={X1: ONE})
    await offered(database, (A, X1), sent=False, same_title=True)
    sender = Recorder()

    stats = await deliver(database, sender)

    assert stats.families == 1
    [card] = sender.sent
    assert card[0] == (
        f"🌳 Возможно, семья: «Fake Notes» в Telegram и {YT_NAMED}"
        f"\n\nСклеит: «Fake Notes» в Telegram и {YT_NAMED} — пока по одному."
        "\n\nОдинаковое название."
    )


@pytest.mark.parametrize("elsewhere", ["confirmed", "rejected", "one family"])
async def test_a_pair_reviewed_elsewhere_is_not_sent(
    database: Database, elsewhere: str
) -> None:
    """Decided with a family command, or made one family through other
    pairs, before its card went: the pass closes the offer unsent, and no
    run raises the pair again."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, SEED), (X2, SEED))
    await offered(database, (A, X1), sent=False)
    async with database.session() as session:
        if elsewhere == "confirmed":
            await confirm_affiliation(session, (A, X1))
        elif elsewhere == "rejected":
            await reject_affiliation(session, (A, X1))
        else:
            await confirm_telegram(session, [A, B])
            await confirm_affiliation(session, (B, X1))
    sender = Recorder()

    stats = await deliver(database, sender)

    assert sender.sent == []
    assert stats.families == 0
    [row] = await offers(database)
    assert (row["card_sent"], row["message_id"]) == (True, None)
    assert await raising(database) == []


async def test_the_telegram_destination_sends_telegram_s_cards_and_then_the_cross_ones(
    database: Database,
) -> None:
    """Strongest first among Telegram's pairs, and strongest first among
    the pairs across the platforms after them: no order reaches across the
    two."""
    await TELEGRAM.channels(
        database,
        (SEED_N, "seed", SEED),
        (2, "other", CANDIDATE),
        (3, "third", CANDIDATE),
    )
    telegram_weak = await TELEGRAM.pair(database, SEED_N, 2, score=1.0)
    telegram_strong = await TELEGRAM.pair(database, SEED_N, 3, score=2.0)
    await telegram(database, NOTES)
    await youtube(database, (X1, SEED), (X2, SEED))
    cross_strong = await offered(database, (A, X1), 0.9, sent=False)
    cross_weak = await offered(database, (A, X2), 0.8, sent=False)
    sender = Recorder()

    stats = await deliver(database, sender)

    assert stats.families == 4
    assert offers_of(sender.sent) == [
        telegram_strong,
        telegram_weak,
        cross_strong,
        cross_weak,
    ]
    assert [card[3][0][0][1].split(":")[0] for card in sender.sent] == [
        "tf",
        "tf",
        "cf",
        "cf",
    ]
    assert {card[1].chat_id for card in sender.sent} == {ADMIN}
    assert {card[1].topic_id for card in sender.sent} == {None}


# --- a card that lost its question says so ---------------------------------


async def test_the_other_cards_of_a_group_say_already_one_family(
    database: Database,
) -> None:
    """Cards sent for three cross pairs of one group of channels — two
    families the operator knows, one on each platform — none answered; one
    of them confirmed from the command line joins the families, and the
    other two are one family through it."""
    await telegram(database, NOTES, POD)
    await youtube(database, (X1, SEED), (X2, SEED), payloads={X1: ONE})
    async with database.session() as session:
        await confirm_telegram(session, [A, B])
        await confirm_youtube(session, [X1, X2])
    await store(
        database,
        [
            proposed((A, X1), 3.0),
            proposed((B, X1), 2.0),
            proposed((A, X2), 1.0),
        ],
    )
    async with database.session() as session:
        # Strongest first, in messages of their own.
        for message_id, offer in enumerate(
            await cross.raise_offers(session), 501
        ):
            await cross.mark_card_sent(
                session, offer.id, at=NOW, message_id=message_id
            )
        await confirm_affiliation(session, (A, X1))
    sender = Recorder()

    stats = await deliver(database, sender)

    assert {
        message_id: closing(text) for message_id, text in sender.closed
    } == {
        501: "Семья — размечено не в боте",
        502: "Уже в одной семье",
        503: "Уже в одной семье",
    }
    assert ", 3 family card(s) closed" in stats.line()
    assert all(row["retired"] for row in await offers(database))

    # Marked: no pass edits them again.
    again = Recorder()
    await deliver(database, again)
    assert again.closed == []


@pytest.mark.parametrize("now", [NOW, NIGHT], ids=["by day", "at night"])
@pytest.mark.parametrize(
    ("elsewhere", "drawn", "line"),
    [
        # Confirmed: the two are one family now, and the card says so.
        (
            "confirmed",
            (
                f"{HEAD}\n\nСклеит: семью {TG_NAMED} (1 канал в Telegram, "
                f"1 на YouTube) и семью {YT_NAMED} (1 канал на YouTube, "
                "1 в Telegram)."
            ),
            "Семья — размечено не в боте",
        ),
        ("rejected", CARD, "Не семья — размечено не в боте"),
    ],
)
async def test_a_card_whose_pair_was_decided_with_a_family_command_says_so(
    database: Database, now: datetime, elsewhere: str, drawn: str, line: str
) -> None:
    """The card is drawn again as it would be drawn now, with the line
    that says its question is closed under it — whatever the hour: an
    edit, which sends nothing into the chat."""
    await sown(database)
    await offered(database, (A, X1))
    decide = (
        confirm_affiliation if elsewhere == "confirmed" else reject_affiliation
    )
    async with database.session() as session:
        await decide(session, (A, X1))
    sender = Recorder()

    stats = await deliver(database, sender, now=now)

    assert sender.closed == [(MESSAGE, f"{drawn}\n\n{line}")]
    assert stats.closed == 1
    assert (await offers(database))[0]["retired"]


async def test_a_message_the_chat_no_longer_holds_is_given_up(
    database: Database,
) -> None:
    await sown(database)
    await offered(database, (A, X1))
    async with database.session() as session:
        await reject_affiliation(session, (A, X1))
    sender = Recorder(gone=frozenset({MESSAGE}))

    stats = await deliver(database, sender)

    assert len(sender.closed) == 1
    assert (stats.given_up, stats.closed) == (1, 0)
    assert (await offers(database))[0]["retired"]

    # Recorded, so that it is not asked for again.
    again = Recorder()
    await deliver(database, again)
    assert again.closed == []


# --- a press on the pair's card -------------------------------------------


@pytest.mark.parametrize(
    ("button", "decision", "line"),
    [("yes", "confirmed", FAMILY), ("no", "rejected", NOT_FAMILY)],
)
async def test_a_pair_s_button_records_once_and_says_it(
    database_url: str,
    database: Database,
    button: str,
    decision: str,
    line: str,
) -> None:
    """Two seeds: nothing is left to review, so only the pair is decided,
    and no second card goes."""
    await sown(database)
    offer_id = await offered(database, (A, X1))

    session = await press(database_url, f"cf:{offer_id}:{button}")

    assert holds(
        (await offers(database))[0],
        decision=decision,
        decided=True,
        review_tg_channel_id=None,
        review_yt_channel_id=None,
    )
    (edit,) = calls(session, "EditMessageText")
    assert edit.text == f"{pair_text()}\n\n{line}"
    assert (edit.chat_id, edit.message_id) == (CHAT, MESSAGE)
    assert edit.reply_markup is None
    assert calls(session, "SendMessage") == []


async def test_a_second_press_on_a_pair_s_card_is_told_so(
    database_url: str, database: Database
) -> None:
    await sown(database)
    offer_id = await offered(database, (A, X1))
    await press(database_url, f"cf:{offer_id}:yes")

    late = await press(
        database_url, f"cf:{offer_id}:no", text=f"{pair_text()}\n\n{FAMILY}"
    )

    assert answered(late) == ["уже размечено"]
    # The card in the chat already says it: only its buttons go.
    (edit,) = calls(late, "EditMessageReplyMarkup")
    assert edit.reply_markup is None
    assert calls(late, "EditMessageText") == []
    assert holds(
        (await offers(database))[0], decision="confirmed", decided=True
    )


async def test_nobody_who_pressed_is_recorded(
    database_url: str,
    database: Database,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await sown(database)
    offer_id = await offered(database, (A, X1))

    with caplog.at_level(logging.DEBUG):
        await press(database_url, f"cf:{offer_id}:yes")

    row = await scalar(
        database, "SELECT o::text FROM affiliation_offers o", {}
    )
    assert isinstance(row, str)
    for trace in (str(PRESSER.id), "Fakename", "fake_presser"):
        assert trace not in row
        assert trace not in caplog.text


@pytest.mark.parametrize(
    "data", ["cf:99999:yes", "ct:99999:maybe", "cy:99999:maybe"]
)
async def test_an_offer_this_database_lacks_is_answered_and_writes_nothing(
    database_url: str, data: str
) -> None:
    """A press on either card's buttons, on an id no offer has."""

    session = await press(database_url, data)

    assert answered(session) == ["нет такого предложения"]
    assert calls(session, "EditMessageText") == []
    assert calls(session, "SendMessage") == []


async def test_a_pair_s_card_the_bot_did_not_send_decides_nothing(
    database_url: str, database: Database
) -> None:
    await sown(database)
    offer_id = await offered(database, (A, X1), sent=False)

    session = await press(database_url, f"cf:{offer_id}:yes")

    assert answered(session) == ["нет такого предложения"]
    assert holds((await offers(database))[0], decision=None, decided=False)
    assert calls(session, "EditMessageText") == []


async def test_a_withdrawn_pair_is_offered_again_and_the_earlier_card_left(
    database_url: str, database: Database
) -> None:
    """Confirmed on its card, and the confirmation withdrawn with a family
    command: the next run raises the pair again, a new card goes, and the
    card already in the chat stays as it was — its buttons answering that
    the decision was withdrawn."""
    await sown(database)
    first = await offered(database, (A, X1))
    await press(database_url, f"cf:{first}:yes")
    async with database.session() as session:
        await withdraw_affiliation(session, (A, X1))
    [again] = await raising(database)
    sender = Recorder()

    await deliver(database, sender)

    assert offers_of(sender.sent) == [again.id]
    assert sender.closed == []
    earlier, new = await offers(database)
    assert (
        earlier["message_id"],
        earlier["decision"],
        earlier["withdrawn"],
    ) == (MESSAGE, "confirmed", True)
    assert new["card_sent"] and new["message_id"]

    late = await press(
        database_url, f"cf:{first}:no", text=f"{pair_text()}\n\n{FAMILY}"
    )

    assert answered(late) == ["решение отозвано"]
    assert calls(late, "EditMessageText") == []
    assert calls(late, "SendMessage") == []
    earlier, _ = await offers(database)
    assert (earlier["decision"], earlier["retired"]) == ("confirmed", False)


# --- the candidate's card under a confirmed cross pair ---------------------


@dataclass(frozen=True, slots=True)
class ToReview:
    """A cross pair whose «Да» leaves one channel to review: its offer, the
    group its review is written in, the reviewed channel, the pair's card
    and the candidate's as Telegram holds them — links left out — the
    candidate's card as the pass draws it, and the prefix of its buttons."""

    offer_id: int
    # The review group the reviewed channel's card is written in: the
    # platform's own.
    group: cross.Platform
    channel: int | str
    pair: str
    held: str
    card: str
    prefix: str


REVIEWED = ["telegram", "youtube", "missing"]


def candidate_card(named: str, also: str, seed: str) -> str:
    """The candidate's card — the card a candidate gets on either platform:
    the channel, what is said after its name, and the seed it is one family
    with now. As the pass draws it with its links, or as the chat holds it
    without them."""
    said = f"{named} — {also}" if also else named
    return (
        f"🌱 Канал из новой семьи\n{said}\n"
        f"Теперь в одной семье с {seed}. Разметить?"
    )


async def to_review(database: Database, reviewed: str) -> ToReview:
    """A pair raised and its card sent, with for a candidate a Telegram
    channel, a YouTube one, or a YouTube channel the inventory does not
    hold."""
    if reviewed == "telegram":
        await telegram(database, NOTES, POD)
        await youtube(database, (X1, SEED), payloads={X1: ONE})
        return ToReview(
            await offered(database, (B, X1)),
            "tg",
            B,
            pair_text("@fake_pod"),
            candidate_card("@fake_pod", "«Fake Pod»", "Video One"),
            candidate_card(
                '<a href="https://t.me/fake_pod">@fake_pod</a>',
                "«Fake Pod»",
                YT_BARE,
            ),
            CROSS_TG_REVIEW,
        )
    await telegram(database, NOTES)
    if reviewed == "youtube":
        await youtube(database, (X2, CANDIDATE), payloads={X2: TWO})
        return ToReview(
            await offered(database, (A, X2)),
            "yt",
            X2,
            pair_text(youtube="«Video Two»"),
            candidate_card("Video Two", "@fake_two", "@fake_notes"),
            candidate_card(
                '<a href="https://www.youtube.com/@fake_two">Video Two</a>',
                "@fake_two",
                TG_NAMED,
            ),
            CROSS_YT_REVIEW,
        )
    assert reviewed == "missing"
    return ToReview(
        await offered(database, (A, OUTSIDE)),
        "yt",
        OUTSIDE,
        pair_text(youtube=OUTSIDE),
        candidate_card(OUTSIDE, "", "@fake_notes"),
        candidate_card(
            f'<a href="https://www.youtube.com/channel/{OUTSIDE}">{OUTSIDE}</a>',
            "",
            TG_NAMED,
        ),
        CROSS_YT_REVIEW,
    )


@pytest.mark.parametrize("reviewed", REVIEWED)
async def test_yes_on_a_pair_with_a_candidate_sends_its_card_at_once(
    database_url: str, database: Database, reviewed: str
) -> None:
    """Whatever the hour: every destination here is inside its quiet hours
    at the moment of the press, and the card goes all the same — a reply
    to the pair's card, in the destination the pair's card is in:
    Telegram's, for a cross pair."""
    candidate = await to_review(database, reviewed)
    moment = datetime.now(UTC)
    # The hour that holds the moment, to the next one — past midnight too.
    hour = moment.astimezone(ZoneInfo("Europe/Moscow")).hour
    quiet = [
        replace(one, quiet_from=hour, quiet_to=(hour + 1) % 24) for one in ALL
    ]
    assert all(one.is_quiet(moment) for one in quiet)

    session = await press(
        database_url,
        f"cf:{candidate.offer_id}:yes",
        text=candidate.pair,
        destinations=quiet,
    )

    group = candidate.group
    assert holds(
        (await offers(database))[0],
        decision="confirmed",
        decided=True,
        **{
            f"review_{group}_channel_id": candidate.channel,
            f"{group}_card_sent": True,
            f"review_{group}_message_id": SENT_MESSAGE,
        },
    )
    (pair,) = calls(session, "EditMessageText")
    assert pair.text == f"{candidate.pair}\n\n{FAMILY}"
    (card,) = calls(session, "SendMessage")
    assert card.chat_id == CHAT
    assert card.message_thread_id is None
    # Under the pair's card.
    assert card.reply_parameters.message_id == MESSAGE
    assert card.text == candidate.card
    assert labels(card.reply_markup) == [
        "🌱 В сиды",
        "🤔 Может быть",
        "🚫 Отклонить",
    ]
    assert datas(card.reply_markup) == [
        f"{candidate.prefix}:{candidate.offer_id}:{step}"
        for step in ("seed", "maybe", "reject")
    ]


# What is decided on a candidate's card: the button, the second step it
# asks for where one is needed, and the line the card then gains — a seed's
# naming its language too where the channel's payload names one.
CHOICES = [
    ("seed", "kind:media", "✅ В сиды · медиа"),
    ("reject", "reason:crypto", "🚫 Отклонён · крипта"),
    ("maybe", None, "🤔 Может быть"),
]


@pytest.mark.parametrize(("choice", "second", "gains"), CHOICES)
@pytest.mark.parametrize("reviewed", REVIEWED)
async def test_a_candidate_s_card_is_reviewed_as_a_rising_card_is(
    database_url: str,
    database: Database,
    reviewed: str,
    choice: str,
    second: str | None,
    gains: str,
) -> None:
    """A seed of kind media, a rejection for a reason and a maybe decided
    on the card under a cross pair: in the group of the platform the
    reviewed channel is of, under its own kinds and reasons — and on
    YouTube a seed with the language the channel's payload names, or one
    asked for where it names none. Final: a later press changes nothing,
    and says what the row holds."""
    candidate = await to_review(database, reviewed)
    youtube = candidate.group == "yt"
    other = "yt" if not youtube else "tg"

    def data(step: str) -> str:
        return f"{candidate.prefix}:{candidate.offer_id}:{step}"

    await press(
        database_url, f"cf:{candidate.offer_id}:yes", text=candidate.pair
    )
    on_card = {"message_id": REVIEW_MESSAGE, "text": candidate.held}
    session = await press(database_url, data(choice), **on_card)
    if second is None:
        # Maybe is one press.
        assert calls(session, "EditMessageReplyMarkup") == []
    else:
        (shown,) = calls(session, "EditMessageReplyMarkup")
        # The reviewed channel's platform's step, under the family review's
        # prefix.
        if choice == "seed":
            assert labels(shown.reply_markup)[:2] == (
                ["👤 Личный", "🏢 Компания"]
                if youtube
                else ["👤 Личный", "📰 Агрегатор"]
            )
        else:
            assert ("📱 Гаджеты" if youtube else "🪙 Крипта") in labels(
                shown.reply_markup
            )
        assert labels(shown.reply_markup)[-1] == "↩️ Назад"
        assert all(
            button.startswith(f"{candidate.prefix}:{candidate.offer_id}:")
            for button in datas(shown.reply_markup)
        )

        session = await press(database_url, data(second), **on_card)
        if reviewed == "missing" and choice == "seed":
            # No payload names the channel's language: the kind press asks.
            (languages,) = calls(session, "EditMessageReplyMarkup")
            assert [
                (button.text, button.callback_data)
                for row in languages.reply_markup.inline_keyboard
                for button in row
            ] == [
                ("🇬🇧 EN", data("lang:media:en")),
                ("🇷🇺 RU", data("lang:media:ru")),
                ("🌐 Другой", data("lang:media:other")),
                ("↩️ Назад", data("back")),
            ]
            session = await press(
                database_url, data("lang:media:en"), **on_card
            )

    language = {"youtube": "ru", "missing": "en"}.get(reviewed)
    if choice != "seed":
        language = None
    line = gains + (f" · {language.upper()}" if language else "")
    decided = {
        "seed": ("seed", "media", None),
        "reject": ("rejected", None, "crypto"),
        "maybe": ("maybe", None, None),
    }[choice]
    group = candidate.group
    assert holds(
        (await offers(database))[0],
        **{
            f"{other}_review": None,
            f"{other}_card_sent": False,
            f"{group}_card_sent": True,
            f"review_{group}_attempts": 0,
            f"{group}_review": decided[0],
            f"{group}_kind": decided[1],
            f"{group}_reason": decided[2],
            **({"yt_language": language} if youtube else {}),
        },
    )
    (said,) = calls(session, "EditMessageText")
    assert said.text == f"{candidate.held}\n\n{line}"
    assert said.reply_markup is None

    # On a card the chat still holds as it was sent — the edit it should
    # have got missed — the decision is said again, as the row holds it.
    late = await press(database_url, data("maybe"), **on_card)

    assert answered(late) == ["уже размечено"]
    (again,) = calls(late, "EditMessageText")
    assert again.text == f"{candidate.held}\n\n{line}"
    assert again.reply_markup is None
    assert holds(
        (await offers(database))[0], **{f"{group}_review": decided[0]}
    )


@pytest.mark.parametrize("reviewed", REVIEWED)
async def test_a_candidate_s_card_a_press_could_not_send_is_sent_by_the_next_pass(
    database_url: str, database: Database, reviewed: str
) -> None:
    """Telegram refused it at the press: the attempt is counted in the
    group of the reviewed channel's platform, and the next pass sends the
    card under the pair's, to the admin DM — and no pass sends it twice."""
    candidate = await to_review(database, reviewed)
    group = candidate.group

    refused = await press(
        database_url,
        f"cf:{candidate.offer_id}:yes",
        text=candidate.pair,
        bot=bot_on(Refusing(send=True)),
    )

    # The pair is decided and its card says so; the candidate's card counts
    # an attempt and stays unsent — which is what the pass reads.
    assert holds(
        (await offers(database))[0],
        decision="confirmed",
        decided=True,
        **{
            f"review_{group}_channel_id": candidate.channel,
            f"{group}_card_sent": False,
            f"review_{group}_attempts": 1,
        },
    )
    (pair,) = calls(refused, "EditMessageText")
    assert pair.text == f"{candidate.pair}\n\n{FAMILY}"

    sender = Recorder()
    stats = await deliver(database, sender)

    assert stats.families == 1
    assert offers_of(sender.sent) == [candidate.offer_id]
    [card] = sender.sent
    assert card[0] == candidate.card
    assert card[1].chat_id == ADMIN
    assert card[1].topic_id is None
    assert card[3] == first_step(
        candidate.offer_id, Offers.CROSS, youtube=group == "yt"
    )
    # Under the pair's card, where the press meant it to go.
    assert card[4] == MESSAGE
    assert holds(
        (await offers(database))[0],
        **{f"{group}_card_sent": True, f"review_{group}_message_id": 7001},
    )

    # Marked sent: a later pass sends none of it again.
    again = Recorder()
    assert (await deliver(database, again)).families == 0
    assert again.sent == []


@pytest.mark.parametrize("reviewed", ["telegram", "youtube"])
async def test_a_candidate_reviewed_some_other_way_is_closed_unsent(
    database: Database, reviewed: str
) -> None:
    """Marked a seed by hand before its card went: the pass closes the card
    unsent, in the group of the reviewed channel's platform."""
    candidate = await to_review(database, reviewed)
    group = candidate.group
    await asked_for(database, candidate)
    if reviewed == "telegram":
        await telegram(database, (B, "fake_pod", "Fake Pod", SEED))
    else:
        await marked_a_seed(database, X2)

    stats = await deliver(database, Recorder())

    assert stats.families == 0
    assert holds(
        (await offers(database))[0],
        **{f"{group}_card_sent": True, f"review_{group}_message_id": None},
    )


async def asked_for(database: Database, candidate: ToReview) -> None:
    """The pair confirmed on its card and the candidate's review asked, as
    the press records them."""
    async with database.session() as session:
        await cross.record_decision(
            session, candidate.offer_id, decision=CONFIRMED
        )
        await cross.start_review(
            session,
            candidate.offer_id,
            platform=candidate.group,
            channel_id=candidate.channel,
        )


async def test_a_press_sends_the_candidate_s_card_of_its_own_offers(
    database: Database,
) -> None:
    """Offer ids are each table's own: Telegram's first offer and the
    first across the platforms share one. A press on a cross pair's card
    asks for its own source's card alone."""
    await TELEGRAM.channels(
        database, (SEED_N, "seed", SEED), (2, "candidate", CANDIDATE)
    )
    telegram_id = await TELEGRAM.pair(database, SEED_N, 2)
    await TELEGRAM.sent(database, telegram_id)
    await TELEGRAM.review_asked(database, telegram_id, 2)
    candidate = await to_review(database, "telegram")
    assert candidate.offer_id == telegram_id
    await asked_for(database, candidate)
    [destination] = [
        place
        for _, destinations in configured_queues()
        for place in destinations
        if place.topic_id == TOPIC_TELEGRAM
    ]
    sender = Recorder()

    await send_family_review(
        database, destination, sender, candidate.offer_id, offers=Offers.CROSS
    )

    assert [card[0] for card in sender.sent] == [candidate.card]
    assert holds(
        (await offers(database))[0],
        tg_card_sent=True,
        review_tg_message_id=7001,
    )


async def test_the_candidate_s_card_under_a_withdrawn_pair_answers_so(
    database_url: str, database: Database
) -> None:
    """The pair was confirmed on its card, its candidate's card went under
    it, and the confirmation was withdrawn with a family command: the
    candidate's card decides nothing, and answers that the pair's decision
    was withdrawn."""
    candidate = await to_review(database, "telegram")
    await press(
        database_url, f"cf:{candidate.offer_id}:yes", text=candidate.pair
    )
    async with database.session() as session:
        await withdraw_affiliation(session, (B, X1))

    session = await press(
        database_url,
        f"{candidate.prefix}:{candidate.offer_id}:seed",
        message_id=REVIEW_MESSAGE,
        text=candidate.held,
    )

    assert answered(session) == ["решение отозвано"]
    assert calls(session, "EditMessageReplyMarkup") == []
    assert holds((await offers(database))[0], tg_review=None, withdrawn=True)
