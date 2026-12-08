"""The tokens of a channel's name, one rule at a time.

Pure functions over strings: no database, no network, no fixture beyond a
literal. Each scenario of the "Title Tokens" and "Username Tokens"
requirements is read here, where it is written. What two names sharing a
token are worth is the signals' own: ``test_tg_affiliation_signals`` and
``test_yt_affiliation_signals``.

The names are synthetic and spell ``fake`` out, as everywhere in the
suite.
"""

from itgraph.affiliation_tokens import (
    name_length,
    title_tokens,
    username_tokens,
)

MIN = 4


# --- title tokens ---------------------------------------------------------


def test_punctuation_at_a_words_edges_is_not_part_of_it() -> None:
    assert title_tokens("Fakey!", MIN) == {"fakey"}
    assert title_tokens("--Notes--", MIN) == {"notes"}
    assert title_tokens("«Подкаст»", MIN) == {"подкаст"}


def test_a_title_is_lowercased_and_split_on_whitespace() -> None:
    assert title_tokens("FAKEY NOTES", MIN) == {"fakey", "notes"}
    assert title_tokens("Fakey\n\tNotes", MIN) == {"fakey", "notes"}


def test_a_word_shorter_than_the_minimum_is_no_token() -> None:
    assert title_tokens("Fakey AI Hub", MIN) == {"fakey"}


def test_punctuation_inside_a_word_keeps_it_whole() -> None:
    """Nothing inside a word is a boundary anyone agreed on, so each of
    these matches only itself."""
    assert title_tokens("Fake-Notes", MIN) == {"fake-notes"}
    assert title_tokens("Fake Notes", MIN) == {"fake", "notes"}
    assert title_tokens("freecodecamp.org", MIN) == {"freecodecamp.org"}


def test_a_possessive_is_its_word() -> None:
    assert title_tokens("Fakey's", MIN) == {"fakey"}
    assert title_tokens("Fakey’s Notes", MIN) == {"fakey", "notes"}


def test_a_possessive_of_a_short_word_is_no_token() -> None:
    """The word left after ``'s`` is what the minimum is asked of."""
    assert title_tokens("AI's", MIN) == set()


def test_a_word_with_an_inner_capital_is_one_token() -> None:
    assert title_tokens("FakeNotes", MIN) == {"fakenotes"}


def test_a_word_that_is_only_punctuation_is_no_token() -> None:
    assert title_tokens("🙂 — …", MIN) == set()


def test_a_title_in_another_script_is_read_by_its_own_letters() -> None:
    """A vowel sign is a combining mark: it does not split a word in
    half."""
    assert title_tokens("डेटा विज्ञान", MIN) == {"डेटा", "विज्ञान"}


def test_a_short_word_is_counted_in_its_name() -> None:
    """It is no token, and it is what the token is a share of."""
    assert name_length("Fakey AI") == 7
    assert name_length("Fakey!") == 5


# --- username tokens ------------------------------------------------------


def test_separators() -> None:
    assert username_tokens("fake_notes_daily", MIN) == {
        "fake",
        "notes",
        "daily",
    }
    assert username_tokens("fake-notes.daily", MIN) == {
        "fake",
        "notes",
        "daily",
    }


def test_a_leading_at_is_not_part_of_a_username() -> None:
    assert username_tokens("@fake_notes", MIN) == {"fake", "notes"}


def test_camel_case_opens_a_part() -> None:
    assert username_tokens("FakeNotesDaily", MIN) == {
        "fake",
        "notes",
        "daily",
    }


def test_an_acronym_keeps_its_last_capital_for_the_next_part() -> None:
    assert username_tokens("FAKENetworkDaily", MIN) == {
        "fake",
        "network",
        "daily",
    }


def test_a_digit_stays_with_what_precedes_it() -> None:
    assert username_tokens("Fake4NotesDaily", MIN) == {
        "fake4",
        "notes",
        "daily",
    }


def test_a_capital_of_another_script_opens_a_part() -> None:
    assert username_tokens("ФейкНоты", MIN) == {"фейк", "ноты"}


def test_a_fused_username_is_one_token() -> None:
    """Where a fused word ends is not for a program to say."""
    assert username_tokens("fakenotes", MIN) == {"fakenotes"}
    assert username_tokens("FakeNotes", MIN) == {"fake", "notes"}


def test_a_part_shorter_than_the_minimum_is_no_token() -> None:
    assert username_tokens("the_fake_hub", MIN) == {"fake"}


def test_a_name_is_counted_without_its_separators() -> None:
    assert name_length("fake_notes") == 9
    assert name_length("Fake-Notes.daily") == 14
