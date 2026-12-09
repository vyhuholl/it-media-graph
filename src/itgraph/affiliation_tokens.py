"""The tokens of a channel's name, and the pairs two names sharing one
propose.

Platform-agnostic as ``usernames.py`` is, and for the same reason: a
token means the same thing on Telegram and on YouTube, so it is read in
one place. Each platform's affiliation signals carried a tokenizer of
its own, and the two had drifted into two rules for a title. Pure
functions over strings and plain mappings — no session, no engine, no
network.

A name is read from two fields, its username and its title. On YouTube
the username is the handle, the custom URL without its leading ``@``. A
username's parts are found by what a person sees — separators and the
edge of a capital letter — because the platform joins them without
spaces; a title's words are found by whitespace, and nothing inside a
word splits it.

What a shared token is worth is decided here too
(:func:`shared_token_pairs`), because the rule is neither platform's.
Measured against the operator's labels on 2026-12-08, how rare a token
is did not separate a family from noise — on Telegram a token on two
channels was decided 15 : 25 and one on three 20 : 49 — while how much
of the two names it is did: two or more shared tokens 4 : 0, one token
covering at least 0.6 of each name 9 : 2, everything below 24 : 39.
"""

import unicodedata
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from itertools import combinations

__all__ = [
    "Name",
    "SharedTokens",
    "name_length",
    "read_name",
    "shared_token_pairs",
    "title_tokens",
    "title_words",
    "username_tokens",
]

# What separates the parts of a username: the underscore a Telegram
# username may carry, and the hyphen and the period a YouTube handle may.
_SEPARATORS = frozenset("_-.")

# A possessive is its word: the apostrophe is inside the word, where no
# edge rule reaches it.
_POSSESSIVE = ("'s", "’s")


def _token_char(char: str) -> bool:
    """A letter, a digit or a combining mark, of any script.

    A title in Devanagari is a title, and a token that a vowel sign
    splits in half is not two tokens.
    """
    return char.isalnum() or unicodedata.category(char).startswith("M")


def name_length(name: str) -> int:
    """How long a name is to a token's coverage of it.

    Its count of letters, digits and combining marks: a word too short to
    be a token is counted and punctuation is not. ``Fakey AI`` is seven
    long, so ``fakey`` covers five sevenths of it.
    """
    return sum(1 for char in name if _token_char(char))


def title_words(title: str) -> tuple[str, ...]:
    """A title's words as the title rule reads them, in their order.

    The rule's first steps and no more: lowercased, split on whitespace,
    and each word stripped at its edges of what is not a letter, a digit
    or a combining mark. No length floor and no possessive, so a short
    word stays and the apostrophe does. Two titles with the same words in
    the same order are the same title, punctuation and case apart:
    ``Fake Notes!`` and ``fake notes``.
    """
    return tuple(word for word in map(_edges, title.lower().split()) if word)


def title_tokens(title: str, min_length: int) -> set[str]:
    """The words of a title long enough to be tokens.

    Lowercased and split on whitespace. From each word's edges every
    character is removed that is not a letter, a digit or a combining
    mark, and then a trailing ``'s``. Nothing inside a word splits it:
    ``Fake-Notes``, ``FakeNotes`` and ``freecodecamp.org`` are each one
    token, and each matches only itself.
    """
    tokens: set[str] = set()
    for word in title_words(title):
        token = word
        for ending in _POSSESSIVE:
            if token.endswith(ending) and len(token) > len(ending):
                token = token[: -len(ending)]
                break
        if len(token) >= min_length:
            tokens.add(token)
    return tokens


def _edges(word: str) -> str:
    """A word without what is not a letter, a digit or a mark at either
    edge."""
    start, end = 0, len(word)
    while start < end and not _token_char(word[start]):
        start += 1
    while end > start and not _token_char(word[end - 1]):
        end -= 1
    return word[start:end]


def username_tokens(username: str, min_length: int) -> set[str]:
    """The parts of a username long enough to be tokens.

    The username as the platform stores it, without a leading ``@``. A
    part ends at a separator; before a capital letter that follows a
    lowercase letter or a digit (``FakeNotesHub``); and before the last
    capital of a run of capitals that a lowercase letter follows
    (``FAKENetworkHub``). A digit stays with what precedes it, so
    ``Fake4NotesHub`` is ``fake4``, ``notes`` and ``hub``. The parts are
    lowercased.

    A username with none of these boundaries is one token: where a fused
    word ends is not for a program to say, so ``fakenotes`` and
    ``FakeNotes`` share nothing. Case is read with the string's own
    predicates, so a capital of any script opens a part.
    """
    text = username.removeprefix("@")
    boundaries = _camel_boundaries(text)
    parts: list[str] = []
    current: list[str] = []
    for index, char in enumerate(text):
        if char in _SEPARATORS or index in boundaries:
            parts.append("".join(current))
            # A separator ends a part and belongs to none; a capital
            # opens the next one.
            current = [] if char in _SEPARATORS else [char]
        else:
            current.append(char)
    parts.append("".join(current))
    return {part.lower() for part in parts if len(part) >= min_length}


def _camel_boundaries(text: str) -> frozenset[int]:
    """Where a capital letter opens a new part of a username: after a
    lowercase letter or a digit, and at the last capital of a run of
    capitals that a lowercase letter follows."""
    boundaries: set[int] = set()
    for index in range(1, len(text)):
        if not text[index].isupper():
            continue
        before = text[index - 1]
        after = text[index + 1] if index + 1 < len(text) else ""
        after_a_lower = before.islower() or before.isdigit()
        last_of_a_run = before.isupper() and after.islower()
        if after_a_lower or last_of_a_run:
            boundaries.add(index)
    return frozenset(boundaries)


