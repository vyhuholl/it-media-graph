"""A possible family's cards, their buttons and a press, pure.

Names and ids are fake and spelled so.
"""

import string
from collections.abc import Callable
from dataclasses import fields, replace

import pytest

from itgraph.bot import tg_review, yt_review
from itgraph.bot.family import (
    ALREADY_FAMILY,
    DECIDED_FAMILY,
    DECIDED_NOT_FAMILY,
    NO,
    YES,
    Named,
    Offers,
    PairPress,
    closed_line,
    first_step,
    kinds,
    languages,
    pair_decision_line,
    pair_step,
    parse_pair,
    parse_tg_review,
    parse_yt_review,
    reasons,
    render_review,
    render_tg_pair,
    render_yt_pair,
)
from itgraph.bot.tg_review import Keyboard, Press, PressKind
from itgraph.db.models import (
    AboutDirection,
    AffiliationDecision,
    RejectReason,
    TokenField,
    YtChannelKind,
    YtLang,
    YtRefDirection,
    YtTokenField,
)
from itgraph.db.tg_affiliation_offers import Evidence as TgEvidence
from itgraph.db.yt_affiliation_offers import Evidence as YtEvidence

OFFER = 9223372036854775807  # the largest id, for the longest data

PODCAST = Named("@fake_podcast", 2000000001, "https://t.me/fake_podcast")
NOTES = Named("@fake_notes", 2000000002, "https://t.me/fake_notes")
HUB = Named(
    "Fake Hub", "UCfake_family_0000000001", "https://www.youtube.com/@fakehub"
)
BLOG = Named(
    "Fake Blog",
    "UCfake_family_0000000002",
    "https://www.youtube.com/@fakeblog",
)
# A channel as a card names it in its sentences too: its name, linked.
AT_PODCAST = '<a href="https://t.me/fake_podcast">@fake_podcast</a>'
AT_NOTES = '<a href="https://t.me/fake_notes">@fake_notes</a>'
HUB_SAID = '<a href="https://www.youtube.com/@fakehub">Fake Hub</a>'
BLOG_SAID = '<a href="https://www.youtube.com/@fakeblog">Fake Blog</a>'


def evidence[Kind: (TgEvidence, YtEvidence)](
    kind: type[Kind], **said: object
) -> Kind:
    """An evidence of the platform's holding nothing but what the test
    names."""
    blank = kind(**{field.name: None for field in fields(kind)})
    return replace(blank, **said)


def tg(
    evidence: TgEvidence,
    a: Named | None = None,
    b: Named | None = None,
) -> str:
    """A Telegram pair's card over an evidence with nothing but what the
    test names."""
    return render_tg_pair(a or PODCAST, b or NOTES, evidence)


def yt(
    evidence: YtEvidence, a: Named | None = None, b: Named | None = None
) -> str:
    """A YouTube pair's card over an evidence with nothing but what the
    test names."""
    return render_yt_pair(a or HUB, b or BLOG, evidence)


def said(text: str) -> str:
    """The card's evidence line: its second line, as a card is drawn."""
    return text.splitlines()[1]


def buttons(keyboard: Keyboard) -> list[tuple[str, str]]:
    return [button for row in keyboard for button in row]


# --- the pair's card --------------------------------------------------


def test_one_signal_says_whose_description_names_whom() -> None:
    text = tg(evidence(TgEvidence, about_direction=AboutDirection.A_TO_B))

    assert text == (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_podcast">@fake_podcast</a> и '
        '<a href="https://t.me/fake_notes">@fake_notes</a>\n'
        f"В описании {AT_PODCAST} есть ссылка на {AT_NOTES}."
    )


