"""The ONNX wrapper's own decisions, with the backend faked.

What is pinned here: every vector names the int8 export that made it; the
model's recipe is the wrapper's to apply — a query carries the prompt and
a stored text goes bare, and the vector is the CLS token and not the mean
of the text's tokens; the feed holds what the session declares and
nothing more; the vector lands as float16 little-endian; a call's texts
are sorted by their tokens, run eight at a time, and come back in the
order they went; the loader opens only the two files it names — a missing
model is a configuration error, never a download — the embedding
tokenizer truncates and pads as the wrapper says, whatever its file
carries, and the loader's second tokenizer, the one that counts, is left
whole where the first stops at the window.
"""

import math
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import onnxruntime as ort
import pytest
from tokenizers import Tokenizer
from tokenizers.models import WordLevel
from tokenizers.pre_tokenizers import WhitespaceSplit
from tokenizers.processors import TemplateProcessing

from itgraph.embed.model import (
    MAX_TOKENS,
    MODEL_KEY,
    RUN,
    TOKENIZER_FILE,
    WEIGHTS_FILE,
    EmbeddingModel,
)

# Two dimensions are enough to reason about; the wrapper owns no
# dimension of its own — the model it loads does.
DIMS = 2

# What arctic's graph declares: the ids and the mask, and no token types.
INPUTS = ("input_ids", "attention_mask")


def _tokenized(text: str, vocabulary: dict[str, int]) -> list[int]:
    """A token a word; a word's id is its place in the vocabulary, as the
    tokenizer meets it."""
    return [
        vocabulary.setdefault(word, len(vocabulary) + 1)
        for word in text.split()
    ]


class FakeEncoding:
    """One text's encoding: its tokens, and which of them are the text's."""

    def __init__(self, ids: list[int], kept: list[int]) -> None:
        self._ids = ids
        self._kept = kept

    @property
    def ids(self) -> list[int]:
        return self._ids

    @property
    def attention_mask(self) -> list[int]:
        return self._kept


class FakeTokenizer:
    """A token a word, padded to the batch's longest as the real one pads;
    it remembers every batch it was asked for."""

    def __init__(self) -> None:
        self.vocabulary: dict[str, int] = {}
        self.seen: list[list[str]] = []

    def encode_batch(self, texts: Sequence[str]) -> list[FakeEncoding]:
        tokenized = [_tokenized(text, self.vocabulary) for text in texts]
        self.seen.append(list(texts))
        width = max(map(len, tokenized))
        return [
            FakeEncoding(
                ids + [0] * (width - len(ids)),
                [1] * len(ids) + [0] * (width - len(ids)),
            )
            for ids in tokenized
        ]


class FakeCountingTokenizer(FakeTokenizer):
    """The same tokens, one text at a time and never padded — the counting
    tokenizer is the embedding one's file again."""

    def encode(
        self, sequence: str, add_special_tokens: bool = True
    ) -> FakeEncoding:
        ids = _tokenized(sequence, self.vocabulary)
        return FakeEncoding(ids, [1] * len(ids))


class FakeSession:
    """Declares ``inputs``. Each text's CLS position answers with the id
    of its first token — so a vector says which text made it — and every
    other position with a value a mean would be carried off by."""

    def __init__(self, inputs: Sequence[str] = INPUTS) -> None:
        self.declared = [SimpleNamespace(name=name) for name in inputs]
        self.feeds: list[dict[str, np.ndarray]] = []

    def get_inputs(self) -> list[SimpleNamespace]:
        return self.declared

    def run(
        self,
        output_names: list[str] | None,
        input_feed: dict[str, np.ndarray],
    ) -> list[np.ndarray]:
        self.feeds.append(input_feed)
        ids = input_feed["input_ids"]
        hidden = np.full((*ids.shape, DIMS), 99.0, dtype=np.float32)
        hidden[:, 0, 0] = ids[:, 0]
        hidden[:, 0, 1] = 1.0
        return [hidden]


def _unit(first_token: int) -> list[float]:
    """The vector the session's CLS answer makes once it is unit."""
    norm = math.hypot(first_token, 1.0)
    return [first_token / norm, 1.0 / norm]


def _decoded(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype="<f2").astype(np.float32)


def _model() -> tuple[EmbeddingModel, FakeTokenizer, FakeSession]:
    tokenizer = FakeTokenizer()
    session = FakeSession()
    return (
        EmbeddingModel(session, tokenizer, FakeCountingTokenizer()),
        tokenizer,
        session,
    )


def test_every_vector_names_the_int8_export() -> None:
    # Every embedding row carries this name, and a search ranks the rows
    # of the model it runs by it: another export of the same architecture
    # gives other vectors, and must not answer to the same name.
    assert MODEL_KEY == "snowflake-arctic-embed-m-v2.0-int8"
    assert WEIGHTS_FILE == "model_int8.onnx"


def test_stored_texts_go_to_the_model_bare() -> None:
    model, tokenizer, _ = _model()

    model.embed_passages(["Kubernetes убивает поды", "postgres нуждается в"])

    assert tokenizer.seen == [
        ["Kubernetes убивает поды", "postgres нуждается в"]
    ]


