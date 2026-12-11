"""A pair across the platforms' card, its buttons and a press, pure.

A test per scenario of "A Cross Card Says What It Joins" in the
`affiliation-offers` delta; the clauses follow the drafts of the change's
`design.md`, which are the operator's to word-review. Names and ids are
fake and spelled so.
"""

from collections.abc import Callable
from dataclasses import fields, replace
from typing import Any

import pytest

from itgraph.bot import tg_review, yt_review
from itgraph.bot.family import (
    CROSS_PAIR,
    CROSS_TG_REVIEW,
    CROSS_YT_REVIEW,
    NO,
    YES,
    Named,
    Offers,
    PairPress,
    first_step,
    kinds,
    languages,
    pair_step,
    parse_cross_tg_review,
    parse_cross_yt_review,
    parse_pair,
    reasons,
    render_cross_pair,
    under,
)
from itgraph.bot.tg_review import Keyboard, Press, PressKind
from itgraph.db.affiliation_offers import Evidence as CrossEvidence
from itgraph.db.affiliation_offers import Joins
from itgraph.db.models import (
    AffiliationDecision,
    DescriptionDirection,
    LinkPlace,
    RejectReason,
    TokenField,
    YtChannelKind,
    YtLang,
)

OFFER = 9223372036854775807  # the largest id, for the longest data

NOTES = Named("@fake_notes", 1001, "https://t.me/fake_notes")
PODCAST = Named(
    "Fake Podcast",
    "UCfake_channel_0000000001",
    "https://www.youtube.com/@fakepodcast",
)
# A channel the inventory does not hold: no title, its id alone.
OUTSIDE_ID = "UCfake_channel_0000000009"
OUTSIDE = Named(
    None, OUTSIDE_ID, f"https://www.youtube.com/channel/{OUTSIDE_ID}"
)
ALONE = (Joins(1, 0), Joins(0, 1))

# A channel as the card names it wherever it carries it: linked, its id
# too where it has no title.
AT_NOTES = '<a href="https://t.me/fake_notes">@fake_notes</a>'
QUOTED_PODCAST = (
    '<a href="https://www.youtube.com/@fakepodcast">«Fake Podcast»</a>'
)
LINKED_OUTSIDE = (
    f'<a href="https://www.youtube.com/channel/{OUTSIDE_ID}">{OUTSIDE_ID}</a>'
)


def evidence(**said: Any) -> CrossEvidence:
    """An evidence holding nothing but what the test names."""
    blank = CrossEvidence(
        **{field.name: None for field in fields(CrossEvidence)}
    )
    return replace(blank, **said)


def card(
    evidence: CrossEvidence,
    joins: tuple[Joins, Joins] = ALONE,
    *,
    telegram: Named = NOTES,
    youtube: Named = PODCAST,
) -> str:
    return render_cross_pair(telegram, youtube, evidence, joins)


def paragraphs(text: str) -> list[str]:
    return text.split("\n\n")


def joining(text: str) -> str:
    """The card's line of what confirming the pair joins: its second
    paragraph, as a card is drawn."""
    return paragraphs(text)[1]


def signals(text: str) -> str:
    """The card's line of the signals: its last paragraph."""
    return paragraphs(text)[-1]


def buttons(keyboard: Keyboard) -> list[tuple[str, str]]:
    return [button for row in keyboard for button in row]


HEAD = f"🌳 Возможно, семья: {AT_NOTES} и {QUOTED_PODCAST}"


# --- what confirming the pair joins --------------------------------------


def test_a_channel_and_a_channel() -> None:
    """Two channels in no family: the card says that confirming it joins
    the two of them, so far alone."""
    text = card(evidence(same_handle=True))

    assert paragraphs(text) == [
        HEAD,
        f"Склеит: {AT_NOTES} и {QUOTED_PODCAST} — пока по одному.",
        f"Одинаковый юзернейм: {AT_NOTES}.",
    ]


