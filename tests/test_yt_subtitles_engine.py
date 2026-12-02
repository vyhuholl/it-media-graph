"""The subtitles' engine seam.

What the engine is given, what its errors mean, which tracks are kept,
and a track's request of the project's own. The engine itself is never
run: a fake stands where ``build_engine`` puts the real one, and answers
only what the pass asks of it. No subtitle here is real — the fixtures
are written for the tests.
"""

import json
import logging
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self

import httpx
import pytest
from conftest import FIXTURES
from pydantic import SecretStr
from yt_dlp.extractor.common import ExtractorError
from yt_dlp.networking.exceptions import HTTPError, TransportError
from yt_dlp.utils import DownloadError

from itgraph.config import ProxyType, settings
from itgraph.db.models import YtLang, YtSubtitleKind, YtSubtitleLang
from itgraph.yt import subtitles

# Spelled out, on the same footing as the api hash in the other tests.
PASSWORD = "test-proxy-password"
PROXY = f"socks5h://collector:{PASSWORD}@proxy.invalid:1080"
VIDEO = "fakevideo00"
AGENT = "invented-agent/1.0"
# The same invented lines under the two roots a track comes with:
# `timedtext`, the answer to an address asked bare on a probe, and
# `transcript`, the answer to the engine's `visionos` address in
# production on 2026-11-29.
TRACK_FORMS = [
    pytest.param(FIXTURES / "subtitles_track.xml", id="timedtext"),
    pytest.param(FIXTURES / "subtitles_track_transcript.xml", id="transcript"),
]

KEPT = subtitles.Kept(
    lang=YtSubtitleLang.EN,
    kind=YtSubtitleKind.ASR,
    language="en",
    url=(
        "https://www.youtube.com/api/timedtext?v=fakevideo00&lang=en"
        "&kind=asr&caps=asr&xoaf=5&xowf=1"
    ),
    user_agent=AGENT,
)


@pytest.fixture
def route(monkeypatch: pytest.MonkeyPatch) -> None:
    """A proxy configured the way the role configures the subtitles'."""
    monkeypatch.setattr(settings, "proxy_type", ProxyType.SOCKS5)
    monkeypatch.setattr(settings, "proxy_host", "proxy.invalid")
    monkeypatch.setattr(settings, "proxy_port", 1080)
    monkeypatch.setattr(settings, "proxy_username", "collector")
    monkeypatch.setattr(settings, "proxy_password", SecretStr(PASSWORD))
    monkeypatch.setattr(settings, "youtube_subtitles_gap_seconds", 3.0)


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body
        self.status = 200

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            data, self._body = self._body, b""
            return data
        data, self._body = self._body[:size], self._body[size:]
        return data

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None


class FakeDirector:
    def __init__(self, body: bytes = b"<html/>") -> None:
        self.body = body
        self.requests: list[Any] = []

    def send(self, request: Any) -> FakeResponse:
        self.requests.append(request)
        return FakeResponse(self.body)


class FakeEngine:
    """Stands where ``build_engine`` puts the real one.

    ``_info`` is what it answers, ``_error`` what it raises, ``_say`` what
    it hands its logger.
    """

    def __init__(self, params: dict[str, Any]) -> None:
        self.params = params
        self._request_director = FakeDirector()
        self.asked: list[str] = []

    def extract_info(
        self, url: str, *, download: bool, process: bool
    ) -> dict[str, Any]:
        assert download is False and process is True
        self.asked.append(url)
        if self.params.get("_say") is not None:
            self.params["_say"](self.params["logger"])
        if self.params.get("_error") is not None:
            raise self.params["_error"]
        return self.params.get("_info")


def _wrapped(cause: BaseException, message: str) -> DownloadError:
    """The engine's wrapper around what went wrong, as it raises it."""
    return DownloadError(message, (type(cause), cause, None))


class _Answer:
    """What the engine's HTTP error reads of a response."""

    def __init__(self, status: int) -> None:
        self.status = status
        self.reason = "Invented"

    def close(self) -> None:
        return None


