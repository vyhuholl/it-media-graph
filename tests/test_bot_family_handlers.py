"""A press on a possible family's cards, through the dispatcher.

Both platforms' pair's card — «Да» and «Нет» — and the candidate's card
sent under it, read as the rising press tests read theirs
(`test_bot_handlers`, `test_bot_yt_handlers`): a deciding press writes
once and redraws the card decided, without its buttons; a decided card
changes nothing; a withdrawn pair's cards answer so; and nobody who
pressed is recorded. Ids, usernames, handles and titles are fake and
spelled so.
"""

import logging
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from aiogram import Bot
from aiogram.dispatcher.event.bases import UNHANDLED
from aiogram.types import CallbackQuery, Chat, Message, Update, User
from sqlalchemy import text
from test_bot_handlers import (
    ADMIN,
    ALL,
    CHAT,
    STRANGER,
    YOUTUBE_EN,
    YOUTUBE_RU,
    OfflineSession,
    Refusing,
    bot_on,
    calls,
    feed,
    labels,
)
from test_family_delivery import (
    BOTH,
    SEED,
    TELEGRAM,
    YOUTUBE,
    Platform,
    Recorder,
    offers_of,
)
from ytfakes import channel_id, channel_resource

from itgraph.bot.app import BotStats, deliver_once
from itgraph.bot.destinations import Destination
from itgraph.bot.queues import TelegramQueue, YoutubeQueue
from itgraph.db.session import Database
from itgraph.db.yt_channels import store_payloads

PRESSER = User(
    id=ADMIN, is_bot=False, first_name="Fakename", username="fake_presser"
)
# The messages the two cards went in, as the seed keeps their ids.
PAIR_MESSAGE, REVIEW_MESSAGE = 501, 502
NOW = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
FAMILY, NOT_FAMILY = "✅ Семья", "❌ Не семья"


# --- what the bot is asked -------------------------------------------------


def pair_text(platform: Platform) -> str:
    """A pair's card as Telegram holds it, its links left out."""
    first, second = (
        ("Fake seed", "Fake other")
        if platform.youtube
        else ("@fake_seed", "@fake_other")
    )
    return (
        f"🌳 Возможно, семья: {first} и {second}\n"
        f"В описании {first} есть ссылка на {second}."
    )


def review_text(platform: Platform) -> str:
    """A candidate's card as Telegram holds it, its links left out."""
    channel, seed = (
        ("Fake other", "Fake seed")
        if platform.youtube
        else ("@fake_other", "@fake_seed")
    )
    return (
        f"🌱 Канал из новой семьи\n{channel}\n"
        f"Теперь в одной семье с {seed}. Разметить?"
    )


async def the_offer(database_url: str, platform: Platform) -> dict[str, Any]:
    """What the platform's one offer holds of its decisions and its cards."""
    language = "review_language::text, " if platform.youtube else ""
    database = Database(database_url)
    try:
        async with database.session() as session:
            row = (
                (
                    await session.execute(
                        text(
                            "SELECT decision::text, decided_at IS NOT NULL AS decided, "
                            "review_channel_id, "
                            "review_delivered_at IS NOT NULL AS review_sent, "
                            "review_message_id, review_attempts, "
                            "review_last_error IS NOT NULL AS review_failed, "
                            "review_decision::text, review_kind::text, "
                            f"{language}"
                            "review_reject_reason::text, "
                            "review_decided_at IS NOT NULL AS review_decided "
                            f"FROM {platform.offers}"
                        )
                    )
                )
                .mappings()
                .one()
            )
            return dict(row)
    finally:
        await database.dispose()


def holds(row: dict[str, Any], **expected: Any) -> bool:
    """Whether the offer holds what is named, of what was asked."""
    return all(row[key] == value for key, value in expected.items())


def a_press(
    data: str,
    *,
    chat_id: int = CHAT,
    message_id: int = PAIR_MESSAGE,
    text: str = "",
) -> Update:
    """A press on a card of the chat's, by someone with a name and a
    username, on the message the card is in as Telegram holds it."""
    return Update(
        update_id=5,
        callback_query=CallbackQuery(
            id="4",
            from_user=PRESSER,
            chat_instance="4",
            data=data,
            message=Message(
                message_id=message_id,
                date=NOW,
                chat=Chat(id=chat_id, type="supergroup"),
                text=text,
            ),
        ),
    )