@pytest.mark.parametrize(
    ("joins", "line"),
    [
        # A family on Telegram, a channel on YouTube.
        (
            (Joins(3, 0), Joins(0, 1)),
            (
                f"Склеит: семью {AT_NOTES} (3 канала в Telegram) и семью "
                f"{QUOTED_PODCAST} (1 канал на YouTube)."
            ),
        ),
        # A side already joined across the platforms, its own first.
        (
            (Joins(3, 1), Joins(0, 1)),
            (
                f"Склеит: семью {AT_NOTES} (3 канала в Telegram, 1 на YouTube) "
                f"и семью {QUOTED_PODCAST} (1 канал на YouTube)."
            ),
        ),
        (
            (Joins(1, 0), Joins(1, 2)),
            (
                f"Склеит: семью {AT_NOTES} (1 канал в Telegram) и семью "
                f"{QUOTED_PODCAST} (2 канала на YouTube, 1 в Telegram)."
            ),
        ),
        (
            (Joins(1, 0), Joins(0, 21)),
            f"Склеит: семью {AT_NOTES} (1 канал в Telegram) и семью {QUOTED_PODCAST} (21 канал на YouTube).",
        ),
        (
            (Joins(1, 0), Joins(0, 12)),
            f"Склеит: семью {AT_NOTES} (1 канал в Telegram) и семью {QUOTED_PODCAST} (12 каналов на YouTube).",
        ),
    ],
)
def test_a_family_and_a_channel(joins: tuple[Joins, Joins], line: str) -> None:
    """A side in a family: the card says how many channels it holds, on
    each platform where it holds any."""
    assert joining(card(evidence(same_title=True), joins)) == line


def test_a_channel_the_inventory_does_not_hold_is_named_by_its_id() -> None:
    """Linked to the channel, with no title to show — in the line of what
    confirming joins as in the heading."""
    text = card(
        evidence(same_handle=True), (Joins(1, 0), Joins(0, 1)), youtube=OUTSIDE
    )

    assert paragraphs(text) == [
        f"🌳 Возможно, семья: {AT_NOTES} и {LINKED_OUTSIDE}",
        f"Склеит: {AT_NOTES} и {LINKED_OUTSIDE} — пока по одному.",
        f"Одинаковый юзернейм: {AT_NOTES}.",
    ]


def test_a_telegram_channel_with_no_username_is_said_by_its_title() -> None:
    """Its title stands in for the username, carried bare; beside a
    YouTube channel that may carry the same title, its platform is said
    with it in the heading and in the line of what confirming joins."""
    text = card(
        evidence(
            same_title=True,
            description_direction=DescriptionDirection.TG_TO_YT,
        ),
        telegram=Named("«Fake Podcast»", 1001, no_username=True),
    )

    assert text == (
        f"🌳 Возможно, семья: «Fake Podcast» в Telegram и {QUOTED_PODCAST}\n\n"
        f"Склеит: «Fake Podcast» в Telegram и {QUOTED_PODCAST} — пока по одному.\n\n"
        "В описании «Fake Podcast» есть ссылка на YouTube-канал. Одинаковое "
        "название."
    )


def test_a_title_with_a_slash_in_it_is_a_link_in_the_line_of_what_it_joins() -> (
    None
):
    """Carried bare, the part from the slash on is read by Telegram's
    clients as a bot command; inside its link it is the title still."""
    text = card(
        evidence(same_title=True),
        (Joins(2, 0), Joins(0, 1)),
        youtube=Named(
            "Fake AI /Dev",
            "UCfake_channel_0000000001",
            "https://www.youtube.com/@fakeaidev",
        ),
    )

    assert paragraphs(text)[:2] == [
        (
            "🌳 Возможно, семья: "
            f"{AT_NOTES} и "
            '<a href="https://www.youtube.com/@fakeaidev">«Fake AI /Dev»</a>'
        ),
        (
            f"Склеит: семью {AT_NOTES} (2 канала в Telegram) и семью "
            '<a href="https://www.youtube.com/@fakeaidev">«Fake AI /Dev»</a> '
            "(1 канал на YouTube)."
        ),
    ]


# --- the signals -----------------------------------------------------------


