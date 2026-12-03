"""Cutting a subtitle track into chunks the model reads whole.

A track is a list of lines, each with its start in milliseconds and its
text. The model's window holds about 150 seconds of speech, so a track
is cut into runs of lines, each within the window: every line lands in
exactly one run and nothing is discarded. A generated track carries no
punctuation — a pause between two lines is the only mark of a sentence's
end — so where a pause falls among the last lines of a chunk, the cut is
made there rather than at the window's edge. It is a preference: a chunk
that finds no pause keeps every line that fits.

Pure: a track's lines and a way to count tokens in, the chunks out. The
count is asked of single lines and, once a chunk is closed, of its lines
read joined — lines counted apart can differ from the same lines joined
— so each chunk is within the budget by the count the model reads, not
by the estimate that filled it.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

# An interval between two lines' starts longer than this is a pause. On
# the generated tracks stored on 2026-12-03 a line started every 2.3 s at
# the median, and 2.6% of the intervals exceeded 4.6 s.
PAUSE_MS = 4_000

# A pause is looked for among the last lines of a chunk, its fifth, so
# that the preference never costs a chunk more than a fifth of its lines.
LAST_PART = 5


@dataclass(frozen=True)
class Chunk:
    """A run of a track's lines, by the positions of its first and last.

    A line too long for a window is split into pieces that share its
    position, so a chunk of one such piece names the line alone.
    """

    first_line: int
    last_line: int
    text: str


@dataclass(frozen=True)
class _Piece:
    """A line, or a piece of a line too long for a window."""

    line: int
    start: int
    text: str
    tokens: int


def chunk(
    lines: Sequence[dict[str, Any]],
    count_tokens: Callable[[str], int],
    budget: int,
) -> list[Chunk]:
    """A track's lines as chunks, in order, each within ``budget`` tokens.

    A line without text is left out and keeps its position, so a chunk's
    range may hold one. A track with nothing to say gives no chunk.
    """
    pieces = _pieces(lines, count_tokens, budget)
    chunks = []
    first = 0
    while first < len(pieces):
        end = _filled(pieces, first, budget)
        if end < len(pieces):
            end = _at_pause(pieces, first, end)
        # By the count the model reads: the chunk's lines, joined.
        while (
            end - first > 1
            and count_tokens(_joined(pieces, first, end)) > budget
        ):
            end -= 1
        chunks.append(
            Chunk(
                first_line=pieces[first].line,
                last_line=pieces[end - 1].line,
                text=_joined(pieces, first, end),
            )
        )
        first = end
    return chunks


def _pieces(
    lines: Sequence[dict[str, Any]],
    count_tokens: Callable[[str], int],
    budget: int,
) -> list[_Piece]:
    """The track's text as pieces each within the budget, with positions."""
    pieces = []
    for number, line in enumerate(lines):
        text = " ".join((line.get("text") or "").split())
        if not text:
            continue
        start = int(line.get("start") or 0)
        tokens = count_tokens(text)
        if tokens <= budget:
            pieces.append(_Piece(number, start, text, tokens))
        else:
            pieces.extend(_split(number, start, text, count_tokens, budget))
    return pieces


def _split(
    number: int,
    start: int,
    text: str,
    count_tokens: Callable[[str], int],
    budget: int,
) -> list[_Piece]:
    """A line too long for a window, between words, in order.

    A word too long for a window on its own stays a piece by itself:
    there is nothing left to split, and the model truncates that piece.
    """
    pieces = []
    words: list[str] = []
    for word in text.split():
        if words and count_tokens(" ".join([*words, word])) > budget:
            joined = " ".join(words)
            pieces.append(_Piece(number, start, joined, count_tokens(joined)))
            words = []
        words.append(word)
    if words:
        joined = " ".join(words)
        pieces.append(_Piece(number, start, joined, count_tokens(joined)))
    return pieces


def _filled(pieces: Sequence[_Piece], first: int, budget: int) -> int:
    """Where a chunk opening at ``first`` fills the budget, by lines
    counted apart: the first piece that does not fit."""
    total = 0
    end = first
    while end < len(pieces):
        total += pieces[end].tokens
        if total > budget:
            break
        end += 1
    return max(end, first + 1)


def _at_pause(pieces: Sequence[_Piece], first: int, end: int) -> int:
    """Where the chunk ending at ``end`` had better end: before the
    longest pause among its last lines, where there is one."""
    length = end - first
    # The first of the last fifth: four fifths of the length, rounded up.
    last = first + -(-length * (LAST_PART - 1) // LAST_PART)
    cut = end
    longest = PAUSE_MS
    for position in range(max(last, first + 1), end):
        interval = pieces[position].start - pieces[position - 1].start
        if interval > longest:
            longest = interval
            cut = position
    return cut


def _joined(pieces: Sequence[_Piece], first: int, end: int) -> str:
    return " ".join(piece.text for piece in pieces[first:end])
