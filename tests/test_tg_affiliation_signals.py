"""The five affiliation signals, one shape at a time.

Pure functions over plain mappings: no database, no network, no fixture
beyond a dict. Each signal is tested where it fires, where it does not,
and at the boundary between the two — the boundary is the part that
decides how much noise reaches the operator.
"""

import pytest

from itgraph.db.models import AboutDirection, TokenField
from itgraph.tg.affiliation.signals import (
    Thresholds,
    description_references,
    mutual_density,
    named_handle_tokens,
    outgoing_concentration,
    shared_tokens,
)

A = 1001
B = 1002
C = 1003
D = 1004
E = 1005
# Two discussion chats, for the tests of the chat rule.
X = 1006
Y = 1007


# --- description references -------------------------------------------


def test_a_description_naming_another_channel_proposes_it() -> None:
    result = description_references(
        {A: "Подкаст: @example_pod"},
        channel_by_username={"example_pod": B},
        known_channels=frozenset({A, B}),
    )

    assert len(result.signals) == 1
    signal = result.signals[0]
    assert signal.pair == (A, B)
    assert signal.strength == 0.5
    assert signal.direction is AboutDirection.A_TO_B


def test_a_reference_from_the_higher_id_is_recorded_as_such() -> None:
    """The pair is ordered by id, so the direction needs an anchor."""
    result = description_references(
        {B: "Основной: @example_main"},
        channel_by_username={"example_main": A},
        known_channels=frozenset({A, B}),
    )

    assert result.signals[0].pair == (A, B)
    assert result.signals[0].direction is AboutDirection.B_TO_A


def test_references_both_ways_weigh_more_and_appear_once() -> None:
    result = description_references(
        {A: "Подкаст @example_pod", B: "Основной канал @example_main"},
        channel_by_username={"example_pod": B, "example_main": A},
        known_channels=frozenset({A, B}),
    )

    assert len(result.signals) == 1
    assert result.signals[0].direction is AboutDirection.MUTUAL
    assert result.signals[0].strength == 1.0


def test_a_handle_outside_the_inventory_is_counted_not_proposed() -> None:
    result = description_references(
        {A: "Автор @someone_else"},
        channel_by_username={},
        known_channels=frozenset({A}),
    )

    assert result.signals == []
    assert result.refs_outside_inventory == 1


def test_an_e_mail_address_is_no_mention() -> None:
    """A contact e-mail at a host a channel carries as its username names
    nobody: no pair with that channel, and nothing counted as outside the
    inventory. A mention in the same description still proposes."""
    result = description_references(
        {A: "Подкаст @example_pod. По вопросам: hi@example_host.com"},
        channel_by_username={"example_pod": B, "example_host": C},
        known_channels=frozenset({A, B, C}),
    )

    assert [signal.pair for signal in result.signals] == [(A, B)]
    assert result.refs_outside_inventory == 0


def test_a_description_naming_its_own_channel_proposes_nothing() -> None:
    result = description_references(
        {A: "Это @example_main"},
        channel_by_username={"example_main": A},
        known_channels=frozenset({A}),
    )

    assert result.signals == []
    assert result.refs_outside_inventory == 0


def test_a_link_by_bare_id_reaches_the_channel() -> None:
    result = description_references(
        {A: f"см. t.me/c/{B}"},
        channel_by_username={},
        known_channels=frozenset({A, B}),
    )

    assert result.signals[0].pair == (A, B)


def test_a_link_by_bare_id_outside_the_inventory_is_counted() -> None:
    result = description_references(
        {A: "см. t.me/c/987654"},
        channel_by_username={},
        known_channels=frozenset({A}),
    )

    assert result.signals == []
    assert result.refs_outside_inventory == 1


def test_an_invite_link_in_a_description_proposes_nothing() -> None:
    result = description_references(
        {A: "Чат t.me/+AbCdEfGh"},
        channel_by_username={},
        known_channels=frozenset({A}),
    )

    assert result.signals == []
    assert result.refs_outside_inventory == 0


# --- shared tokens ------------------------------------------------------


def test_a_distinctive_token_in_the_usernames_proposes_the_pair() -> None:
    signals = shared_tokens(
        {A: "gonzo_one", B: "gonzo_two"}, {}, thresholds=Thresholds()
    )

    assert [(s.pair, s.token, s.token_channels) for s in signals] == [
        ((A, B), "gonzo", 2)
    ]
    assert signals[0].field is TokenField.USERNAME