def test_the_signals_name_what_they_measured_and_no_score() -> None:
    """A pair proposed by its videos and by its handle."""
    text = card(
        evidence(same_handle=True, video_count=5, video_chat_count=2),
        (Joins(2, 0), Joins(0, 1)),
    )

    assert signals(text) == (
        f"Одинаковый юзернейм: {AT_NOTES}. Канал ссылается на {AT_NOTES} "
        "в 5 видео, 2 из них — на чат."
    )
    assert all(word not in text for word in ("score", "балл", "0.", "1.0"))


@pytest.mark.parametrize(
    ("evidence", "said"),
    [
        (
            evidence(description_direction=DescriptionDirection.TG_TO_YT),
            f"В описании {AT_NOTES} есть ссылка на YouTube-канал.",
        ),
        (
            evidence(description_direction=DescriptionDirection.YT_TO_TG),
            f"В описании YouTube-канала есть ссылка на {AT_NOTES}.",
        ),
        (
            evidence(description_direction=DescriptionDirection.MUTUAL),
            "В описаниях ссылаются друг на друга.",
        ),
        # Where the YouTube channel wrote its link: the links its page
        # lists, both places, and each beside a return link.
        (
            evidence(
                description_direction=DescriptionDirection.YT_TO_TG,
                youtube_link_place=LinkPlace.LISTED,
            ),
            f"В ссылках YouTube-канала есть {AT_NOTES}.",
        ),
        (
            evidence(
                description_direction=DescriptionDirection.YT_TO_TG,
                youtube_link_place=LinkPlace.BOTH,
            ),
            (
                "В описании и в ссылках YouTube-канала есть ссылка на "
                f"{AT_NOTES}."
            ),
        ),
        (
            evidence(
                description_direction=DescriptionDirection.MUTUAL,
                youtube_link_place=LinkPlace.LISTED,
            ),
            (
                f"{AT_NOTES} ссылается на YouTube-канал в описании, а тот "
                f"указывает {AT_NOTES} в своих ссылках."
            ),
        ),
        (
            evidence(
                description_direction=DescriptionDirection.MUTUAL,
                youtube_link_place=LinkPlace.BOTH,
            ),
            (
                "В описаниях ссылаются друг на друга, и в ссылках "
                f"YouTube-канала есть {AT_NOTES}."
            ),
        ),
        (
            evidence(link_posts=12, link_days=11, link_share=0.8),
            (
                f"Семья {AT_NOTES} ссылается на канал в 12 постах за 11 дней, "
                "80% её ссылок на YouTube."
            ),
        ),
        (
            evidence(link_posts=1, link_days=1, link_share=1.0),
            (
                f"Семья {AT_NOTES} ссылается на канал в 1 посте за 1 день, "
                "все её ссылки на YouTube."
            ),
        ),
        (
            evidence(link_posts=21, link_days=21, link_share=0.7),
            (
                f"Семья {AT_NOTES} ссылается на канал в 21 посте за 21 день, "
                "70% её ссылок на YouTube."
            ),
        ),
        (
            evidence(video_count=5, video_chat_count=0),
            f"Канал ссылается на {AT_NOTES} в 5 видео.",
        ),
        (
            evidence(
                shared_token="fakey",
                shared_token_field=TokenField.USERNAME,
                shared_token_tg_channels=1,
                shared_token_yt_channels=1,
            ),
            (
                "Общее слово в юзернеймах: fakey, большая часть обоих — больше "
                "ни у кого."
            ),
        ),
        (
            evidence(
                shared_token="fakey",
                shared_token_field=TokenField.TITLE,
                shared_token_tg_channels=3,
                shared_token_yt_channels=2,
            ),
            (
                "Общее слово в названиях: fakey, большая часть обоих — оно ещё "
                "у 2 каналов в Telegram и у 1 канала на YouTube."
            ),
        ),
        (
            evidence(
                shared_token="fakey",
                shared_token_field=TokenField.TITLE,
                shared_token_tg_channels=2,
                shared_token_yt_channels=1,
            ),
            (
                "Общее слово в названиях: fakey, большая часть обоих — оно ещё "
                "у 1 канала в Telegram."
            ),
        ),
    ],
)
def test_each_signal_says_what_it_measured(
    evidence: CrossEvidence, said: str
) -> None:
    assert signals(card(evidence)) == said


