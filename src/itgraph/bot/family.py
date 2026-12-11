"""Possible families offered in the bot: the pair's card, the candidate's
card, their buttons.

Pure, so the wording and the choices are testable without aiogram:
`bot/handlers.py` turns the keyboards here into Telegram's and the data a
button carries back into a press.

A pair's card heads «🌳 Возможно, семья:» with both channels — on Telegram
by username, on YouTube by title, linked, or by id where it has neither
— and follows with one line naming every signal that proposed the pair
and what it measured, without a score. Everything from a channel is
escaped. A channel is linked wherever a card names it, in the line of
the signals as in the heading: carried bare, a title is read by
Telegram's clients as a bot command from the first slash in it. A pair
across the platforms says besides what confirming it would join: on each
side the channel alone, or its family with how many channels it holds on
each platform.

A pair's buttons are `tf:<offer id>:yes|no`, `yf:<offer id>:yes|no` and
`cf:<offer id>:yes|no`. A candidate's card carries the rising review's own
buttons — built from `bot/tg_review.py`'s and `bot/yt_review.py`'s
keyboards, never a second copy of them — under `tr:` and `yr:`, and for
the pairs across the platforms, whose candidate is of either platform,
under `ct:` and `cy:`, for the pair's row. At most 64 bytes, as the Bot
API requires; every label is one to three words with a leading emoji and
no trailing punctuation, as `AGENTS.md` asks of a button.
"""

import html
from dataclasses import dataclass
from enum import Enum, auto
from types import ModuleType

from itgraph.bot import tg_review, yt_review
from itgraph.bot.tg_review import (
    DATA_LIMIT,
    Keyboard,
    Press,
)
from itgraph.bot.yt_review import Press as YtPress
from itgraph.db.affiliation_offers import Evidence as CrossEvidence
from itgraph.db.affiliation_offers import Joins
from itgraph.db.models import (
    AboutDirection,
    AffiliationDecision,
    DescriptionDirection,
    LinkPlace,
    TokenField,
    YtChannelKind,
    YtRefDirection,
    YtTokenField,
)
from itgraph.db.tg_affiliation_offers import Evidence as TgEvidence
from itgraph.db.yt_affiliation_offers import Evidence as YtEvidence

__all__ = [
    "ALREADY_FAMILY",
    "CROSS_PAIR",
    "CROSS_TG_REVIEW",
    "CROSS_YT_REVIEW",
    "DECIDED_FAMILY",
    "DECIDED_NOT_FAMILY",
    "FAMILY",
    "NO",
    "NOT_FAMILY",
    "TG_PAIR",
    "TG_REVIEW",
    "YES",
    "YT_PAIR",
    "YT_REVIEW",
    "Named",
    "Offers",
    "PairPress",
    "closed_line",
    "first_step",
    "kinds",
    "languages",
    "pair_decision_line",
    "pair_step",
    "parse_cross_tg_review",
    "parse_cross_yt_review",
    "parse_pair",
    "parse_tg_review",
    "parse_yt_review",
    "reasons",
    "render_cross_pair",
    "render_review",
    "render_tg_pair",
    "render_yt_pair",
    "under",
]

TG_PAIR, TG_REVIEW = "tf", "tr"
YT_PAIR, YT_REVIEW = "yf", "yr"
CROSS_PAIR, CROSS_TG_REVIEW, CROSS_YT_REVIEW = "cf", "ct", "cy"


class Offers(Enum):
    """Which offers a press is on: a platform's pairs', or the pairs
    across the platforms'."""

    TELEGRAM = auto()
    YOUTUBE = auto()
    CROSS = auto()


_PAIR_PREFIX = {
    Offers.TELEGRAM: TG_PAIR,
    Offers.YOUTUBE: YT_PAIR,
    Offers.CROSS: CROSS_PAIR,
}

YES = "✅ Да"
NO = "❌ Нет"

FAMILY = "✅ Семья"
NOT_FAMILY = "❌ Не семья"
ALREADY_FAMILY = "Уже в одной семье"
DECIDED_FAMILY = "Семья — размечено не в боте"
DECIDED_NOT_FAMILY = "Не семья — размечено не в боте"


