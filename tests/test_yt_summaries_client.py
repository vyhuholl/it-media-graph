"""The summaries client, over a mock transport.

The provider is never reached: a transport written for the tests answers
each request as the test says. What is under test is what leaves and how
what comes back is read — the body of a request, and each answer once,
or asked again after an overload.
"""

import logging
from datetime import timedelta
from email.utils import format_datetime
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from yt_summaries_fakes import (
    KEY,
    MODEL,
    NOW,
    RUSSIAN,
    Pace,
    Provider,
    answered,
    in_two,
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
    video_: Video, spent: Spent, pace: Pace | None = None
) -> Answer:
    """The video asked for under a clock that stands still and a sleep
    that only counts."""
    pace = pace or Pace()
    async with client() as asked:
        return await ask(
            asked, video_, settings, spent, clock=pace.clock, sleep=pace.sleep
        )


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
    """A Russian track's request is the one there was: its summary alone,
    in Russian, with the one text's room to answer."""
    provider.answers.append(answered("Выдуманная аннотация."))

    answer = await _ask(video(YtSubtitleLang.RU), spent)

    system = _sent(provider)[0]["messages"][0]["content"]
    assert "Russian" in system
    assert "---" not in system
    assert _sent(provider)[0]["max_tokens"] == 480
    assert answer.text == "Выдуманная аннотация."
    assert answer.text_ru is None


async def test_a_russian_track_s_answer_is_never_parted(
    provider: Provider, spent: Spent
) -> None:
    """A line holding the divider in a Russian summary is the summary's:
    only an English track's answer is read as two texts."""
    text = "Первая аннотация.\n---\nВторая, того же видео."
    provider.answers.append(answered(text))

    answer = await _ask(video(YtSubtitleLang.RU), spent)

    assert answer == Answer(text=text, input_tokens=400, output_tokens=60)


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
    # Two texts' room: an answer cut off by its limit refuses the video,
    # and the longest answer to one text comes near what one text's allows.
    assert sent["max_tokens"] == 960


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


# --- an English track's two texts ------------------------------------------


async def test_an_english_track_is_asked_for_the_summary_and_its_russian(
    provider: Provider, spent: Spent
) -> None:
    """What the request asks of an English track: the summary, a line
    holding the divider alone, and the same in Russian, each within the
    word limit — in one request."""
    provider.answers.append(answered())

    await _ask(video(), spent)

    system = _sent(provider)[0]["messages"][0]["content"]
    assert (
        "three to five connected sentences in English, of at most 120 words; "
        "then a line holding only ---; then the same in three to five "
        "connected sentences in Russian, of at most 120 words"
    ) in system
    assert len(provider.requests) == 1