def test_the_query_carries_the_prompt() -> None:
    model, tokenizer, _ = _model()

    model.embed_query("почему падают контейнеры")

    assert tokenizer.seen == [["query: почему падают контейнеры"]]


def test_the_feed_is_what_the_session_declares() -> None:
    """The ids and the mask the graph asks for, and nothing it does not:
    the shorter text first — the call is sorted — and padded to the
    longer, which the mask says."""
    model, _, session = _model()

    model.embed_passages(["one two", "three"])

    (feed,) = session.feeds
    assert set(feed) == {"input_ids", "attention_mask"}
    assert feed["input_ids"].tolist() == [[1, 0], [2, 3]]
    assert feed["attention_mask"].tolist() == [[1, 0], [1, 1]]


def test_the_vector_is_the_cls_token_and_not_the_mean() -> None:
    """One text, three tokens: the CLS position says (1, 1) and the two
    after it 99 — a mean of the text's tokens would be carried off by
    them, and one that kept the padding out would be no better."""
    model, _, _ = _model()

    (blob,) = model.embed_passages(["alpha beta gamma"])

    vector = _decoded(blob)
    assert vector.shape == (DIMS,)
    assert vector == pytest.approx(_unit(1), abs=1e-3)
    assert np.linalg.norm(vector) == pytest.approx(1.0, abs=1e-3)


def test_a_call_is_sorted_and_run_eight_at_a_time() -> None:
    """Eleven texts of one to nine words leave in two runs — eight and
    three — the shorter first and equals in the order they came; and
    every vector comes back at its text's place."""
    counts = [5, 1, 4, 2, 6, 3, 7, 2, 8, 3, 9]
    texts = [
        " ".join(f"t{at}w{step}" for step in range(count))
        for at, count in enumerate(counts)
    ]
    assert RUN == 8
    model, tokenizer, session = _model()

    blobs = model.embed_passages(texts)

    shortest_first = [1, 3, 7, 5, 9, 2, 0, 4, 6, 8, 10]
    assert tokenizer.seen == [
        [texts[at] for at in shortest_first[:8]],
        [texts[at] for at in shortest_first[8:]],
    ]
    assert len(session.feeds) == 2
    assert len(blobs) == len(texts)
    for at, blob in enumerate(blobs):
        first = tokenizer.vocabulary[f"t{at}w0"]
        assert _decoded(blob) == pytest.approx(_unit(first), abs=1e-3), at


def test_no_passages_embed_nothing() -> None:
    model, tokenizer, session = _model()

    assert model.embed_passages([]) == []
    assert tokenizer.seen == []
    assert session.feeds == []


def test_a_missing_model_is_a_named_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError) as raised:
        EmbeddingModel.load(tmp_path)

    message = str(raised.value)
    assert str(tmp_path) in message
    assert "model_int8.onnx" in message
    assert "tokenizer.json" in message


def test_the_counting_tokenizer_is_left_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The loader opens the tokenizer file twice.

    The instance the model reads through truncates and pads as the
    wrapper says, whatever the file carries; the one that counts sees
    past the window and padded to nothing, or a chunker working from its
    counts would believe a whole track fits one window. A tokenizer of
    one word stands in for the real one — saved, as arctic's file comes,
    with a truncation and a padding of its own built in — written to the
    file the loader names; the weights are whatever makes the file exist,
    the session being faked.
    """
    words = {"[UNK]": 0, "<s>": 1, "</s>": 2, "word": 3}
    tokenizer = Tokenizer(WordLevel(words, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = WhitespaceSplit()
    tokenizer.post_processor = TemplateProcessing(
        single="<s> $A </s>", special_tokens=[("<s>", 1), ("</s>", 2)]
    )
    tokenizer.enable_truncation(max_length=64)
    tokenizer.enable_padding()
    tokenizer.save(str(tmp_path / TOKENIZER_FILE))
    (tmp_path / WEIGHTS_FILE).write_bytes(b"not the weights")
    monkeypatch.setattr(
        ort, "InferenceSession", lambda *_, **__: FakeSession()
    )

    model = EmbeddingModel.load(tmp_path)

    track = "word " * 600
    # The wrapper's window, not the file's: the head reaches the model.
    (encoding,) = model.tokenizer.encode_batch([track])
    assert len(encoding.ids) == MAX_TOKENS
    assert model.count_tokens(track) == 600
    # A count is of the text alone: never padded up to another's length.
    counted = model.counting.encode("word word", add_special_tokens=False)
    assert len(counted.ids) == 2
    # The shorter text is padded to the longer, and its mask says so.
    short, longer = model.tokenizer.encode_batch(["word", "word " * 9])
    assert len(short.ids) == len(longer.ids) == 9 + 2
    assert sum(short.attention_mask) == 3
    # The budget is the window less the frame: `<s>` and `</s>` — two
    # tokens of this tokenizer's, a passage going bare.
    assert model.passage_budget() == MAX_TOKENS - 2
