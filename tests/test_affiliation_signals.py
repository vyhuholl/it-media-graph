"""The six signals across the platforms, one shape at a time.

Pure functions over plain mappings: no database, no network, no fixture
beyond a dict. Each signal is tested where it fires, where it does not,
and at the boundary between the two — the boundary is the part that
decides how much noise reaches the operator. What a run stores, shows
and refuses to write is `test_affiliation_db.py`'s.
"""

from datetime import UTC, datetime

import pytest

from itgraph.affiliation.detect import (
    InvalidParameterError,
    validate_parameters,
)
from itgraph.affiliation.signals import (
    DEFAULT_THRESHOLDS,
    DEFAULT_WEIGHTS,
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
from itgraph.derive.tg_youtube import Known, Post, PostLinks

A = 1001
B = 1002
C = 1003
D = 1004
# A discussion chat of A's.
CHAT = 1005
Y = "UCfakeChannel0000000000a"
Z = "UCfakeChannel0000000000b"


def handles(**channels: str) -> dict[str, frozenset[str]]:
    """Each handle a stored payload carries, with the one channel carrying
    it: the argument's name is the handle."""
    return {
        handle: frozenset({channel}) for handle, channel in channels.items()
    }


def known(**channels: str) -> Known:
    """What answers a handle without a request: ``handles``', and nothing
    else stored."""
    return Known(handles=handles(**channels))


def post(channel: int, family: int, day: int, *channels: str) -> Post:
    """An own post of a channel, on a day of January 2026, linking the
    channels by their ids — or linking YouTube and naming nobody when no
    channel is given."""
    links = (
        PostLinks(channel_ids=frozenset(channels))
        if channels
        else PostLinks(playlists=1)
    )
    return Post(
        channel=channel,
        family=family,
        posted_at=datetime(2026, 1, day, 12, tzinfo=UTC),
        links=links,
    )


# --- description links -----------------------------------------------------


def test_a_telegram_description_names_a_youtube_channel() -> None:
    result = description_links(
        {A: "Смотрите youtube.com/@fake_podcast"},
        {},
        known=known(fake_podcast=Y),
        tg_by_username={},
        tg_channels=frozenset({A}),
    )

    assert result.signals[0].pair == (A, Y)
    assert result.signals[0].strength == 0.5
    assert result.signals[0].direction is DescriptionDirection.TG_TO_YT
    # The YouTube channel named nobody: there is no place to name.
    assert result.signals[0].place is None


def test_a_youtube_description_names_a_telegram_channel() -> None:
    result = description_links(
        {},
        {Y: "Наш Telegram: t.me/fake_notes"},
        known=Known(),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
    )

    assert result.signals[0].pair == (A, Y)
    assert result.signals[0].strength == 0.5
    assert result.signals[0].direction is DescriptionDirection.YT_TO_TG
    assert result.signals[0].place is LinkPlace.DESCRIPTION


def test_a_bare_name_in_youtube_text() -> None:
    """In YouTube's text an ``@name`` is a YouTube handle, not a Telegram
    channel's username."""
    result = description_links(
        {},
        {Y: "Наш Telegram: @fake_notes"},
        known=Known(),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
    )

    assert result.signals == []


def test_a_link_by_a_bare_id_reaches_the_telegram_channel() -> None:
    result = description_links(
        {},
        {Y: "Чат: t.me/c/1001"},
        known=Known(),
        tg_by_username={},
        tg_channels=frozenset({A}),
    )

    assert result.signals[0].pair == (A, Y)


def test_a_link_in_both_directions_is_one_signal_at_full_strength() -> None:
    result = description_links(
        {A: "Смотрите youtube.com/@fake_podcast"},
        {Y: "Наш Telegram: t.me/fake_notes"},
        known=known(fake_podcast=Y),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
    )

    assert len(result.signals) == 1
    assert result.signals[0].pair == (A, Y)
    assert result.signals[0].strength == 1.0
    assert result.signals[0].direction is DescriptionDirection.MUTUAL


def test_an_e_mail_address_is_no_link() -> None:
    """On either platform: a contact e-mail at a host a channel carries as
    its name names nobody, and is not a lead either."""
    result = description_links(
        {A: "Почта: hi@fake_podcast.com"},
        {Y: "Почта: hi@fake_notes.com"},
        known=known(fake_podcast=Y),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
    )

    assert result.signals == []
    assert result.refs_outside_inventory == 0


def test_a_link_naming_a_channel_nothing_holds_is_counted_not_proposed() -> (
    None
):
    result = description_links(
        {A: "Смотрите youtube.com/@nobody_here"},
        {Y: "Наш Telegram: t.me/fake_nobody"},
        known=Known(),
        tg_by_username={},
        tg_channels=frozenset({A}),
    )

    assert result.signals == []
    assert result.refs_outside_inventory == 2


# --- the links a channel's page lists -------------------------------------


def listed(*addresses: str) -> dict[str, list[dict[str, str]]]:
    """What the inventory carries of channel Y's reading: its links, each
    with the address as the page gave it."""
    return {
        Y: [
            {"title": "Fake Link", "address": address} for address in addresses
        ]
    }


def test_a_listed_link_names_a_telegram_channel() -> None:
    result = description_links(
        {},
        {Y: "Just words."},
        known=Known(),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
        yt_links=listed("t.me/fake_notes"),
    )

    assert result.signals[0].pair == (A, Y)
    assert result.signals[0].strength == 0.5
    assert result.signals[0].direction is DescriptionDirection.YT_TO_TG
    assert result.signals[0].place is LinkPlace.LISTED


def test_a_listed_link_by_a_bare_id_reaches_the_telegram_channel() -> None:
    """As a description's link does: by the id of a channel the inventory
    holds."""
    result = description_links(
        {},
        {},
        known=Known(),
        tg_by_username={},
        tg_channels=frozenset({A}),
        yt_links=listed("t.me/c/1001"),
    )

    assert result.signals[0].pair == (A, Y)
    assert result.signals[0].place is LinkPlace.LISTED


def test_a_listed_link_and_a_description_s_link_are_one_signal() -> None:
    result = description_links(
        {},
        {Y: "Наш Telegram: t.me/fake_notes"},
        known=Known(),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
        yt_links=listed("telegram.me/fake_notes"),
    )

    assert len(result.signals) == 1
    assert result.signals[0].strength == 0.5
    assert result.signals[0].direction is DescriptionDirection.YT_TO_TG
    assert result.signals[0].place is LinkPlace.BOTH


def test_a_listed_link_weighs_as_a_description_s() -> None:
    """Two channels alike but for where the link was written: one signal
    each, of one strength."""
    result = description_links(
        {},
        {Y: "Наш Telegram: t.me/fake_notes"},
        known=Known(),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
        yt_links={Z: [{"title": "Fake Link", "address": "t.me/fake_notes"}]},
    )

    assert [(link.pair, link.strength) for link in result.signals] == [
        ((A, Y), 0.5),
        ((A, Z), 0.5),
    ]


def test_a_listed_link_and_a_return_link_are_one_signal_at_full_strength() -> (
    None
):
    result = description_links(
        {A: "Смотрите youtube.com/@fake_podcast"},
        {},
        known=known(fake_podcast=Y),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
        yt_links=listed("t.me/fake_notes"),
    )

    assert len(result.signals) == 1
    assert result.signals[0].strength == 1.0
    assert result.signals[0].direction is DescriptionDirection.MUTUAL
    assert result.signals[0].place is LinkPlace.LISTED


def test_a_listed_link_that_names_no_channel() -> None:
    """An invite link names no username; a username nobody holds is a
    lead, counted as a description's is and proposed for nobody."""
    result = description_links(
        {},
        {},
        known=Known(),
        tg_by_username={},
        tg_channels=frozenset({A}),
        yt_links={
            **listed("t.me/+fakeinvite00000000aa"),
            Z: [{"title": "Fake Link", "address": "t.me/fake_nobody"}],
        },
    )

    assert result.signals == []
    assert result.refs_outside_inventory == 1


# --- the same handle -------------------------------------------------------


def test_the_same_name() -> None:
    signals = same_handles(
        {A: "Fake_Notes"}, handles(fake_notes=Y), chats=frozenset()
    )

    assert [signal.pair for signal in signals] == [(A, Y)]
    assert signals[0].strength == 1.0


def test_a_chat_is_not_paired_by_its_handle() -> None:
    signals = same_handles(
        {CHAT: "fake_notes"}, handles(fake_notes=Y), chats={CHAT}
    )

    assert signals == []


def test_a_channel_with_no_username_and_a_channel_with_no_payload() -> None:
    assert same_handles({}, handles(fake_notes=Y), chats=frozenset()) == []
    assert same_handles({A: "fake_notes"}, {}, chats=frozenset()) == []


def test_a_handle_two_channels_carry_names_neither() -> None:
    carried = {"fake_notes": frozenset({Y, Z})}

    assert same_handles({A: "fake_notes"}, carried, chats=frozenset()) == []


# --- the same title --------------------------------------------------------


def test_the_same_words() -> None:
    signals = same_titles(
        {A: "Fake Notes!"}, {Y: "fake notes"}, chats=frozenset()
    )

    assert [signal.pair for signal in signals] == [(A, Y)]
    assert signals[0].strength == 1.0


def test_another_order_or_another_word() -> None:
    assert (
        same_titles(
            {A: "Fake Notes"}, {Y: "Fake Notes Hub"}, chats=frozenset()
        )
        == []
    )
    assert (
        same_titles({A: "Notes Fake"}, {Y: "Fake Notes"}, chats=frozenset())
        == []
    )


def test_a_chat_is_not_paired_by_its_title() -> None:
    assert (
        same_titles({CHAT: "Fake Notes"}, {Y: "Fake Notes"}, chats={CHAT})
        == []
    )


def test_a_title_with_no_word_in_it_is_no_title() -> None:
    assert same_titles({A: "!!!"}, {Y: "—"}, chats=frozenset()) == []


# --- shared tokens ---------------------------------------------------------


def test_one_token_most_of_both_titles() -> None:
    (signal,) = shared_tokens(
        {},
        {A: "Fakey"},
        {},
        {Y: "Fakey AI"},
        thresholds=Thresholds(),
        chats=frozenset(),
    )

    assert signal.pair == (A, Y)
    assert signal.token == "fakey"
    assert signal.field is TokenField.TITLE
    assert signal.shared == 1
    assert signal.coverage == pytest.approx(5 / 7)
    assert signal.strength == pytest.approx(5 / 7)
    assert (signal.tg_channels, signal.yt_channels) == (1, 1)


def test_two_shared_tokens_in_a_username_and_a_handle() -> None:
    (signal,) = shared_tokens(
        {A: "fake_notes_hub"},
        {},
        {Y: "FakeNotes"},
        {},
        thresholds=Thresholds(),
        chats=frozenset(),
    )

    assert signal.pair == (A, Y)
    assert signal.field is TokenField.USERNAME
    assert signal.shared == 2
    assert signal.strength == 1.0


def test_a_username_against_a_title() -> None:
    assert (
        shared_tokens(
            {A: "gonzo_hub"},
            {},
            {},
            {Y: "Gonzo Talks"},
            thresholds=Thresholds(),
            chats=frozenset(),
        )
        == []
    )


def test_a_common_token_on_either_platform() -> None:
    """Four Telegram channels carry the token and the cap is three: on that
    platform it is a subject, whatever it is on YouTube."""
    signals = shared_tokens(
        {A: "gonzo_a", B: "gonzo_b", C: "gonzo_c", D: "gonzo_d"},
        {},
        {},
        {Y: "gonzo_yt"},
        thresholds=Thresholds(max_token_channels=3),
        chats=frozenset(),
    )

    assert signals == []


def test_a_token_on_the_cap_on_each_platform_apart_is_read() -> None:
    """Three here and three there: on neither platform a subject."""
    signals = shared_tokens(
        {A: "gonzo_a", B: "gonzo_b", C: "gonzo_c"},
        {},
        {Y: "gonzo_x", Z: "gonzo_z"},
        {},
        thresholds=Thresholds(max_token_channels=3),
        chats=frozenset(),
    )

    assert {signal.pair for signal in signals} == {
        (A, Y),
        (A, Z),
        (B, Y),
        (B, Z),
        (C, Y),
        (C, Z),
    }
    assert {
        (signal.tg_channels, signal.yt_channels) for signal in signals
    } == {(3, 2)}


def test_a_chat_carries_no_token() -> None:
    assert (
        shared_tokens(
            {},
            {CHAT: "Fakey"},
            {},
            {Y: "Fakey AI"},
            thresholds=Thresholds(),
            chats={CHAT},
        )
        == []
    )


# --- a family's posts link the channel ------------------------------------


def test_often_enough() -> None:
    """Twelve posts of one family on eleven days, all naming one channel:
    seven of A's and five of B's."""
    posts = [post(A, A, day, Y) for day in range(1, 8)] + [
        post(B, A, day, Y) for day in range(7, 12)
    ]

    (signal,) = family_links(posts, Known(), thresholds=Thresholds()).signals

    assert signal.pair == (A, Y)
    assert (signal.posts, signal.days) == (12, 11)
    assert signal.share == 1.0
    assert signal.strength == 1.0


def test_too_few_days() -> None:
    posts = [
        post(A, A, day, Y) for day in (1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4)
    ]

    assert family_links(posts, Known(), thresholds=Thresholds()).signals == []


def test_below_the_share() -> None:
    posts = [post(A, A, day, Y) for day in range(1, 13)] + [
        post(A, A, day, Z) for day in range(1, 11)
    ]

    result = family_links(
        posts, Known(), thresholds=Thresholds(min_link_share=0.7)
    )

    assert result.signals == []


def test_the_share_is_the_posts_over_the_familys_named_links() -> None:
    """Twelve to one channel and ten to another: the first is 12 of 22."""
    posts = [post(A, A, day, Y) for day in range(1, 13)] + [
        post(A, A, day, Z) for day in range(1, 11)
    ]

    signals = family_links(
        posts, Known(), thresholds=Thresholds(min_link_share=0.5)
    ).signals

    assert [(signal.pair, signal.share) for signal in signals] == [
        ((A, Y), pytest.approx(12 / 22))
    ]


def test_one_pair_for_a_family() -> None:
    """Two members link the channel, one in 9 posts and the other in 3."""
    posts = [post(A, A, day, Y) for day in range(1, 10)] + [
        post(B, A, day, Y) for day in range(10, 13)
    ]

    (signal,) = family_links(posts, Known(), thresholds=Thresholds()).signals

    assert signal.pair == (A, Y)
    assert signal.posts == 12


def test_a_tie_between_two_members_names_the_smaller_id() -> None:
    posts = [post(B, A, day, Y) for day in range(1, 11)]

    (signal,) = family_links(posts, Known(), thresholds=Thresholds()).signals

    assert signal.pair == (B, Y)


def test_a_link_that_names_no_channel_is_not_counted() -> None:
    posts = [post(A, A, day, Y) for day in range(1, 11)] + [
        post(A, A, 1) for _ in range(20)
    ]

    result = family_links(posts, Known(), thresholds=Thresholds())

    assert [(signal.pair, signal.share) for signal in result.signals] == [
        ((A, Y), 1.0)
    ]
    assert (result.posts_linking, result.posts_naming_no_channel) == (30, 20)


def test_a_post_naming_two_channels_is_two_links() -> None:
    posts = [post(A, A, day, Y, Z) for day in range(1, 11)]

    signals = family_links(
        posts, Known(), thresholds=Thresholds(min_link_share=0.5)
    ).signals

    assert [(signal.pair, signal.share) for signal in signals] == [
        ((A, Y), 0.5),
        ((A, Z), 0.5),
    ]


# --- a channel's videos link the Telegram channel -------------------------


def videos(*texts: str) -> list[Video]:
    """A YouTube channel's stored videos, each carrying the given text."""
    return [Video(channel_id=Y, text=text) for text in texts]


def test_five_videos() -> None:
    (signal,) = video_links(
        videos(*["Смотрите t.me/fake_notes"] * 6),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
        linked_to={},
        thresholds=Thresholds(),
    )

    assert signal.pair == (A, Y)
    assert signal.videos == 6
    assert signal.through_chat == 0
    assert signal.strength == 1.0


def test_fewer_than_the_minimum() -> None:
    assert (
        video_links(
            videos(*["Смотрите t.me/fake_notes"] * 4),
            tg_by_username={"fake_notes": A},
            tg_channels=frozenset({A}),
            linked_to={},
            thresholds=Thresholds(),
        )
        == []
    )


def test_through_the_discussion_chat() -> None:
    (signal,) = video_links(
        videos(*["Чат: t.me/fake_notes_chat"] * 5),
        tg_by_username={"fake_notes_chat": CHAT},
        tg_channels=frozenset({A, CHAT}),
        linked_to={CHAT: A},
        thresholds=Thresholds(),
    )

    assert signal.pair == (A, Y)
    assert signal.videos == 5
    assert signal.through_chat == 5


def test_a_link_by_a_bare_id_counts_for_its_channel() -> None:
    (signal,) = video_links(
        videos(*["Чат: t.me/c/1001"] * 5),
        tg_by_username={},
        tg_channels=frozenset({A}),
        linked_to={},
        thresholds=Thresholds(),
    )

    assert signal.pair == (A, Y)


def test_a_link_naming_a_channel_the_inventory_does_not_hold() -> None:
    assert (
        video_links(
            videos(*["Чат: t.me/fake_nobody"] * 5),
            tg_by_username={"fake_notes": A},
            tg_channels=frozenset({A}),
            linked_to={},
            thresholds=Thresholds(),
        )
        == []
    )


def test_a_bare_name_in_a_video_is_not_read() -> None:
    assert (
        video_links(
            videos(*["Мы в Telegram: @fake_notes"] * 5),
            tg_by_username={"fake_notes": A},
            tg_channels=frozenset({A}),
            linked_to={},
            thresholds=Thresholds(),
        )
        == []
    )


def test_a_video_naming_a_channel_twice_is_one_video() -> None:
    (signal,) = video_links(
        videos(*["Чат: t.me/fake_notes и t.me/fake_notes/42"] * 5),
        tg_by_username={"fake_notes": A},
        tg_channels=frozenset({A}),
        linked_to={},
        thresholds=Thresholds(),
    )

    assert signal.videos == 5


# --- the parameters --------------------------------------------------------


def test_the_defaults_are_valid() -> None:
    validate_parameters(DEFAULT_THRESHOLDS, DEFAULT_WEIGHTS)


@pytest.mark.parametrize(
    ("thresholds", "weights", "named"),
    [
        (Thresholds(min_token_coverage=0.0), Weights(), "min_token_coverage"),
        (Thresholds(min_token_coverage=1.5), Weights(), "min_token_coverage"),
        (Thresholds(min_link_share=1.01), Weights(), "min_link_share"),
        (Thresholds(min_link_share=-0.1), Weights(), "min_link_share"),
        (Thresholds(min_link_posts=0), Weights(), "min_link_posts"),
        (Thresholds(min_link_days=0), Weights(), "min_link_days"),
        (Thresholds(min_videos=0), Weights(), "min_videos"),
        (Thresholds(min_token_length=0), Weights(), "min_token_length"),
        (Thresholds(max_token_channels=1), Weights(), "max_token_channels"),
        (Thresholds(), Weights(links=-0.1), "links"),
        (Thresholds(), Weights(description=-1.0), "description"),
    ],
)
def test_a_parameter_outside_its_range_is_refused_by_name(
    thresholds: Thresholds, weights: Weights, named: str
) -> None:
    with pytest.raises(InvalidParameterError, match=named):
        validate_parameters(thresholds, weights)


def test_a_share_of_nothing_and_one_are_both_a_share() -> None:
    validate_parameters(Thresholds(min_link_share=0.0), Weights())
    validate_parameters(Thresholds(min_link_share=1.0), Weights())