@dataclass(frozen=True, slots=True)
class Named:
    """A channel as a family's cards name it.

    ``name`` is its username on Telegram and its title on YouTube. A
    Telegram channel with no username is named by its title, in
    guillemets, and ``no_username`` says so; ``None`` is left for a
    channel with neither, which the cards name by its id. ``link`` is
    the link to its channel, or ``None`` where it has none to give. A
    candidate's card says ``also`` after the name: the channel's title on
    Telegram, its handle on YouTube.
    """

    name: str | None
    channel_id: int | str
    link: str | None = None
    also: str | None = None
    no_username: bool = False


def _escape(text: str) -> str:
    return html.escape(text, quote=False)


def _id(channel: Named) -> str:
    return str(channel.channel_id)


def _linked(channel: Named) -> str:
    """The channel as a card names it, in its heading and in its
    sentences alike: its name, or its id where it has none — linked where
    it has a link."""
    return _anchored(
        channel, _escape(channel.name if channel.name else _id(channel))
    )


def _anchored(channel: Named, said: str) -> str:
    """A channel's name as a link to its channel, where it has one."""
    if channel.link is None:
        return said
    return f'<a href="{html.escape(channel.link)}">{said}</a>'


def _others(count: int) -> str:
    """A count of channels after «у», as Russian declines them: "1
    канала", "2 каналов"."""
    return (
        f"{count} канала"
        if count % 10 == 1 and count % 100 != 11
        else f"{count} каналов"
    )


def _counted(count: int, one: str, few: str, many: str) -> str:
    """A count with its noun in the form Russian gives it: "1 канал", "2
    канала", "5 каналов"."""
    if count % 10 == 1 and count % 100 != 11:
        return f"{count} {one}"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return f"{count} {few}"
    return f"{count} {many}"


def _carriers(count: int) -> str:
    """A count of channels carrying a word: "1 канал", "2 канала", "5
    каналов"."""
    return _counted(count, "канал", "канала", "каналов")


def _times(count: int) -> str:
    """A count of times: "1 раз", "2 раза", "13 раз"."""
    return _counted(count, "раз", "раза", "раз")


_SPELLED = {2: "два", 3: "три", 4: "четыре"}


def _shared_words(count: int) -> str:
    """A count of the words two names share, as a sentence carries it:
    «два общих слова», «три общих слова», «5 общих слов»."""
    if count in _SPELLED:
        return f"{_SPELLED[count]} общих слова"
    return _counted(count, "общее слово", "общих слова", "общих слов")


def _shared_token(token: str, channels: int, shared: int, where: str) -> str:
    """The clause of a token two names share: where it sat, how many
    words the names share there and which of them is recorded, and how
    many channels besides the pair's own two carry it."""
    # The pair's own two are no one else's.
    others = max(channels, 2) - 2
    further = (
        "больше ни у кого" if others < 1 else f"оно ещё у {_others(others)}"
    )
    if shared >= 2:
        return (
            f"в {where} {_shared_words(shared)}, среди них "
            f"„{token}“ — {further}"
        )
    return f"в {where} общее слово „{token}“ — {further}"


def _reference(
    direction: AboutDirection | YtRefDirection, a: Named, b: Named
) -> str:
    """The clause of a description that names the other channel: which
    description names which."""
    # The two enums spell their values alike; compared as strings, an
    # enum answers for its own class only.
    if direction.value == AboutDirection.MUTUAL.value:
        return "в описаниях ссылаются друг на друга"
    if direction.value == AboutDirection.A_TO_B.value:
        return f"в описании {_linked(a)} есть ссылка на {_linked(b)}"
    return f"в описании {_linked(b)} есть ссылка на {_linked(a)}"


