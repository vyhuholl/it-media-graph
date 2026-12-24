"""The bot's translator (`bot.translation`).

The model is never reached: a stand-in answers each request as the test
says, over httpx's mock transport, through the real client the
translator builds — so what leaves is what leaves in production, down to
the headers. The key is spelled out in words: no real provider's key
looks like it.

What a search cannot show is read here: the shape of the one request,
every refusal, the hour and the bound of the cache, and the minute of
quiet. That a search is answered without a translation is
`test_bot_searching`'s, at the job.
"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from itgraph.bot import translation
from itgraph.bot.translation import (
    KEPT_FOR,
    PATH,
    SECONDS,
    TOKENS,
    Missing,
    Translator,
    search_translator,
)
from itgraph.config import settings

KEY = "fake-translation-key"
BASE = "https://model.invalid/v1"
MODEL = "fake-translator"

# Asked in Russian and answered in English: the design's own example of
# a query a model was asked to translate, and answered in Russian.
QUERY = "Настройка CI/CD"
ANSWER = "CI/CD setup"


class Clock:
    """A clock that stands still until moved."""

    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now

    def move(self, seconds: float) -> None:
        self.now += seconds


def answered(text: str | None) -> httpx.Response:
    """A translation as a chat completion answers one, and whatever text
    a test names otherwise."""
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": "stop",
                }
            ]
        },
    )


def refused(status: int, code: int | None = None) -> httpx.Response:
    """An error as a provider answers one: a code where it has one."""
    error: dict[str, Any] = {"message": "The provider would not answer."}
    if code is not None:
        error["code"] = code
    return httpx.Response(status, json={"error": error})


def timed_out(request: httpx.Request) -> httpx.Response:
    raise httpx.ReadTimeout("read timed out", request=request)


async def silent(request: httpx.Request) -> httpx.Response:
    """A model that has not answered by any wait a test has."""
    await asyncio.sleep(30)
    return answered(ANSWER)


type Answer = Callable[
    [httpx.Request],
    Awaitable[httpx.Response | BaseException] | httpx.Response | BaseException,
]


class Provider:
    """Stands where the translator finds the model.

    ``answer`` is asked for each request's response — a response, an
    exception to raise, or a coroutine giving either. ``requests`` holds
    what arrived, and ``built`` what the translator asked
    ``httpx.AsyncClient`` for.
    """

    def __init__(self, answer: Answer = lambda _request: answered(ANSWER)):
        self.answer = answer
        self.requests: list[httpx.Request] = []
        self.built: list[dict[str, Any]] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        result = self.answer(request)
        if asyncio.iscoroutine(result):
            result = await result
        if isinstance(result, BaseException):
            raise result
        return result

    def sent(self) -> list[dict[str, Any]]:
        """The bodies of the requests that arrived, as the model read them."""
        return [json.loads(request.content) for request in self.requests]


def stand_in(monkeypatch: pytest.MonkeyPatch, provider: Provider) -> Provider:
    """Stand where the model's address is: the real client, built as the
    translator builds it, over the transport. Its certificates are not
    loaded — nothing leaves — so that asking costs a test no time."""
    real = httpx.AsyncClient

    def build(**kwargs: Any) -> httpx.AsyncClient:
        provider.built.append(kwargs)
        return real(
            transport=httpx.MockTransport(provider), verify=False, **kwargs
        )

    monkeypatch.setattr(translation.httpx, "AsyncClient", build)
    return provider


def a_translator(clock: Clock | None = None) -> Translator:
    return Translator(
        key=KEY, base_url=BASE, model=MODEL, clock=clock or Clock()
    )


async def test_one_request_of_a_fixed_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The path, the bearer key, the model, `temperature` 0 and
    `max_tokens` 200, and the instruction and the query alone in the
    messages; the client from the host's own address, waiting no longer
    than the request may take."""
    provider = stand_in(monkeypatch, Provider())

    assert await a_translator().translate(QUERY) == ANSWER

    assert len(provider.requests) == 1
    request = provider.requests[0]
    assert request.method == "POST"
    assert str(request.url) == BASE + PATH
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert provider.sent() == [
        {
            "model": MODEL,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Translate the search query from Russian into "
                        "English. Answer with the translation alone: no "
                        "quotes, no explanation."
                    ),
                },
                {"role": "user", "content": QUERY},
            ],
            "temperature": 0,
            "max_tokens": TOKENS,
            # The model thinks before it answers unless told not to.
            "thinking": {"type": "disabled"},
        }
    ]
    assert provider.built == [
        {
            "base_url": BASE,
            "headers": {"Authorization": f"Bearer {KEY}"},
            "timeout": SECONDS,
            "trust_env": False,
        }
    ]


