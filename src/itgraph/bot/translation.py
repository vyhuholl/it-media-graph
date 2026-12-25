"""A search query written in the other language, by the summaries' model.

A small model's meaning keeps to the query's language, and the corpus is
lopsided: asked in Russian, the bot's search rarely met the English
videos on the topic, and asked in English, the Russian posts. So the
query is translated — once, by the language model the summaries use,
over an OpenAI-compatible endpoint — and each language's channels are
ranked by the query written in their language (``embed.rank``). The
console's search and ``🔎 Похожее`` bring no text to translate.

A reader is waiting on «🔍 Ищу…», which makes this the summarizer's
opposite: one request, one attempt, five seconds, and no pause before
it. A translation that did not come leaves the list as it is without
one. After a failure — a timeout, a refused answer, a status other than
200 — the model is left alone for a minute: at an overloaded hour every
search would otherwise wait its five seconds and fall back.

Nothing is stored. A translation lives in memory alone, under the
normalised query, for an hour — the same topic is asked again within
minutes — and at most a thousand do; all are gone on restart. The one
request carries the query and a fixed instruction, and nothing of the
reader. Without a key there is no translator (``search_translator``):
nothing is built, and nothing is sent.
"""

import asyncio
import enum
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import httpx

from itgraph.config import Settings, settings
from itgraph.embed.rank import language_of
from itgraph.embed.search import Lang

__all__ = [
    "KEPT",
    "KEPT_FOR",
    "QUIET_FOR",
    "SECONDS",
    "TOKENS",
    "Missing",
    "Translator",
    "search_translator",
]

logger = logging.getLogger(__name__)

# Where an OpenAI-compatible provider answers a chat completion, joined on
# the address the settings name.
PATH = "/chat/completions"

# How long the one request may take, from its first byte to the answer's
# last: a translation of a phrase returns in one to three seconds, and
# five covers a slow hour while a search stays under what a caller waits.
SECONDS = 5.0
# What one translation may run to: a query is a phrase, and so is its
# translation.
TOKENS = 200
# How long a translation is kept, in seconds, and how many are at most:
# the bot keeps a results message for a day, and a query's life is
# shorter; a translation is a few hundred characters, and the bound is
# for a crawler of queries, not for readers.
KEPT_FOR = 3600.0
KEPT = 1000
# How long the model is left alone after a failure, in seconds: at an
# overloaded hour a minute without a request costs one search its
# translation and saves the next ones their wait.
QUIET_FOR = 60.0
# An answer longer than this many times the query, and this many
# characters more, is not a translation of it.
TOO_LONG_TIMES = 3
TOO_LONG_CHARS = 40

# The languages as the instruction names them.
_NAMED = {Lang.RU: "Russian", Lang.EN: "English"}


class Missing(enum.Enum):
    """Why a query has no translation."""

    # The model was asked, and no translation came: its answer was
    # refused, or none arrived in time.
    REFUSED = "refused"
    # It was not asked: a failure lies within the minute of quiet.
    QUIET = "quiet"


def instruction(query: str) -> str:
    """What the model is asked: the query from its language into the
    other, by the rule that labels the channels."""
    own = language_of(query)
    other = Lang.EN if own is Lang.RU else Lang.RU
    return (
        f"Translate the search query from {_NAMED[own]} into "
        f"{_NAMED[other]}. Answer with the translation alone: no quotes, "
        "no explanation."
    )


def _answered(answer: str | None, query: str) -> str | None:
    """The model's answer as a translation of ``query``, or ``None`` where
    it is not one: empty, an explanation rather than the query, or a
    sentence in the query's own language — what a model answers that
    will not translate, and what would rank nothing well as the other
    language's phrasing."""
    if not answer:
        return None
    if len(answer) > TOO_LONG_TIMES * len(query) + TOO_LONG_CHARS:
        return None
    if language_of(answer) is language_of(query):
        return None
    return answer


def _said(payload: object) -> str | None:
    """The text the model answered, on one line and trimmed; ``None``
    where the answer holds no text."""
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    message = first.get("message") if isinstance(first, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        return None
    return " ".join(content.split())


class Translator:
    """Translates a query by one model, keeping what came in memory.

    ``clock`` is the clock the hour and the minute are read by. The
    searcher runs one job at a time, so one translator answers one query
    at a time; a client is built for each request, since each job runs
    under an event loop of its own.
    """

    def __init__(
        self,
        *,
        key: str,
        base_url: str,
        model: str,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._key = key
        self._base_url = base_url
        self._model = model
        self._clock = clock
        # The last KEPT normalised queries with their translation and the
        # moment it came, the least recently asked first.
        self._kept: OrderedDict[str, tuple[str, float]] = OrderedDict()
        # When the last failure was; None before one.
        self._failed_at: float | None = None

    def _client(self) -> httpx.AsyncClient:
        """The client the model is asked with, from the host's own
        address: ``trust_env`` off, so that no variable of the
        environment names another route."""
        return httpx.AsyncClient(
            base_url=self._base_url,
            headers={"Authorization": f"Bearer {self._key}"},
            timeout=SECONDS,
            trust_env=False,
        )

    async def translate(self, query: str) -> str | Missing:
        """The query written in the other language — asked of the model
        once, and answered from memory within the hour — or why it was
        not."""
        normalised = " ".join(query.split()).casefold()
        kept = self._kept.get(normalised)
        if kept is not None and self._clock() - kept[1] <= KEPT_FOR:
            self._kept.move_to_end(normalised)
            return kept[0]
        if (
            self._failed_at is not None
            and self._clock() - self._failed_at < QUIET_FOR
        ):
            return Missing.QUIET
        translation = await self._ask(query)
        if translation is None:
            self._failed_at = self._clock()
            return Missing.REFUSED
        self._kept[normalised] = (translation, self._clock())
        self._kept.move_to_end(normalised)
        while len(self._kept) > KEPT:
            self._kept.popitem(last=False)
        return translation

    async def _ask(self, query: str) -> str | None:
        """One request, within ``SECONDS``: the translation, or ``None``
        where the model was not reached in time, answered otherwise than
        200, unreadably, or with what is not a translation."""
        content: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": instruction(query)},
                {"role": "user", "content": query},
            ],
            "temperature": 0,
            "max_tokens": TOKENS,
            # GLM-4.7 thinks before it answers unless told not to, and
            # the thinking is output — time, and tokens of the bound —
            # that a translation does not use. The summarizer's provider
            # is told the same (`itgraph_yt_summaries_request_extra`).
            "thinking": {"type": "disabled"},
        }
        try:
            async with asyncio.timeout(SECONDS):
                async with self._client() as asked:
                    response = await asked.post(PATH, json=content)
        except Exception:
            logger.warning(
                "bot search translation: the model was not reached or "
                "did not answer in time",
                exc_info=True,
            )
            return None
        if response.status_code != 200:
            logger.info(
                "bot search translation: the model answered %s",
                response.status_code,
            )
            return None
        try:
            payload = response.json()
        except ValueError:
            logger.warning("bot search translation: the answer is not JSON")
            return None
        return _answered(_said(payload), query)


def search_translator(config: Settings = settings) -> Translator | None:
    """The bot's translator from the settings, or ``None`` where no key
    is set: nothing is built, nothing is sent, and the search is as it is
    without a translation.

    The address and the model unset are the summarizer's own.
    """
    if config.bot_translation_api_key is None:
        return None
    return Translator(
        key=config.bot_translation_api_key.get_secret_value(),
        base_url=str(
            config.bot_translation_base_url
            or config.youtube_summaries_base_url
        ),
        model=config.bot_translation_model or config.youtube_summaries_model,
    )