def test_a_distinctive_token_in_the_titles_proposes_the_pair() -> None:
    signals = shared_tokens(
        {}, {A: "Fakey", B: "Fakey AI"}, thresholds=Thresholds()
    )

    assert [(s.pair, s.token, s.token_channels) for s in signals] == [
        ((A, B), "fakey", 2)
    ]
    assert signals[0].field is TokenField.TITLE


def test_a_common_token_is_not_evidence() -> None:
    """`tech`, `news`, `data` are subjects, not authors, however much of
    a name each is."""
    signals = shared_tokens(
        {A: "tech_one", B: "tech_two", C: "tech_six", D: "tech_ten"},
        {},
        thresholds=Thresholds(max_token_channels=3),
    )

    assert signals == []


def test_a_short_token_is_not_evidence() -> None:
    signals = shared_tokens(
        {A: "ml_one", B: "ml_two"},
        {},
        thresholds=Thresholds(min_token_length=4),
    )

    assert signals == []


def test_a_channel_without_a_username_is_read_by_its_title() -> None:
    signals = shared_tokens(
        {B: "unrelated_name"},
        {A: "Fakey", B: "Fakey AI"},
        thresholds=Thresholds(),
    )

    assert [(s.pair, s.field) for s in signals] == [((A, B), TokenField.TITLE)]


def test_separators_camel_case_and_an_acronym_each_share_two_tokens() -> None:
    """The username rule's three shapes, each read as the two tokens the
    two names share."""
    for first, second in (
        ("fake_notes_daily", "fake_notes_hub"),
        ("FakeNotesDaily", "fake_notes"),
        ("FAKENetworkDaily", "fake_network"),
    ):
        signals = shared_tokens(
            {A: first, B: second}, {}, thresholds=Thresholds()
        )

        assert [(s.shared, s.strength) for s in signals] == [(2, 1.0)], (
            first,
            second,
        )


def test_a_digit_stays_with_what_precedes_it() -> None:
    """`Fake4NotesHub` and `fake_notes` share `notes` alone, a third of
    the longer name: no pair."""
    signals = shared_tokens(
        {A: "Fake4NotesHub", B: "fake_notes"}, {}, thresholds=Thresholds()
    )

    assert signals == []


# --- one field ----------------------------------------------------------


def test_a_username_against_a_title_proposes_nothing() -> None:
    """A brand written in one channel's title is not matched against
    another channel's username."""
    signals = shared_tokens(
        {A: "gonzo_one"}, {A: "Main", B: "Gonzo"}, thresholds=Thresholds()
    )

    assert signals == []


def test_the_token_in_both_fields_of_both_proposes_the_pair_once() -> None:
    signals = shared_tokens(
        {A: "gonzo_one", B: "gonzo_two"},
        {A: "Gonzo One", B: "Gonzo Two"},
        thresholds=Thresholds(),
    )

    assert len(signals) == 1
    assert signals[0].pair == (A, B)
    assert signals[0].field is TokenField.USERNAME


# --- coverage -----------------------------------------------------------


def test_two_shared_tokens_propose_the_pair() -> None:
    signals = shared_tokens(
        {A: "fake_gonzo_main", B: "fake_gonzo_pod"},
        {},
        thresholds=Thresholds(),
    )

    assert [(s.pair, s.shared, s.strength) for s in signals] == [
        ((A, B), 2, 1.0)
    ]


def test_one_token_most_of_both_names_proposes_the_pair() -> None:
    signals = shared_tokens(
        {}, {A: "Kindred", B: "Kindred AI"}, thresholds=Thresholds()
    )

    assert [(s.pair, s.strength, s.coverage) for s in signals] == [
        ((A, B), pytest.approx(7 / 9), pytest.approx(7 / 9))
    ]


def test_a_word_too_short_to_be_a_token_still_counts_in_its_name() -> None:
    """`AI` is no token, and the token is a share of a name seven long,
    not of one five long."""
    signals = shared_tokens(
        {}, {A: "Fakey AI", B: "Fakey"}, thresholds=Thresholds()
    )

    assert signals[0].coverage == pytest.approx(5 / 7)


def test_one_token_inside_longer_names_proposes_nothing() -> None:
    signals = shared_tokens(
        {A: "gonzo_alpha_beta", B: "gonzo_gamma_delta"},
        {},
        thresholds=Thresholds(),
    )

    assert signals == []