def _track(
    language: str,
    kind: YtSubtitleKind = YtSubtitleKind.ASR,
    **query: str,
) -> subtitles.Track:
    tail = "".join(f"&{key}={value}" for key, value in query.items())
    return subtitles.Track(
        language=language,
        kind=kind,
        url=f"https://www.youtube.com/api/timedtext?v=fakevideo00&fmt=json3{tail}",
        user_agent="invented-agent/1.0",
    )


# --- what the engine is given ------------------------------------------------


def test_the_engine_is_given_only_what_a_subtitle_needs(
    route: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: dict[str, Any] = {}

    class Engine(FakeEngine):
        def __init__(self, params: dict[str, Any]) -> None:
            super().__init__(params)
            given.update(params)

    monkeypatch.setattr(subtitles.yt_dlp, "YoutubeDL", Engine)

    subtitles.build_engine(logging.getLogger("test"), subtitles.Spent())

    assert given["proxy"] == PROXY
    assert given["skip_download"] is True
    # Neither write flag: the result is an address list, and nothing is written.
    assert "writesubtitles" not in given
    assert "writeautomaticsub" not in given
    # A failed request is not made again, by the pass or on its behalf.
    for name in (
        "retries",
        "fragment_retries",
        "extractor_retries",
        "file_access_retries",
    ):
        assert given[name] == 0
    assert given["extractor_args"] == {
        "youtube": {
            "player_skip": ["js"],
            "skip": ["hls", "dash", "translated_subs"],
        }
    }
    assert given["cachedir"] is False
    assert given["sleep_interval_requests"] == 3.0
    assert given["quiet"] is True
    assert given["no_warnings"] is True
    assert given["noplaylist"] is True
    assert PASSWORD not in repr(given["logger"])


def test_nothing_is_built_where_no_proxy_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The site is never reached from the host's own address."""
    monkeypatch.setattr(settings, "proxy_host", None)
    with pytest.raises(subtitles.NoRoute, match="PROXY_HOST"):
        subtitles.build_engine(logging.getLogger("test"), subtitles.Spent())


def test_the_proxy_is_one_url_with_its_credentials(route: None) -> None:
    assert subtitles.proxy_url() == PROXY


def test_a_proxy_without_credentials_and_an_http_one(
    route: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "proxy_username", None)
    monkeypatch.setattr(settings, "proxy_password", None)
    assert subtitles.proxy_url() == "socks5h://proxy.invalid:1080"

    monkeypatch.setattr(settings, "proxy_type", ProxyType.HTTP)
    assert subtitles.proxy_url() == "http://proxy.invalid:1080"


def test_a_client_without_a_route_has_no_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "proxy_host", None)
    monkeypatch.setattr(settings, "proxy_port", None)
    assert subtitles.proxy_url() is None


# --- what an error from the engine is ----------------------------------------


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (
            _wrapped(
                ExtractorError(
                    f"{VIDEO}: {subtitles.BOT_CHECK}. This may be a bot",
                    expected=True,
                ),
                f"ERROR: [youtube] {VIDEO}: {subtitles.BOT_CHECK}",
            ),
            subtitles.BotCheck,
        ),
        (
            _wrapped(
                ExtractorError(
                    "All player responses are invalid. "
                    "Your IP is likely being blocked by Youtube",
                    expected=True,
                ),
                "ERROR: [youtube] all invalid",
            ),
            subtitles.BotCheck,
        ),
        (
            _wrapped(HTTPError(_Answer(429)), "unable to download: anything"),
            subtitles.BotCheck,
        ),
        (
            _wrapped(HTTPError(_Answer(403)), "unable to download: a text"),
            subtitles.BotCheck,
        ),
        (
            DownloadError(
                "ERROR: [youtube] x: Unable to download API page: "
                "HTTP Error 429: Too Many Requests"
            ),
            subtitles.BotCheck,
        ),
        (
            _wrapped(
                ExtractorError(
                    f"{VIDEO}: Private video. Sign in if you've been granted "
                    "access to this video",
                    expected=True,
                ),
                "ERROR: [youtube] private",
            ),
            subtitles.Refusal,
        ),
        (_wrapped(HTTPError(_Answer(500)), "server error"), subtitles.Failure),
        (_wrapped(HTTPError(_Answer(404)), "not found"), subtitles.Failure),
        (
            _wrapped(
                TransportError("Cannot connect to proxy proxy.invalid:1080"),
                "unable to download webpage",
            ),
            subtitles.Failure,
        ),
        (
            _wrapped(
                ExtractorError("KeyError: 'captions'", expected=False),
                "a parse failure",
            ),
            subtitles.Failure,
        ),
        (RuntimeError("anything else"), subtitles.Failure),
    ],
)
def test_what_an_error_from_the_engine_is(
    error: BaseException, expected: type[subtitles.SubtitlesError]
) -> None:
    assert isinstance(subtitles.classify(error, VIDEO), expected)


