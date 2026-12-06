"""The summaries client, over a mock transport.

The provider is never reached: a transport written for the tests answers
each request as the test says. What is under test is what leaves and how
what comes back is read — the body of a request, and each answer once.
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from email.utils import format_datetime
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from yt_summaries_fakes import (
    KEY,
    MODEL,
    NOW,
    Provider,
    answered,
    refused,
    use_provider,
)

from itgraph.config import settings
from itgraph.db.models import YtSubtitleLang
from itgraph.yt import summaries
from itgraph.yt.summaries import (
    Answer,
    Failure,
    Halt,
    NoKey,
    RateLimited,
    Refusal,
    Spent,
    SummariesError,
    Video,
    ask,
    client,
)

# Written for the tests. The second line says nothing: a pause, a sound
# tag alone.
LINES = [
    {"start": 0, "duration": 1500, "text": "An invented line."},
    {"start": 1500, "duration": 900},
    {"start": 2400, "duration": 600, "text": "Another, to have two."},
]


def video(
    lang: YtSubtitleLang = YtSubtitleLang.EN,
    *,
    lines: list[dict[str, Any]] | None = None,
    description: str = "An invented description.",
) -> Video:
    return Video(
        title="An invented title",
        description=description,
        lang=lang,
        lines=LINES if lines is None else lines,
    )


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> Provider:
    return use_provider(monkeypatch)


@pytest.fixture
def spent() -> Spent:
    return Spent()


async def _ask(
    video_: Video,
    spent: Spent,
    clock: Callable[[], datetime] = lambda: NOW,
) -> Answer:
    async with client() as asked:
        return await ask(asked, video_, settings, spent, clock=clock)


def _sent(provider: Provider) -> list[dict[str, Any]]:
    return provider.sent()


# --- the request -----------------------------------------------------------


async def test_a_request_holds_a_title_a_description_and_the_lines(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered())

    await _ask(video(), spent)

    sent = _sent(provider)[0]
    assert sent["model"] == MODEL
    system, user = sent["messages"]
    assert system["role"] == "system"
    assert "English" in system["content"]
    assert "120 words" in system["content"]
    assert user["role"] == "user"
    assert user["content"] == (
        "Title: An invented title\n"
        "\n"
        "Description:\n"
        "An invented description.\n"
        "\n"
        "Subtitles:\n"
        "An invented line.\n"
        "Another, to have two."
    )


async def test_a_track_of_600_lines_is_sent_as_its_texts_in_order(
    provider: Provider, spent: Spent
) -> None:
    lines = [
        {"start": index * 1000, "duration": 900, "text": f"Line {index}."}
        for index in range(600)
    ]
    provider.answers.append(answered())

    await _ask(video(lines=lines), spent)

    content = _sent(provider)[0]["messages"][1]["content"]
    sent = content.split("\nSubtitles:\n")[1].split("\n")
    assert sent == [f"Line {index}." for index in range(600)]
    # No start and no duration: the timings never leave.
    assert "start" not in _sent(provider)[0]["messages"][1]
    assert "1000" not in content


async def test_a_russian_track_is_asked_for_in_russian(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered("Выдуманная аннотация."))

    answer = await _ask(video(YtSubtitleLang.RU), spent)

    system = _sent(provider)[0]["messages"][0]["content"]
    assert "Russian" in system
    assert answer.text == "Выдуманная аннотация."


async def test_a_video_without_a_description_sends_its_title_and_track(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered())

    await _ask(video(description=""), spent)

    assert _sent(provider)[0]["messages"][1]["content"] == (
        "Title: An invented title\n\nSubtitles:\nAn invented line.\nAnother, to have two."
    )


async def test_the_extra_body_is_beside_the_model_and_the_rest(
    provider: Provider,
    spent: Spent,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        settings,
        "youtube_summaries_request_extra",
        {"thinking": {"type": "disabled"}},
    )
    provider.answers.append(answered())

    await _ask(video(), spent)

    sent = _sent(provider)[0]
    assert sent["thinking"] == {"type": "disabled"}
    assert sent["temperature"] == 0.2
    assert sent["max_tokens"] == 480


async def test_the_key_is_in_the_header_and_nowhere_in_the_body(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered())

    await _ask(video(), spent)

    request = provider.requests[0]
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert KEY not in request.content.decode()
    # From the host's own address: no proxy is named, and no variable of
    # the environment names one.
    built = provider.built[0]
    assert built["trust_env"] is False
    assert not {"proxy", "proxies", "mounts"} & built.keys()


async def test_another_provider_is_asked_at_its_address(
    provider: Provider, spent: Spent, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        settings, "youtube_summaries_base_url", "https://other.invalid/api"
    )
    monkeypatch.setattr(settings, "youtube_summaries_model", "another-model")
    monkeypatch.setattr(
        settings, "youtube_summaries_api_key", SecretStr("fake-other-key")
    )
    provider.answers.append(answered())

    await _ask(video(), spent)

    request = provider.requests[0]
    assert str(request.url) == "https://other.invalid/api/chat/completions"
    assert request.headers["Authorization"] == "Bearer fake-other-key"
    assert _sent(provider)[0]["model"] == "another-model"


async def test_without_a_key_nothing_is_asked(
    provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_api_key", None)

    with pytest.raises(NoKey, match="youtube_summaries_api_key"):
        client()
    assert provider.requests == []


# --- a 200 -----------------------------------------------------------------


async def test_an_answer_gives_its_text_trimmed_and_its_tokens(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered("  An invented summary.\n"))

    answer = await _ask(video(), spent)

    assert answer == Answer(
        text="An invented summary.", input_tokens=400, output_tokens=60
    )
    assert (spent.requests, spent.input_tokens, spent.output_tokens) == (
        1,
        400,
        60,
    )


async def test_an_answer_that_names_no_tokens_counts_none(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered(usage=None))

    answer = await _ask(video(), spent)

    assert (answer.input_tokens, answer.output_tokens) == (0, 0)
    assert spent.requests == 1


async def test_an_answer_somewhat_past_the_limit_is_stored(
    provider: Provider, spent: Spent
) -> None:
    """Three times the limit is the line; past the limit alone is not."""
    provider.answers.append(answered(" ".join(["word"] * 150)))

    answer = await _ask(video(), spent)

    assert len(answer.text.split()) == 150


async def test_an_answer_cut_off_is_refused(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered("An invented summ", finish="length"))

    with pytest.raises(Refusal, match="cut off"):
        await _ask(video(), spent)
    # Spent all the same.
    assert (spent.input_tokens, spent.output_tokens) == (400, 60)


@pytest.mark.parametrize("text", ["", "   \n "])
async def test_an_empty_answer_is_refused(
    provider: Provider, spent: Spent, text: str
) -> None:
    provider.answers.append(answered(text))

    with pytest.raises(Refusal, match="empty"):
        await _ask(video(), spent)


async def test_an_answer_far_past_the_limit_is_refused(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered(" ".join(["word"] * 400)))

    with pytest.raises(Refusal, match="400 words.*limit of 120"):
        await _ask(video(), spent)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="not an answer"),
        httpx.Response(200, json={"choices": []}),
        httpx.Response(
            200, json={"choices": [{"message": {"content": ["parts"]}}]}
        ),
    ],
)
async def test_an_answer_that_holds_no_summary_is_refused(
    provider: Provider, spent: Spent, response: httpx.Response
) -> None:
    provider.answers.append(response)

    with pytest.raises(Refusal):
        await _ask(video(), spent)


# --- a 429 -----------------------------------------------------------------


async def test_a_429_gives_the_rate_limit(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(429, "1302"))

    with pytest.raises(RateLimited, match="429.*would not take") as caught:
        await _ask(video(), spent)

    assert caught.value.retry_after is None


async def test_a_retry_after_of_seconds_names_the_moment(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(429, "1302", **{"Retry-After": "7200"}))

    with pytest.raises(RateLimited) as caught:
        await _ask(video(), spent)

    assert caught.value.retry_after == NOW + timedelta(hours=2)


async def test_a_retry_after_of_a_date_names_the_moment(
    provider: Provider, spent: Spent
) -> None:
    moment = NOW + timedelta(hours=3)
    provider.answers.append(
        refused(
            429,
            "1302",
            **{"Retry-After": format_datetime(moment, usegmt=True)},
        )
    )

    with pytest.raises(RateLimited) as caught:
        await _ask(video(), spent)

    assert caught.value.retry_after == moment


async def test_a_retry_after_that_is_no_moment_names_none(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(429, "1302", **{"Retry-After": "a while"}))

    with pytest.raises(RateLimited) as caught:
        await _ask(video(), spent)

    assert caught.value.retry_after is None


# --- a halt ----------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refused_key_or_a_forbidden_one_halts(
    provider: Provider, spent: Spent, status: int
) -> None:
    provider.answers.append(refused(status))

    with pytest.raises(Halt, match=f"the provider answered {status}"):
        await _ask(video(), spent)


@pytest.mark.parametrize("code", ["1313", 1113])
async def test_a_429_of_a_halting_code_halts(
    provider: Provider, spent: Spent, code: str | int
) -> None:
    provider.answers.append(refused(429, code))

    with pytest.raises(Halt, match=f"429.*code {code}"):
        await _ask(video(), spent)


async def test_a_429_of_another_code_does_not_halt(
    provider: Provider, spent: Spent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the codes configured halt: the code Z.AI names an overload by
    is waited out like any other cap."""
    monkeypatch.setattr(settings, "youtube_summaries_halting_codes", "1113")
    provider.answers.append(refused(429, "1305"))

    with pytest.raises(RateLimited):
        await _ask(video(), spent)