def test_a_listed_link_alone() -> None:
    """A pair proposed by a listed link alone: the line says the YouTube
    channel's links name the Telegram one — and not that its description
    does, which would be false."""
    text = card(
        evidence(
            description_direction=DescriptionDirection.YT_TO_TG,
            youtube_link_place=LinkPlace.LISTED,
        )
    )

    assert paragraphs(text) == [
        HEAD,
        f"Склеит: {AT_NOTES} и {QUOTED_PODCAST} — пока по одному.",
        f"В ссылках YouTube-канала есть {AT_NOTES}.",
    ]


def test_a_listed_link_and_a_description_s_link() -> None:
    """Named in both places: one clause, saying both."""
    text = card(
        evidence(
            description_direction=DescriptionDirection.YT_TO_TG,
            youtube_link_place=LinkPlace.BOTH,
        )
    )

    assert signals(text) == (
        f"В описании и в ссылках YouTube-канала есть ссылка на {AT_NOTES}."
    )


def test_the_signals_come_in_the_order_they_are_described() -> None:
    said = signals(
        card(
            evidence(
                description_direction=DescriptionDirection.TG_TO_YT,
                same_handle=True,
                same_title=True,
                link_posts=12,
                link_days=10,
                link_share=1.0,
                video_count=5,
            )
        )
    )

    assert said == (
        f"В описании {AT_NOTES} есть ссылка на YouTube-канал. "
        f"Одинаковый юзернейм: {AT_NOTES}. Одинаковое название. "
        f"Семья {AT_NOTES} ссылается на канал в 12 постах за 10 дней, все "
        f"её ссылки на YouTube. Канал ссылается на {AT_NOTES} в 5 видео."
    )


def test_a_title_that_looks_like_markup_is_shown_as_written() -> None:
    """Angle brackets and an ampersand: nothing in the title is read as
    markup, in the heading or in the line under it."""
    text = card(
        evidence(same_title=True),
        (Joins(2, 0), Joins(0, 1)),
        youtube=Named(
            "Fake <Podcast> & Co", "UCfake_channel_0000000001", None
        ),
    )

    # No link to give: the title is carried bare, escaped, in both.
    assert paragraphs(text)[:2] == [
        f"🌳 Возможно, семья: {AT_NOTES} и «Fake &lt;Podcast&gt; &amp; Co»",
        (
            f"Склеит: семью {AT_NOTES} (2 канала в Telegram) и семью "
            "«Fake &lt;Podcast&gt; &amp; Co» (1 канал на YouTube)."
        ),
    ]


# --- the buttons -----------------------------------------------------------


def test_a_pair_s_card_carries_yes_and_no() -> None:
    assert buttons(pair_step(OFFER, Offers.CROSS)) == [
        (YES, f"cf:{OFFER}:yes"),
        (NO, f"cf:{OFFER}:no"),
    ]
    assert (CROSS_PAIR, CROSS_TG_REVIEW, CROSS_YT_REVIEW) == ("cf", "ct", "cy")


@pytest.mark.parametrize("youtube", [False, True])
def test_a_candidate_s_buttons_are_the_reviewed_channel_s_platform_s(
    youtube: bool,
) -> None:
    """Label for label and step for step: Telegram's rising review's under
    `ct:`, YouTube's under `cy:`, on the pair's row."""
    review = yt_review if youtube else tg_review
    spelled = f"{CROSS_YT_REVIEW if youtube else CROSS_TG_REVIEW}:"
    for mine, theirs in zip(
        (
            first_step(OFFER, Offers.CROSS, youtube=youtube),
            kinds(OFFER, Offers.CROSS, youtube=youtube),
            reasons(OFFER, Offers.CROSS, youtube=youtube),
        ),
        (review.first_step(OFFER), review.kinds(OFFER), review.reasons(OFFER)),
        strict=True,
    ):
        assert [
            [
                (label, data.replace(spelled, f"{review.PREFIX}:", 1))
                for label, data in row
            ]
            for row in mine
        ] == [list(row) for row in theirs]