async def test_an_answer_in_two_texts_gives_the_summary_and_its_russian(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(answered())

    answer = await _ask(video(), spent)

    assert answer == Answer(
        text="An invented summary.",
        input_tokens=400,
        output_tokens=60,
        text_ru=RUSSIAN,
    )


async def test_an_answer_in_english_alone_with_no_divider_is_the_summary_alone(
    provider: Provider, spent: Spent
) -> None:
    """One text, and no divider to part it by: stored as the summary,
    refused for nothing."""
    provider.answers.append(answered("An invented summary."))

    answer = await _ask(video(), spent)

    assert answer == Answer(
        text="An invented summary.", input_tokens=400, output_tokens=60
    )


async def test_english_paragraphs_before_the_russian_keep_their_place(
    provider: Provider, spent: Spent
) -> None:
    """The blank line that parts the languages is found past the English
    text's own: every English paragraph stays in the summary, as written."""
    provider.answers.append(
        answered(f"An invented summary.\n\nMore of it.\n\n{RUSSIAN}")
    )

    answer = await _ask(video(), spent)

    assert answer == Answer(
        text="An invented summary.\n\nMore of it.",
        input_tokens=400,
        output_tokens=60,
        text_ru=RUSSIAN,
    )


async def test_an_english_summary_naming_a_thing_in_cyrillic_is_not_parted(
    provider: Provider, spent: Spent
) -> None:
    """A Cyrillic name in an English paragraph is no Russian text: the
    answer is the summary, whole."""
    text = "An invented summary about Яндекс.\n\nMore of it."
    provider.answers.append(answered(text))

    answer = await _ask(video(), spent)

    assert answer == Answer(text=text, input_tokens=400, output_tokens=60)


async def test_an_answer_written_in_russian_alone_is_not_parted(
    provider: Provider, spent: Spent
) -> None:
    """No English before the blank line, so no two texts to part: stored
    as it came, as every answer was."""
    text = f"{RUSSIAN}\n\nЕщё одно предложение."
    provider.answers.append(answered(text))

    answer = await _ask(video(), spent)

    assert answer == Answer(text=text, input_tokens=400, output_tokens=60)


async def test_dividers_around_the_texts_are_no_piece(
    provider: Provider, spent: Spent
) -> None:
    """The empty pieces are dropped: a rule above the first text and one
    under the last are no piece."""
    provider.answers.append(answered(f"---\n{in_two('An invented summary.')}"))

    answer = await _ask(video(), spent)

    assert answer == Answer(
        text="An invented summary.",
        input_tokens=400,
        output_tokens=60,
        text_ru=RUSSIAN,
    )


async def test_a_divider_inside_a_text_gives_the_summary_and_no_russian(
    provider: Provider, spent: Spent
) -> None:
    """Three or more pieces: an answer that cannot be parted. The first is
    the summary, as it was written, and the English side pays for nothing."""
    text = in_two("An invented summary.") + "\n---\nAnd a third piece."
    provider.answers.append(answered(text))

    answer = await _ask(video(), spent)

    assert answer == Answer(
        text="An invented summary.", input_tokens=400, output_tokens=60
    )


async def test_a_russian_text_past_the_limit_is_left_out(
    provider: Provider, spent: Spent
) -> None:
    """Too long to be the text that was asked for: not stored, and the
    video is not refused for it."""
    provider.answers.append(
        answered(in_two("An invented summary.", " ".join(["слово"] * 400)))
    )

    answer = await _ask(video(), spent)

    assert answer == Answer(
        text="An invented summary.", input_tokens=400, output_tokens=60
    )


async def test_an_english_summary_past_the_limit_refuses_beside_a_russian(
    provider: Provider, spent: Spent
) -> None:
    """The English text keeps its rule whoever came with it."""
    provider.answers.append(answered(in_two(" ".join(["word"] * 400))))

    with pytest.raises(Refusal, match="400 words.*limit of 120"):
        await _ask(video(), spent)


# --- a 429 -----------------------------------------------------------------


async def test_a_429_gives_the_rate_limit(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(429, "1302"))

    with pytest.raises(RateLimited, match="429.*would not take") as caught:
        await _ask(video(), spent)

    # A cap: the run ends, and nothing is read on past it.
    assert (caught.value.retry_after, caught.value.outlasted) == (None, False)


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


# --- an overload -----------------------------------------------------------


async def test_an_overload_that_clears_gives_the_answer_after_a_pause(
    provider: Provider, spent: Spent
) -> None:
    """An overload is a moment, which a short wait mends: the same request
    again twenty seconds later, and each try a request."""
    provider.answers += [
        refused(429, "1305"),
        answered("An invented summary."),
    ]
    pace = Pace()

    answer = await _ask(video(), spent, pace)

    assert answer == Answer(
        text="An invented summary.", input_tokens=400, output_tokens=60
    )
    assert len(provider.requests) == spent.requests == 2
    assert pace.slept == [20.0]
    assert provider.sent()[1] == provider.sent()[0]


async def test_an_overload_that_stays_raises_rate_limited_after_nine_pauses(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(429, "1305"))
    pace = Pace()

    with pytest.raises(RateLimited, match="429.*code 1305") as caught:
        await _ask(video(), spent, pace)

    # Outlasted, with no moment named: the pass reads on past the video.
    assert (caught.value.retry_after, caught.value.outlasted) == (None, True)
    assert len(provider.requests) == spent.requests == 10
    assert pace.slept == [20.0] * 9


async def test_a_retry_after_on_the_last_try_names_the_moment_and_is_no_outlasting(
    provider: Provider, spent: Spent
) -> None:
    """Nine askings-again refused, and the tenth answer naming forty
    seconds: a moment is named, so the provider asked to be waited, and
    the video is not left for the run to read on past."""
    provider.answers += [refused(429, "1305")] * 9 + [
        refused(429, "1305", **{"Retry-After": "40"})
    ]
    pace = Pace()

    with pytest.raises(RateLimited, match="code 1305") as caught:
        await _ask(video(), spent, pace)

    assert caught.value.retry_after == NOW + timedelta(seconds=40)
    assert caught.value.outlasted is False
    assert len(provider.requests) == 10
    assert pace.slept == [20.0] * 9


@pytest.mark.parametrize("seconds", [40, 180])
async def test_a_retry_after_inside_the_retries_is_waited_in_its_place(
    provider: Provider, spent: Spent, seconds: int
) -> None:
    """Later than the pause, and no later than the pauses together: 180
    seconds at the nine retries of the default."""
    provider.answers += [
        refused(429, "1305", **{"Retry-After": str(seconds)}),
        answered(),
    ]
    pace = Pace()

    await _ask(video(), spent, pace)

    assert pace.slept == [float(seconds)]


async def test_a_retry_after_beyond_the_retries_ends_the_asking_at_once(
    provider: Provider, spent: Spent
) -> None:
    """Five minutes is a cap's by another name: the run ends, and waits
    until the moment it names."""
    provider.answers.append(refused(429, "1305", **{"Retry-After": "300"}))
    pace = Pace()

    with pytest.raises(RateLimited) as caught:
        await _ask(video(), spent, pace)

    assert caught.value.retry_after == NOW + timedelta(minutes=5)
    assert caught.value.outlasted is False
    assert pace.slept == []
    assert len(provider.requests) == 1


@pytest.mark.parametrize("retries", [0, 1, 2])
async def test_an_overload_is_asked_again_as_many_times_as_configured(
    provider: Provider,
    spent: Spent,
    monkeypatch: pytest.MonkeyPatch,
    retries: int,
) -> None:
    monkeypatch.setattr(
        settings, "youtube_summaries_overload_retries", retries
    )
    provider.answers.append(refused(429, "1305"))
    pace = Pace()

    with pytest.raises(RateLimited, match="code 1305"):
        await _ask(video(), spent, pace)

    assert len(provider.requests) == retries + 1
    assert pace.slept == [20.0] * retries


async def test_a_429_whose_body_names_no_code_is_not_asked_again(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(429))
    pace = Pace()

    with pytest.raises(RateLimited) as caught:
        await _ask(video(), spent, pace)

    assert "code" not in str(caught.value)
    assert len(provider.requests) == 1
    assert pace.slept == []


async def test_a_code_in_both_lists_halts(
    provider: Provider, spent: Spent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The halting codes are read first."""
    monkeypatch.setattr(settings, "youtube_summaries_halting_codes", "1305")
    provider.answers.append(refused(429, "1305"))
    pace = Pace()

    with pytest.raises(Halt, match="429.*code 1305"):
        await _ask(video(), spent, pace)

    assert len(provider.requests) == 1
    assert pace.slept == []


async def test_an_overload_is_logged_with_its_code_and_its_wait(
    provider: Provider, spent: Spent, caplog: pytest.LogCaptureFixture
) -> None:
    provider.answers += [
        refused(429, "1305", **{"Retry-After": "40"}),
        answered(),
    ]
    pace = Pace()

    with caplog.at_level(logging.INFO, logger="itgraph.yt.summaries"):
        await _ask(video(), spent, pace)

    line = [record.getMessage() for record in caplog.records]
    assert len(line) == 1
    assert "1305" in line[0] and "40 seconds" in line[0]
    assert KEY not in line[0]


async def test_a_code_that_echoes_the_key_is_given_without_it(
    provider: Provider, spent: Spent
) -> None:
    provider.answers.append(refused(429, KEY))
    pace = Pace()

    with pytest.raises(RateLimited) as caught:
        await _ask(video(), spent, pace)

    assert KEY not in str(caught.value)
    assert "(code [key])" in str(caught.value)


# --- a halt ----------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
async def test_a_refused_key_or_a_forbidden_one_halts(
    provider: Provider, spent: Spent, status: int
) -> None:
    provider.answers.append(refused(status))

    with pytest.raises(Halt, match=f"the provider answered {status}"):
        await _ask(video(), spent)


@pytest.mark.parametrize(
    "code", ["1309", "1311", 1313, "1314", "1315", "1113"]
)
async def test_a_429_of_a_halting_code_halts(
    provider: Provider, spent: Spent, code: str | int
) -> None:
    provider.answers.append(refused(429, code))

    with pytest.raises(Halt, match=f"429.*code {code}"):
        await _ask(video(), spent)


async def test_a_429_of_another_code_does_not_halt(
    provider: Provider, spent: Spent
) -> None:
    """A code in neither list is a cap's, as a limit on requests is: the
    run is not halted, and the video is not asked again inside it."""
    provider.answers.append(refused(429, "1302"))
    pace = Pace()

    with pytest.raises(RateLimited, match="429.*code 1302"):
        await _ask(video(), spent, pace)

    assert len(provider.requests) == 1
    assert pace.slept == []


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
    """A 5xx is asked again first; a 408 is not."""
    provider.answers.append(refused(status))

    with pytest.raises(Failure, match=f"the provider answered {status}"):
        await _ask(video(), spent)

    assert len(provider.requests) == (3 if status >= 500 else 1)


async def test_a_5xx_that_clears_gives_the_answer_after_a_pause(
    provider: Provider,
    spent: Spent,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The provider's own failure is a moment too: the same request again
    twenty seconds later, each try a request, the try logged by its status
    alone."""
    provider.answers += [refused(500), answered("An invented summary.")]
    pace = Pace()

    with caplog.at_level(logging.INFO, logger="itgraph.yt.summaries"):
        answer = await _ask(video(), spent, pace)

    assert answer == Answer(
        text="An invented summary.", input_tokens=400, output_tokens=60
    )
    assert len(provider.requests) == spent.requests == 2
    assert pace.slept == [20.0]
    assert provider.sent()[1] == provider.sent()[0]
    line = [record.getMessage() for record in caplog.records]
    assert len(line) == 1
    assert "answered 500; asking again in 20 seconds" in line[0]
    assert "would not take" not in line[0]


@pytest.mark.parametrize("retries", [0, 1, 2])
async def test_a_5xx_that_stays_fails_the_route_after_its_tries(
    provider: Provider,
    spent: Spent,
    monkeypatch: pytest.MonkeyPatch,
    retries: int,
) -> None:
    monkeypatch.setattr(settings, "youtube_summaries_failure_retries", retries)
    provider.answers.append(refused(500))
    pace = Pace()

    with pytest.raises(Failure, match="the provider answered 500"):
        await _ask(video(), spent, pace)

    assert len(provider.requests) == spent.requests == retries + 1
    assert pace.slept == [20.0] * retries


async def test_a_5xx_and_an_overload_are_each_asked_again(
    provider: Provider, spent: Spent
) -> None:
    """Two counts of their own: one does not spend the other's tries."""
    provider.answers += [refused(500), refused(429, "1305"), answered()]
    pace = Pace()

    await _ask(video(), spent, pace)

    assert len(provider.requests) == 3
    assert pace.slept == [20.0, 20.0]


async def test_a_5xx_past_its_own_tries_fails_the_route(
    provider: Provider, spent: Spent, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The overload's tries left carry no 5xx."""
    monkeypatch.setattr(settings, "youtube_summaries_failure_retries", 1)
    provider.answers += [refused(500), refused(429, "1305"), refused(500)]
    pace = Pace()

    with pytest.raises(Failure, match="the provider answered 500"):
        await _ask(video(), spent, pace)

    assert len(provider.requests) == 3
    assert pace.slept == [20.0, 20.0]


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
    """Not asked again: the request may have been answered and paid for."""
    provider.answers.append(error)

    with pytest.raises(Failure, match="the request failed"):
        await _ask(video(), spent)

    assert len(provider.requests) == 1


async def test_every_answer_is_one_request_and_nothing_more(
    provider: Provider, spent: Spent
) -> None:
    """Of a video one request is made for every answer but an overload and
    a 5xx, whatever comes back."""
    for answer in (refused(429), refused(401), refused(400)):
        provider.answers = [answer]
        with pytest.raises(SummariesError):
            await _ask(video(), spent)

    assert len(provider.requests) == 3
    assert spent.requests == 3
