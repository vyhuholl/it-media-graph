"""A video's subtitles summarized by a chat model reached over an API.

The first workload to send what was collected to a party other than
Telegram and YouTube: a video's title, its description and the lines of
its track, in clear, over TLS, from the host's own address and through
neither proxy. Nothing a person wrote into the database is read for a
request, and nothing of the operator's.

The provider is three settings — the address, the key and the model —
spoken to as an OpenAI-compatible chat completion with a bearer key, so
another provider is a change of inputs and not of code. One JSON object
of settings is added to the body, for a switch of the provider's own.
The instruction's wording lives here, and is what the pilot calibrates.

An English track is asked for two texts in one answer: the summary in
English, a line holding a divider alone, and the same in Russian —
written for readers who write in Russian, who are shown it, and
embedded beside the summary for the search. The answer is parted at
its divider lines; with no divider, at the blank line that parts an
English text from a Russian one. What cannot be parted is the English
summary's, as every answer was, and a Russian text that cannot be
stored is left out and never refuses the video. A Russian track is
asked for its summary alone.

What an answer is, is read from its status and its body. A 429 is how a
provider says a cap is reached: it ends the run, which waits — unless
its code names an overload, a moment that a short wait mends, and then
the same request is made again a few times first. An overload that
outlasts them leaves its video due, and the pass reads on. A 401, a 403
or a code that names the account, its plan or its key is what waiting
cannot mend: the pass halts until a person resumes it. A request the provider
will not take, and an answer that cannot be stored, refuse the video. An
answer of 5xx is the provider's own failure: the same request is made
again twice more first. A timeout, a connection that fails and a 5xx
that stays are the route's, and are counted against the video. The key
is replaced in every message that leaves here, so that it reaches a
run's error and a log line as a mark.
"""

import logging
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from itgraph.config import Settings, settings
from itgraph.db.models import YtSubtitleLang

__all__ = [
    "DIVIDER",
    "ERROR_CHARS",
    "TEMPERATURE",
    "TIMEOUT_SECONDS",
    "TOKENS_A_WORD",
    "TOO_LONG",
    "Answer",
    "Clock",
    "Failure",
    "Halt",
    "NoKey",
    "RateLimited",
    "Refusal",
    "RefusedInRow",
    "Sleep",
    "Spent",
    "SummariesError",
    "Video",
    "ask",
    "body",
    "client",
    "messages",
    "transcript",
]

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]
# A pause is slept through this, as a moment is read through the clock: a
# test's stands still, and counts the pauses.
Sleep = Callable[[float], Awaitable[None]]

# So that one track gives much the same summary twice.
TEMPERATURE = 0.2
# Russian spends near two tokens a word; four leaves the sentence in hand
# room to end where the limit is reached.
TOKENS_A_WORD = 4
# An answer this many times past the word limit is not the summary that was
# asked for — a list, the track restated — and is not stored.
TOO_LONG = 3
# The longest track sent is about 200,000 tokens in, and the answer 480 out,
# at a concurrency of one: minutes, and for most tracks seconds.
TIMEOUT_SECONDS = 600.0
# How much of what the provider said is kept with an error.
ERROR_CHARS = 200

LANGUAGES = {YtSubtitleLang.EN: "English", YtSubtitleLang.RU: "Russian"}

# How many texts a track's answer holds, and so what its limit of tokens has
# to hold: an English track's the summary and its Russian, one a track.
TEXTS = {YtSubtitleLang.EN: 2, YtSubtitleLang.RU: 1}

# What parts the two texts of an answer to an English track: a line holding
# this alone, between them.
DIVIDER = "---"

_ABOUT = (
    "You are given a video's title, its description and the lines of its "
    "subtitles, in order. Write what the video is about: its subject and its "
    "conclusion, naming things as the text names them. "
)
_PROSE = (
    "Prose only: no list, no heading, no greeting, no restating of the "
    "title, and no verdict on the video. "
)