def test_a_lower_minimum_admits_the_pair() -> None:
    signals = shared_tokens(
        {A: "gonzo_alpha_beta", B: "gonzo_gamma_delta"},
        {},
        thresholds=Thresholds(min_token_coverage=1 / 3),
    )

    assert [s.strength for s in signals] == [pytest.approx(1 / 3)]


def test_rarity_does_not_weigh() -> None:
    """A token on two channels and one on three, each most of both names
    it proposes: the same strength."""
    signals = shared_tokens(
        {},
        {
            A: "Podcast",
            B: "Podcast AI",
            C: "Kindred",
            D: "Kindred AI",
            E: "Kindred Hub",
        },
        thresholds=Thresholds(),
    )

    by_pair = {s.pair: s for s in signals}
    assert by_pair[(A, B)].token_channels == 2
    assert by_pair[(C, D)].token_channels == 3
    assert by_pair[(A, B)].strength == by_pair[(C, D)].strength


def test_a_share_is_never_more_than_the_whole_name() -> None:
    """`İ` lowercases to two characters, so the token would be longer
    than the name it is the whole of. The stored coverage is a share: at
    most 1."""
    signals = shared_tokens(
        {}, {A: "İstanbul", B: "İstanbul"}, thresholds=Thresholds()
    )

    assert signals[0].coverage == 1.0


def test_the_best_covered_token_is_the_one_recorded() -> None:
    signals = shared_tokens(
        {A: "fake_gonzo_main", B: "fake_gonzo_pod"},
        {},
        thresholds=Thresholds(),
    )

    assert signals[0].token == "gonzo"


def test_a_tie_between_two_shared_tokens_is_broken_the_same_way_always() -> (
    None
):
    """`gonzo` and `notes` cover the same share of both names and are as
    long: the alphabetically first is recorded, whatever order the
    mapping came in."""
    usernames = {A: "fake_gonzo_notes", B: "fake_notes_gonzo"}

    first = shared_tokens(usernames, {}, thresholds=Thresholds())
    again = shared_tokens(
        dict(reversed(list(usernames.items()))), {}, thresholds=Thresholds()
    )

    assert [s.token for s in first] == ["gonzo"]
    assert [s.token for s in again] == ["gonzo"]


# --- a discussion chat carries no token ---------------------------------


def test_its_own_chat_does_not_make_a_token_common() -> None:
    """Three channels and one of their chats carry the token: the cap of
    three admits it, because the chat is no carrier."""
    signals = shared_tokens(
        {},
        {A: "Gonzo One", B: "Gonzo Two", C: "Gonzo Ten", X: "Gonzo Chat"},
        thresholds=Thresholds(max_token_channels=3),
        chats=frozenset({X}),
    )

    assert [s.pair for s in signals] == [(A, B), (A, C), (B, C)]
    assert all(s.token_channels == 3 for s in signals)


def test_a_chat_is_paired_by_no_token() -> None:
    signals = shared_tokens(
        {},
        {X: "Fakey", Y: "Fakey AI"},
        thresholds=Thresholds(),
        chats=frozenset({X, Y}),
    )

    assert signals == []


# --- outgoing concentration -------------------------------------------


def test_a_concentrated_channel_proposes_its_target() -> None:
    signals = outgoing_concentration(
        {(A, B): 18, (A, C): 2}, thresholds=Thresholds()
    )

    assert len(signals) == 1
    assert signals[0].pair == (A, B)
    assert signals[0].src == A
    assert signals[0].share == 0.9
    assert signals[0].edges == 20
    assert signals[0].strength == 0.9


def test_a_channel_under_the_edge_floor_proposes_nothing() -> None:
    """Two of three references to one target is 0.67 of nothing."""
    signals = outgoing_concentration(
        {(A, B): 19}, thresholds=Thresholds(min_out_edges=20)
    )

    assert signals == []


def test_a_share_below_the_threshold_proposes_nothing() -> None:
    signals = outgoing_concentration(
        {(A, B): 13, (A, C): 12}, thresholds=Thresholds(max_share_min=0.7)
    )

    assert signals == []


def test_a_share_exactly_at_the_threshold_proposes_and_scores() -> None:
    """Rescaling from the threshold would give this pair a strength of
    zero — in the list and contributing nothing to its own place in it."""
    signals = outgoing_concentration(
        {(A, B): 14, (A, C): 6},
        thresholds=Thresholds(min_out_edges=20, max_share_min=0.7),
    )

    assert len(signals) == 1
    assert signals[0].strength == 0.7