async def press(
    database_url: str,
    platform: Platform,
    data: str,
    *,
    message_id: int = PAIR_MESSAGE,
    text: str | None = None,
    bot: Bot | None = None,
    destinations: list[Destination] | None = None,
) -> OfflineSession:
    """Drive one press through the dispatcher, on the card's message as
    Telegram holds it — the pair's or the candidate's, by ``message_id`` —
    unless ``text`` says what the chat holds by then."""
    card = (
        pair_text(platform)
        if message_id == PAIR_MESSAGE
        else review_text(platform)
    )
    _, session = await feed(
        database_url,
        a_press(
            data, message_id=message_id, text=card if text is None else text
        ),
        bot=bot,
        destinations=destinations,
    )
    return session


def answered(session: OfflineSession) -> list[str | None]:
    return [
        getattr(method, "text", None)
        for method in calls(session, "AnswerCallbackQuery")
    ]


def datas(markup: Any) -> list[str]:
    """What every button of a keyboard carries back."""
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
    ]


# --- the pair's card -------------------------------------------------------


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
@pytest.mark.parametrize(
    ("button", "decision", "line"),
    [("yes", "confirmed", FAMILY), ("no", "rejected", NOT_FAMILY)],
)
async def test_a_pair_s_button_records_once_and_says_it(
    database_url: str,
    database: Database,
    platform: Platform,
    button: str,
    decision: str,
    line: str,
) -> None:
    """Two seeds: nothing is left to review, so only the pair is decided."""
    offer_id = await platform.offered(database, other=SEED)

    session = await press(
        database_url,
        platform,
        f"{platform.pair_button}:{offer_id}:{button}",
    )

    assert holds(
        await the_offer(database_url, platform),
        decision=decision,
        decided=True,
        review_channel_id=None,
    )
    (edit,) = calls(session, "EditMessageText")
    assert edit.text == f"{pair_text(platform)}\n\n{line}"
    assert (edit.chat_id, edit.message_id) == (CHAT, PAIR_MESSAGE)
    assert edit.reply_markup is None
    assert calls(session, "SendMessage") == []


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_second_press_on_a_pair_s_card_is_told_so(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered(database, other=SEED)
    card = f"{pair_text(platform)}\n\n{FAMILY}"
    await press(
        database_url,
        platform,
        f"{platform.pair_button}:{offer_id}:yes",
    )

    late = await press(
        database_url,
        platform,
        f"{platform.pair_button}:{offer_id}:no",
        text=card,
    )

    assert answered(late) == ["уже размечено"]
    # The card in the chat already says it: only its buttons go.
    (edit,) = calls(late, "EditMessageReplyMarkup")
    assert edit.reply_markup is None
    assert calls(late, "EditMessageText") == []
    assert holds(
        await the_offer(database_url, platform),
        decision="confirmed",
        decided=True,
    )


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_withdrawn_pair_s_card_answers_so(
    database_url: str, database: Database, platform: Platform
) -> None:
    """The pair was decided by a family command, and that decision was
    withdrawn: the card stays in the chat, and says so when pressed."""
    offer_id = await platform.offered(database, other=SEED)
    await platform.withdrawn(database)

    session = await press(
        database_url,
        platform,
        f"{platform.pair_button}:{offer_id}:yes",
    )

    assert answered(session) == ["решение отозвано"]
    assert holds(
        await the_offer(database_url, platform), decision=None, decided=False
    )
    assert calls(session, "EditMessageText") == []
    assert calls(session, "SendMessage") == []


# A pair's card is in the Telegram destination, which is no topic, or in
# a YouTube topic: the English one by default, the Russian one when the
# seed on a side is `ru`.
PLACES = [
    (TELEGRAM, False, None),
    (YOUTUBE, False, YOUTUBE_EN.topic_id),
    (YOUTUBE, True, YOUTUBE_RU.topic_id),
]


@pytest.mark.parametrize(
    ("platform", "ru", "topic"),
    PLACES,
    ids=["telegram", "youtube-en", "youtube-ru"],
)
async def test_yes_on_a_pair_with_a_candidate_sends_its_card_at_once(
    database_url: str,
    database: Database,
    platform: Platform,
    ru: bool,
    topic: int | None,
) -> None:
    """Whatever the hour: every destination here is inside its quiet
    hours at the moment of the press, and the card goes all the same."""
    offer_id = await platform.offered(database, ru=ru)
    moment = datetime.now(UTC)
    # The hour that holds the moment, to the next one — past midnight too.
    hour = moment.astimezone(ZoneInfo("Europe/Moscow")).hour
    quiet = [
        replace(one, quiet_from=hour, quiet_to=(hour + 1) % 24) for one in ALL
    ]
    assert all(one.is_quiet(moment) for one in quiet)

    session = await press(
        database_url,
        platform,
        f"{platform.pair_button}:{offer_id}:yes",
        destinations=quiet,
    )

    assert holds(
        await the_offer(database_url, platform),
        decision="confirmed",
        decided=True,
        review_channel_id=platform.key(2),
        review_sent=True,
        review_message_id=2,
    )
    (pair,) = calls(session, "EditMessageText")
    assert pair.text == f"{pair_text(platform)}\n\n{FAMILY}"
    (card,) = calls(session, "SendMessage")
    assert card.chat_id == CHAT
    assert card.message_thread_id is None
    # Under the pair's card.
    assert card.reply_parameters.message_id == PAIR_MESSAGE
    # The candidate's card, both of its channels linked.
    assert card.text.startswith("🌱 Канал из новой семьи\n")
    assert card.text.endswith(". Разметить?")
    channel, seed = (
        ("Fake other", "Fake seed")
        if platform.youtube
        else ("@fake_other", "@fake_seed")
    )
    assert f">{channel}<" in card.text
    assert f">{seed}<" in card.text
    assert labels(card.reply_markup) == [
        "🌱 В сиды",
        "🤔 Может быть",
        "🚫 Отклонить",
    ]
    assert datas(card.reply_markup) == [
        f"{platform.review_button}:{offer_id}:{step}"
        for step in ("seed", "maybe", "reject")
    ]


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_refused_card_is_counted_and_sent_by_the_next_pass(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered(database)

    session = await press(
        database_url,
        platform,
        f"{platform.pair_button}:{offer_id}:yes",
        bot=bot_on(Refusing(send=True)),
    )

    # The pair is decided and its card says so; the candidate's card counts
    # an attempt and stays unsent — which is what the pass reads.
    assert holds(
        await the_offer(database_url, platform),
        decision="confirmed",
        decided=True,
        review_channel_id=platform.key(2),
        review_sent=False,
        review_attempts=1,
        review_failed=True,
    )
    (pair,) = calls(session, "EditMessageText")
    assert pair.text == f"{pair_text(platform)}\n\n{FAMILY}"

    sender = Recorder()
    await deliver_once(
        database,
        sender,
        BotStats(),
        now=NOW,
        queues=[
            (queue, [one for one in ALL if one.platform is queue.platform])
            for queue in (TelegramQueue(), YoutubeQueue())
        ],
        admin=Destination(
            key="admin",
            platform=ALL[0].platform,
            chat_id=ADMIN,
            topic_id=None,
            daily_cap=0,
            quiet_from=2,
            quiet_to=7,
            digest_hour=0,
            zone="Europe/Moscow",
        ),
    )

    assert offers_of(sender.sent) == [offer_id]
    # Under the pair's card, where the press meant it to go.
    assert sender.sent[0][4] == PAIR_MESSAGE


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
@pytest.mark.parametrize("card", ["pair", "review"])
async def test_an_offer_this_database_lacks_is_answered_and_writes_nothing(
    database_url: str, platform: Platform, card: str
) -> None:
    prefix = platform.pair_button if card == "pair" else platform.review_button
    step = "yes" if card == "pair" else "maybe"

    session = await press(database_url, platform, f"{prefix}:99999:{step}")

    assert answered(session) == ["нет такого предложения"]
    assert calls(session, "EditMessageText") == []
    assert calls(session, "SendMessage") == []


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_pair_s_card_the_bot_did_not_send_decides_nothing(
    database_url: str, database: Database, platform: Platform
) -> None:
    await platform.offered(database, sent=False)

    session = await press(
        database_url, platform, f"{platform.pair_button}:1:yes"
    )

    assert answered(session) == ["нет такого предложения"]
    assert holds(
        await the_offer(database_url, platform), decision=None, decided=False
    )
    assert calls(session, "EditMessageText") == []


async def test_a_stranger_s_press_is_ignored(
    database_url: str, database: Database
) -> None:
    """The guarantee that cannot be checked anywhere else: a press from
    a chat that is not the operator's reaches no handler."""
    offer_id = await TELEGRAM.offered(database, other=SEED)

    outcome, session = await feed(
        database_url,
        a_press(f"{TELEGRAM.pair_button}:{offer_id}:yes", chat_id=STRANGER),
    )

    assert outcome is UNHANDLED
    assert session.calls == []
    assert holds(
        await the_offer(database_url, TELEGRAM), decision=None, decided=False
    )


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_nobody_who_pressed_is_recorded(
    database_url: str,
    database: Database,
    platform: Platform,
    caplog: pytest.LogCaptureFixture,
) -> None:
    offer_id = await platform.offered(database)

    with caplog.at_level(logging.DEBUG):
        await press(
            database_url,
            platform,
            f"{platform.pair_button}:{offer_id}:yes",
        )

    async with database.session() as session:
        row = await session.scalar(
            text(f"SELECT o::text FROM {platform.offers} o")
        )
    assert isinstance(row, str)
    for trace in (str(PRESSER.id), "Fakename", "fake_presser"):
        assert trace not in row
        assert trace not in caplog.text


# --- the candidate's card --------------------------------------------------


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_seed_asks_for_a_kind_and_records_nothing(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)

    session = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:seed",
        message_id=REVIEW_MESSAGE,
    )

    (edit,) = calls(session, "EditMessageReplyMarkup")
    # The platform's own kinds, under the family review's prefix.
    assert labels(edit.reply_markup)[:2] == (
        ["👤 Личный", "🏢 Компания"]
        if platform.youtube
        else ["👤 Личный", "📰 Агрегатор"]
    )
    assert labels(edit.reply_markup)[-1] == "↩️ Назад"
    assert all(
        data.startswith(f"{platform.review_button}:{offer_id}:")
        for data in datas(edit.reply_markup)
    )
    assert holds(
        await the_offer(database_url, platform),
        review_decision=None,
        review_decided=False,
    )


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_seed_of_a_kind_is_decided_and_said(
    database_url: str, database: Database, platform: Platform
) -> None:
    """On YouTube the candidate's payload names `en`: the kind press
    decides, the language filled in silently — two presses, as on a rising
    card of a known language."""
    offer_id = await platform.offered_for_review(database)
    language = {"review_language": "en"} if platform.youtube else {}
    line = (
        "✅ В сиды · медиа · EN" if platform.youtube else "✅ В сиды · медиа"
    )

    session = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:kind:media",
        message_id=REVIEW_MESSAGE,
    )

    assert holds(
        await the_offer(database_url, platform),
        review_decision="seed",
        review_kind="media",
        review_decided=True,
        **language,
    )
    (edit,) = calls(session, "EditMessageText")
    assert edit.text == f"{review_text(platform)}\n\n{line}"
    assert edit.reply_markup is None


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_reject_asks_for_a_reason_then_decides(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)

    asked = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:reject",
        message_id=REVIEW_MESSAGE,
    )
    (edit,) = calls(asked, "EditMessageReplyMarkup")
    assert ("📱 Гаджеты" if platform.youtube else "🪙 Крипта") in labels(
        edit.reply_markup
    )

    decided = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:reason:crypto",
        message_id=REVIEW_MESSAGE,
    )

    assert holds(
        await the_offer(database_url, platform),
        review_decision="rejected",
        review_kind=None,
        review_reject_reason="crypto",
        review_decided=True,
    )
    (said,) = calls(decided, "EditMessageText")
    assert said.text.endswith("🚫 Отклонён · крипта")
    assert said.reply_markup is None


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_maybe_is_one_press(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)

    session = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:maybe",
        message_id=REVIEW_MESSAGE,
    )

    assert holds(
        await the_offer(database_url, platform),
        review_decision="maybe",
        review_decided=True,
    )
    (said,) = calls(session, "EditMessageText")
    assert said.text == f"{review_text(platform)}\n\n🤔 Может быть"
    assert said.reply_markup is None


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_back_shows_the_three_again(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)

    session = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:back",
        message_id=REVIEW_MESSAGE,
    )

    (edit,) = calls(session, "EditMessageReplyMarkup")
    assert labels(edit.reply_markup) == [
        "🌱 В сиды",
        "🤔 Может быть",
        "🚫 Отклонить",
    ]
    assert holds(await the_offer(database_url, platform), review_decision=None)