def _tg_clauses(a: Named, b: Named, evidence: TgEvidence) -> list[str]:
    """What proposed a Telegram pair — a clause per signal that fired, in
    the order the signals are described, each with what it measured."""
    said: list[str] = []
    if evidence.about_direction is not None:
        said.append(_reference(evidence.about_direction, a, b))
    if evidence.shared_token is not None:
        # A pair measured before the token said which name it sat in was
        # measured on the usernames, which were all the signal read.
        where = (
            "названиях"
            if evidence.shared_token_field is TokenField.TITLE
            else "юзернеймах"
        )
        said.append(
            _shared_token(
                _escape(evidence.shared_token),
                evidence.shared_token_channels or 2,
                evidence.shared_token_shared or 1,
                where,
            )
        )
    if evidence.handle_token is not None:
        said.append(
            f"@{_escape(evidence.handle_token)} подписан в описании одного "
            f"из них; это слово носят {_carriers(evidence.handle_token_channels or 0)}"
        )
    if evidence.out_share is not None and evidence.out_share_src is not None:
        source, other = (
            (a, b) if evidence.out_share_src == a.channel_id else (b, a)
        )
        said.append(
            f"{_linked(source)} делает {round(evidence.out_share * 100)}% "
            f"своих репостов из {_linked(other)}"
        )
    if evidence.edges_a_to_b is not None and evidence.edges_b_to_a is not None:
        said.append(
            f"репостят друг в друга: {evidence.edges_a_to_b} и "
            f"{_times(evidence.edges_b_to_a)}"
        )
    return said


def _yt_clauses(a: Named, b: Named, evidence: YtEvidence) -> list[str]:
    """What proposed a YouTube pair — a clause per signal that fired, in
    the order the signals are described, each with what it measured."""
    said: list[str] = []
    if evidence.ref_direction is not None:
        said.append(_reference(evidence.ref_direction, a, b))
    if evidence.shared_token is not None:
        # A pair measured before the token said which name it sat in was
        # measured on the titles, which were all the signal read.
        where = (
            "хэндлах"
            if evidence.shared_token_field is YtTokenField.HANDLE
            else "названиях"
        )
        said.append(
            _shared_token(
                _escape(evidence.shared_token),
                evidence.shared_token_channels or 2,
                evidence.shared_token_shared or 1,
                where,
            )
        )
    if evidence.corroborated_token is not None:
        token = _escape(evidence.corroborated_token)
        said.append(
            f"в названиях слово „{token}“ "
            f"({_carriers(evidence.corroborated_token_channels or 0)}), "
            "и один из них ссылается в описании на другого — похоже на "
            "организацию или франшизу"
        )
    return said


def _pair(a: Named, b: Named, clauses: list[str]) -> str:
    lines = [f"🌳 Возможно, семья: {_linked(a)} и {_linked(b)}"]
    if clauses:
        # The clauses are spelled as a sentence carries them; the line
        # begins with a capital, as a line does.
        line = "; ".join(clauses)
        lines.append(line[0].upper() + line[1:] + ".")
    return "\n".join(lines)


def render_tg_pair(a: Named, b: Named, evidence: TgEvidence) -> str:
    """A Telegram pair's card, in Telegram's HTML."""
    return _pair(a, b, _tg_clauses(a, b, evidence))


def render_yt_pair(a: Named, b: Named, evidence: YtEvidence) -> str:
    """A YouTube pair's card, in Telegram's HTML."""
    return _pair(a, b, _yt_clauses(a, b, evidence))


# --- a pair across the platforms ---------------------------------------------


def _titled(channel: Named) -> str:
    """A YouTube channel as a pair across the platforms' card names it:
    its title in guillemets, or its id where it has none — linked where it
    has a link."""
    if not channel.name:
        return _linked(channel)
    return _anchored(channel, f"«{_escape(channel.name)}»")


def _telegram(channel: Named) -> str:
    """A Telegram channel as a pair across the platforms' card names it
    where it stands beside the YouTube one: as a card names it elsewhere —
    unless it is named by its title for want of a username, when its
    platform is said beside it, or a title the two channels share would
    read as one channel named twice."""
    named = _linked(channel)
    return f"{named} в Telegram" if channel.no_username else named


def _posts(count: int) -> str:
    """A count of posts as a clause locates them: "в 1 посте", "в 2
    постах", "в 12 постах"."""
    return (
        f"в {count} посте"
        if count % 10 == 1 and count % 100 != 11
        else f"в {count} постах"
    )