def test_concentration_is_reported_from_the_concentrated_side() -> None:
    signals = outgoing_concentration(
        {(C, A): 20}, thresholds=Thresholds(min_out_edges=20)
    )

    assert signals[0].pair == (A, C)
    assert signals[0].src == C


# --- mutual density ---------------------------------------------------


def test_a_densely_mutual_pair_is_proposed() -> None:
    signals = mutual_density(
        {(A, B): 8, (B, A): 6}, thresholds=Thresholds(min_mutual_edges=5)
    )

    assert len(signals) == 1
    assert signals[0].pair == (A, B)
    assert signals[0].edges_a_to_b == 8
    assert signals[0].edges_b_to_a == 6


def test_a_one_directional_relationship_proposes_nothing() -> None:
    signals = mutual_density(
        {(A, B): 40}, thresholds=Thresholds(min_mutual_edges=5)
    )

    assert signals == []


def test_a_thin_return_direction_proposes_nothing() -> None:
    """Heavy one way and thin the other is an audience, not a peer."""
    signals = mutual_density(
        {(A, B): 40, (B, A): 2}, thresholds=Thresholds(min_mutual_edges=5)
    )

    assert signals == []


def test_the_weaker_direction_sets_the_strength() -> None:
    signals = mutual_density(
        {(A, B): 100, (B, A): 5}, thresholds=Thresholds(min_mutual_edges=5)
    )

    assert signals[0].strength == 0.5


def test_twice_the_minimum_each_way_reaches_full_strength() -> None:
    signals = mutual_density(
        {(A, B): 10, (B, A): 12}, thresholds=Thresholds(min_mutual_edges=5)
    )

    assert signals[0].strength == 1.0


def test_counts_are_reported_against_the_stored_order() -> None:
    signals = mutual_density(
        {(B, A): 9, (A, B): 6}, thresholds=Thresholds(min_mutual_edges=5)
    )

    assert signals[0].pair == (A, B)
    assert signals[0].edges_a_to_b == 6
    assert signals[0].edges_b_to_a == 9


# --- named handle tokens ----------------------------------------------


def test_a_signed_handle_proposes_every_pair_in_the_group() -> None:
    """The shape the signal was written for: one hub, three satellites,
    one handle, and the hub's description signing it."""
    signals = named_handle_tokens(
        {
            A: "tg_gonzo",
            B: "logs_gonzo",
            C: "files_gonzo",
            D: "braindump_gonzo",
        },
        {A: "Канал про ИИ\n\nБлоггер @gonzo\nИмя: Олег"},
        thresholds=Thresholds(),
    )

    assert {signal.pair for signal in signals} == {
        (A, B),
        (A, C),
        (A, D),
        (B, C),
        (B, D),
        (C, D),
    }
    assert {signal.token for signal in signals} == {"gonzo"}
    assert {signal.token_channels for signal in signals} == {4}


def test_a_handle_named_by_a_channel_that_does_not_carry_it() -> None:
    """The carrier requirement is the whole precision of the signal.

    Without it a description naming a big brand pulls every channel of
    that brand into one group on a stranger's say-so — measured, that is
    `@yandex` across 13 usernames, and 27 pairs becoming 105.
    """
    signals = named_handle_tokens(
        {A: "yandex_cup", B: "yandex_weather", C: "someone_else"},
        {C: "Пишу про поиск, много про @yandex"},
        thresholds=Thresholds(),
    )

    assert signals == []


def test_a_larger_group_is_not_weaker_evidence() -> None:
    """The shared token signal leaves a handle on many channels out; this
    one must not."""
    two = named_handle_tokens(
        {A: "tg_alpha", B: "logs_alpha"},
        {A: "@alpha"},
        thresholds=Thresholds(),
    )
    five = named_handle_tokens(
        {
            A: "tg_gonzo",
            B: "logs_gonzo",
            C: "files_gonzo",
            D: "braindump_gonzo",
            1005: "chat_gonzo",
        },
        {A: "@gonzo"},
        thresholds=Thresholds(),
    )

    assert min(signal.strength for signal in five) >= max(
        signal.strength for signal in two
    )