def test_the_languages_and_a_later_step_go_under_the_youtube_prefix() -> None:
    """A kind press on a YouTube candidate whose language is unknown asks
    it, as on a rising card."""
    theirs = yt_review.languages(OFFER, YtChannelKind.EDUCATION)
    assert [
        [(label, data.replace("cy:", "yv:", 1)) for label, data in row]
        for row in languages(OFFER, YtChannelKind.EDUCATION, Offers.CROSS)
    ] == [list(row) for row in theirs]
    assert under(theirs, Offers.CROSS, youtube=True) == languages(
        OFFER, YtChannelKind.EDUCATION, Offers.CROSS
    )
    # Telegram's candidate's later step goes under Telegram's prefix.
    assert under(tg_review.kinds(OFFER), Offers.CROSS) == kinds(
        OFFER, Offers.CROSS
    )


def test_a_press_s_data_stays_within_the_limit() -> None:
    for data in (
        f"cf:{OFFER}:yes",
        f"ct:{OFFER}:reason:other_scene",
        f"cy:{OFFER}:lang:education:other",
    ):
        assert len(data.encode()) <= 64


def test_a_press_round_trips() -> None:
    assert parse_pair(f"cf:{OFFER}:yes", Offers.CROSS) == PairPress(
        OFFER, AffiliationDecision.CONFIRMED
    )
    assert parse_cross_tg_review(f"ct:{OFFER}:reason:other_scene") == Press(
        OFFER, PressKind.REASON, RejectReason.OTHER_SCENE
    )
    assert parse_cross_yt_review(
        f"cy:{OFFER}:lang:education:other"
    ) == yt_review.Press(
        OFFER,
        yt_review.PressKind.LANG,
        (YtChannelKind.EDUCATION, YtLang.OTHER),
    )


# Each parser refuses what is not its own: another prefix's data, the
# rising review's own included, and what is not a press at all.
NOT_A_CROSS_PAIR_PRESS = [
    "",
    None,
    f"cf:{OFFER}:yes" + "0" * 70,
    "cf:one:yes",
    "cf:1",
    "cf:1:maybe",
    "cf:1:yes:extra",
    "rv:1:maybe",
    "ct:1:maybe",
    "cy:1:maybe",
]
CROSS_PAIR_PRESSES = [f"cf:{OFFER}:yes", f"cf:{OFFER}:no"]


@pytest.mark.parametrize("data", CROSS_PAIR_PRESSES)
@pytest.mark.parametrize("offers", [Offers.TELEGRAM, Offers.YOUTUBE])
def test_a_platform_s_pair_parser_refuses_a_cross_press(
    data: str, offers: Offers
) -> None:
    assert parse_pair(data, offers) is None


@pytest.mark.parametrize(
    "data", [*NOT_A_CROSS_PAIR_PRESS, "tf:1:yes", "yf:1:no"]
)
def test_a_cross_pair_parser_refuses_what_is_not_its_own(
    data: str | None,
) -> None:
    assert parse_pair(data, Offers.CROSS) is None


@pytest.mark.parametrize(
    "parse", [parse_cross_tg_review, parse_cross_yt_review]
)
@pytest.mark.parametrize(
    "data",
    [
        "",
        None,
        "ct:one:maybe",
        "ct:1:nope",
        "ct:1:kind",
        "cy:1:kind:not_a_kind",
        "tr:1:maybe",
        "yr:1:maybe",
        "rv:1:maybe",
        "yv:1:maybe",
        "cf:1:yes",
        "tf:1:yes",
    ],
)
def test_a_cross_review_parser_refuses_what_is_not_its_own(
    parse: Callable[[str | None], Any], data: str | None
) -> None:
    assert parse(data) is None


def test_each_cross_review_parser_leaves_the_other_platform_s_to_it() -> None:
    """Telegram's review has no language step, and YouTube's no reason
    named as Telegram spells one."""
    assert parse_cross_yt_review("ct:1:reason:other_scene") is None
    assert parse_cross_tg_review("cy:1:lang:education:other") is None