@pytest.mark.parametrize(
    ("query", "way"),
    [
        (QUERY, "from Russian into English"),
        ("Ansible playbook setup", "from English into Russian"),
        # The rule that labels the channels: one Cyrillic letter makes a
        # query Russian, whatever else it holds.
        ("запрос про Ansible", "from Russian into English"),
        ("Ansible 2026", "from English into Russian"),
    ],
)
async def test_the_instruction_names_the_way_by_the_query_s_language(
    monkeypatch: pytest.MonkeyPatch, query: str, way: str
) -> None:
    provider = stand_in(monkeypatch, Provider())

    await a_translator().translate(query)

    instruction, asked = provider.sent()[0]["messages"]
    assert way in instruction["content"]
    assert asked == {"role": "user", "content": query}


@pytest.mark.parametrize(
    "answer",
    [
        # A model asked to translate and answering in the query's own
        # language: a refusal, as a sentence.
        answered("Я не могу перевести этот запрос."),
        answered(""),
        answered("   \n  "),
        answered(None),
        # A thinking model's answer, its text elsewhere than a string.
        httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": {"type": "text", "text": ANSWER},
                        }
                    }
                ]
            },
        ),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(200, json={"choices": "none"}),
        httpx.Response(200, json=["not", "an", "answer"]),
    ],
    ids=[
        "in the query's language",
        "empty",
        "blank",
        "no content",
        "content of another shape",
        "no choice",
        "choices of another shape",
        "not an object",
    ],
)
async def test_an_answer_that_is_not_a_translation_is_refused(
    monkeypatch: pytest.MonkeyPatch, answer: httpx.Response
) -> None:
    provider = stand_in(monkeypatch, Provider(lambda _request: answer))

    assert await a_translator().translate(QUERY) is Missing.REFUSED
    assert len(provider.requests) == 1


