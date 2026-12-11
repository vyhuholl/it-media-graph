"""Merging the six signals into one ranked list of candidate pairs.

The union of what the signals found, not the intersection. One signal is
enough to propose a pair, as on each platform: the two that read
behaviour — a family's posts, a channel's videos — reach pairs no name
rule names, and a name spelled alike is evidence whether or not a post
ever linked it.

So the score orders a reading list, it does not measure confidence.
Nothing here decides that two channels share an author — the ranking
exists to spend a human's attention well, and ``db/affiliation.py`` is
reached by a confirmation alone.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from itgraph.affiliation.signals import (
    DEFAULT_THRESHOLDS,
    DEFAULT_WEIGHTS,
    Chats,
    Pair,
    Thresholds,
    Video,
    Weights,
    description_links,
    family_links,
    same_handles,
    same_titles,
    shared_tokens,
    video_links,
)
from itgraph.db.models import DescriptionDirection, LinkPlace, TokenField
from itgraph.derive.tg_youtube import Known, Post

__all__ = [
    "DEFAULT_THRESHOLDS",
    "DEFAULT_WEIGHTS",
    "Candidate",
    "Detection",
    "InvalidParameterError",
    "Inventory",
    "detect",
    "validate_parameters",
]

# What each weight is named by in an error, as `Weights` declares them.
_WEIGHTS = ("description", "same_handle", "title", "token", "links", "videos")


class InvalidParameterError(ValueError):
    """A threshold or weight outside the range it can mean anything in."""


@dataclass(frozen=True, slots=True)
class Inventory:
    """Everything detection reads, already in memory.

    Fetched whole rather than queried per pair, as each platform's is: the
    signals *emit* the pairs they found. A few thousand channels, ten
    thousand posts and seventy thousand videos fit in memory by a wide
    margin, which is why the signals are plain Python over rows fetched
    once rather than SQL, and why every one of them is testable without a
    database.

    What YouTube said lives only in ``yt_raw_*``: a channel whose payload
    is not stored has no handle, title or description here, and is still
    pairable by a post that links it or by its own description. A channel
    the inventory does not hold is in ``yt_known``'s answers alone.
    """

    # The username per Telegram channel, as the platform stores it: a
    # camel-case boundary is read off the spelling. A channel without one
    # is absent.
    tg_usernames: Mapping[int, str]
    tg_titles: Mapping[int, str]
    # Stored `full_chat.about` per Telegram channel; absent without one.
    tg_descriptions: Mapping[int, str]
    # Each YouTube channel's handle from `snippet.customUrl`, without the
    # `@` and as the platform stores it.
    yt_handles: Mapping[str, str]
    # Stored `snippet.title` and `snippet.description`; absent likewise.
    yt_titles: Mapping[str, str]
    yt_descriptions: Mapping[str, str]
    # The inventory, the stored handles and videos, the lookups in date.
    yt_known: Known
    # Every Telegram channel id the inventory holds, whatever its status.
    tg_channels: frozenset[int]
    # A discussion chat -> the channel it belongs to.
    tg_linked_to: Chats
    # The own posts of the seeds that are not chats and can link YouTube.
    tg_posts: Sequence[Post]
    # The stored videos whose text carries a Telegram link.
    yt_videos: Sequence[Video]
    # `tg:<id>` or `yt:<id>` -> the family's key over both platforms, for
    # the channels in one. Two channels already in one family — through
    # pairs of either platform — have nothing left to decide.
    family_of: Mapping[str, str]
    # The links each YouTube channel's page lists, each with its title
    # and its address as the page gave it. A channel with no reading, or
    # one that lists none, is absent.
    yt_links: Mapping[str, Sequence[Mapping[str, str]]] = field(
        default_factory=dict
    )


@dataclass(slots=True)
class Candidate:
    """One proposed pair, its score, and the evidence behind it.

    Mutable, and deliberately so: it is filled in one signal at a time.
    Each signal owns a disjoint group of the evidence fields, so they
    accumulate without ever overwriting each other, and the score adds up
    as they arrive. ``None`` in a group means its signal did not fire.
    """

    pair: Pair
    score: float = 0.0

    description_direction: DescriptionDirection | None = None
    # Where the YouTube channel's link to the Telegram one was written,
    # where it wrote one.
    youtube_link_place: LinkPlace | None = None
    same_handle: bool | None = None
    same_title: bool | None = None
    shared_token: str | None = None
    # Which name the shared token sat in, how many rare tokens the two
    # names share there, how much of each name the recorded one is, and
    # how many channels carry it on each platform.
    shared_token_field: TokenField | None = None
    shared_token_shared: int | None = None
    shared_token_coverage: float | None = None
    shared_token_tg_channels: int | None = None
    shared_token_yt_channels: int | None = None
    # The family's posts, days and share; the channel's videos, and how
    # many of them came through a chat.
    link_posts: int | None = None
    link_days: int | None = None
    link_share: float | None = None
    video_count: int | None = None
    video_chat_count: int | None = None


@dataclass(frozen=True, slots=True)
class Detection:
    """A whole run: what it proposed, and what it could see.

    The coverage travels with the candidates because a short list means
    two different things depending on it: most Telegram channels have no
    stored description, so the description signal's silence about them is
    ignorance rather than evidence of no affiliation.
    """

    candidates: list[Candidate]
    tg_channels: int
    tg_with_username: int
    tg_with_title: int
    tg_with_description: int
    yt_channels: int
    yt_with_payload: int
    yt_with_handle: int
    yt_with_title: int
    yt_with_description: int
    posts_linking: int
    posts_naming_no_channel: int
    refs_outside_inventory: int
    videos_read: int

    def silent(self) -> tuple[str, ...]:
        """The signals that could not run, by name: no channel holds the
        data one reads.

        Such a signal has not found nothing, it has looked nowhere, and a
        report says so rather than counting it as a reading.
        """
        silent = []
        if self.tg_with_description == 0 and self.yt_with_description == 0:
            silent.append("description")
        if self.tg_with_username == 0 or self.yt_with_handle == 0:
            silent.append("same handle")
        if self.tg_with_title == 0 or self.yt_with_title == 0:
            silent.append("same title")
        if (self.tg_with_username == 0 and self.tg_with_title == 0) or (
            self.yt_with_handle == 0 and self.yt_with_title == 0
        ):
            silent.append("shared token")
        if self.posts_linking == 0:
            silent.append("links")
        if self.videos_read == 0:
            silent.append("videos")
        return tuple(silent)


def validate_parameters(thresholds: Thresholds, weights: Weights) -> None:
    """Refuse a parameter that cannot mean anything, before any work.

    A share is a ratio and lives in ``[0, 1]``, and a minimum coverage of
    nothing would admit every shared token; a minimum below one admits
    everything; a cap below two can hold no pair; a negative weight would
    rank a signal's absence above its presence. Each is named in the
    error, because a run that fails silently on a typo is worse than one
    that never started.
    """
    if thresholds.min_token_length < 1:
        raise InvalidParameterError(
            "min_token_length must be at least 1, "
            f"got {thresholds.min_token_length}"
        )
    if not 0.0 < thresholds.min_token_coverage <= 1.0:
        raise InvalidParameterError(
            "min_token_coverage must be above 0 and at most 1 — it is a "
            f"share of a name, got {thresholds.min_token_coverage}"
        )
    if thresholds.max_token_channels < 2:
        raise InvalidParameterError(
            "max_token_channels must be at least 2 — a token on one channel "
            f"is shared with nobody, got {thresholds.max_token_channels}"
        )
    if not 0.0 <= thresholds.min_link_share <= 1.0:
        raise InvalidParameterError(
            "min_link_share must be between 0 and 1 — it is a share of a "
            f"family's links, got {thresholds.min_link_share}"
        )
    for name in ("min_link_posts", "min_link_days", "min_videos"):
        value = getattr(thresholds, name)
        if value < 1:
            raise InvalidParameterError(
                f"{name} must be at least 1, got {value}"
            )
    for name in _WEIGHTS:
        value = getattr(weights, name)
        if value < 0:
            raise InvalidParameterError(
                f"weight for {name} must not be negative, got {value}"
            )


def detect(
    inventory: Inventory,
    *,
    thresholds: Thresholds,
    weights: Weights,
) -> Detection:
    """Every pair any signal proposes, scored and ranked.

    Signals contribute independently: a pair reached by one appears, a
    pair reached by three ranks above it, and each pair appears once with
    every signal that found it on its evidence.
    """
    merged: dict[Pair, Candidate] = {}

    def entry_for(pair: Pair) -> Candidate:
        return merged.setdefault(pair, Candidate(pair=pair))

    # Lowercased here, where the lookup is built: a username parsed out
    # of a link is lowercase, while the shared token signal needs the
    # username as the platform stores it.
    tg_by_username = {
        username.lower(): tg_id
        for tg_id, username in inventory.tg_usernames.items()
    }
    chats = frozenset(inventory.tg_linked_to)

    descriptions = description_links(
        inventory.tg_descriptions,
        inventory.yt_descriptions,
        known=inventory.yt_known,
        tg_by_username=tg_by_username,
        tg_channels=inventory.tg_channels,
        yt_links=inventory.yt_links,
    )
    for link in descriptions.signals:
        entry = entry_for(link.pair)
        entry.score += weights.description * link.strength
        entry.description_direction = link.direction
        entry.youtube_link_place = link.place

    for handle in same_handles(
        inventory.tg_usernames, inventory.yt_known.handles, chats=chats
    ):
        entry = entry_for(handle.pair)
        entry.score += weights.same_handle * handle.strength
        entry.same_handle = True

    for title in same_titles(
        inventory.tg_titles, inventory.yt_titles, chats=chats
    ):
        entry = entry_for(title.pair)
        entry.score += weights.title * title.strength
        entry.same_title = True

    for token in shared_tokens(
        inventory.tg_usernames,
        inventory.tg_titles,
        inventory.yt_handles,
        inventory.yt_titles,
        thresholds=thresholds,
        chats=chats,
    ):
        entry = entry_for(token.pair)
        entry.score += weights.token * token.strength
        entry.shared_token = token.token
        entry.shared_token_field = token.field
        entry.shared_token_shared = token.shared
        entry.shared_token_coverage = token.coverage
        entry.shared_token_tg_channels = token.tg_channels
        entry.shared_token_yt_channels = token.yt_channels

    links = family_links(
        inventory.tg_posts, inventory.yt_known, thresholds=thresholds
    )
    for linked in links.signals:
        entry = entry_for(linked.pair)
        entry.score += weights.links * linked.strength
        entry.link_posts = linked.posts
        entry.link_days = linked.days
        entry.link_share = linked.share

    videos = video_links(
        inventory.yt_videos,
        tg_by_username=tg_by_username,
        tg_channels=inventory.tg_channels,
        linked_to=inventory.tg_linked_to,
        thresholds=thresholds,
    )
    for video in videos:
        entry = entry_for(video.pair)
        entry.score += weights.videos * video.strength
        entry.video_count = video.videos
        entry.video_chat_count = video.through_chat

    candidates = [
        candidate
        for pair, candidate in merged.items()
        if _worth_proposing(pair, inventory)
    ]
    # Ties break on the pair itself, so a run is reproducible rather than
    # dependent on which signal happened to insert first.
    candidates.sort(key=lambda candidate: (-candidate.score, candidate.pair))
    return Detection(
        candidates=candidates,
        tg_channels=len(inventory.tg_channels),
        tg_with_username=len(inventory.tg_usernames),
        tg_with_title=len(inventory.tg_titles),
        tg_with_description=len(inventory.tg_descriptions),
        yt_channels=len(inventory.yt_known.inventory),
        yt_with_payload=len(
            inventory.yt_handles.keys()
            | inventory.yt_titles.keys()
            | inventory.yt_descriptions.keys()
        ),
        yt_with_handle=len(inventory.yt_handles),
        yt_with_title=len(inventory.yt_titles),
        yt_with_description=len(inventory.yt_descriptions),
        posts_linking=links.posts_linking,
        posts_naming_no_channel=links.posts_naming_no_channel,
        refs_outside_inventory=descriptions.refs_outside_inventory,
        videos_read=len(inventory.yt_videos),
    )


def _worth_proposing(pair: Pair, inventory: Inventory) -> bool:
    """Whether this pair is a question anyone still needs answering.

    Two channels already in one family have nothing left to decide,
    through pairs of either platform: a Telegram channel and a YouTube
    one confirmed with the same Telegram family are one family already.
    Pairs already *confirmed or rejected* are excluded too, but not here:
    that filter belongs to the read, because the row must stay
    inspectable after the decision rather than vanish from the table.
    """
    tg_id, yt_id = pair
    family_tg = inventory.family_of.get(f"tg:{tg_id}", f"tg:{tg_id}")
    family_yt = inventory.family_of.get(f"yt:{yt_id}", f"yt:{yt_id}")
    return family_tg != family_yt