def test_several_signals_each_with_what_they_measured() -> None:
    text = tg(
        evidence(
            TgEvidence,
            about_direction=AboutDirection.B_TO_A,
            shared_token="kindred",
            shared_token_channels=3,
            shared_token_field=TokenField.USERNAME,
            shared_token_shared=1,
            shared_token_coverage=0.7,
            out_share=0.62,
            out_share_edges=40,
            out_share_src=PODCAST.channel_id,
            edges_a_to_b=13,
            edges_b_to_a=7,
        )
    )

    assert said(text) == (
        f"В описании {AT_NOTES} есть ссылка на {AT_PODCAST}; "
        "в юзернеймах общее слово „kindred“ — оно ещё у 1 канала; "
        f"{AT_PODCAST} делает 62% своих репостов из {AT_NOTES}; "
        "репостят друг в друга: 13 и 7 раз."
    )
    # Two lines: the heading and the line. No score is anywhere.
    assert len(text.splitlines()) == 2


def a_token(
    kind: type[TgEvidence | YtEvidence],
    field: TokenField | YtTokenField,
    **said: object,
) -> TgEvidence | YtEvidence:
    """A shared token's evidence: ``kindred``, carried by the pair's own
    two and by one more channel, unless the test says otherwise."""
    return replace(
        evidence(
            kind,
            shared_token="kindred",
            shared_token_channels=3,
            shared_token_field=field,
            shared_token_shared=1,
        ),
        **said,
    )


@pytest.mark.parametrize(
    ("evidence", "clause"),
    [
        (
            evidence(TgEvidence, about_direction=AboutDirection.A_TO_B),
            f"В описании {AT_PODCAST} есть ссылка на {AT_NOTES}.",
        ),
        (
            evidence(TgEvidence, about_direction=AboutDirection.B_TO_A),
            f"В описании {AT_NOTES} есть ссылка на {AT_PODCAST}.",
        ),
        (
            evidence(TgEvidence, about_direction=AboutDirection.MUTUAL),
            "В описаниях ссылаются друг на друга.",
        ),
        (
            a_token(TgEvidence, TokenField.USERNAME),
            "В юзернеймах общее слово „kindred“ — оно ещё у 1 канала.",
        ),
        (
            a_token(TgEvidence, TokenField.USERNAME, shared_token_channels=2),
            "В юзернеймах общее слово „kindred“ — больше ни у кого.",
        ),
        (
            a_token(TgEvidence, TokenField.USERNAME, shared_token_channels=5),
            "В юзернеймах общее слово „kindred“ — оно ещё у 3 каналов.",
        ),
        (
            a_token(TgEvidence, TokenField.TITLE),
            "В названиях общее слово „kindred“ — оно ещё у 1 канала.",
        ),
        (
            a_token(TgEvidence, TokenField.USERNAME, shared_token_shared=2),
            (
                "В юзернеймах два общих слова, среди них „kindred“ — оно ещё "
                "у 1 канала."
            ),
        ),
        (
            a_token(TgEvidence, TokenField.TITLE, shared_token_shared=2),
            (
                "В названиях два общих слова, среди них „kindred“ — оно ещё "
                "у 1 канала."
            ),
        ),
        (
            a_token(TgEvidence, TokenField.TITLE, shared_token_shared=3),
            (
                "В названиях три общих слова, среди них „kindred“ — оно ещё "
                "у 1 канала."
            ),
        ),
        (
            a_token(TgEvidence, TokenField.USERNAME, shared_token_shared=4),
            (
                "В юзернеймах четыре общих слова, среди них „kindred“ — оно "
                "ещё у 1 канала."
            ),
        ),
        (
            a_token(TgEvidence, TokenField.TITLE, shared_token_shared=5),
            (
                "В названиях 5 общих слов, среди них „kindred“ — оно ещё "
                "у 1 канала."
            ),
        ),
        (
            # A pair measured before the token said which name it sat in.
            evidence(
                TgEvidence, shared_token="kindred", shared_token_channels=3
            ),
            "В юзернеймах общее слово „kindred“ — оно ещё у 1 канала.",
        ),
        (
            evidence(
                TgEvidence, handle_token="kindred", handle_token_channels=4
            ),
            "@kindred подписан в описании одного из них; это слово носят 4 канала.",
        ),
        (
            evidence(
                TgEvidence, handle_token="kindred", handle_token_channels=1
            ),
            "@kindred подписан в описании одного из них; это слово носят 1 канал.",
        ),
        (
            evidence(
                TgEvidence,
                out_share=0.25,
                out_share_edges=40,
                out_share_src=NOTES.channel_id,
            ),
            f"{AT_NOTES} делает 25% своих репостов из {AT_PODCAST}.",
        ),
        (
            evidence(TgEvidence, edges_a_to_b=21, edges_b_to_a=1),
            "Репостят друг в друга: 21 и 1 раз.",
        ),
        (
            evidence(TgEvidence, edges_a_to_b=3, edges_b_to_a=2),
            "Репостят друг в друга: 3 и 2 раза.",
        ),
    ],
)
def test_each_telegram_clause(evidence: TgEvidence, clause: str) -> None:
    assert said(tg(evidence)) == clause