async def test_a_kind_of_an_unknown_language_asks_for_it(
    database_url: str, database: Database
) -> None:
    """A YouTube candidate whose payload names no language: the kind
    press opens the languages, carrying the kind — three presses, as on a
    rising card."""
    offer_id = await YOUTUBE.offered_for_review(database)
    async with database.session() as session:
        await store_payloads(
            session,
            {
                channel_id(2): channel_resource(
                    2, handle="fakehandle2", title="Fake other"
                )
            },
            fetched_at=NOW,
        )

    asked = await press(
        database_url,
        YOUTUBE,
        f"{YOUTUBE.review_button}:{offer_id}:kind:education",
        message_id=REVIEW_MESSAGE,
    )
    (edit,) = calls(asked, "EditMessageReplyMarkup")
    assert labels(edit.reply_markup) == [
        "🇬🇧 EN",
        "🇷🇺 RU",
        "🌐 Другой",
        "↩️ Назад",
    ]
    assert holds(await the_offer(database_url, YOUTUBE), review_decision=None)

    decided = await press(
        database_url,
        YOUTUBE,
        f"{YOUTUBE.review_button}:{offer_id}:lang:education:ru",
        message_id=REVIEW_MESSAGE,
    )

    assert holds(
        await the_offer(database_url, YOUTUBE),
        review_decision="seed",
        review_kind="education",
        review_language="ru",
        review_decided=True,
    )
    (said,) = calls(decided, "EditMessageText")
    assert said.text.endswith("✅ В сиды · обучение · RU")


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_second_press_on_a_decided_review_is_told_so(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)
    card = f"{review_text(platform)}\n\n🤔 Может быть"
    await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:maybe",
        message_id=REVIEW_MESSAGE,
    )

    late = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:seed",
        message_id=REVIEW_MESSAGE,
        text=card,
    )

    assert answered(late) == ["уже размечено"]
    (edit,) = calls(late, "EditMessageReplyMarkup")
    assert edit.reply_markup is None
    assert calls(late, "EditMessageText") == []
    assert holds(
        await the_offer(database_url, platform), review_decision="maybe"
    )


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_review_card_the_bot_did_not_send_decides_nothing(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered(database)
    await platform.review_asked(database, offer_id, 2)

    session = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:maybe",
        message_id=REVIEW_MESSAGE,
    )

    assert answered(session) == ["нет такого предложения"]
    assert holds(await the_offer(database_url, platform), review_decision=None)
    assert calls(session, "EditMessageText") == []


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
async def test_a_withdrawn_pair_s_review_card_answers_so(
    database_url: str, database: Database, platform: Platform
) -> None:
    offer_id = await platform.offered_for_review(database)
    await platform.withdrawn(database)

    session = await press(
        database_url,
        platform,
        f"{platform.review_button}:{offer_id}:maybe",
        message_id=REVIEW_MESSAGE,
    )

    assert answered(session) == ["решение отозвано"]
    assert holds(await the_offer(database_url, platform), review_decision=None)
    assert calls(session, "EditMessageText") == []


@pytest.mark.parametrize("platform", BOTH, ids=["telegram", "youtube"])
@pytest.mark.parametrize(
    "shape",
    [
        "{pair}:{offer}:maybe",
        "{pair}:{offer}:yes:again",
        "{review}:rv:{offer}:maybe",
    ],
    ids=["a-review-s-step", "one-step-too-many", "the-rising-review-s-data"],
)
async def test_data_that_is_no_press_writes_nothing(
    database_url: str, database: Database, platform: Platform, shape: str
) -> None:
    """A pair's handler takes no review's step, and a review's handler no
    rising review's data: each answers the press with nothing."""
    offer_id = await platform.offered_for_review(database)
    data = shape.format(
        pair=platform.pair_button,
        review=platform.review_button,
        offer=offer_id,
    )

    session = await press(
        database_url, platform, data, message_id=REVIEW_MESSAGE
    )

    assert answered(session) == [None]
    assert holds(
        await the_offer(database_url, platform),
        decision="confirmed",
        review_decision=None,
    )
    assert calls(session, "EditMessageText") == []
    assert calls(session, "EditMessageReplyMarkup") == []
    assert calls(session, "SendMessage") == []
