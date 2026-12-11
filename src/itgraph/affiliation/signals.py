"""The six signals that suggest a Telegram channel and a YouTube one
share an author.

Pure functions over plain mappings — no session, no engine, no network,
no quota. Every input is data the project already holds: both platforms'
channels with their names and their stored descriptions, the own posts of
the Telegram seeds that are not chats, the stored videos, and the answers
that name a link without a request. What comes back is a proposal with
the evidence behind it, never a decision.

Each signal answers with a strength in ``[0, 1]``; the caller weights and
sums them, as each platform's detection does. Any one proposes a pair.
Measured on the working database on 2026-12-09, before any of them was
implemented: 153 pairs between them — the four that read names 28 to 48
each, the two that read behaviour 47 and 89. That reading took a bare
``@name`` in YouTube's text for a channel too; the two readers of that
text here do not, so the description and the videos signals find fewer.

Two readers, each the platform's own. A Telegram description is read by
YouTube's grammar (``derive/yt_references.py``) and resolved as the
rising ranking resolves a link (``derive/tg_youtube.py``), so that a link
affiliation reads is the link rising reads. A YouTube description is read
for ``t.me`` links alone, by Telegram's reader
(``derive/tg_references.py``): a bare ``@name`` in YouTube's text is a
YouTube handle. The operator's decision of 2026-12-09 lets the name of a
Telegram link be read here, where the mention graph counts it and never
follows it.

A discussion chat is no carrier of the three name signals: its username
and its title are its parent's doing. A link in its own description
proposes it, and a video's link to its username counts for its parent.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from itgraph.affiliation_tokens import (
    Name,
    read_name,
    shared_token_pairs,
    title_words,
)
from itgraph.db.models import DescriptionDirection, LinkPlace, TokenField
from itgraph.derive.tg_references import (
    Reference,
    extract_text_links,
    parse_tme_link,
)
from itgraph.derive.tg_youtube import Known, Post, PostLinks, name_links
from itgraph.derive.yt_references import read_text

__all__ = [
    "DEFAULT_THRESHOLDS",
    "DEFAULT_WEIGHTS",
    "DescriptionResult",
    "Handles",
    "LinkSignal",
    "LinksResult",
    "LinksSignal",
    "NameSignal",
    "Pair",
    "Thresholds",
    "TokenSignal",
    "Video",
    "VideoSignal",
    "Weights",
    "description_links",
    "family_links",
    "same_handles",
    "same_titles",
    "shared_tokens",
    "video_links",
]

# A pair, a Telegram channel's id and a YouTube channel's id. The
# platforms are unlike, so the pair has an order of its own — Telegram's
# side first — and two signals reaching the same two channels produce one
# candidate whatever order they run in.
Pair = tuple[int, str]

# handle (normalized, no ``@``) -> the channels whose payload carries it.
# The same shape ``Known.handles`` has.
Handles = Mapping[str, frozenset[str]]

# A discussion chat -> the channel it belongs to.
Chats = Mapping[int, int]


@dataclass(frozen=True, slots=True)
class Thresholds:
    """What each signal requires before it says anything.

    The token's three are the platforms' defaults. The links signal's are
    the operator's decision of 2026-12-09 on what "often" is; five videos
    is where the videos signal stops reading an accident. Every one is
    settable per run.
    """

    # Length in characters, of any script; a shorter word is a fragment.
    min_token_length: int = 4
    # A token on more channels than this, on either platform apart, is a
    # subject there and is not read at all: a brand with two channels
    # here and two there is an author.
    max_token_channels: int = 3
    # How much of each of the two names one shared token has to be to
    # propose a pair; two shared tokens propose it whatever this is.
    min_token_coverage: float = 0.6
    # A family's own posts linking one channel: how many posts, on how
    # many distinct days, and what share of the family's named links.
    min_link_posts: int = 10
    min_link_days: int = 10
    min_link_share: float = 0.7
    # A channel's stored videos linking one Telegram channel.
    min_videos: int = 5


@dataclass(frozen=True, slots=True)
class Weights:
    """How much each signal contributes to the combined score.

    The weights order a reading list, they do not measure confidence: a
    link either of the channels wrote, a name spelled alike and a token
    that is most of both names are level at 1.0 or near it, a token that
    is less of the names sits lower, as on both platforms.
    """

    description: float = 1.0
    same_handle: float = 1.0
    title: float = 1.0
    token: float = 0.6
    links: float = 0.8
    videos: float = 0.8


# The defaults, as instances. `slots=True` turns the class attributes into
# slot descriptors, so `Thresholds.min_videos` is *not* the default. These
# are the one place a default is named, and what the CLI reads.
DEFAULT_THRESHOLDS = Thresholds()
DEFAULT_WEIGHTS = Weights()


# --- description links -----------------------------------------------------


@dataclass(frozen=True, slots=True)
class LinkSignal:
    """A pair whose descriptions link each other, and which way; and
    where the YouTube channel's link was written — its description, the
    links its page lists, or both — or ``None`` where it wrote none."""

    pair: Pair
    strength: float
    direction: DescriptionDirection
    place: LinkPlace | None = None


def _resolved(
    reference: Reference,
    *,
    tg_by_username: Mapping[str, int],
    tg_channels: frozenset[int],
) -> int | None:
    """The Telegram channel a YouTube link names, by its id or by its
    username as the platform spells it; ``None`` where the inventory
    holds none."""
    if reference.channel_id is not None:
        return (
            reference.channel_id
            if reference.channel_id in tg_channels
            else None
        )
    if reference.username is None:
        return None
    return tg_by_username.get(reference.username)


@dataclass(frozen=True, slots=True)
class DescriptionResult:
    """What the descriptions named, and what they could not place.

    ``refs_outside_inventory`` counts the links that named no channel the
    inventory holds — a channel id it lacks, a name no stored answer
    resolves, a legacy name — as the platforms' description signals count
    theirs: a lead for the inventory rather than a failure.
    """

    signals: list[LinkSignal]
    refs_outside_inventory: int


def description_links(
    tg_descriptions: Mapping[int, str],
    yt_descriptions: Mapping[str, str],
    *,
    known: Known,
    tg_by_username: Mapping[str, int],
    tg_channels: frozenset[int],
    yt_links: Mapping[str, Sequence[Mapping[str, str]]] | None = None,
) -> DescriptionResult:
    """Pairs proposed by a description of one platform naming a channel of
    the other.

    A link found one way is evidence at ``0.5``; found both ways, at
    ``1.0``. A one-way link is deliberately **not** penalised for the
    return link that was not found, because most channels have no stored
    description in which one could exist — treating silence as denial
    would score description coverage rather than affiliation.

    A Telegram description is read as rising reads a post: what it links
    is resolved through the inventory, the stored payloads and the
    lookups in date, so the channel it names may be one the inventory
    does not hold yet. A YouTube description is read for ``t.me`` links
    alone, a username resolved against the Telegram inventory and
    ``t.me/c/<id>`` by its id. ``tg_by_username`` maps a lowercased
    username to its channel, a chat's included: a link to a chat proposes
    the chat.

    A YouTube channel's listed links — those its page on the site shows,
    ``yt_links`` — are read beside its description, each address as a
    description's link is: they name the same way, weigh the same, and
    make one signal a pair with the description's. Where the YouTube
    channel's link was written is on the signal.
    """
    yt_links = yt_links or {}
    tg_to_yt: dict[int, set[str]] = defaultdict(set)
    yt_to_tg: dict[str, set[int]] = defaultdict(set)
    # A YouTube channel id -> the channels its description named, and
    # those its listed links did.
    written: dict[str, tuple[set[int], set[int]]] = {}
    outside = 0
    for tg_id, about in tg_descriptions.items():
        found = read_text(about)
        named = name_links(
            PostLinks(
                channel_ids=frozenset(found.channel_ids),
                handles=frozenset(found.handles),
                legacy_names=frozenset(found.legacy_names),
                video_ids=frozenset(found.video_ids),
            ),
            known,
        )
        tg_to_yt[tg_id].update(named.named)
        # A channel id the inventory does not hold and a legacy name —
        # never resolvable from what is stored — are counted here; a
        # handle or a video that no stored answer names is counted where
        # `name_links` says it could not.
        outside += (
            len(named.awaiting)
            + len(named.not_found)
            + len(found.legacy_names)
            + sum(
                1
                for channel in found.channel_ids
                if channel not in known.inventory
            )
        )
    for yt_id in dict.fromkeys((*yt_descriptions, *yt_links)):
        described: set[int] = set()
        listed: set[int] = set()
        for link in yt_links.get(yt_id, ()):
            address = link.get("address")
            # An invite and a service path name no channel, as they name
            # none in a description.
            reference = parse_tme_link(address) if address else None
            if reference is None:
                continue
            target = _resolved(
                reference,
                tg_by_username=tg_by_username,
                tg_channels=tg_channels,
            )
            if target is None:
                outside += 1
            else:
                listed.add(target)
        for reference in extract_text_links(yt_descriptions.get(yt_id, "")):
            target = _resolved(
                reference,
                tg_by_username=tg_by_username,
                tg_channels=tg_channels,
            )
            if target is None:
                outside += 1
            else:
                described.add(target)
        written[yt_id] = (described, listed)
        yt_to_tg[yt_id] = described | listed

    signals: list[LinkSignal] = []
    pairs = {
        (tg_id, yt_id)
        for tg_id, targets in tg_to_yt.items()
        for yt_id in targets
    }
    pairs.update(
        (tg_id, yt_id)
        for yt_id, targets in yt_to_tg.items()
        for tg_id in targets
    )
    for tg_id, yt_id in sorted(pairs):
        to_yt = yt_id in tg_to_yt.get(tg_id, frozenset())
        to_tg = tg_id in yt_to_tg.get(yt_id, frozenset())
        # One signal per pair, whatever found it and from which side.
        if to_yt and to_tg:
            direction, strength = DescriptionDirection.MUTUAL, 1.0
        elif to_yt:
            direction, strength = DescriptionDirection.TG_TO_YT, 0.5
        else:
            direction, strength = DescriptionDirection.YT_TO_TG, 0.5
        place: LinkPlace | None = None
        if to_tg:
            described, listed = written.get(yt_id, (set(), set()))
            in_description, in_links = tg_id in described, tg_id in listed
            place = (
                LinkPlace.BOTH
                if in_description and in_links
                else LinkPlace.DESCRIPTION
                if in_description
                else LinkPlace.LISTED
            )
        signals.append(
            LinkSignal(
                pair=(tg_id, yt_id),
                strength=strength,
                direction=direction,
                place=place,
            )
        )
    return DescriptionResult(signals=signals, refs_outside_inventory=outside)


# --- the same name ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class NameSignal:
    """A pair proposed by a name alone: the same handle, or the same
    title."""

    pair: Pair
    strength: float


def same_handles(
    tg_usernames: Mapping[int, str],
    yt_handles: Handles,
    *,
    chats: frozenset[int],
) -> list[NameSignal]:
    """Pairs proposed by a Telegram username and a YouTube handle that are
    the same name, lowercased.

    ``yt_handles`` maps a normalized handle to the channels carrying it;
    one carried by two names neither, as everywhere a handle is resolved:
    an ambiguity is not a choice. A chat is not paired here even when its
    username is the handle.
    """
    signals: list[NameSignal] = []
    for tg_id, username in tg_usernames.items():
        if tg_id in chats:
            continue
        carriers = yt_handles.get(username.lower(), frozenset())
        if len(carriers) == 1:
            signals.append(
                NameSignal(pair=(tg_id, next(iter(carriers))), strength=1.0)
            )
    # By the pair, so a run is reproducible rather than dependent on
    # mapping order.
    signals.sort(key=lambda signal: signal.pair)
    return signals


def same_titles(
    tg_titles: Mapping[int, str],
    yt_titles: Mapping[str, str],
    *,
    chats: frozenset[int],
) -> list[NameSignal]:
    """Pairs proposed by two titles that are the same words in the same
    order.

    A title is read by the title rule's first steps — lowercased, split on
    whitespace, each word stripped at its edges — so ``Fake Notes!`` and
    ``fake notes`` are one title and ``Fake Notes Hub`` is another. A
    title with no word in it, punctuation alone, is no title and proposes
    nothing. A chat is not paired here.
    """
    by_words: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for yt_id, title in yt_titles.items():
        if words := title_words(title):
            by_words[words].append(yt_id)
    signals: list[NameSignal] = []
    for tg_id, title in tg_titles.items():
        if tg_id in chats:
            continue
        if words := title_words(title):
            signals.extend(
                NameSignal(pair=(tg_id, yt_id), strength=1.0)
                for yt_id in by_words.get(words, ())
            )
    signals.sort(key=lambda signal: signal.pair)
    return signals


# --- shared tokens ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TokenSignal:
    """Two names sharing a token, and how much of them it is.

    ``field`` is the name the token sat in: both usernames — Telegram's
    against YouTube's handle — or both titles. ``shared`` how many rare
    tokens the two names share there; ``coverage`` how much of each name
    ``token`` is. ``tg_channels`` and ``yt_channels`` count the channels
    carrying it on each platform apart: what the cap admitted.
    """

    pair: Pair
    strength: float
    token: str
    field: TokenField
    shared: int
    coverage: float
    tg_channels: int
    yt_channels: int


# The fields of a name in the order `read_name` numbers them: on YouTube
# the handle stands for the username.
_FIELDS = (TokenField.USERNAME, TokenField.TITLE)


def _carried_on(platform: str, holders: Iterable[str]) -> int:
    return sum(1 for holder in holders if holder.startswith(f"{platform}:"))


def shared_tokens(
    tg_usernames: Mapping[int, str],
    tg_titles: Mapping[int, str],
    yt_handles: Mapping[str, str],
    yt_titles: Mapping[str, str],
    *,
    thresholds: Thresholds,
    chats: frozenset[int],
) -> list[TokenSignal]:
    """Pairs proposed by a token two names share, in the same field.

    ``itgraph.affiliation_tokens.shared_token_pairs``'s rule over both
    platforms' names at once — a Telegram username against a YouTube
    handle, a title against a title, never one against the other; two or
    more shared tokens, or one covering at least ``min_token_coverage`` of
    each name — so one tokenizer and one rule serve the three tables.

    The carrier cap is applied on each platform apart. A token on more
    channels than ``max_token_channels`` on either is a subject there and
    is withheld before anything is counted; the cap the rule then applies
    over both platforms together can bind nothing, a token admitted being
    on at most the cap's worth on each.

    ``yt_handles`` maps each channel to its handle as the platform stores
    it, for the camel-case boundary is read off the spelling. A channel
    with neither of its names is in no pair, and a chat in none: its
    username and its title are its parent's doing.
    """
    names: dict[str, Name] = {}
    for tg_id in tg_usernames.keys() | tg_titles.keys():
        if tg_id not in chats:
            names[f"tg:{tg_id}"] = read_name(
                tg_usernames.get(tg_id),
                tg_titles.get(tg_id),
                thresholds.min_token_length,
            )
    for yt_id in yt_handles.keys() | yt_titles.keys():
        names[f"yt:{yt_id}"] = read_name(
            yt_handles.get(yt_id),
            yt_titles.get(yt_id),
            thresholds.min_token_length,
        )

    # A token -> the channels carrying it, from either field of their name.
    carriers: dict[str, set[str]] = defaultdict(set)
    for key, name in names.items():
        for tokens in name.tokens:
            for token in tokens:
                carriers[token].add(key)
    common = frozenset(
        token
        for token, holders in carriers.items()
        if max(_carried_on("tg", holders), _carried_on("yt", holders))
        > thresholds.max_token_channels
    )

    signals: list[TokenSignal] = []
    for found in shared_token_pairs(
        names,
        max_channels=2 * thresholds.max_token_channels,
        min_coverage=thresholds.min_token_coverage,
        excluding=common,
    ):
        # Sorted keys put Telegram's side first; two channels of one
        # platform are each platform's own pair to propose.
        if not (
            found.first.startswith("tg:") and found.second.startswith("yt:")
        ):
            continue
        holders = carriers[found.token]
        signals.append(
            TokenSignal(
                pair=(int(found.first[3:]), found.second[3:]),
                strength=found.strength,
                token=found.token,
                field=_FIELDS[found.field],
                shared=found.shared,
                coverage=found.coverage,
                tg_channels=_carried_on("tg", holders),
                yt_channels=_carried_on("yt", holders),
            )
        )
    return signals


# --- a family's posts link the channel ------------------------------------


@dataclass(frozen=True, slots=True)
class LinksSignal:
    """A Telegram family whose own posts link one YouTube channel often.

    ``posts`` and ``days`` count the family's, its Telegram side being one
    member of it; ``share`` is ``posts`` over the family's named links,
    and the strength.
    """

    pair: Pair
    strength: float
    posts: int
    days: int
    share: float


@dataclass(frozen=True, slots=True)
class LinksResult:
    """What the posts linked, and what could not be named."""

    signals: list[LinksSignal]
    # The posts read that link YouTube at all, followed or not.
    posts_linking: int
    # Of those, the ones that name no channel: a playlist, a custom URL,
    # a name no stored answer resolves.
    posts_naming_no_channel: int


def family_links(
    posts: Iterable[Post], known: Known, *, thresholds: Thresholds
) -> LinksResult:
    """Pairs proposed by a family's own posts linking one YouTube channel
    in at least ``min_link_posts`` posts on ``min_link_days`` distinct
    days, and in at least ``min_link_share`` of the family's named links.

    The posts are the own posts of the seeds that are not chats, each
    named by the one reading every queue shares (``name_links``): the
    channel a post links may be one the inventory does not hold yet, named
    by a lookup in date. A post that names no channel is left out of the
    share — the share is over the family's *named* links — and a post
    naming two channels is two links there.

    One pair per family and channel. Its Telegram side is the member with
    the most posts naming the channel, the one with the smaller id where
    two tie, so the same posts always give the same pair. Strength is the
    share itself, which is already above the minimum: rescaled to span
    the whole range, a pair sitting exactly on it would score nothing.
    """
    # (family, channel) -> what the family's posts linking it measured.
    counts: dict[tuple[int, str], int] = defaultdict(int)
    days: dict[tuple[int, str], set[date]] = defaultdict(set)
    by_member: dict[tuple[int, str], dict[int, int]] = defaultdict(
        lambda: defaultdict(int)
    )
    named_links: dict[int, int] = defaultdict(int)
    linking = naming_no_channel = 0
    for post in posts:
        if not post.links.links_youtube():
            continue
        linking += 1
        named = name_links(post.links, known)
        if not named.named:
            naming_no_channel += 1
            continue
        named_links[post.family] += len(named.named)
        for channel in named.named:
            key = (post.family, channel)
            counts[key] += 1
            days[key].add(post.posted_at.date())
            by_member[key][post.channel] += 1

    signals: list[LinksSignal] = []
    for (family, channel), posts_count in sorted(counts.items()):
        key = (family, channel)
        distinct_days = len(days[key])
        if (
            posts_count < thresholds.min_link_posts
            or distinct_days < thresholds.min_link_days
        ):
            continue
        share = posts_count / named_links[family]
        if share < thresholds.min_link_share:
            continue
        members = by_member[key]
        side = min(members, key=lambda member: (-members[member], member))
        signals.append(
            LinksSignal(
                pair=(side, channel),
                strength=share,
                posts=posts_count,
                days=distinct_days,
                share=share,
            )
        )
    return LinksResult(
        signals=signals,
        posts_linking=linking,
        posts_naming_no_channel=naming_no_channel,
    )


# --- a channel's videos link the Telegram channel --------------------------


@dataclass(frozen=True, slots=True)
class Video:
    """One stored video as the videos signal reads it: whose, and its
    text — the title and the description as one."""

    channel_id: str
    text: str


@dataclass(frozen=True, slots=True)
class VideoSignal:
    """A YouTube channel whose stored videos link one Telegram channel.

    ``videos`` counts the videos linking it; ``through_chat`` those whose
    link was to a discussion chat's username and counts for its parent.
    """

    pair: Pair
    strength: float
    videos: int
    through_chat: int


def video_links(
    videos: Iterable[Video],
    *,
    tg_by_username: Mapping[str, int],
    tg_channels: frozenset[int],
    linked_to: Chats,
    thresholds: Thresholds,
) -> list[VideoSignal]:
    """Pairs proposed by a channel's stored videos carrying a ``t.me`` link
    to one Telegram channel, in at least ``min_videos`` of them.

    Each video is read once, for its links: a video naming a channel twice
    — a link and a post of its own — is one video. A ``t.me/<name>`` link
    names the channel carrying the username, ``t.me/c/<id>`` the channel of
    that id, each where the inventory holds it; a link to a discussion
    chat's username counts for the channel the chat belongs to, and so for
    a chat whose parent is not recorded names nobody. A bare ``@name`` is
    not read: in YouTube's text it is a YouTube handle.

    Strength is a flat ``1.0``: a channel either says it in video after
    video or does not, and the count is what the minimum asked of it.
    """
    counts: dict[Pair, int] = defaultdict(int)
    through_chat: dict[Pair, int] = defaultdict(int)
    for video in videos:
        # The channel a video links -> whether through a chat.
        found: dict[int, bool] = {}
        for reference in extract_text_links(video.text):
            target: int | None
            via_chat = False
            if reference.channel_id is not None:
                target = (
                    reference.channel_id
                    if reference.channel_id in tg_channels
                    else None
                )
            elif (
                reference.username is not None
                and (named := tg_by_username.get(reference.username))
                is not None
            ):
                target = linked_to.get(named, named)
                via_chat = target != named
            else:
                target = None
            if target is not None:
                found[target] = found.get(target, False) or via_chat
        for target, via_chat in found.items():
            pair = (target, video.channel_id)
            counts[pair] += 1
            through_chat[pair] += via_chat
    return [
        VideoSignal(
            pair=pair,
            strength=1.0,
            videos=count,
            through_chat=through_chat[pair],
        )
        for pair, count in sorted(counts.items())
        if count >= thresholds.min_videos
    ]