def test_a_token_read_from_titles_is_named_and_the_titles_are_not() -> None:
    """A Telegram card heads with usernames alone, so the titles the
    token sat in are said by the clause and nowhere else."""
    talks = Named("@fake_talks", 2000000003, "https://t.me/fake_talks")

    text = render_tg_pair(
        NOTES,
        talks,
        evidence(
            TgEvidence,
            shared_token="fakey",
            shared_token_channels=2,
            shared_token_field=TokenField.TITLE,
            shared_token_shared=1,
            shared_token_coverage=1.0,
        ),
    )

    assert text == (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_notes">@fake_notes</a> и '
        '<a href="https://t.me/fake_talks">@fake_talks</a>\n'
        "В названиях общее слово „fakey“ — больше ни у кого."
    )


CORROBORATED = (
    "В названиях слово „kindred“ ({channels}), и один из них ссылается "
    "в описании на другого — похоже на организацию или франшизу."
)


@pytest.mark.parametrize(
    ("evidence", "clause"),
    [
        (
            evidence(YtEvidence, ref_direction=YtRefDirection.A_TO_B),
            f"В описании {HUB_SAID} есть ссылка на {BLOG_SAID}.",
        ),
        (
            evidence(YtEvidence, ref_direction=YtRefDirection.B_TO_A),
            f"В описании {BLOG_SAID} есть ссылка на {HUB_SAID}.",
        ),
        (
            evidence(YtEvidence, ref_direction=YtRefDirection.MUTUAL),
            "В описаниях ссылаются друг на друга.",
        ),
        (
            a_token(YtEvidence, YtTokenField.TITLE),
            "В названиях общее слово „kindred“ — оно ещё у 1 канала.",
        ),
        (
            a_token(YtEvidence, YtTokenField.TITLE, shared_token_channels=2),
            "В названиях общее слово „kindred“ — больше ни у кого.",
        ),
        (
            a_token(YtEvidence, YtTokenField.HANDLE),
            "В хэндлах общее слово „kindred“ — оно ещё у 1 канала.",
        ),
        (
            a_token(
                YtEvidence,
                YtTokenField.TITLE,
                shared_token_shared=2,
                shared_token_channels=2,
            ),
            (
                "В названиях два общих слова, среди них „kindred“ — больше "
                "ни у кого."
            ),
        ),
        (
            a_token(YtEvidence, YtTokenField.HANDLE, shared_token_shared=2),
            (
                "В хэндлах два общих слова, среди них „kindred“ — оно ещё "
                "у 1 канала."
            ),
        ),
        (
            # A pair measured before the token said which name it sat in.
            evidence(
                YtEvidence, shared_token="kindred", shared_token_channels=3
            ),
            "В названиях общее слово „kindred“ — оно ещё у 1 канала.",
        ),
        (
            evidence(
                YtEvidence,
                corroborated_token="kindred",
                corroborated_token_channels=5,
            ),
            CORROBORATED.format(channels="5 каналов"),
        ),
        (
            evidence(
                YtEvidence,
                corroborated_token="kindred",
                corroborated_token_channels=21,
            ),
            CORROBORATED.format(channels="21 канал"),
        ),
    ],
)
def test_each_youtube_clause(evidence: YtEvidence, clause: str) -> None:
    assert said(yt(evidence)) == clause


