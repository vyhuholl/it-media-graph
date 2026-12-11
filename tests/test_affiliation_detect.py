"""Merging the six signals across the platforms into a ranked list.

No database: an `Inventory` is a handful of dicts, which is the whole
point of keeping the computation pure. What is checked here is the
merge — that a pair reached twice is one row, that one signal is enough,
and that the exclusions hold. What a run stores, shows and refuses to
write is `test_affiliation_db.py`'s.
"""

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from itgraph.affiliation.detect import (
    DEFAULT_THRESHOLDS,
    DEFAULT_WEIGHTS,
    Inventory,
    detect,
)
from itgraph.affiliation.signals import (
    Thresholds,
    Video,
    Weights,
)
from itgraph.db.models import DescriptionDirection, LinkPlace, TokenField
from itgraph.derive.tg_youtube import Known, Post, PostLinks

A = 1001
B = 1002
C = 1003
Y = "UCfakeChannel0000000000a"
Z = "UCfakeChannel0000000000b"


def inventory(
    *,
    usernames: dict[int, str] | None = None,
    titles: dict[int, str] | None = None,
    descriptions: dict[int, str] | None = None,
    yt_handles: dict[str, str] | None = None,
    yt_titles: dict[str, str] | None = None,
    yt_descriptions: dict[str, str] | None = None,
    known: Known | None = None,
    linked_to: dict[int, int] | None = None,
    posts: list[Post] | None = None,
    videos: list[Video] | None = None,
    family_of: dict[str, str] | None = None,
    yt_links: dict[str, list[dict[str, str]]] | None = None,
) -> Inventory:
    handles = yt_handles or {}
    return Inventory(
        tg_usernames=usernames or {},
        tg_titles=titles or {},
        tg_descriptions=descriptions or {},
        yt_handles=handles,
        yt_titles=yt_titles or {},
        yt_descriptions=yt_descriptions or {},
        # As the loader reads it: each channel's handle and what answers
        # that handle come off the same stored `customUrl`.
        yt_known=replace(
            known or Known(),
            handles={
                handle.lower(): frozenset({channel})
                for channel, handle in handles.items()
            },
        ),
        tg_channels=frozenset({A, B, C}),
        tg_linked_to=linked_to or {},
        tg_posts=posts or [],
        yt_videos=videos or [],
        family_of=family_of or {},
        yt_links=yt_links or {},
    )


def linking(channel: int, target: str) -> Video:
    """One stored video of a YouTube channel, linking a Telegram channel."""
    return Video(channel_id=channel, text=f"Наш Telegram: t.me/{target}")


def post_date(day: int) -> datetime:
    """A moment on a day of January 2026."""
    return datetime(2026, 1, day, 12, tzinfo=UTC)


