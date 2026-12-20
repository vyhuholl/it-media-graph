"""A stand-in for the summaries' provider, and the settings it is asked under.

The provider is never reached: ``Provider`` answers each request as the
test says, over httpx's mock transport, through the real client that
``yt.summaries.client`` builds — so what leaves is what leaves in
production, down to the headers. The key is spelled out in words: no
real provider's key looks like it.
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from itgraph.config import Settings, settings
from itgraph.yt import summaries

NOW = datetime(2026, 12, 6, 12, 27, tzinfo=UTC)
KEY = "fake-summaries-key"
MODEL = "fake-summarizer"

USAGE = {"prompt_tokens": 400, "completion_tokens": 60}
# No test means to ask this often: past it, a try that never runs out
# fails the test instead of hanging it.
ASKINGS = 50


class Provider:
    """Stands where ``client`` finds the provider.

    ``answers`` are given to the requests in order, one each; a request
    past the last gets the last again, until ``ASKINGS``. ``requests``
    holds what arrived, and ``built`` what ``client`` asked
    ``httpx.AsyncClient`` for. ``takes`` is called as each answer is
    given: a test sets it to move the pass's clock by what the answer
    took.
    """

    def __init__(self) -> None:
        self.answers: list[httpx.Response | BaseException] = []
        self.requests: list[httpx.Request] = []
        self.built: list[dict[str, Any]] = []
        self.takes: Callable[[], None] = lambda: None

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if len(self.requests) > ASKINGS:
            raise AssertionError(
                f"asked {len(self.requests)} times: a try that never runs out"
            )
        answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
        self.takes()
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def sent(self) -> list[dict[str, Any]]:
        """The bodies of the requests that arrived, as the provider read them."""
        return [json.loads(request.content) for request in self.requests]


# The same in Russian, as a provider that follows the instruction answers
# an English track: the English summary, a line holding the divider alone,
# then this.
RUSSIAN = "Выдуманная аннотация."


def in_two(english: str, russian: str = RUSSIAN) -> str:
    """An answer to an English track as the instruction asks for it: the
    English summary, the divider, the Russian text that says the same."""
    return f"{english}\n---\n{russian}"


def answered(
    text: str = in_two("An invented summary."),
    *,
    finish: str = "stop",
    usage: dict[str, int] | None = USAGE,
) -> httpx.Response:
    """A summary as a chat completion answers one: an English track's in
    two texts, and whatever text a test names otherwise."""
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {"role": "assistant", "content": text},
                    "finish_reason": finish,
                }
            ],
            "usage": usage,
        },
    )


def refused(
    status: int, code: str | int | None = None, **headers: str
) -> httpx.Response:
    """An error as a provider answers one: a code where it has one."""
    error: dict[str, Any] = {
        "message": "The provider would not take the request."
    }
    if code is not None:
        error["code"] = code
    return httpx.Response(status, json={"error": error}, headers=headers)


def configure(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """A provider configured and every ceiling where its default puts it."""
    for name, value in (
        ("youtube_summaries_api_key", SecretStr(KEY)),
        ("youtube_summaries_base_url", "https://provider.invalid/v1"),
        ("youtube_summaries_model", MODEL),
        ("youtube_summaries_request_extra", {}),
        ("youtube_summaries_max_words", 120),
        ("youtube_summaries_max_chars", 600_000),
        ("youtube_summaries_run_videos", 150),
        ("youtube_summaries_run_minutes", 40),
        ("youtube_summaries_daily_videos", 0),
        ("youtube_summaries_monthly_tokens", 0),
        ("youtube_summaries_gap_seconds", 1.0),
        ("youtube_summaries_retry_minutes", 30),
        ("youtube_summaries_overload_codes", "1305"),
        ("youtube_summaries_overload_retries", 9),
        ("youtube_summaries_overload_seconds", 20.0),
        ("youtube_summaries_failure_retries", 2),
        ("youtube_summaries_halting_codes", "1113,1309,1311,1313,1314,1315"),
        ("youtube_summaries_backfill_enabled", False),
        ("youtube_watch_horizon_days", 29.0),
    ):
        monkeypatch.setattr(settings, name, value)
    return settings


def use_provider(monkeypatch: pytest.MonkeyPatch) -> Provider:
    """Configure the provider, and stand where its address is: the real
    client, built as ``client`` builds it, over the transport."""
    configure(monkeypatch)
    fake = Provider()
    real = httpx.AsyncClient

    def build(**kwargs: Any) -> httpx.AsyncClient:
        fake.built.append(kwargs)
        return real(transport=httpx.MockTransport(fake.answer), **kwargs)

    monkeypatch.setattr(summaries.httpx, "AsyncClient", build)
    return fake


class Pace:
    """A clock that stands still until moved, and a sleep that only counts."""

    def __init__(self, now: datetime = NOW) -> None:
        self.now = now
        self.slept: list[float] = []

    def move(self, seconds: float) -> None:
        """Move the clock forward by ``seconds``: what an answer took."""
        self.now += timedelta(seconds=seconds)

    def clock(self) -> datetime:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


def standing(now: datetime = NOW) -> Callable[[], datetime]:
    return lambda: now