INSTRUCTION = (
    _ABOUT
    + "Write three to five connected sentences in {language}, of at most "
    "{words} words. " + _PROSE + "Answer with the summary alone."
)

# An English track's: the summary, and then the same in Russian for a reader
# who writes in Russian — things named as the English text names them.
INSTRUCTION_IN_TWO = (
    _ABOUT
    + "Write it twice: three to five connected sentences in English, of at "
    "most {words} words; then a line holding only {divider}; then the same "
    "in three to five connected sentences in Russian, of at most {words} "
    "words, naming things as the English text names them. "
    + _PROSE
    + "Answer with the two texts alone."
)

# Where an OpenAI-compatible provider answers a chat completion, joined on
# the address the settings name.
PATH = "/chat/completions"


class SummariesError(Exception):
    """What a request to the provider ended with, or why none was made."""


class NoKey(SummariesError):
    """No key is configured, so nothing can be asked of a provider.

    Raised before any request and before any run is recorded: a workload
    that was not handed the key cannot reach the provider by accident.
    """


class RateLimited(SummariesError):
    """The provider's 429: a cap is reached, or an overload outlasted the
    askings-again — either way, waiting mends it.

    ``retry_after`` is the moment its ``Retry-After`` names, where the
    answer carries one. ``outlasted`` says that an overload's
    askings-again are spent and that no moment was named: the pass then
    leaves the video due and reads on, where a cap and a named moment end
    the run.
    """

    def __init__(
        self,
        message: str,
        retry_after: datetime | None = None,
        *,
        outlasted: bool = False,
    ) -> None:
        super().__init__(message)
        self.retry_after = retry_after
        self.outlasted = outlasted


class Halt(SummariesError):
    """What ends the asking until a person resumes it.

    A key the provider refuses, a forbidden one, or a 429 whose code
    names what waiting cannot mend: the account, its plan or its key.
    The pass records the run as halted, and no later run makes a request
    until ``itgraph yt summarize --resume``.
    """


class Refusal(SummariesError):
    """A request the provider will not take, or an answer that cannot be
    stored.

    Either would come again for the same text, so the video is recorded
    as refused and is not asked for again while its track and the model
    stay.
    """

    def __init__(self, reason: str, *, asked: bool = True) -> None:
        super().__init__(reason)
        self.reason = reason
        # Whether a request was made before the refusal. A track too long,
        # or with nothing to say, is refused without one — and so is no
        # request for the day's ceiling to count.
        self.asked = asked


class Failure(SummariesError):
    """Not the provider's answer, and not the pass's own.

    A connection that cannot be made, a timeout, or an answer of 5xx that
    stayed after its asking-again. The first on a video ends the run
    failed and leaves the video due; from the second the video is refused
    and the run reads on.
    """


class RefusedInRow(Failure):
    """Videos in a row that were refused, each after a request was made
    or without one.

    What is refused whatever the video is the pass's own fault, in its
    request or in what it accepts; a release mends it, and the run after
    a release needs nobody to resume it.
    """

    def __init__(self, video_ids: Sequence[str], count: int) -> None:
        super().__init__(
            f"{count} videos in a row were refused "
            f"({', '.join(video_ids)}): what is refused whatever the video "
            "is the request or the answer the pass has wrong"
        )


@dataclass(frozen=True, slots=True)
class Video:
    """What is sent of a video: its title, its description and its track.

    ``lines`` are the track's as stored, timings and all. Only their text
    leaves, in order, one a line — and nothing names the video: the
    provider is told what a video says, not which one it is.
    """

    title: str
    description: str
    lang: YtSubtitleLang
    lines: Sequence[Mapping[str, Any]]


@dataclass(frozen=True, slots=True)
class Answer:
    """A summary as the model wrote it, and what it cost.

    ``text_ru`` is the same in Russian, where an English track's answer
    held one that could be stored; ``None`` for every other answer.
    """

    text: str
    input_tokens: int
    output_tokens: int
    text_ru: str | None = None


