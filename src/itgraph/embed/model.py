"""`Snowflake/snowflake-arctic-embed-m-v2.0`, loaded straight from its
ONNX export.

No embedding library sits between this module and the weights: fastembed
was dropped because its registry does not carry the models this project
has measured, and what it would have added here — prefix handling it
does not do, downloads the job's egress forbids — is nothing this
wrapper wants. The files it loads are the author's own
`onnx/model_int8.onnx` (311 MB; its vectors a cosine of 0.994 from the
fp32 export's) and `tokenizer.json`, fetched into
``settings.embed_model_dir`` at image build or by hand on a developer
machine — never at runtime, from this code.

The model's recipe is applied here, because nothing below this module
knows it: a query carries the prompt ``query:`` and a stored text goes
bare — the model was trained with a prompt on queries and bare passages
— and a text's vector is its CLS token, made unit so that a cosine is a
dot product.

One text yields exactly one vector: a text longer than the model's
512-token window is head-truncated by the tokenizer, at a length this
module names, not the file's — the tokenizer file carries a truncation
of its own, and a padding too. Both are set here for the tokenizer that
embeds, and switched off for the one that counts: the same file loaded a
second time, so that a count is never the window's edge. A text meant to
reach the model whole is cut to fit before that — a subtitle track, by
the chunker — and the wrapper says how much fits.

Memory is the run's, not the batch's. A call's texts are counted, sorted
by their tokens and sent to the model ``RUN`` at a time, each run padded
to its own longest, and their vectors come back in the order they went.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Protocol, cast

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

# What every embedding row names as its maker. The name carries the
# weights, not just the architecture: the Hub ships fp32, fp16 and int8
# exports of the one model, and they give different vectors, so switching
# weights without switching this key would quietly mix two exports under
# one name — exactly what the key exists to prevent.
MODEL_KEY = "snowflake-arctic-embed-m-v2.0-int8"

MAX_TOKENS = 512
# The design's neighbourly pod: four ONNX threads inside a 4-CPU limit.
THREADS = 4

# The texts of one inference run. Memory is the run's and the speed is
# not: measured on the collection host at four threads, eight long texts
# peak at 1.9 GiB, sixteen at 3.1 and sixty-four over ten — at 2.9, 2.8
# and 2.7 texts a second. So the smallest run is the cheapest, and the
# job's 4 Gi limit carries eight with two to spare.
RUN = 8

# The two files the image bakes; see the Dockerfile's fetch step.
WEIGHTS_FILE = "model_int8.onnx"
TOKENIZER_FILE = "tokenizer.json"

# The model's recipe: a prompt before a query, and a stored text bare.
QUERY_PREFIX = "query: "
PASSAGE_PREFIX = ""


class EncodingLike(Protocol):
    """What the wrapper reads off a tokenizer's encoding."""

    @property
    def ids(self) -> list[int]: ...

    @property
    def attention_mask(self) -> list[int]: ...


class TokenizerLike(Protocol):
    """The tokenizer's one method the wrapper calls.

    Spelled as ``tokenizers`` spells it, so the real class satisfies the
    protocol without a cast.
    """

    def encode_batch(
        self,
        input: Sequence[Any],
        is_pretokenized: bool = ...,
        add_special_tokens: bool = ...,
    ) -> list[EncodingLike]: ...


class CountingTokenizerLike(Protocol):
    """The one method the wrapper calls to count a text's tokens.

    ``tokenizers``' spelling again. The instance behind it is the same
    file as the embedding tokenizer's with nothing switched on — neither
    truncation nor padding — so a count is never the window's edge.
    """

    def encode(
        self,
        sequence: str,
        add_special_tokens: bool = ...,
    ) -> EncodingLike: ...


class InputLike(Protocol):
    """What the wrapper reads off an input the session declares."""

    @property
    def name(self) -> str: ...


class SessionLike(Protocol):
    """The inference session's two methods the wrapper calls."""

    def get_inputs(self) -> Sequence[InputLike]: ...

    def run(
        self,
        output_names: Sequence[str] | None,
        input_feed: dict[str, np.ndarray],
    ) -> list[np.ndarray]: ...