def test_a_handle_beginning_with_a_digit_is_read() -> None:
    """`1red2black` cannot be a Telegram username and is still the handle
    an author signs five channels with."""
    signals = named_handle_tokens(
        {A: "tg_1red2black", B: "logs_1red2black"},
        {A: "Блоггер @1red2black\nYouTube: https://youtube.com/@1red2black"},
        thresholds=Thresholds(),
    )

    assert [signal.pair for signal in signals] == [(A, B)]
    assert signals[0].token == "1red2black"


def test_a_handle_naming_no_channel_is_evidence_all_the_same() -> None:
    """The signal never resolves a handle, so naming nothing costs it
    nothing — `@gonzo` is no channel here and still signs two."""
    signals = named_handle_tokens(
        {A: "tg_gonzo", B: "logs_gonzo"},
        {A: "@gonzo"},
        thresholds=Thresholds(),
    )

    assert [signal.pair for signal in signals] == [(A, B)]


def test_a_handle_on_too_many_channels_proposes_nothing() -> None:
    """The cap bounds d(d−1)/2, and says nothing about credibility."""
    signals = named_handle_tokens(
        {A: "tg_gonzo", B: "logs_gonzo", C: "files_gonzo"},
        {A: "@gonzo"},
        thresholds=Thresholds(max_handle_token_channels=2),
    )

    assert signals == []


def test_a_handle_below_the_length_floor_proposes_nothing() -> None:
    signals = named_handle_tokens(
        {A: "tg_gonzo", B: "logs_gonzo"},
        {A: "@gonzo"},
        thresholds=Thresholds(min_token_length=6),
    )

    assert signals == []


def test_a_group_with_no_description_anywhere_proposes_nothing() -> None:
    signals = named_handle_tokens(
        {A: "tg_gonzo", B: "logs_gonzo"},
        {},
        thresholds=Thresholds(),
    )

    assert signals == []


def test_an_empty_description_signs_nothing() -> None:
    """Three of the four channels this signal was written for hold `''`
    rather than no row at all."""
    signals = named_handle_tokens(
        {A: "tg_gonzo", B: "logs_gonzo"},
        {A: "", B: ""},
        thresholds=Thresholds(),
    )

    assert signals == []


def test_a_tie_between_two_signed_handles_is_broken_the_same_way_always() -> (
    None
):
    """`_tokens` returns a set, and its iteration order for strings moves
    with `PYTHONHASHSEED`. The stored handle is what the operator reviews
    the pair on, so it may not depend on the seed."""
    usernames = {A: "fake_gonzo_main", B: "fake_gonzo_pod"}
    descriptions = {A: "@fake и @gonzo"}

    first = named_handle_tokens(
        usernames, descriptions, thresholds=Thresholds()
    )
    again = named_handle_tokens(
        dict(reversed(list(usernames.items()))),
        descriptions,
        thresholds=Thresholds(),
    )

    # `gonzo` over `fake`, the same total order the shared token signal
    # uses: equal claim, longer token.
    assert [signal.token for signal in first] == ["gonzo"]
    assert [signal.token for signal in again] == ["gonzo"]


def test_a_camel_case_boundary_is_not_read_here() -> None:
    """A fused username is one part for this signal: `@notes` is not the
    handle `FakeNotesHub` carries, so it signs nothing."""
    signals = named_handle_tokens(
        {A: "FakeNotesHub", B: "fake_notes"},
        {A: "@notes"},
        thresholds=Thresholds(),
    )

    assert signals == []


def test_a_signed_token_is_withheld_from_the_shared_token_signal() -> None:
    """One observation, one contribution — the exclusion is what keeps a
    shared token from being read twice."""
    usernames = {A: "tg_gonzo", B: "tv_gonzo"}

    unfiltered = shared_tokens(usernames, {}, thresholds=Thresholds())
    filtered = shared_tokens(
        usernames, {}, thresholds=Thresholds(), excluding=frozenset({"gonzo"})
    )

    assert [signal.token for signal in unfiltered] == ["gonzo"]
    assert filtered == []


def test_excluding_a_token_leaves_the_weaker_ones_standing() -> None:
    """Excluding a token must not drop the pair that still shares two,
    only move its evidence to them."""
    signals = shared_tokens(
        {A: "fake_gonzo_notes", B: "fake_gonzo_notes_daily"},
        {},
        thresholds=Thresholds(),
        excluding=frozenset({"gonzo"}),
    )

    assert [(signal.token, signal.shared) for signal in signals] == [
        ("notes", 2)
    ]