@dataclass(slots=True)
class Spent:
    """What a run has spent: its requests, and the tokens its answers named."""

    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0


def transcript(lines: Sequence[Mapping[str, Any]]) -> str:
    """The track's text: the lines that carry one, in their order."""
    return "\n".join(
        text for line in lines if (text := str(line.get("text") or "").strip())
    )


def instruction(video: Video, config: Settings) -> str:
    """What the model is asked for: the summary in the track's language —
    and, where the track is English, the same in Russian after a divider."""
    words = config.youtube_summaries_max_words
    if TEXTS[video.lang] == 2:
        return INSTRUCTION_IN_TWO.format(words=words, divider=DIVIDER)
    return INSTRUCTION.format(language=LANGUAGES[video.lang], words=words)


def messages(video: Video, config: Settings) -> list[dict[str, str]]:
    """One instruction, and one message holding the title, the description
    and the track's lines: nothing else of the database."""
    sent = [f"Title: {video.title}"]
    if video.description.strip():
        sent += ["", "Description:", video.description]
    sent += ["", "Subtitles:", transcript(video.lines)]
    return [
        {"role": "system", "content": instruction(video, config)},
        {"role": "user", "content": "\n".join(sent)},
    ]


def body(video: Video, config: Settings) -> dict[str, Any]:
    """The request's body: the model, the messages, and the rest beside.

    The limit of tokens holds every text the track is asked for: the
    longest answer to one text comes near what one text's limit allows, and
    an answer cut off by its limit refuses the video.
    """
    return {
        "model": config.youtube_summaries_model,
        "messages": messages(video, config),
        "temperature": TEMPERATURE,
        "max_tokens": (
            TOKENS_A_WORD
            * config.youtube_summaries_max_words
            * TEXTS[video.lang]
        ),
        **config.youtube_summaries_request_extra,
    }


def _key(config: Settings) -> str:
    if config.youtube_summaries_api_key is None:
        raise NoKey(
            "youtube_summaries_api_key is not set: no summary can be asked "
            "of a provider"
        )
    return config.youtube_summaries_api_key.get_secret_value()


def client(config: Settings = settings) -> httpx.AsyncClient:
    """The client the provider is asked with, from the host's own address.

    ``trust_env`` off, so that no variable of the environment names
    another route: the request leaves by the host's address, and by no
    proxy's. Refused without a key, before any request is made.
    """
    return httpx.AsyncClient(
        base_url=config.youtube_summaries_base_url,
        headers={"Authorization": f"Bearer {_key(config)}"},
        timeout=TIMEOUT_SECONDS,
        trust_env=False,
    )


def _kept(text: str, key: str) -> str:
    """As much of ``text`` as is kept, without the key: a provider's message
    may echo it.

    The key is replaced before the cut, so that no cut leaves half of it.
    """
    return text.replace(key, "[key]")[:ERROR_CHARS]


def _read(response: httpx.Response) -> Any:
    """The answer as JSON, or ``None`` where it is not."""
    try:
        return response.json()
    except ValueError:
        return None


def _error(payload: Any) -> dict[str, Any]:
    """The error object a provider answers with, where there is one."""
    error = payload.get("error") if isinstance(payload, dict) else None
    return error if isinstance(error, dict) else {}


def _said(response: httpx.Response, payload: Any) -> str:
    """What the provider said: its error's message, or the answer as it is."""
    message = _error(payload).get("message")
    return " ".join(
        str(message if isinstance(message, str) else response.text).split()
    )


def _code(payload: Any) -> str | None:
    """The code the provider answered with, where its error names one."""
    code = _error(payload).get("code")
    if isinstance(code, bool) or not isinstance(code, str | int):
        return None
    return str(code)