def test_a_youtube_channel_with_no_handle_is_linked_by_its_id() -> None:
    lone = Named(
        "Fake <Co>",
        "UCfake_family_0000000003",
        "https://www.youtube.com/channel/UCfake_family_0000000003",
    )

    text = yt(
        evidence(YtEvidence, ref_direction=YtRefDirection.A_TO_B), HUB, lone
    )

    assert text.splitlines()[0] == (
        "🌳 Возможно, семья: "
        '<a href="https://www.youtube.com/@fakehub">Fake Hub</a> и '
        '<a href="https://www.youtube.com/channel/UCfake_family_0000000003">'
        "Fake &lt;Co&gt;</a>"
    )
    # In the evidence line the id is linked as a name is.
    assert said(text) == (
        "В описании "
        '<a href="https://www.youtube.com/@fakehub">Fake Hub</a> есть ссылка '
        "на "
        '<a href="https://www.youtube.com/channel/UCfake_family_0000000003">'
        "Fake &lt;Co&gt;</a>."
    )


def test_a_title_that_looks_like_markup_is_shown_as_written() -> None:
    loud = Named(
        "<b>Fake & Co</b>",
        "UCfake_family_0000000004",
        "https://www.youtube.com/@fakeandco?a=1&b=2",
    )

    text = yt(evidence(YtEvidence, ref_direction=YtRefDirection.A_TO_B), loud)

    assert text.splitlines()[0] == (
        "🌳 Возможно, семья: "
        '<a href="https://www.youtube.com/@fakeandco?a=1&amp;b=2">'
        "&lt;b&gt;Fake &amp; Co&lt;/b&gt;</a> и "
        '<a href="https://www.youtube.com/@fakeblog">Fake Blog</a>'
    )
    # In the evidence line the title is linked and escaped as well.
    assert said(text) == (
        "В описании "
        '<a href="https://www.youtube.com/@fakeandco?a=1&amp;b=2">'
        "&lt;b&gt;Fake &amp; Co&lt;/b&gt;</a> есть ссылка на "
        '<a href="https://www.youtube.com/@fakeblog">Fake Blog</a>.'
    )


def test_a_title_with_a_slash_in_it_is_a_link_wherever_the_card_carries_it() -> (
    None
):
    """Carried bare, the part from the slash on is read by Telegram's
    clients as a bot command; inside its link it is the title still."""
    slash = Named(
        "Fake AI /Dev",
        "UCfake_family_0000000006",
        "https://www.youtube.com/@fakeaidev",
    )

    text = yt(evidence(YtEvidence, ref_direction=YtRefDirection.A_TO_B), slash)

    assert text == (
        "🌳 Возможно, семья: "
        '<a href="https://www.youtube.com/@fakeaidev">Fake AI /Dev</a> и '
        '<a href="https://www.youtube.com/@fakeblog">Fake Blog</a>\n'
        "В описании "
        '<a href="https://www.youtube.com/@fakeaidev">Fake AI /Dev</a> есть '
        'ссылка на <a href="https://www.youtube.com/@fakeblog">Fake Blog</a>.'
    )


def test_a_telegram_channel_with_no_username_is_said_by_its_title() -> None:
    """Its title stands in for the username, carried bare: a channel with
    no username has no link to give."""
    titled = Named("«Fake Untitled»", 2000000003, no_username=True)

    text = tg(
        evidence(TgEvidence, about_direction=AboutDirection.A_TO_B),
        PODCAST,
        titled,
    )

    assert text == (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_podcast">@fake_podcast</a> и «Fake Untitled»\n'
        f"В описании {AT_PODCAST} есть ссылка на «Fake Untitled»."
    )


def test_a_telegram_channel_with_neither_username_nor_title_is_said_by_its_id() -> (
    None
):
    nameless = Named(None, 2000000003, None)

    text = tg(
        evidence(TgEvidence, about_direction=AboutDirection.A_TO_B),
        PODCAST,
        nameless,
    )

    assert text == (
        "🌳 Возможно, семья: "
        '<a href="https://t.me/fake_podcast">@fake_podcast</a> и 2000000003\n'
        f"В описании {AT_PODCAST} есть ссылка на 2000000003."
    )