async def test_an_answer_too_long_is_refused_past_its_bound(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Three times the query and forty characters is still a translation
    of it; one character more is an explanation."""
    bound = 3 * len(QUERY) + 40

    stand_in(monkeypatch, Provider(lambda _r: answered("x" * bound)))
    assert await a_translator().translate(QUERY) == "x" * bound

    stand_in(monkeypatch, Provider(lambda _r: answered("x" * (bound + 1))))
    assert await a_translator().translate(QUERY) is Missing.REFUSED


@pytest.mark.parametrize(
    "answer",
    [
        # An overload of the free tier, as its code names it; a cap; a
        # key the provider does not know; the provider's own failure.
        refused(429, code=1305),
        refused(429),
        refused(401),
        refused(500),
        timed_out,
        # Bodies that are not an answer.
        httpx.Response(200, text="<html>gateway</html>"),
    ],
    ids=["429 overload", "429", "401", "500", "timeout", "unreadable"],
)
async def test_what_is_not_a_200_with_an_answer_is_refused(
    monkeypatch: pytest.MonkeyPatch, answer: Answer
) -> None:
    provider = stand_in(monkeypatch, Provider(answer))

    assert await a_translator().translate(QUERY) is Missing.REFUSED
    assert len(provider.requests) == 1


async def test_a_model_slower_than_the_wait_is_left(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Five seconds is the request's bound from its first byte to the
    answer's last. The wait is shortened for the test, and a second one
    bounds the test itself: a translator that waited for the model would
    fail here rather than pass."""
    monkeypatch.setattr(translation, "SECONDS", 0.05)
    provider = stand_in(monkeypatch, Provider(silent))

    async with asyncio.timeout(2):
        answer = await a_translator().translate(QUERY)

    assert answer is Missing.REFUSED
    assert len(provider.requests) == 1


async def test_the_same_query_is_translated_once_an_hour_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«The translation is kept in memory alone»: the same query asked
    again within the hour is not sent again, and one in another case or
    padding is the same query. An entry an hour old is kept; one older
    is asked for again."""
    clock = Clock()
    provider = stand_in(monkeypatch, Provider())
    translator = a_translator(clock)

    assert await translator.translate(QUERY) == ANSWER
    clock.move(1800)
    assert await translator.translate("  настройка   CI/CD ") == ANSWER
    assert await translator.translate(QUERY.upper()) == ANSWER
    assert len(provider.requests) == 1

    clock.move(KEPT_FOR - 1800)
    assert await translator.translate(QUERY) == ANSWER
    assert len(provider.requests) == 1

    clock.move(1)
    assert await translator.translate(QUERY) == ANSWER
    assert len(provider.requests) == 2


async def test_after_a_failure_the_model_is_left_alone_a_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure — here the provider's overload — is followed by a
    minute in which nothing is sent, whatever is asked; the minute past,
    the model is asked again."""
    clock = Clock()
    provider = stand_in(
        monkeypatch, Provider(lambda _request: refused(429, code=1305))
    )
    translator = a_translator(clock)

    assert await translator.translate(QUERY) is Missing.REFUSED
    clock.move(30)
    assert await translator.translate("другой запрос") is Missing.QUIET
    clock.move(29)
    assert await translator.translate("третий запрос") is Missing.QUIET
    assert len(provider.requests) == 1

    provider.answer = lambda _request: answered("fourth query")
    clock.move(1)
    assert await translator.translate("четвёртый запрос") == "fourth query"
    assert len(provider.requests) == 2


async def test_the_query_asked_longest_ago_leaves_the_cache_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bound of three, where the translator keeps a thousand: the
    fourth query evicts the one asked longest ago — asked for again, it
    is sent for again — and one asked again in between is not."""
    monkeypatch.setattr(translation, "KEPT", 3)
    answers = iter(("раз", "два", "три", "четыре", "пять"))
    provider = stand_in(
        monkeypatch, Provider(lambda _request: answered(next(answers)))
    )
    translator = a_translator()

    for asked in ("one", "two", "three"):
        await translator.translate(asked)
    assert await translator.translate("two") == "два"
    assert await translator.translate("four") == "четыре"
    assert len(provider.requests) == 4

    assert await translator.translate("two") == "два"
    assert len(provider.requests) == 4
    assert await translator.translate("one") == "пять"
    assert len(provider.requests) == 5


async def test_without_a_key_no_translator_is_built(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """«No key, no translation»: nothing is built, so no client is and no
    request made."""
    provider = stand_in(monkeypatch, Provider())
    monkeypatch.setattr(settings, "bot_translation_api_key", None)

    assert search_translator() is None
    assert provider.built == [] and provider.requests == []


async def test_the_address_and_the_model_are_the_summarizer_s_unless_given(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The translator carries the bot's own key. Where its address and
    its model are unset it asks the summarizer's; where they are set, its
    own."""
    provider = stand_in(monkeypatch, Provider())
    monkeypatch.setattr(settings, "bot_translation_api_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "bot_translation_base_url", None)
    monkeypatch.setattr(settings, "bot_translation_model", None)
    monkeypatch.setattr(
        settings, "youtube_summaries_base_url", "https://summarizer.invalid/v1"
    )
    monkeypatch.setattr(settings, "youtube_summaries_model", "fake-summarizer")

    summarizer = search_translator()
    assert summarizer is not None
    assert await summarizer.translate(QUERY) == ANSWER
    assert provider.built[0]["base_url"] == "https://summarizer.invalid/v1"
    assert provider.sent()[0]["model"] == "fake-summarizer"

    monkeypatch.setattr(settings, "bot_translation_base_url", BASE)
    monkeypatch.setattr(settings, "bot_translation_model", MODEL)
    own = search_translator()
    assert own is not None
    assert await own.translate(QUERY) == ANSWER
    assert provider.built[1]["base_url"] == BASE
    assert provider.sent()[1]["model"] == MODEL