class EmbeddingModel:
    """Passages in, float16 bytes out; one query at a time.

    The sessions and tokenizers arrive by protocol rather than by class,
    so the tests stand in for both without the weights and without
    pretending a 311 MB file exists.
    """

    def __init__(
        self,
        session: SessionLike,
        tokenizer: TokenizerLike,
        counting: CountingTokenizerLike,
    ) -> None:
        self.session = session
        self.tokenizer = tokenizer
        self.counting = counting
        # Read once: what the graph asks for is what the weights file
        # fixed, and every run feeds exactly that.
        self.inputs = tuple(item.name for item in session.get_inputs())

    @classmethod
    def load(cls, model_dir: Path) -> EmbeddingModel:
        """Load the baked weights from ``model_dir``.

        Nothing here downloads. A missing directory is a configuration
        error, and the operator should hear exactly that, not watch a
        job try to reach the internet its egress denies.
        """
        weights = model_dir / WEIGHTS_FILE
        tokenizer_file = model_dir / TOKENIZER_FILE
        if not weights.is_file() or not tokenizer_file.is_file():
            raise FileNotFoundError(
                f"the embedding model is not at {model_dir}: expected "
                f"{WEIGHTS_FILE} and {TOKENIZER_FILE} there. The image "
                "bakes them at build; a developer machine fetches them "
                "once with huggingface-hub into this directory."
            )
        options = ort.SessionOptions()
        options.intra_op_num_threads = THREADS
        session = ort.InferenceSession(
            str(weights),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        tokenizer = Tokenizer.from_file(str(tokenizer_file))
        # The wrapper's, not the file's: the file carries a truncation
        # at this length and a padding of its own, and the head of a long
        # text is the vector, the tail discarded. Batches pad to their
        # longest member, so every encoding the wrapper builds carries a
        # full attention mask.
        tokenizer.enable_truncation(max_length=MAX_TOKENS)
        tokenizer.enable_padding()
        counting = Tokenizer.from_file(str(tokenizer_file))
        # The same file again, with what it carries switched off: a count
        # reaches past the window, and is never padded up to another's.
        counting.no_truncation()
        counting.no_padding()
        # One cast at the third-party boundary: tokenizers' stub
        # declares `ids` and `attention_mask` as methods while at
        # runtime they are properties, so mypy cannot be shown what the
        # wrapper's every call proves. Everything inside is checked
        # against the protocol; only this handover is trusted.
        return cls(
            session,
            cast(TokenizerLike, tokenizer),
            cast(CountingTokenizerLike, counting),
        )

    def count_tokens(self, text: str) -> int:
        """How many tokens the tokenizer makes of ``text``, past the
        window too — the embedding tokenizer would stop at its edge."""
        return len(self.counting.encode(text, add_special_tokens=False).ids)

    def passage_budget(self) -> int:
        """The tokens of text a passage may hold and reach the model whole.

        The window, less what the tokenizer puts around every passage —
        ``<s>``, the prefix and ``</s>`` — counted as it frames the
        prefix alone.
        """
        frame = len(self.counting.encode(PASSAGE_PREFIX).ids)
        return MAX_TOKENS - frame

    def embed_passages(self, texts: Sequence[str]) -> list[bytes]:
        """Embed stored texts: each becomes one float16 little-endian blob,
        at the place its text came in."""
        if not texts:
            return []
        return self._embed([PASSAGE_PREFIX + text for text in texts])

    def embed_query(self, text: str) -> bytes:
        """Embed the one text a search is ranked against."""
        return self._embed([QUERY_PREFIX + text])[0]

    def _embed(self, prefixed: list[str]) -> list[bytes]:
        """The texts' vectors, in the order they came.

        Sorted by their tokens, the shorter first and equals in the order
        they came, and run ``RUN`` at a time: a batch in key order holds
        texts of twenty tokens and of five hundred, and unsorted every
        run would be padded to nearly a full window.
        """
        order = sorted(
            range(len(prefixed)),
            key=lambda at: self.count_tokens(prefixed[at]),
        )
        vectors: list[bytes] = [b""] * len(prefixed)
        for start in range(0, len(order), RUN):
            at_run = order[start : start + RUN]
            for at, vector in zip(
                at_run,
                self._run([prefixed[at] for at in at_run]),
                strict=True,
            ):
                vectors[at] = vector
        return vectors

    def _run(self, texts: Sequence[str]) -> list[bytes]:
        """One run's texts through the model, in their order."""
        encodings = self.tokenizer.encode_batch(texts)
        arrays = {
            "input_ids": np.array([e.ids for e in encodings], dtype=np.int64),
            "attention_mask": np.array(
                [e.attention_mask for e in encodings], dtype=np.int64
            ),
        }
        # What the graph declares, and nothing it does not: this one asks
        # for the ids and the mask alone.
        feed = {name: arrays[name] for name in self.inputs}
        hidden = self.session.run(None, feed)[0]
        # The model's own pooling: the CLS token, made unit, so a cosine
        # is a dot product.
        pooled = hidden[:, 0]
        pooled = pooled / np.linalg.norm(pooled, axis=1, keepdims=True)
        # float16 little-endian: every platform the image and the
        # developer machines run is little-endian, and numpy's float16
        # has no byte-order form of its own to ask for.
        return [row.astype(np.float16).tobytes() for row in pooled]