def test_a_refusal_keeps_youtube_s_reason_and_only_that_much() -> None:
    error = _wrapped(
        ExtractorError(
            f"{VIDEO}: The uploader has not made this video available in "
            "your country",
            expected=True,
        ),
        "ERROR: wrapped",
    )

    refusal = subtitles.classify(error, VIDEO)

    assert isinstance(refusal, subtitles.Refusal)
    assert (
        refusal.reason
        == "The uploader has not made this video available in your country"
    )


def test_a_long_reason_is_cut() -> None:
    error = _wrapped(
        ExtractorError(f"{VIDEO}: " + "x" * 500, expected=True), "wrapped"
    )
    refusal = subtitles.classify(error, VIDEO)
    assert isinstance(refusal, subtitles.Refusal)
    assert len(refusal.reason) == subtitles.REASON_CHARS


# --- which track is kept -----------------------------------------------------


def _info(**containers: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    return {"http_headers": {"User-Agent": "invented-agent/1.0"}, **containers}


def _listing(
    *tracks: subtitles.Track, original: Collection[str] = ()
) -> subtitles.Listing:
    return subtitles.Listing(tracks=tracks, original=original)


def _dubs() -> dict[str, Any]:
    """A dubbed video's result, shaped as a probe printed one on 2026-12-02.

    Written for the tests: every id and address is invented. YouTube
    lists the Arabic dub's track first; the engine keys the languages
    alphabetically, so under `en` come the translations made from the
    Arabic track and only then the English track's own address.
    """
    return json.loads((FIXTURES / "subtitles_listing_dubs.json").read_text())


REPLAY = {
    "url": f"https://www.youtube.com/watch?v={VIDEO}&bpctr=9999999999&has_verified=1",
    "video_id": VIDEO,
    "ext": "json",
    "protocol": "youtube_live_chat_replay",
}
DUB = {"variant": "timing-optimized"}
ORIGINAL = {"variant": "gemini"}


@dataclass(frozen=True)
class Of:
    """A track of the listing, kept as the kind given."""

    index: int
    kind: YtSubtitleKind


@dataclass(frozen=True)
class Translation:
    """YouTube's translation of the track of the listing at the index."""

    index: int


def _expected(
    tracks: list[subtitles.Track], wanted: Of | Translation | None
) -> subtitles.Kept | None:
    """What ``keep`` is to have made of ``wanted``, built from the listing
    itself: the track's own address — and for a translation, that address
    with ``tlang=en`` after everything else on it."""
    if wanted is None:
        return None
    if isinstance(wanted, Translation):
        return subtitles.Kept(
            lang=YtSubtitleLang.EN,
            kind=YtSubtitleKind.TRANSLATION,
            language="en",
            url=tracks[wanted.index].url + "&tlang=en",
            user_agent=AGENT,
        )
    track = tracks[wanted.index]
    return subtitles.Kept(
        lang=YtSubtitleLang.RU
        if track.language == "ru"
        else YtSubtitleLang.EN,
        kind=wanted.kind,
        language=track.language,
        url=track.url,
        user_agent=AGENT,
    )


def test_the_tracks_a_result_names_by_hand_first_in_the_plain_form() -> None:
    def address(language: str, **query: str) -> dict[str, Any]:
        tail = "".join(f"&{key}={value}" for key, value in query.items())
        return {
            "ext": "json3",
            "url": (
                f"https://www.youtube.com/api/timedtext?v={VIDEO}"
                f"&lang={language}&fmt=json3&xosf=1{tail}"
            ),
        }

    tracks = subtitles.tracks_of(
        _info(
            subtitles={"de": [address("de")], "fr": [address("fr")]},
            # A generated track as the engine lists it: twice, the same
            # address under the language with `-orig` and under it.
            automatic_captions={
                "ru-orig": [address("ru", kind="asr")],
                "ru": [address("ru", kind="asr")],
                "en": [address("ru", tlang="en")],
            },
        )
    )

    assert [(t.language, t.kind) for t in tracks] == [
        ("de", YtSubtitleKind.MANUAL),
        ("fr", YtSubtitleKind.MANUAL),
        ("ru", YtSubtitleKind.ASR),
    ]
    # The translation the engine would make of the Russian track is not
    # a track of the video's own.
    assert all("tlang=" not in t.url for t in tracks)
    assert all("fmt=" not in t.url and "xosf=" not in t.url for t in tracks)
    assert all(t.user_agent == AGENT for t in tracks)


def test_a_result_with_no_tracks() -> None:
    assert subtitles.tracks_of(_info()) == []


def test_a_dubbed_video_s_own_tracks_are_found_however_deep_they_lie() -> None:
    listing = subtitles.extract(FakeEngine({"_info": _dubs()}), VIDEO)

    # A dub before the original, as YouTube lists them; no `-orig` twin,
    # no translation, and no chat replay.
    assert [(t.language, t.kind) for t in listing.tracks] == [
        ("ar", YtSubtitleKind.ASR),
        ("bn", YtSubtitleKind.ASR),
        ("en", YtSubtitleKind.ASR),
    ]
    english = listing.tracks[-1].url
    assert "&lang=en&" in english and "variant=gemini" in english
    assert all(
        "tlang=" not in t.url and "fmt=" not in t.url for t in listing.tracks
    )
    # The formats say which audio is the original's.
    assert listing.original == {"en"}
    # So the pass keeps the video's own English track, not the Arabic one
    # it kept in production from 2026-11-29 to 2026-12-02 — and, the video
    # speaking English, neither a translation nor a Russian track.
    kept = subtitles.keep(listing)
    assert kept.english is not None and kept.english.language == "en"
    assert kept.english.kind is YtSubtitleKind.ASR
    assert kept.russian is None


def test_the_chat_replay_of_a_stream_is_not_a_track() -> None:
    # A former stream with no captions: nothing to ask for.
    assert subtitles.tracks_of(_info(subtitles={"live_chat": [REPLAY]})) == []

    def generated(language: str) -> dict[str, Any]:
        address = {
            "ext": "json3",
            "url": f"https://www.youtube.com/api/timedtext?v={VIDEO}&lang={language}&kind=asr",
        }
        return [address]

    # One with a generated track: the track is kept, the replay is not.
    tracks = subtitles.tracks_of(
        _info(
            subtitles={"live_chat": [REPLAY]},
            automatic_captions={
                "en-orig": generated("en"),
                "en": generated("en"),
            },
        )
    )
    assert [(t.language, t.kind) for t in tracks] == [
        ("en", YtSubtitleKind.ASR)
    ]


def test_the_original_audio_is_read_from_the_formats() -> None:
    def audio(*formats: dict[str, Any]) -> dict[str, Any]:
        return {**_info(), "formats": list(formats)}

    original = subtitles.original_languages

    assert original(_info()) == frozenset()
    # Single audio tracks carry no language, and name nothing.
    assert (
        original(audio({"language": None, "language_preference": -1}))
        == frozenset()
    )
    assert original(
        audio(
            {"language": "ar", "language_preference": -1},
            {"language": "en-US", "language_preference": 10},
        )
    ) == {"en"}
    # Where no track is the original's, the default audio's language is taken.
    assert original(
        audio({"language": "en-GB", "language_preference": 5})
    ) == {"en"}


@pytest.mark.parametrize(
    ("tracks", "original", "channel", "english", "russian"),
    [
        # --- an English track for every video --------------------------------
        # A track by hand and a generated one: the video's own, by hand.
        (
            [_track("en", kind=YtSubtitleKind.MANUAL), _track("en")],
            (),
            None,
            Of(0, YtSubtitleKind.MANUAL),
            None,
        ),
        # A video dubbed into other languages: its own English track, and
        # neither dub.
        (
            [
                _track("ar", **DUB),
                _track("bn", **DUB),
                _track("en", **ORIGINAL),
            ],
            ("en-US",),
            None,
            Of(2, YtSubtitleKind.ASR),
            None,
        ),
        # Where the formats name nothing, YouTube's mark does.
        (
            [_track("ar", **DUB), _track("en", **ORIGINAL)],
            (),
            None,
            Of(1, YtSubtitleKind.ASR),
            None,
        ),
        # The formats win over the mark, each naming one language.
        (
            [_track("ar", **ORIGINAL), _track("en", **DUB)],
            ("en",),
            None,
            Of(1, YtSubtitleKind.ASR),
            None,
        ),
        # A track by hand in English wins over the generated one.
        (
            [
                _track("en", kind=YtSubtitleKind.MANUAL),
                _track("ar", **DUB),
                _track("en", **ORIGINAL),
            ],
            ("en",),
            None,
            Of(0, YtSubtitleKind.MANUAL),
            None,
        ),
        # The formats name a language that is not among the tracks: nothing said.
        (
            [_track("ar"), _track("en")],
            ("de",),
            YtLang.EN,
            Of(1, YtSubtitleKind.ASR),
            None,
        ),
        # --- nothing names the video's: the channel's language ---------------
        # By hand before generated.
        (
            [
                _track("de", kind=YtSubtitleKind.MANUAL),
                _track("ar"),
                _track("en"),
            ],
            (),
            YtLang.EN,
            Of(2, YtSubtitleKind.ASR),
            None,
        ),
        (
            [
                _track("en", kind=YtSubtitleKind.MANUAL),
                _track("ar"),
                _track("en"),
            ],
            (),
            YtLang.EN,
            Of(0, YtSubtitleKind.MANUAL),
            None,
        ),
        # The primary subtag is what matches: the channel's `en` is `en-US`.
        (
            [_track("ar"), _track("en-US")],
            (),
            YtLang.EN,
            Of(1, YtSubtitleKind.ASR),
            None,
        ),
        # In the channel's language, a track needing a token is passed over.
        (
            [
                _track("ar"),
                _track("en", exp="xpv"),
                _track("en-GB", kind=YtSubtitleKind.MANUAL),
            ],
            (),
            YtLang.EN,
            Of(2, YtSubtitleKind.MANUAL),
            None,
        ),
        (
            [
                _track("en", kind=YtSubtitleKind.MANUAL, exp="xpv"),
                _track("en"),
            ],
            (),
            None,
            Of(1, YtSubtitleKind.ASR),
            None,
        ),
        # A video whose only track's address marks a token as required:
        # it is not asked for, nor a translation of it.
        ([_track("en", exp="xpe")], (), None, None, None),
        # A Russian video dubbed into English: the dub's captions, and no
        # translation is asked for; the Russian original beside them.
        (
            [_track("en", **DUB), _track("ru", **ORIGINAL)],
            ("ru",),
            None,
            Of(0, YtSubtitleKind.DUB),
            Of(1, YtSubtitleKind.ASR),
        ),
        # A dub that needs a token: the translation of the Russian track.
        (
            [_track("en", **DUB, exp="xpe"), _track("ru")],
            ("ru",),
            None,
            Translation(1),
            Of(1, YtSubtitleKind.ASR),
        ),
        # A Russian video with no dub: YouTube's translation of its track.
        (
            [_track("ru")],
            ("ru",),
            None,
            Translation(0),
            Of(0, YtSubtitleKind.ASR),
        ),
        # A track in English written by hand: kept, and no translation.
        (
            [_track("en", kind=YtSubtitleKind.MANUAL), _track("ru")],
            ("ru",),
            None,
            Of(0, YtSubtitleKind.MANUAL),
            Of(1, YtSubtitleKind.ASR),
        ),
        # --- the Russian original beside it ----------------------------------
        # By hand in Russian, over the generated one; and the translation
        # is asked of the generated track.
        (
            [_track("ru", kind=YtSubtitleKind.MANUAL), _track("ru", xorb="2")],
            ("ru",),
            None,
            Translation(1),
            Of(0, YtSubtitleKind.MANUAL),
        ),
        # A Russian video on a channel of another language.
        (
            [_track("en", **DUB), _track("ru", **ORIGINAL)],
            ("ru",),
            YtLang.EN,
            Of(0, YtSubtitleKind.DUB),
            Of(1, YtSubtitleKind.ASR),
        ),
        # Russian by the channel's language, where nothing names the original.
        (
            [_track("ru"), _track("en")],
            (),
            YtLang.RU,
            Of(1, YtSubtitleKind.DUB),
            Of(0, YtSubtitleKind.ASR),
        ),
        # An English video on a Russian channel, with a Russian dub: no
        # Russian track, whatever the channel's language.
        (
            [_track("en", **ORIGINAL), _track("ru", **DUB)],
            ("en",),
            YtLang.RU,
            Of(0, YtSubtitleKind.ASR),
            None,
        ),
        # --- nothing in another language is kept -----------------------------
        # No generated track: the track by hand is translated, and not kept.
        (
            [_track("iw", kind=YtSubtitleKind.MANUAL)],
            (),
            None,
            Translation(0),
            None,
        ),
        # A video in Spanish with an English dub: the dub's captions, and
        # not the Spanish track.
        (
            [_track("es", **ORIGINAL), _track("en", **DUB)],
            ("es",),
            None,
            Of(1, YtSubtitleKind.DUB),
            None,
        ),
        # A video with no track at all.
        ([], (), None, None, None),
    ],
)
def test_the_tracks_kept(
    tracks: list[subtitles.Track],
    original: Collection[str],
    channel: YtLang | None,
    english: Of | Translation | None,
    russian: Of | None,
) -> None:
    kept = subtitles.keep(
        _listing(*tracks, original=original), channel_language=channel
    )
    assert (kept.english, kept.russian) == (
        _expected(tracks, english),
        _expected(tracks, russian),
    )


def test_the_english_track_comes_first_when_iterated() -> None:
    kept = subtitles.keep(
        _listing(
            _track("en", **DUB), _track("ru", **ORIGINAL), original=("ru",)
        )
    )
    assert [track.lang for track in kept] == [
        YtSubtitleLang.EN,
        YtSubtitleLang.RU,
    ]


def test_a_translation_s_address_is_the_original_s_own_with_one_parameter_more() -> (
    None
):
    # An address with everything the engine left on it, and nothing of
    # the original changed in the translation's.
    original = _track("iw", kind=YtSubtitleKind.MANUAL, caps="asr", xoaf="5")
    kept = subtitles.keep(_listing(original))
    assert kept.english is not None
    assert kept.english.url == original.url + "&tlang=en"
    assert (kept.english.lang, kept.english.kind, kept.english.language) == (
        YtSubtitleLang.EN,
        YtSubtitleKind.TRANSLATION,
        "en",
    )
    assert kept.english.user_agent == AGENT


@pytest.mark.parametrize(
    ("tracks", "channel", "said"),
    [
        (
            [_track("ar"), _track("bn")],
            YtLang.EN,
            "no track is in the channel's language, en",
        ),
        (
            [_track("ar"), _track("en")],
            YtLang.RU,
            "no track is in the channel's language, ru",
        ),
        (
            [_track("ar"), _track("de")],
            YtLang.OTHER,
            "the channel's language is other",
        ),
        (
            [_track("ar"), _track("de")],
            None,
            "the channel's language is not set",
        ),
    ],
)
def test_where_nothing_names_the_video_s_and_the_channel_cannot(
    tracks: list[subtitles.Track],
    channel: YtLang | None,
    said: str,
) -> None:
    with pytest.raises(subtitles.Failure) as failed:
        subtitles.keep(_listing(*tracks), channel_language=channel)
    # The languages found are named, for the operator to read.
    assert said in str(failed.value)
    assert "ar" in str(failed.value)


# --- the seam ----------------------------------------------------------------


def test_extract_asks_for_the_video_and_classifies_what_comes() -> None:
    spent = subtitles.Spent()
    engine = FakeEngine(
        {"_info": _info(subtitles={"en": [{"url": "https://x"}]})}
    )

    listing = subtitles.extract(engine, VIDEO)

    assert engine.asked == [f"https://www.youtube.com/watch?v={VIDEO}"]
    assert [t.language for t in listing.tracks] == ["en"]
    assert listing.original == frozenset()
    assert spent.requests == 0


def test_extract_classifies_the_engine_s_error() -> None:
    engine = FakeEngine(
        {
            "_error": _wrapped(
                ExtractorError(f"{VIDEO}: off", expected=True), "x"
            )
        }
    )
    with pytest.raises(subtitles.Refusal):
        subtitles.extract(engine, VIDEO)


def test_extract_fails_on_an_answer_it_cannot_read() -> None:
    engine = FakeEngine({"_info": None})
    with pytest.raises(subtitles.Failure, match="nothing to read"):
        subtitles.extract(engine, VIDEO)


def test_what_the_engine_asks_for_and_reads_is_counted() -> None:
    spent = subtitles.Spent()
    director = FakeDirector(b"0123456789")
    subtitles.count_bytes(SimpleNamespace(_request_director=director), spent)

    response = director.send("first")
    response.read()
    director.send("second").read(4)

    assert spent == subtitles.Spent(requests=2, bytes=14)
    # The rest of the answer is still the response's.
    assert response.status == 200


def test_a_count_that_cannot_be_made_fails_before_any_request() -> None:
    with pytest.raises(subtitles.Failure, match="uncounted"):
        subtitles.count_bytes(SimpleNamespace(), subtitles.Spent())


# --- the track's own request -------------------------------------------------


def _client(handler: Any) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.parametrize("fixture", TRACK_FORMS)
async def test_the_track_is_fetched_under_either_root(fixture: Path) -> None:
    seen: dict[str, Any] = {}
    body = fixture.read_bytes()

    def answer(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["user_agent"] = request.headers.get("User-Agent")
        return httpx.Response(200, content=body)

    spent = subtitles.Spent()
    lines = await subtitles.fetch_track(_client(answer), KEPT, spent)

    assert seen["url"] == KEPT.url
    assert seen["user_agent"] == AGENT
    assert lines == [
        subtitles.Line(
            240, 2100, "An invented first line, with an entity: a & b."
        ),
        subtitles.Line(2400, 1505, 'A second, quoted "as is".'),
        subtitles.Line(4900, 0, "A third with no duration."),
    ]
    assert spent == subtitles.Spent(requests=1, bytes=len(body))


@pytest.mark.parametrize("status", [403, 429])
async def test_a_track_refused_is_a_bot_check(status: int) -> None:
    spent = subtitles.Spent()
    with pytest.raises(subtitles.BotCheck):
        await subtitles.fetch_track(
            _client(lambda request: httpx.Response(status)),
            KEPT,
            spent,
        )
    assert spent.requests == 1


@pytest.mark.parametrize("status", [500, 404, 302])
async def test_a_track_answered_anything_else_is_a_failure(
    status: int,
) -> None:
    with pytest.raises(subtitles.Failure, match=str(status)):
        await subtitles.fetch_track(
            _client(lambda request: httpx.Response(status)),
            KEPT,
            subtitles.Spent(),
        )


@pytest.mark.parametrize(
    ("body", "said"),
    [
        (b"", "empty"),
        (b"not a track at all", "not in the form a track comes in"),
        (b"<html><body>An error page</body></html>", "not a track but <html>"),
        (
            (
                b"<?xml version='1.0'?><!DOCTYPE timedtext [<!ENTITY a 'x'>]>"
                b"<timedtext>&a;</timedtext>"
            ),
            "declares entities",
        ),
    ],
)
async def test_a_track_that_is_not_one_is_a_failure(
    body: bytes, said: str
) -> None:
    """And its failure says what came: an operator has nothing else to read."""

    with pytest.raises(subtitles.Failure, match=said):
        await subtitles.fetch_track(
            _client(lambda request: httpx.Response(200, content=body)),
            KEPT,
            subtitles.Spent(),
        )


async def test_a_track_that_cannot_be_reached_is_a_failure() -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(subtitles.Failure, match="ConnectError"):
        await subtitles.fetch_track(_client(answer), KEPT, subtitles.Spent())


async def test_a_translation_answered_with_nothing_is_no_track() -> None:
    """A translation is the one track an empty answer fails nothing for:
    YouTube saying it has none is not the route's to answer for."""
    translation = subtitles.Kept(
        lang=YtSubtitleLang.EN,
        kind=YtSubtitleKind.TRANSLATION,
        language="en",
        url=KEPT.url + "&tlang=en",
        user_agent=AGENT,
    )
    spent = subtitles.Spent()

    lines = await subtitles.fetch_track(
        _client(lambda request: httpx.Response(200, content=b"")),
        translation,
        spent,
        empty_is_none=True,
    )

    assert lines == []
    assert spent == subtitles.Spent(requests=1, bytes=0)


async def test_a_track_larger_than_any_track_is_not_read_whole(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(subtitles, "MAX_TRACK_BYTES", 16)
    spent = subtitles.Spent()
    with pytest.raises(subtitles.Failure, match="larger"):
        await subtitles.fetch_track(
            _client(
                lambda request: httpx.Response(
                    200,
                    content=(FIXTURES / "subtitles_track.xml").read_bytes(),
                )
            ),
            KEPT,
            spent,
        )
    assert spent.bytes == 0


def test_the_track_s_client_leaves_through_the_same_socks_proxy() -> None:
    client = subtitles.track_client(PROXY)

    pools = [
        type(mount._pool).__name__
        for mount in client._mounts.values()
        if mount is not None
    ]
    # The class is the client's own and named for either of its faces.
    assert any(name.endswith("SOCKSProxy") for name in pools)
    # No variable of the environment names another route.
    assert client.trust_env is False


# --- what is logged ----------------------------------------------------------


async def test_nothing_below_a_warning_and_never_the_password(
    route: None, caplog: pytest.LogCaptureFixture
) -> None:
    def say(logger: Any) -> None:
        # The engine's banner, its chatter, and two ways a line could
        # carry the proxy.
        logger.debug(f"[debug] Proxy map: {{'https': '{PROXY}'}}")
        logger.info(
            "[info] An Invented Title [fakevideo00] Downloading webpage"
        )
        logger.warning(f"WARNING: unable to reach {PROXY}")
        logger.error(f"ERROR: proxy refused {PASSWORD}")

    logger = logging.getLogger("test.subtitles")
    engine = FakeEngine(
        {
            **subtitles.engine_parameters(PROXY, logger),
            "_say": say,
            "_info": _info(),
        }
    )

    with caplog.at_level(logging.DEBUG, logger="test.subtitles"):
        subtitles.extract(engine, VIDEO)

    assert PASSWORD not in caplog.text
    assert "Proxy map" not in caplog.text
    assert "An Invented Title" not in caplog.text
    assert "[password]" in caplog.text
    assert [r.levelname for r in caplog.records] == ["WARNING", "ERROR"]