# --- the candidate's card ---------------------------------------------


def test_a_candidate_s_card_names_the_channel_and_its_new_family() -> None:
    candidate = Named(
        "@fake_candidate",
        2000000004,
        "https://t.me/fake_candidate",
        "«Fake <Channel>»",
    )

    text = render_review(candidate, PODCAST)

    assert text == (
        "🌱 Канал из новой семьи\n"
        '<a href="https://t.me/fake_candidate">@fake_candidate</a>'
        " — «Fake &lt;Channel&gt;»\n"
        "Теперь в одной семье с "
        '<a href="https://t.me/fake_podcast">@fake_podcast</a>. Разметить?'
    )


def test_a_candidate_s_card_on_youtube_links_the_title_and_says_the_handle() -> (
    None
):
    candidate = Named(
        "Fake Talks",
        "UCfake_family_0000000005",
        "https://www.youtube.com/@faketalks",
        "@faketalks",
    )

    text = render_review(candidate, HUB)

    assert text.splitlines()[1:] == [
        '<a href="https://www.youtube.com/@faketalks">Fake Talks</a> — @faketalks',
        (
            "Теперь в одной семье с "
            '<a href="https://www.youtube.com/@fakehub">Fake Hub</a>. Разметить?'
        ),
    ]


# --- what a card says once its question is closed -----------------------


def test_the_decision_lines() -> None:
    assert pair_decision_line(AffiliationDecision.CONFIRMED) == "✅ Семья"
    assert pair_decision_line(AffiliationDecision.REJECTED) == "❌ Не семья"


def test_the_line_a_closed_card_gains() -> None:
    pending = AffiliationDecision.PENDING
    assert closed_line(pending, one_family=True) == ALREADY_FAMILY
    assert closed_line(pending, one_family=False) is None
    assert (
        closed_line(AffiliationDecision.CONFIRMED, one_family=True)
        == DECIDED_FAMILY
    )
    assert (
        closed_line(AffiliationDecision.REJECTED, one_family=False)
        == DECIDED_NOT_FAMILY
    )


# --- the buttons ------------------------------------------------------


def test_a_pair_s_card_carries_yes_and_no() -> None:
    assert buttons(pair_step(OFFER)) == [
        (YES, f"tf:{OFFER}:yes"),
        (NO, f"tf:{OFFER}:no"),
    ]
    assert buttons(pair_step(OFFER, Offers.YOUTUBE)) == [
        (YES, f"yf:{OFFER}:yes"),
        (NO, f"yf:{OFFER}:no"),
    ]


@pytest.mark.parametrize("label", [YES, NO])
def test_every_label_holds_to_the_rule(label: str) -> None:
    """One to three words, a leading emoji not counted, no trailing
    punctuation (`AGENTS.md`)."""
    emoji, *words = label.split(" ")
    assert emoji and not any(char.isalnum() for char in emoji)
    assert 1 <= len(words) <= 3
    assert all(any(char.isalpha() for char in word) for word in words)
    assert label[-1] not in string.punctuation + "…"