def test_one_signal_is_enough_to_propose() -> None:
    result = detect(
        inventory(titles={A: "Fake Notes"}, yt_titles={Y: "Fake Notes"}),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert [candidate.pair for candidate in result.candidates] == [(A, Y)]
    assert result.candidates[0].same_title is True
    assert result.candidates[0].same_handle is None


def test_a_corroborated_pair_ranks_above_a_single_signal() -> None:
    result = detect(
        inventory(
            titles={A: "Fake Notes", B: "IT Pod"},
            yt_titles={Y: "Fake Notes", Z: "IT Pod"},
            usernames={A: "fake_notes"},
            yt_handles={Y: "fake_notes"},
        ),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert [candidate.pair for candidate in result.candidates] == [
        (A, Y),
        (B, Z),
    ]
    # Three signals on the first — the same handle, the same title and a
    # token the names share — and one alone on the second, whose words
    # are too short to be tokens.
    assert result.candidates[0].score == pytest.approx(1.0 + 1.0 + 0.6)
    assert result.candidates[1].score == pytest.approx(1.0)
    assert result.candidates[1].same_title is True
    assert result.candidates[1].shared_token is None


def test_a_pair_is_proposed_once() -> None:
    """Found by its handle and by its family's posts: one candidate, its
    evidence naming each signal that reached it."""
    posts = [
        Post(
            channel=A,
            family=A,
            posted_at=post_date(day),
            links=PostLinks(channel_ids=frozenset({Y})),
        )
        for day in range(1, 11)
    ]
    result = detect(
        inventory(
            usernames={A: "fake_notes"},
            yt_handles={Y: "fake_notes"},
            known=Known(inventory=frozenset({Y})),
            posts=posts,
        ),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    (candidate,) = result.candidates
    assert candidate.pair == (A, Y)
    assert candidate.same_handle is True
    assert (candidate.link_posts, candidate.link_days) == (10, 10)
    # The same handle is two tokens both names carry, so the token signal
    # reads them too: one pair, three signals.
    assert candidate.shared_token_shared == 2
    assert candidate.score == pytest.approx(1.0 + 0.6 + 0.8)


def test_two_channels_already_in_one_family_are_not_proposed() -> None:
    """A and B are one Telegram family, and B is confirmed with Y: a
    signal reaching A with Y asks nothing."""
    result = detect(
        inventory(
            usernames={A: "fake_a", B: "fake_b"},
            videos=[linking(Y, "fake_a")] * 5,
            family_of={
                "tg:1001": "tg:1002",
                "tg:1002": "tg:1002",
                f"yt:{Y}": "tg:1002",
            },
        ),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert result.candidates == []


def test_channels_in_different_families_are_still_proposed() -> None:
    result = detect(
        inventory(
            usernames={A: "fake_a"},
            videos=[linking(Y, "fake_a")] * 5,
            family_of={"tg:1001": "tg:1001", f"yt:{Y}": f"yt:{Z}"},
        ),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert [candidate.pair for candidate in result.candidates] == [(A, Y)]


def test_a_reference_in_both_directions_weighs_more_than_one() -> None:
    both = inventory(
        usernames={A: "fake_a", B: "fake_b"},
        yt_descriptions={Y: "t.me/fake_a", Z: "t.me/fake_b"},
        descriptions={A: "youtube.com/channel/" + Y},
        known=Known(inventory=frozenset({Y, Z})),
    )

    result = detect(both, thresholds=Thresholds(), weights=Weights())

    assert [(c.pair, c.description_direction) for c in result.candidates] == [
        ((A, Y), DescriptionDirection.MUTUAL),
        ((B, Z), DescriptionDirection.YT_TO_TG),
    ]
    assert result.candidates[0].score > result.candidates[1].score


def test_a_listed_link_weighs_as_a_description_s() -> None:
    """Two pairs alike in every signal but where the YouTube channel wrote
    its link: one score, and the evidence saying which place it was."""
    result = detect(
        inventory(
            usernames={A: "fake_a", B: "fake_b"},
            yt_descriptions={Y: "t.me/fake_a"},
            yt_links={
                Z: [{"title": "Fake B (Telegram)", "address": "t.me/fake_b"}]
            },
        ),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert [(c.pair, c.score) for c in result.candidates] == [
        ((A, Y), 0.5),
        ((B, Z), 0.5),
    ]
    assert [c.youtube_link_place for c in result.candidates] == [
        LinkPlace.DESCRIPTION,
        LinkPlace.LISTED,
    ]


def test_a_pair_linked_in_both_places_is_proposed_once() -> None:
    """The same link in the description and in the list: one signal's
    worth, not two."""
    result = detect(
        inventory(
            usernames={A: "fake_a"},
            yt_descriptions={Y: "t.me/fake_a"},
            yt_links={
                Y: [{"title": "Fake A (Telegram)", "address": "t.me/fake_a"}]
            },
        ),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert [
        (c.pair, c.score, c.youtube_link_place) for c in result.candidates
    ] == [((A, Y), 0.5, LinkPlace.BOTH)]


def test_weights_change_the_reading_order() -> None:
    fixture = inventory(
        titles={A: "Fake Notes", B: "Gonzo Talks"},
        yt_titles={Y: "Fake Notes"},
        yt_handles={Z: "gonzo_talks"},
        usernames={B: "gonzo_talks"},
    )

    default = detect(fixture, thresholds=Thresholds(), weights=Weights())
    reordered = detect(
        fixture, thresholds=Thresholds(), weights=Weights(title=0.1)
    )

    assert [candidate.pair for candidate in default.candidates] == [
        (A, Y),
        (B, Z),
    ]
    assert [candidate.pair for candidate in reordered.candidates] == [
        (B, Z),
        (A, Y),
    ]


def test_coverage_travels_with_the_result() -> None:
    result = detect(
        inventory(
            usernames={A: "fake_a"},
            titles={B: "Fake B"},
            descriptions={C: "Подкаст"},
            yt_handles={Y: "fake_y"},
            yt_titles={Z: "Fake Z"},
            yt_descriptions={Y: "t.me/fake_a"},
            posts=[
                Post(
                    channel=A,
                    family=A,
                    posted_at=post_date(1),
                    links=PostLinks(playlists=1),
                )
            ],
            videos=[linking(Y, "fake_a")],
        ),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert (
        result.tg_channels,
        result.tg_with_username,
        result.tg_with_title,
        result.tg_with_description,
    ) == (3, 1, 1, 1)
    assert (
        result.yt_with_payload,
        result.yt_with_handle,
        result.yt_with_title,
        result.yt_with_description,
    ) == (2, 1, 1, 1)
    assert (result.posts_linking, result.posts_naming_no_channel) == (1, 1)
    assert result.videos_read == 1


def test_a_signal_no_channel_holds_data_for_says_so() -> None:
    empty = detect(inventory(), thresholds=Thresholds(), weights=Weights())

    assert empty.silent() == (
        "description",
        "same handle",
        "same title",
        "shared token",
        "links",
        "videos",
    )

    one_side = detect(
        inventory(descriptions={A: "youtube.com/@fake_podcast"}),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    assert one_side.silent() == (
        "same handle",
        "same title",
        "shared token",
        "links",
        "videos",
    )


def test_the_defaults_are_the_documented_ones() -> None:
    assert DEFAULT_THRESHOLDS.min_link_posts == 10
    assert DEFAULT_THRESHOLDS.min_link_days == 10
    assert DEFAULT_THRESHOLDS.min_link_share == 0.7
    assert DEFAULT_THRESHOLDS.min_videos == 5
    assert DEFAULT_THRESHOLDS.min_token_coverage == 0.6
    assert DEFAULT_WEIGHTS.token == 0.6
    assert DEFAULT_WEIGHTS.links == 0.8
    assert DEFAULT_WEIGHTS.videos == 0.8


def test_the_token_evidence_is_on_the_candidate() -> None:
    result = detect(
        inventory(titles={A: "Fakey"}, yt_titles={Y: "Fakey AI"}),
        thresholds=Thresholds(),
        weights=Weights(),
    )

    candidate = result.candidates[0]
    assert candidate.shared_token == "fakey"
    assert candidate.shared_token_field is TokenField.TITLE
    assert candidate.shared_token_coverage == pytest.approx(5 / 7)
    assert (
        candidate.shared_token_tg_channels,
        candidate.shared_token_yt_channels,
    ) == (
        1,
        1,
    )