def _count(value: Any) -> int:
    return (
        value if isinstance(value, int) and not isinstance(value, bool) else 0
    )


# A blank line: what parts one paragraph of an answer from the next.
_BLANK_LINES = re.compile(r"\n\s*\n")
# What a paragraph with no divider above it is judged by: the Russian text
# is written in Cyrillic, whatever things it names in Latin letters.
_LATIN = re.compile(r"[A-Za-z]")
_CYRILLIC = re.compile(r"[А-Яа-яЁё]")


def _letters(text: str) -> tuple[int, int]:
    """How many letters a text holds in the Latin alphabet, and in Cyrillic."""
    return len(_LATIN.findall(text)), len(_CYRILLIC.findall(text))


def _parted(text: str) -> tuple[str, str | None]:
    """An answer with no divider line, in its two texts.

    Cut at the first blank line that parts a paragraph written in Cyrillic
    from a text before it written in Latin letters: the shape the model
    gives a third of its two-text answers — the English summary, a blank
    line, the Russian text, and no divider. An answer with no such line is
    the English summary alone, as every answer was read before there were
    two: one in English alone, or one written in another order, which no
    rule here can part.
    """
    for blank in _BLANK_LINES.finditer(text):
        after = text[blank.end() :]
        paragraph = _BLANK_LINES.split(after, maxsplit=1)[0]
        latin, cyrillic = _letters(paragraph)
        if cyrillic <= latin:
            continue
        before = text[: blank.start()]
        latin, cyrillic = _letters(before)
        if latin <= cyrillic:
            break
        return before.strip(), after.strip()
    return text, None


def _in_two(text: str) -> tuple[str, str | None]:
    """An answer to an English track in its two texts: the English summary,
    and the Russian text where the answer holds one.

    Cut at its divider lines, and the empty pieces dropped. Two pieces are
    the summary and the Russian text; three or more give the summary and no
    Russian text — a divider used as a rule inside a text is an answer that
    cannot be parted, and the English side is not made to pay for it. One
    piece is an answer with no divider, parted by ``_parted``.
    """
    pieces: list[str] = []
    held: list[str] = []
    for line in text.split("\n"):
        if line.strip() == DIVIDER:
            pieces.append("\n".join(held).strip())
            held = []
        else:
            held.append(line)
    pieces.append("\n".join(held).strip())
    kept = [piece for piece in pieces if piece]
    if len(kept) == 2:
        return kept[0], kept[1]
    if len(kept) > 2 or not kept:
        return (kept[0] if kept else ""), None
    return _parted(kept[0])


def _answer(payload: Any, words: int, spent: Spent, *, in_two: bool) -> Answer:
    """A 200 as a summary, or the refusal that says why it is not one.

    The tokens are the run's whatever comes of the answer: they were spent.
    Where ``in_two`` is, an English track's answer is parted first, and
    the English summary is judged as every answer was: a Russian text too
    long to store is left out, and refuses nothing.
    """
    usage = payload.get("usage") if isinstance(payload, dict) else None
    input_tokens = (
        _count(usage.get("prompt_tokens")) if isinstance(usage, dict) else 0
    )
    output_tokens = (
        _count(usage.get("completion_tokens"))
        if isinstance(usage, dict)
        else 0
    )
    spent.input_tokens += input_tokens
    spent.output_tokens += output_tokens
    choices = payload.get("choices") if isinstance(payload, dict) else None
    first = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(first, dict):
        raise Refusal("the answer holds no choice")
    message = first.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    text = content.strip() if isinstance(content, str) else ""
    if first.get("finish_reason") == "length":
        raise Refusal("the answer was cut off by its limit of tokens")
    if not text:
        raise Refusal("the answer is empty")
    english, russian = _in_two(text) if in_two else (text, None)
    length = len(english.split())
    if length > TOO_LONG * words:
        raise Refusal(
            f"the answer is {length} words, over three times the limit "
            f"of {words}"
        )
    if russian is not None and len(russian.split()) > TOO_LONG * words:
        russian = None
    return Answer(
        text=english,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        text_ru=russian,
    )