@pytest.mark.parametrize("youtube", [False, True])
def test_each_label_and_step_equals_the_rising_card_s(youtube: bool) -> None:
    """A candidate's buttons are the platform's rising review's, label
    for label and step for step, on the pair's row."""
    review = yt_review if youtube else tg_review
    prefix = "yr" if youtube else "tr"
    spelled = prefix + ":"
    offers = Offers.YOUTUBE if youtube else Offers.TELEGRAM
    for mine, theirs in zip(
        (
            first_step(OFFER, offers),
            kinds(OFFER, offers),
            reasons(OFFER, offers),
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


def test_the_languages_are_the_rising_review_s() -> None:
    mine = languages(OFFER, YtChannelKind.EDUCATION)

    assert [
        [(label, data.replace("yr:", "yv:", 1)) for label, data in row]
        for row in mine
    ] == [
        list(row)
        for row in yt_review.languages(OFFER, YtChannelKind.EDUCATION)
    ]


def test_a_press_s_data_stays_within_the_limit() -> None:
    for data in (
        f"tf:{OFFER}:yes",
        f"yf:{OFFER}:no",
        f"tr:{OFFER}:reason:other_scene",
        f"yr:{OFFER}:lang:education:other",
    ):
        assert len(data.encode()) <= 64


def test_a_press_round_trips() -> None:
    assert parse_pair(f"tf:{OFFER}:yes") == PairPress(
        OFFER, AffiliationDecision.CONFIRMED
    )
    assert parse_pair(f"yf:{OFFER}:no", Offers.YOUTUBE) == PairPress(
        OFFER, AffiliationDecision.REJECTED
    )
    assert parse_tg_review(f"tr:{OFFER}:reason:other_scene") == Press(
        OFFER, PressKind.REASON, RejectReason.OTHER_SCENE
    )
    assert parse_yt_review(
        f"yr:{OFFER}:lang:education:other"
    ) == yt_review.Press(
        OFFER,
        yt_review.PressKind.LANG,
        (YtChannelKind.EDUCATION, YtLang.OTHER),
    )


# Another prefix's data, the rising review's own included, and what is
# not a press at all.
NOT_A_PAIR_PRESS = [
    "",
    None,
    f"tf:{OFFER}:yes" + "0" * 70,
    "tf:one:yes",
    "tf:1",
    "tf:1:maybe",
    "tf:1:yes:extra",
    "rv:1:maybe",
    "tr:1:maybe",
    "yr:1:maybe",
]
NOT_A_REVIEW_PRESS = [
    "",
    None,
    "tr:one:maybe",
    "tr:1:nope",
    "tr:1:kind",
    "tr:1:lang:media",
    "yr:1:lang:media",
    "yr:1:kind:not_a_kind",
    "tf:1:yes",
    "yf:1:no",
    "rv:1:maybe",
]


@pytest.mark.parametrize("data", ["yf:1:yes", *NOT_A_PAIR_PRESS])
def test_a_pair_s_parser_refuses_another_prefix_s_data(
    data: str | None,
) -> None:
    assert parse_pair(data) is None


@pytest.mark.parametrize("data", ["tf:1:yes", *NOT_A_PAIR_PRESS])
def test_youtube_s_pair_parser_refuses_another_prefix_s_data(
    data: str | None,
) -> None:
    assert parse_pair(data, Offers.YOUTUBE) is None


@pytest.mark.parametrize(
    "data", ["yr:1:maybe", "yv:1:maybe", *NOT_A_REVIEW_PRESS]
)
def test_a_review_s_parser_refuses_another_prefix_s_data(
    data: str | None,
) -> None:
    assert parse_tg_review(data) is None


@pytest.mark.parametrize(
    "data", ["tr:1:maybe", "rv:1:maybe", *NOT_A_REVIEW_PRESS]
)
def test_youtube_s_review_parser_refuses_another_prefix_s_data(
    data: str | None,
) -> None:
    assert parse_yt_review(data) is None


def test_every_builder_is_reached_by_a_press() -> None:
    """Each keyboard's every button parses back as a press on the pair's
    row — none is carried under data its handler would refuse."""
    keyboards: list[tuple[Callable[[], Keyboard], Callable[[str], object]]] = [
        (lambda: first_step(1), parse_tg_review),
        (lambda: kinds(1), parse_tg_review),
        (lambda: reasons(1), parse_tg_review),
        (lambda: first_step(1, Offers.YOUTUBE), parse_yt_review),
        (lambda: kinds(1, Offers.YOUTUBE), parse_yt_review),
        (lambda: reasons(1, Offers.YOUTUBE), parse_yt_review),
        (lambda: languages(1, YtChannelKind.MEDIA), parse_yt_review),
    ]
    for build, read in keyboards:
        for _, data in buttons(build()):
            press = read(data)
            assert press is not None, data
            assert press.offer_id == 1