def _joining(
    channel: Named, joins: Joins, *, youtube: bool, alone: bool
) -> str:
    """A side of a pair as the line of what confirming it joins carries it:
    the channel alone where both are, or its family with how many channels
    it holds — its own platform first, and one alone counted."""
    named = _titled(channel) if youtube else _telegram(channel)
    if alone:
        return named
    own, other = (
        (joins.youtube, joins.telegram)
        if youtube
        else (joins.telegram, joins.youtube)
    )
    sizes = f"{_carriers(own)} {'на YouTube' if youtube else 'в Telegram'}"
    if other:
        there = "в Telegram" if youtube else "на YouTube"
        sizes = f"{sizes}, {other} {there}"
    return f"семью {named} ({sizes})"


def _carried(apart: dict[str, int]) -> str:
    """Where else a shared token is carried, as a clause says it: on each
    platform the channels besides the pair's own, or nowhere."""
    places = [
        f"{_others(count)} {where}"
        for where, count in (
            ("в Telegram", apart["tg"]),
            ("на YouTube", apart["yt"]),
        )
        if count
    ]
    return (
        f"оно ещё у {' и у '.join(places)}" if places else "больше ни у кого"
    )


def _link_clause(telegram: Named, evidence: CrossEvidence) -> str | None:
    """The clause of the link signal: which channel linked which and,
    where the YouTube one did, where it wrote the link — its description,
    the links its page lists, or both. ``None`` where the signal did not
    fire. A pair measured before the place was stored has none, and its
    link was read from a description alone."""
    direction = evidence.description_direction
    if direction is None:
        return None
    place = evidence.youtube_link_place
    if direction is DescriptionDirection.TG_TO_YT:
        return f"в описании {_linked(telegram)} есть ссылка на YouTube-канал"
    if direction is DescriptionDirection.YT_TO_TG:
        if place is LinkPlace.LISTED:
            return f"в ссылках YouTube-канала есть {_linked(telegram)}"
        if place is LinkPlace.BOTH:
            return (
                f"в описании и в ссылках YouTube-канала есть ссылка "
                f"на {_linked(telegram)}"
            )
        return f"в описании YouTube-канала есть ссылка на {_linked(telegram)}"
    if place is LinkPlace.LISTED:
        return (
            f"{_linked(telegram)} ссылается на YouTube-канал в описании, "
            f"а тот указывает {_linked(telegram)} в своих ссылках"
        )
    if place is LinkPlace.BOTH:
        return (
            f"в описаниях ссылаются друг на друга, и в ссылках "
            f"YouTube-канала есть {_linked(telegram)}"
        )
    return "в описаниях ссылаются друг на друга"


def _cross_clauses(
    telegram: Named, youtube: Named, evidence: CrossEvidence
) -> list[str]:
    """What proposed a pair across the platforms — a sentence per signal
    that fired, in the order the signals are described, each with what it
    measured."""
    said: list[str] = []
    link = _link_clause(telegram, evidence)
    if link is not None:
        said.append(link)
    if evidence.same_handle:
        said.append(f"одинаковый юзернейм: {_linked(telegram)}")
    if evidence.same_title:
        said.append("одинаковое название")
    if evidence.shared_token is not None:
        where = (
            "названиях"
            if evidence.shared_token_field is TokenField.TITLE
            else "юзернеймах"
        )
        # Each count is of all the carriers, the pair's own among them.
        apart = {
            "tg": max(evidence.shared_token_tg_channels or 0, 1) - 1,
            "yt": max(evidence.shared_token_yt_channels or 0, 1) - 1,
        }
        said.append(
            f"общее слово в {where}: {_escape(evidence.shared_token)}, "
            f"большая часть обоих — {_carried(apart)}"
        )
    if (
        evidence.link_posts is not None
        and evidence.link_days is not None
        and evidence.link_share is not None
    ):
        share = (
            "все её ссылки на YouTube"
            if evidence.link_share >= 1
            else f"{round(evidence.link_share * 100)}% её ссылок на YouTube"
        )
        said.append(
            f"семья {_linked(telegram)} ссылается на канал "
            f"{_posts(evidence.link_posts)} за "
            f"{_counted(evidence.link_days, 'день', 'дня', 'дней')}, {share}"
        )
    if evidence.video_count is not None:
        through_chat = evidence.video_chat_count or 0
        clause = f"канал ссылается на {_linked(telegram)} в {evidence.video_count} видео"
        if through_chat:
            clause = f"{clause}, {through_chat} из них — на чат"
        said.append(clause)
    return said