def _retry_after(response: httpx.Response, now: datetime) -> datetime | None:
    """The moment a ``Retry-After`` names: a number of seconds, or a date."""
    value = response.headers.get("Retry-After", "").strip()
    if value.isdigit():
        return now + timedelta(seconds=int(value))
    try:
        moment = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def _again(what: str, wait: float, sleep: Sleep) -> None:
    """Log a try and wait it out: the answer's status, never its body."""
    logger.info(
        "summaries: the provider answered %s; asking again in %g seconds",
        what,
        wait,
    )
    await sleep(wait)


async def ask(
    client: httpx.AsyncClient,
    video: Video,
    config: Settings,
    spent: Spent,
    *,
    clock: Clock,
    sleep: Sleep,
) -> Answer:
    """A video's request, asked again after an overload or a 5xx, and what
    came of it.

    The requests are the run's, and so are the tokens where the answer
    names them. One request is made, and another only after an overload
    — a 429 whose code is among ``summaries_overload_codes`` — or after
    an answer of 5xx, while a try of that answer's own remains; each is a
    request of the run's. The halting codes are read first, so a code in
    both lists halts. Raises ``RateLimited``, ``Halt``, ``Refusal`` or
    ``Failure`` for what the answer was.
    """
    key = _key(config)
    content = body(video, config)
    pause = config.youtube_summaries_overload_seconds
    # The askings-again left, and what all their pauses come to: a
    # `Retry-After` past it is a cap's by another name.
    again = config.youtube_summaries_overload_retries
    span = pause * again
    # The askings-again left after a 5xx: the provider's own failure. A
    # count of its own, not the overload's.
    again_5xx = config.youtube_summaries_failure_retries
    halting = config.summaries_halting_codes
    overload = config.summaries_overload_codes
    while True:
        spent.requests += 1
        try:
            response = await client.post(PATH, json=content)
        except httpx.HTTPError as exc:
            raise Failure(_kept(f"the request failed: {exc!r}", key)) from exc
        status = response.status_code
        payload = _read(response)
        said = _kept(
            f"the provider answered {status}: {_said(response, payload)}", key
        )
        if status == 200:
            return _answer(
                payload,
                config.youtube_summaries_max_words,
                spent,
                in_two=TEXTS[video.lang] == 2,
            )
        if status == 429:
            code = _code(payload)
            if code is not None:
                # Without the code, a run's row cannot tell an overload that
                # outlasted its tries from a cap.
                said = f"{said} (code {_kept(code, key)})"
            if code is not None and code in halting:
                raise Halt(said)
            now = clock()
            moment = _retry_after(response, now)
            asked = (moment - now).total_seconds() if moment else 0.0
            # An overload is a moment, which a short wait mends: asked again
            # while a try remains, and its `Retry-After` asks for no more
            # than the pauses together.
            if code in overload and again > 0 and asked <= span:
                again -= 1
                await _again(
                    f"429 (code {_kept(code, key)})", max(pause, asked), sleep
                )
                continue
            # An overload whose askings-again are spent, and for which no
            # moment was named, is one video's bad luck and not a cap: the
            # pass reads on past it.
            raise RateLimited(
                said,
                retry_after=moment,
                outlasted=code in overload and moment is None,
            )
        if status in (401, 403):
            raise Halt(said)
        if status >= 500 or status == 408:
            # The route's: a server that failed, or one that gave up waiting.
            # A server that failed is asked again while a try of its own
            # remains.
            if status >= 500 and again_5xx > 0:
                again_5xx -= 1
                await _again(str(status), pause, sleep)
                continue
            raise Failure(said)
        # Any other answer is a request this provider will not take, as a
        # 400 is: a body it rejects, an address or a model it does not have.
        raise Refusal(said)