@dataclass(frozen=True, slots=True)
class Name:
    """A channel's name as the shared token signal reads it.

    ``tokens`` holds, for each field of the name, the tokens that field
    yields, and ``lengths`` its :func:`name_length` — the two together,
    in the order :func:`read_name` numbers the fields.
    """

    tokens: tuple[set[str], ...]
    lengths: tuple[int, ...]


def read_name(
    username: str | None, title: str | None, min_length: int
) -> Name:
    """A channel's name from its username and its title, the username's
    field first. A field the channel lacks is read as empty."""
    user, head = username or "", title or ""
    return Name(
        tokens=(
            username_tokens(user, min_length),
            title_tokens(head, min_length),
        ),
        lengths=(name_length(user), name_length(head)),
    )


@dataclass(frozen=True, slots=True)
class SharedTokens[IdT]:
    """What two channels' names share in one field, and what it is worth.

    ``first`` and ``second`` are the pair in the order its ids sort in.
    ``field`` is the field's number in :class:`Name`; ``shared`` how many
    rare tokens the two names share there; ``token`` the best covered of
    them. ``coverage`` is that token's of each name and ``channels`` how
    many channels carry it, over both fields together.
    """

    first: IdT
    second: IdT
    field: int
    shared: int
    token: str
    coverage: float
    channels: int
    strength: float


def shared_token_pairs[IdT: (int, str)](
    names: Mapping[IdT, Name],
    *,
    max_channels: int,
    min_coverage: float,
    excluding: frozenset[str] = frozenset(),
) -> list[SharedTokens[IdT]]:
    """The pairs two names sharing tokens propose, with what each shares.

    A channel carries a token when either field of its name yields it. A
    token carried by fewer than two channels, or by more than
    ``max_channels``, proposes nothing: one channel shares it with
    nobody, and on many it is a subject rather than an author.
    ``excluding`` names tokens another signal read; they are skipped
    before anything is counted, so that one observation is counted once.

    A token proposes a pair only where it sits in the same field of both
    names. For a pair and a field, the shared tokens are the rare ones
    both carry there, and the pair is proposed on that field when they
    are two or more, or when the best covered of them covers at least
    ``min_coverage`` of each name — a token's coverage of a name being
    its length over the name's. The strength is ``1`` for two or more
    shared tokens and otherwise that smaller coverage; how many channels
    carry the token does not weigh.

    Among a field's shared tokens the best covered is recorded, ties on
    the longer token and then the alphabetically first. A pair proposed
    on both fields comes back once, from the field with more shared
    tokens, then the higher coverage, then the username's.
    """
    by_token: dict[str, set[IdT]] = defaultdict(set)
    for channel, name in names.items():
        for tokens in name.tokens:
            for token in tokens:
                by_token[token].add(channel)

    # A pair -> each field's shared tokens.
    shared: dict[tuple[IdT, IdT], dict[int, set[str]]] = defaultdict(
        lambda: defaultdict(set)
    )
    for token, carriers in by_token.items():
        if not 2 <= len(carriers) <= max_channels or token in excluding:
            continue
        for first, second in combinations(sorted(carriers), 2):
            for field, (here, there) in enumerate(
                zip(names[first].tokens, names[second].tokens, strict=True)
            ):
                if token in here and token in there:
                    shared[(first, second)][field].add(token)

    pairs: list[SharedTokens[IdT]] = []
    for (first, second), fields in shared.items():
        readings = (
            _read(names[first], names[second], field, tokens)
            for field, tokens in sorted(fields.items())
        )
        fired = [
            reading
            for reading in readings
            if reading.shared >= 2 or reading.coverage >= min_coverage
        ]
        if not fired:
            continue
        chosen = max(
            fired, key=lambda reading: (reading.shared, reading.coverage)
        )
        pairs.append(
            SharedTokens(
                first=first,
                second=second,
                field=chosen.field,
                shared=chosen.shared,
                token=chosen.token,
                coverage=chosen.coverage,
                channels=len(by_token[chosen.token]),
                strength=1.0 if chosen.shared >= 2 else chosen.coverage,
            )
        )
    # By the pair, so a run is reproducible rather than dependent on
    # mapping order.
    pairs.sort(key=lambda found: (found.first, found.second))
    return pairs


@dataclass(frozen=True, slots=True)
class _Reading:
    """What one field says about a pair: how many tokens it shares, and
    its best one with that one's coverage."""

    field: int
    shared: int
    token: str
    coverage: float


def _read(first: Name, second: Name, field: int, tokens: set[str]) -> _Reading:
    """What one field says about a pair, its best token first."""

    def coverage(token: str) -> float:
        # A field that yields a token is at least as long as it, so
        # neither length is zero here. Lowercasing can make a letter two
        # characters long, and a share is never more than the whole.
        return min(
            1.0,
            len(token) / first.lengths[field],
            len(token) / second.lengths[field],
        )

    ranked = sorted(
        tokens, key=lambda token: (-coverage(token), -len(token), token)
    )
    return _Reading(
        field=field,
        shared=len(ranked),
        token=ranked[0],
        coverage=coverage(ranked[0]),
    )