def render_cross_pair(
    telegram: Named,
    youtube: Named,
    evidence: CrossEvidence,
    joins: tuple[Joins, Joins],
) -> str:
    """A pair across the platforms' card, in Telegram's HTML: the two
    channels, what confirming the pair would join — ``joins`` of the
    Telegram side and of the YouTube one — and a sentence per signal that
    proposed it."""
    alone = all(side.telegram + side.youtube == 1 for side in joins)
    first = _joining(telegram, joins[0], youtube=False, alone=alone)
    second = _joining(youtube, joins[1], youtube=True, alone=alone)
    paragraphs = [
        f"🌳 Возможно, семья: {_telegram(telegram)} и {_titled(youtube)}",
        f"Склеит: {first} и {second}"
        + (" — пока по одному." if alone else "."),
    ]
    clauses = _cross_clauses(telegram, youtube, evidence)
    if clauses:
        # The clauses are spelled as a sentence carries them; each begins
        # with a capital, as a sentence does.
        paragraphs.append(
            ". ".join(clause[0].upper() + clause[1:] for clause in clauses)
            + "."
        )
    return "\n\n".join(paragraphs)


def render_review(channel: Named, seed: Named) -> str:
    """A candidate's card: the channel, and the seed it is now a family
    with — in Telegram's HTML."""
    named = _linked(channel)
    if channel.also:
        named = f"{named} — {_escape(channel.also)}"
    return "\n".join(
        (
            "🌱 Канал из новой семьи",
            named,
            f"Теперь в одной семье с {_linked(seed)}. Разметить?",
        )
    )


# --- what a card says once its question is closed ---------------------------


def pair_decision_line(decision: AffiliationDecision) -> str:
    """The line a pair's card gains once decided on it."""
    return FAMILY if decision is AffiliationDecision.CONFIRMED else NOT_FAMILY


def closed_line(
    decision: AffiliationDecision, *, one_family: bool
) -> str | None:
    """The line a sent card gains when it lost its question; ``None``
    while its pair still awaits review and its channels are not one
    family. A pair decided some other way is said so, whatever its
    channels are."""
    if decision is AffiliationDecision.CONFIRMED:
        return DECIDED_FAMILY
    if decision is AffiliationDecision.REJECTED:
        return DECIDED_NOT_FAMILY
    return ALREADY_FAMILY if one_family else None


# --- the buttons ------------------------------------------------------------


def pair_step(offer_id: int, offers: Offers = Offers.TELEGRAM) -> Keyboard:
    """The two buttons a pair's card carries."""
    prefix = _PAIR_PREFIX[offers]
    return (
        ((YES, f"{prefix}:{offer_id}:yes"), (NO, f"{prefix}:{offer_id}:no")),
    )


@dataclass(frozen=True, slots=True)
class PairPress:
    """A press on a pair's card: on which offer, and what it decides."""

    offer_id: int
    decision: AffiliationDecision


def parse_pair(
    data: str | None, offers: Offers = Offers.TELEGRAM
) -> PairPress | None:
    """A pair's button data as a press, or ``None`` for anything else —
    another prefix's data included."""
    if not data or len(data.encode()) > DATA_LIMIT:
        return None
    parts = data.split(":")
    prefix = _PAIR_PREFIX[offers]
    if len(parts) != 3 or parts[0] != prefix or not parts[1].isdigit():
        return None
    if parts[2] == "yes":
        decision = AffiliationDecision.CONFIRMED
    elif parts[2] == "no":
        decision = AffiliationDecision.REJECTED
    else:
        return None
    return PairPress(int(parts[1]), decision)


def _retarget(keyboard: Keyboard, prefix: str) -> Keyboard:
    """The rising review's keyboard under a prefix of its own: every label
    and every step as it is, the data answering a pair's handler."""
    return tuple(
        tuple(
            (label, f"{prefix}:{data.partition(':')[2]}")
            for label, data in row
        )
        for row in keyboard
    )


