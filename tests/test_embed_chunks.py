"""The chunker's own decisions, with the token count faked.

What is pinned here: every line lands in exactly one chunk and in order,
no chunk is over the budget by the count of its lines joined, a cut
falls before the line that would not fit unless a pause among the last
lines takes it earlier, a line too long for a window is split between
words, a line without text is left out, and a track with nothing to say
gives no chunk.

The count is a word a token, unless a test says otherwise.
"""

from itgraph.embed.chunks import PAUSE_MS, Chunk, chunk

BUDGET = 10
STEP = 2_300  # a line every 2.3 s: a generated track's pace


def words(text: str) -> int:
    return len(text.split())


def _line(
    number: int, text: str = "a", start: int | None = None
) -> dict[str, object]:
    return {"start": number * STEP if start is None else start, "text": text}


def _track(count: int, text: str = "a") -> list[dict[str, object]]:
    return [_line(number, text) for number in range(count)]


def test_every_line_lands_in_one_chunk_and_none_is_lost() -> None:
    lines = [_line(number, f"line {number}") for number in range(25)]

    chunks = chunk(lines, words, BUDGET)

    # Two tokens a line and ten a chunk: five lines to a chunk, the last
    # complete — the lines come back in order, each in one chunk.
    assert [(c.first_line, c.last_line) for c in chunks] == [
        (0, 4),
        (5, 9),
        (10, 14),
        (15, 19),
        (20, 24),
    ]
    said = " ".join(c.text for c in chunks).split()
    assert said == [
        word for line in lines for word in str(line["text"]).split()
    ]
    assert all(words(c.text) <= BUDGET for c in chunks)


def test_no_pause_near_the_end_cuts_at_the_window_s_edge() -> None:
    chunks = chunk(_track(23), words, BUDGET)

    # Ten lines fill a window exactly; the twenty-third opens a third.
    assert [(c.first_line, c.last_line) for c in chunks] == [
        (0, 9),
        (10, 19),
        (20, 22),
    ]


def test_a_pause_near_the_end_cuts_there() -> None:
    lines = _track(23)
    # Thirty seconds of silence before line 18 — among the last fifth of
    # the chunk that would run from line 10 to line 19.
    lines[18] = _line(18, start=17 * STEP + 30_000)

    chunks = chunk(lines, words, BUDGET)

    # The second chunk gives up its last two lines to the pause; the
    # first, which has no pause, is cut by the window as before.
    assert [(c.first_line, c.last_line) for c in chunks] == [
        (0, 9),
        (10, 17),
        (18, 22),
    ]


def test_a_pause_early_in_the_chunk_changes_nothing() -> None:
    lines = _track(23)
    # The same pause, but before line 13: outside the last fifth.
    lines[13] = _line(13, start=12 * STEP + 30_000)

    chunks = chunk(lines, words, BUDGET)

    assert [(c.first_line, c.last_line) for c in chunks] == [
        (0, 9),
        (10, 19),
        (20, 22),
    ]


def test_the_longest_pause_wins() -> None:
    lines = _track(10)
    lines[8] = _line(8, start=7 * STEP + PAUSE_MS + 1)
    lines[9] = _line(9, start=8 * STEP + PAUSE_MS + 60_000)

    chunks = chunk(lines + _track(1), words, BUDGET)

    assert chunks[0].last_line == 8


def test_a_line_longer_than_the_window_is_split_between_words() -> None:
    line = _line(0, " ".join(f"word{number}" for number in range(25)))

    chunks = chunk([line], words, BUDGET)

    # In order, between words, and all of it there: every piece names
    # the one line.
    assert [(c.first_line, c.last_line) for c in chunks] == [(0, 0)] * 3
    assert [words(c.text) for c in chunks] == [10, 10, 5]
    assert " ".join(c.text for c in chunks) == line["text"]


def test_a_split_line_is_chunked_on_among_the_lines_after_it() -> None:
    lines = [
        _line(0, " ".join(f"long{number}" for number in range(12))),
        _line(1, "b"),
    ]

    chunks = chunk(lines, words, BUDGET)

    assert [(c.first_line, c.last_line) for c in chunks] == [(0, 0), (0, 1)]
    assert chunks[1].text.endswith(" b")


def test_lines_without_text_are_left_out_and_keep_their_places() -> None:
    lines = [
        {"start": 0, "text": "   "},
        _line(1, "a b"),
        {"start": 2 * STEP, "text": ""},
        _line(3, "c d"),
    ]

    chunks = chunk(lines, words, BUDGET)

    assert chunks == [Chunk(first_line=1, last_line=3, text="a b c d")]


def test_a_track_with_nothing_to_say_gives_no_chunk() -> None:
    assert chunk([], words, BUDGET) == []
    assert chunk([{"start": 0, "text": " "}], words, BUDGET) == []


def test_a_chunk_is_within_budget_by_its_lines_joined() -> None:
    """Two lines that count two tokens each apart — four, the budget,
    so the estimate fills both into one chunk — and seven read joined:
    the count the model reads sends the second to the next."""

    def counted(text: str) -> int:
        both = "x" in text and "z" in text
        return words(text) + (3 if both else 0)

    chunks = chunk([_line(0, "x y"), _line(1, "z w")], counted, 4)

    assert [c.text for c in chunks] == ["x y", "z w"]


def test_the_count_is_asked_of_the_chunk_once_it_is_closed() -> None:
    asked: list[str] = []

    def counting(text: str) -> int:
        asked.append(text)
        return words(text)

    chunk(_track(3), counting, BUDGET)

    # A line at a time while filling, then the chunk's lines joined.
    assert asked == ["a", "a", "a", "a a a"]


def test_a_count_reaching_the_budget_exactly_fits() -> None:
    chunks = chunk(_track(10), words, BUDGET)

    assert len(chunks) == 1