# --- a refusal -------------------------------------------------------------


async def test_a_400_is_refused_with_the_provider_s_message(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(400))

    with pytest.raises(Refusal, match="400.*would not take") as caught:
        await _ask(video(), spent)

    assert caught.value.reason == str(caught.value)


@pytest.mark.parametrize("status", [307, 404, 413, 422])
async def test_any_other_refusal_of_the_request_refuses_the_video(
    provider: Provider, spent: Spent, status: int
) -> None:
    """A status the spec does not name is a request this provider will not
    take, as a 400 is."""
    provider.answers.append(refused(status))

    with pytest.raises(Refusal, match=f"the provider answered {status}"):
        await _ask(video(), spent)


async def test_a_message_that_echoes_the_key_is_given_without_it(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(
        httpx.Response(
            400,
            json={"error": {"message": f"The key {KEY} is not known here."}},
        )
    )

    with pytest.raises(Refusal) as caught:
        await _ask(video(), spent)

    assert KEY not in str(caught.value)
    assert "[key]" in str(caught.value)


async def test_what_the_provider_said_is_cut_to_what_is_kept(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(
        httpx.Response(500, text="x" * (summaries.ERROR_CHARS + 50))
    )

    with pytest.raises(Failure) as caught:
        await _ask(video(), spent)

    assert len(str(caught.value)) < summaries.ERROR_CHARS + 40


# --- a failure -------------------------------------------------------------


@pytest.mark.parametrize("status", [500, 502, 503, 408])
async def test_a_provider_s_own_failure_fails_the_route(
    provider: Provider, spent: Spent, status: int
) -> None:
    provider.answers.append(refused(status))

    with pytest.raises(Failure, match=f"the provider answered {status}"):
        await _ask(video(), spent)


@pytest.mark.parametrize(
    "error",
    [
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("Cannot connect to provider.invalid"),
    ],
)
async def test_a_timeout_and_a_connection_that_fails_fail_the_route(
    provider: Provider, spent: Spent, error: Exception
) -> None:
    provider.answers.append(error)

    with pytest.raises(Failure, match="the request failed"):
        await _ask(video(), spent)


async def test_every_answer_is_one_request_and_nothing_more(
    provider: Provider, spent: Spent
) -> None:
    """Of a video the pass makes one request, whatever comes back."""
    for answer in (refused(429), refused(401), refused(400), refused(500)):
        provider.answers = [answer]
        with pytest.raises(SummariesError):
            await _ask(video(), spent)

    assert len(provider.requests) == 4
    assert spent.requests == 4