def _review(offers: Offers, youtube: bool) -> tuple[ModuleType, str]:
    """The rising review whose buttons a candidate's card carries — the
    reviewed channel's platform's — and the prefix they go under. Of the
    pairs across the platforms the reviewed channel is of either platform,
    and ``youtube`` says which; elsewhere it is the offers' own."""
    if offers is Offers.CROSS:
        return (
            (yt_review, CROSS_YT_REVIEW)
            if youtube
            else (tg_review, CROSS_TG_REVIEW)
        )
    return (
        (yt_review, YT_REVIEW)
        if offers is Offers.YOUTUBE
        else (tg_review, TG_REVIEW)
    )


def under(
    keyboard: Keyboard,
    offers: Offers = Offers.TELEGRAM,
    *,
    youtube: bool = False,
) -> Keyboard:
    """A rising review's keyboard — as `bot/handlers.py` draws the step
    a press opens — under the family review's prefix, so that the step's
    buttons answer a pair's handler."""
    return _retarget(keyboard, _review(offers, youtube)[1])


def first_step(
    offer_id: int, offers: Offers = Offers.TELEGRAM, *, youtube: bool = False
) -> Keyboard:
    """The buttons a candidate's card carries: the platform's rising
    review's."""
    review, prefix = _review(offers, youtube)
    return _retarget(review.first_step(offer_id), prefix)


def kinds(
    offer_id: int, offers: Offers = Offers.TELEGRAM, *, youtube: bool = False
) -> Keyboard:
    """The kinds a seed is marked with, as the platform's rising review
    offers them."""
    review, prefix = _review(offers, youtube)
    return _retarget(review.kinds(offer_id), prefix)


def reasons(
    offer_id: int, offers: Offers = Offers.TELEGRAM, *, youtube: bool = False
) -> Keyboard:
    """The reasons a rejection is marked with, as the platform's rising
    review offers them."""
    review, prefix = _review(offers, youtube)
    return _retarget(review.reasons(offer_id), prefix)


def languages(
    offer_id: int, kind: YtChannelKind, offers: Offers = Offers.YOUTUBE
) -> Keyboard:
    """The languages a seed of an unknown language is marked with, as
    YouTube's rising review offers them."""
    return _retarget(
        yt_review.languages(offer_id, kind), _review(offers, True)[1]
    )


def _re_prefixed(data: str | None, prefix: str, review: str) -> str | None:
    """A family review's button data, as its rising review spells it:
    ``None`` for anything else — the rising review's own data included."""
    head = f"{prefix}:"
    if (
        not data
        or not data.startswith(head)
        or len(data.encode()) > DATA_LIMIT
    ):
        return None
    return f"{review}:{data[len(head) :]}"


def parse_tg_review(data: str | None) -> Press | None:
    """A Telegram candidate's button data as the rising review's press, on
    a pair's row; ``None`` for anything else."""
    spelled = _re_prefixed(data, TG_REVIEW, tg_review.PREFIX)
    return tg_review.parse(spelled) if spelled is not None else None


def parse_yt_review(data: str | None) -> YtPress | None:
    """A YouTube candidate's button data as the rising review's press, on
    a pair's row; ``None`` for anything else."""
    spelled = _re_prefixed(data, YT_REVIEW, yt_review.PREFIX)
    return yt_review.parse(spelled) if spelled is not None else None


def parse_cross_tg_review(data: str | None) -> Press | None:
    """A Telegram candidate's button data on the row of a pair across the
    platforms, as the rising review's press; ``None`` for anything else."""
    spelled = _re_prefixed(data, CROSS_TG_REVIEW, tg_review.PREFIX)
    return tg_review.parse(spelled) if spelled is not None else None


def parse_cross_yt_review(data: str | None) -> YtPress | None:
    """A YouTube candidate's button data on the row of a pair across the
    platforms, as the rising review's press; ``None`` for anything else."""
    spelled = _re_prefixed(data, CROSS_YT_REVIEW, yt_review.PREFIX)
    return yt_review.parse(spelled) if spelled is not None else None
