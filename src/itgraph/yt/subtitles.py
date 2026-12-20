"""One video's subtitles: the engine that names its tracks, the ones kept, and the request that fetches them.

yt-dlp is used for the handshake alone — the page and the player answers
that name a video's tracks — because that handshake is what YouTube keeps
changing, and requests of our own to the same endpoints were refused
where the engine passed. The engine downloads nothing. The tracks are
fetched by the project's own client from the addresses the engine worked
out, in YouTube's plain XML, so that the status of the requests whose
answers are stored is the pass's to read and their bytes the pass's to
count.

Two tracks are kept of a video. The English one where YouTube has it: its
own where it speaks English, and where YouTube dubbed it into English, the
dub's captions — a video YouTube dubs automatically has a generated track
for every dubbed language, and the engine lists a dub before the original.
Where it has neither, the video keeps no English track: no translation is
asked for, YouTube answering one with a 429 to a caller without cookies.
And where the video is Russian, the Russian original beside it. Nothing
in another language is kept. Which track is the original's is decided
here, by what the engine says of the video's audio tracks, by what
YouTube marks the track with, and, where neither says, by the channel's
language.

What the engine is asked for is held to what a subtitle needs — no player
script, no manifest, no retry — and what it transfers is counted where it
reads it. AGENTS.md's Architecture invariants say why.

What an error from the engine is, is read by its cause rather than its
text alone. An answer YouTube gave reaches the pass as the engine's own
"expected" error: its bot check, or a refusal — private, removed,
age-restricted. Anything else, a connection that cannot be made or an
answer that cannot be read, is a failure that is not YouTube's answer.

The exit to the site has two readers. The pass is one; the reader of the
links a channel's page lists (``channel_links.py``) is the other, and
takes the engine, the route, the errors, the budget and the halting
count from here as the pass does.

Nothing here logs what the engine says below a warning. Its debug banner
prints the proxy exactly as it was given, password and all.
"""

import logging
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Self
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

import httpx
import yt_dlp
from yt_dlp.extractor.common import ExtractorError

from itgraph.config import ProxyType, settings
from itgraph.db.models import YtLang, YtSubtitleKind, YtSubtitleLang

__all__ = [
    "BOT_CHECK",
    "ENGINE_BLOCKED",
    "MAX_TRACK_BYTES",
    "REFUSING_CHANNELS",
    "BotCheck",
    "Failure",
    "Halt",
    "Kept",
    "KeptTracks",
    "Line",
    "Listing",
    "NoRoute",
    "Refusal",
    "RefusedChannels",
    "Spent",
    "SubtitlesError",
    "Track",
    "Verdict",
    "bot_check_in",
    "budget_bytes",
    "build_engine",
    "classify",
    "count_bytes",
    "engine_parameters",
    "extract",
    "fetch_track",
    "keep",
    "parse_track",
    "proxy_url",
    "scrub",
    "track_client",
    "tracks_of",
]

# YouTube's own phrase for its bot check, with the apostrophe YouTube
# writes it with, and the engine's reading of a page every client of
# which was refused.
BOT_CHECK = "Sign in to confirm you’re not a bot"
ENGINE_BLOCKED = "Your IP is likely being blocked"

# YouTube's phrase by its words, whichever apostrophe writes them.
_BOT_CHECK = re.compile("Sign in to confirm you['’]re not a bot")

# A track's address that carries one of these marks a token as required:
# the engine's own rule, read from where it builds the addresses.
TOKEN_FLAGS = ("xpe", "xpv")

# The value of ``variant`` in the address of the original audio's
# generated track. A dubbed language's carries another (``timing-optimized``
# on a listing read on 2026-12-02), so the mark tells the one from the rest.
ORIGINAL_VARIANT = "gemini"

# What the engine gives the formats of the original audio's language — its
# reading of "original" in an audio track's name — and, failing that, of the
# default audio's.
ORIGINAL_PREFERENCE = 10
DEFAULT_PREFERENCE = 5

# The engine's name for the chat replay of a stream, which it lists among the
# tracks written by hand: the watch page's own address, and not a track.
CHAT_REPLAY = "live_chat"

# What the engine is told to leave out. The player script serves the `n`
# challenge of a media address and the HLS manifest the formats; a
# subtitle needs neither, and on the probe the tracks came although the
# challenge had failed. Translated tracks are entries the engine builds
# from the page's list of languages for every track; none of them is kept,
# so none of them is needed.
PLAYER_SKIP = ("js",)
SKIP = ("hls", "dash", "translated_subs")

# The roots a track comes under, the same ``<text>`` lines in either:
# ``timedtext`` answered an address asked bare on a probe, ``transcript``
# the engine's own address in production.
TRACK_ROOTS = ("timedtext", "transcript")

# What one track may be. The plain XML of a ten-hour video is about 2 MB;
# an answer past this is not a track, and is not held in memory whole.
MAX_TRACK_BYTES = 64 * 1024 * 1024

# How much of YouTube's reason is kept with a refusal.
REASON_CHARS = 200

# Requests in a row that YouTube would not serve, each of another channel,
# that halt collection: what YouTube refuses whatever the channel is is
# the route or the page that has changed, while a channel's own it
# refuses by content. Videos for the pass, pages for the reader of
# channel links.
REFUSING_CHANNELS = 3

# The engine's error for an answer YouTube refused: the status is in the
# text of the HTTP error the engine wraps.
_HTTP_REFUSED = re.compile(r"HTTP Error (403|429)\b")


class SubtitlesError(Exception):
    """What the engine, or the track's request, ended with."""


class NoRoute(SubtitlesError):
    """No proxy is configured, so nothing can be asked of YouTube's site.

    Raised before any request: the pass never reaches the site from the
    host's own address.
    """


class Halt(SubtitlesError):
    """What ends collection until a person resumes it.

    The pass records the run as halted, and no later run makes a request
    until ``itgraph yt subtitles --resume``.
    """


class BotCheck(Halt):
    """YouTube's bot check, a 429 or a 403."""


class RefusedChannels(Halt):
    """Videos in a row that YouTube would not serve, each of another channel.

    What YouTube refuses whatever the channel is the route or the page
    that has changed; a channel's own videos it refuses by content, and
    those come from one channel.
    """

    def __init__(self, video_ids: Sequence[str], channels: int) -> None:
        super().__init__(
            f"videos of {channels} channels in a row would not be served "
            f"({', '.join(video_ids)}): the route or the page may have changed"
        )


class Refusal(SubtitlesError):
    """YouTube will not serve the video to a caller that is not signed in."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class Failure(SubtitlesError):
    """Not YouTube's answer, and not the pass's own.

    A connection that cannot be made, a timeout, a proxy that does not
    answer, or an answer that cannot be read. Every run ends failed on
    one, however many times the video has failed, and the video stays
    due.
    """


class Verdict(Failure):
    """The pass cannot say which track is the video's own.

    Not the route's: the listing came, and of several generated tracks
    nothing names the video's — the channel's language is neither English
    nor Russian, or names no track. The first run to give the verdict ends
    failed; from the second the video is shelved, asked again only at the
    second age, and the run reads on.
    """


@dataclass(frozen=True, slots=True)
class Track:
    """A track YouTube named: its language, how it came to be, and where.

    ``url`` is the track in YouTube's plain format — no ``fmt`` asked for
    — with the client's own ``User-Agent`` to ask with, as the page that
    named it was asked.
    """

    language: str
    kind: YtSubtitleKind
    url: str
    user_agent: str


@dataclass(frozen=True, slots=True)
class Listing:
    """What one video's result names.

    ``tracks`` are the video's own, by hand first, each in YouTube's plain
    form. ``original`` holds the languages of the video's original audio as
    the engine names them from its formats — empty where it names none —
    and is what tells the original's generated track from a dub's where
    there are several.
    """

    tracks: Sequence[Track]
    original: Collection[str] = ()


@dataclass(frozen=True, slots=True)
class Kept:
    """A track the rule keeps, and how it is stored.

    ``lang`` is which track it is, the English one or the Russian one, and
    ``kind`` how it came to be. ``language`` is how YouTube named the
    track. ``url`` is the track in YouTube's plain format — no ``fmt``
    asked for — with the client's own ``User-Agent`` to ask with, as the
    page that named it was asked.
    """

    lang: YtSubtitleLang
    kind: YtSubtitleKind
    language: str
    url: str
    user_agent: str


@dataclass(frozen=True, slots=True)
class KeptTracks:
    """What the rule keeps of one video.

    Its English track, and its Russian one where the video is Russian;
    ``None`` where there is none to ask for. Iterated, the English comes
    first.
    """

    english: Kept | None
    russian: Kept | None

    def __iter__(self) -> Iterator[Kept]:
        return iter(
            track
            for track in (self.english, self.russian)
            if track is not None
        )


@dataclass(frozen=True, slots=True)
class Line:
    """One line of a track: its text, and when it starts and how long it lasts, in milliseconds."""

    start: int
    duration: int
    text: str


@dataclass(slots=True)
class Spent:
    """What the pass has asked of YouTube: requests, and the bytes they moved.

    One per run; what the ceilings and the budget are counted from.
    """

    requests: int = 0
    bytes: int = 0


class _EngineLog:
    """The engine's logger.

    Warnings and errors go through, each without the proxy's password;
    nothing below a warning does. The engine's debug banner prints the
    proxy exactly as it was given, password and all, and its information
    lines name a video by its title.
    """

    def __init__(self, logger: logging.Logger) -> None:
        self._logger = logger

    def _pass(self, level: int, message: str) -> None:
        self._logger.log(level, scrub(message))

    def debug(self, message: str) -> None:
        """Dropped: the banner prints the proxy as it was given."""

    def info(self, message: str) -> None:
        """Dropped: the engine's chatter names a video by its title."""

    def warning(self, message: str) -> None:
        self._pass(logging.WARNING, message)

    def error(self, message: str) -> None:
        self._pass(logging.ERROR, message)


def proxy_url() -> str | None:
    """The configured proxy as one URL, for the engine and for httpx.

    ``socks5h``: the names are resolved at the proxy, so the host asks
    no one but its exit for YouTube's address. Built in memory for the
    call that needs it and written nowhere: it carries the password.
    ``None`` where no proxy is configured.
    """
    if settings.proxy_host is None or settings.proxy_port is None:
        return None
    scheme = "socks5h" if settings.proxy_type is ProxyType.SOCKS5 else "http"
    authority = ""
    if settings.proxy_username is not None:
        password = (
            settings.proxy_password.get_secret_value()
            if settings.proxy_password is not None
            else ""
        )
        authority = (
            f"{quote(settings.proxy_username, safe='')}:"
            f"{quote(password, safe='')}@"
        )
    return f"{scheme}://{authority}{settings.proxy_host}:{settings.proxy_port}"


def _password() -> str:
    return (
        settings.proxy_password.get_secret_value()
        if settings.proxy_password is not None
        else ""
    )


def scrub(text: str) -> str:
    """``text`` without the proxy's password.

    For anything of the engine's that is kept or logged: an error of its
    own about the route may name the proxy as it was given.
    """
    password = _password()
    return text.replace(password, "[password]") if password else text


def engine_parameters(proxy: str, logger: logging.Logger) -> dict[str, Any]:
    """What the engine is given.

    Every retry at zero: a failed request is not made again, by the pass
    or on its behalf. The gap between requests is the engine's own sleep,
    so its three requests of a video wait like the track's. No cache
    directory: the image's root is read-only and nothing of this is worth
    keeping. ``skip_download`` with neither write flag leaves the result
    an address list and writes nothing; the output template is only the
    engine's to prepare, under the one writable directory a pod has.
    """
    return {
        "skip_download": True,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "logger": _EngineLog(logger),
        "cachedir": False,
        "retries": 0,
        "fragment_retries": 0,
        "extractor_retries": 0,
        "file_access_retries": 0,
        "socket_timeout": settings.youtube_request_timeout_seconds,
        "sleep_interval_requests": settings.youtube_subtitles_gap_seconds,
        "outtmpl": "/tmp/%(id)s.%(ext)s",
        "proxy": proxy,
        "color": "never",
        "extractor_args": {
            "youtube": {
                "player_skip": list(PLAYER_SKIP),
                "skip": list(SKIP),
            }
        },
    }


class _Counted:
    """An answer that adds what is read of it to the run's bytes."""

    def __init__(self, response: Any, spent: Spent) -> None:
        # Not through `__getattr__`, which would look here first.
        self._response = response
        self._spent = spent

    def read(self, *args: Any, **kwargs: Any) -> bytes:
        data: bytes = self._response.read(*args, **kwargs)
        self._spent.bytes += len(data)
        return data

    def __getattr__(self, name: str) -> Any:
        return getattr(self._response, name)

    def __enter__(self) -> Self:
        self._response.__enter__()
        return self

    def __exit__(self, *exc: object) -> None:
        self._response.__exit__(*exc)


def count_bytes(engine: Any, spent: Spent) -> None:
    """Count, in ``spent``, what the engine asks for and what it reads.

    The request director is the engine's own and private to its version.
    Where the engine has none of that name the pass fails here, before
    any request, rather than send anything uncounted.
    """
    director = getattr(engine, "_request_director", None)
    if director is None or not callable(getattr(director, "send", None)):
        raise Failure(
            "the engine's request director is not where this pass counts "
            "bytes: its version has changed, and nothing is sent uncounted"
        )
    send = director.send

    def counted(request: Any) -> _Counted:
        spent.requests += 1
        return _Counted(send(request), spent)

    director.send = counted


def budget_bytes() -> int:
    """What the exit may transfer in thirty days, in bytes: one budget for
    both its readers, on the subtitles' setting."""
    return settings.youtube_subtitles_monthly_gigabytes * 1024**3


def build_engine(logger: logging.Logger, spent: Spent) -> yt_dlp.YoutubeDL:
    """One engine for a run.

    Raises ``NoRoute`` before anything is built where no proxy is
    configured: the site is never reached from the host's own address.
    """
    proxy = proxy_url()
    if proxy is None:
        raise NoRoute(
            "no proxy is configured for the subtitles (PROXY_HOST and "
            "PROXY_PORT): nothing reaches YouTube's site from this "
            "host's own address"
        )
    engine = yt_dlp.YoutubeDL(engine_parameters(proxy, logger))
    count_bytes(engine, spent)
    return engine


def _reason(message: str, video_id: str) -> str:
    """YouTube's reason out of the engine's message, and only that much."""
    reason = message.removeprefix(f"{video_id}: ").strip()
    return reason[:REASON_CHARS]


def bot_check_in(said: str) -> bool:
    """Whether ``said`` — the texts of an error the engine raised, or a
    page — carries YouTube's bot check.

    The phrase is read by its words, with whichever apostrophe writes
    them: YouTube's, the typographic one, and the keyboard's. Read by the
    keyboard's alone it matched none of the 51 answers of 2026-12-04 to
    2026-12-18 that said the caller is a bot: each was recorded as a
    video YouTube will not serve, until three channels refused in a row
    ended a run. The engine's reading of an exit every client of which
    was refused is a bot check too.
    """
    return _BOT_CHECK.search(said) is not None or ENGINE_BLOCKED in said


def classify(error: BaseException, video_id: str) -> SubtitlesError:
    """What an error from the engine is.

    Read by the cause: the engine wraps what went wrong — YouTube's
    answer, or a transport error — and keeps it as ``exc_info``. A 429 or
    a 403 is a bot check whatever its text. YouTube's answer arrives as
    an error the engine marks expected, and is a bot check by its phrase
    or a refusal by anything else it says. An error raised unmarked is
    the engine failing to read what came, and a transport error is the
    route's: both failures that are not YouTube's answer.
    """
    info = getattr(error, "exc_info", None)
    cause: BaseException = info[1] if info and info[0] else error
    # Both texts: the wrapper says less than what it wraps.
    text = str(error)
    said = f"{text} {cause}"
    status = getattr(cause, "status", None)
    refused = _HTTP_REFUSED.search(said)
    if status in (403, 429):
        return BotCheck(f"YouTube answered {status}")
    if refused:
        return BotCheck(f"YouTube answered {refused.group(1)}")
    if bot_check_in(said):
        return BotCheck(BOT_CHECK)
    if isinstance(cause, ExtractorError) and cause.expected:
        return Refusal(_reason(str(cause), video_id))
    return Failure(text[:REASON_CHARS] or type(error).__name__)


def tracks_of(info: Mapping[str, Any]) -> list[Track]:
    """The tracks a result names, those written by hand first.

    Each asked for with no form named: ``fmt`` and ``xosf`` dropped from
    the address the engine built. Left out are a track the engine
    translated from another — not a track of the video's own, its address
    carrying the language it was asked in — the engine's second listing of
    a generated track, under its language with ``-orig``, and the chat
    replay of a stream, which the engine lists among the tracks written by
    hand and which is the watch page's own address.
    """
    headers = info.get("http_headers") or {}
    user_agent = str(headers.get("User-Agent") or "")
    out: list[Track] = []
    listed = (
        (info.get("subtitles"), YtSubtitleKind.MANUAL),
        (info.get("automatic_captions"), YtSubtitleKind.ASR),
    )
    for container, kind in listed:
        if not isinstance(container, Mapping):
            continue
        for language, entries in container.items():
            if str(language) == CHAT_REPLAY:
                continue
            url = _address(entries)
            if url is None or _is_second_listing(str(language), kind):
                continue
            out.append(
                Track(
                    language=str(language),
                    kind=kind,
                    url=_plain(url),
                    user_agent=user_agent,
                )
            )
    return out


def _address(entries: object) -> str | None:
    """The address among a language's entries of the video's own: the first that translates into none.

    On a dubbed video the engine lists under a language first the
    translations made from the other languages' tracks, and the language's
    own track last; a language whose entries are all translations names no
    track.
    """
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        return None
    for entry in entries:
        if isinstance(entry, Mapping) and entry.get("url"):
            url = str(entry["url"])
            if not _is_translation(url):
                return url
    return None


def _primary(language: str) -> str:
    """A language's primary subtag: ``en-US`` is ``en``."""
    return language.split("-", 1)[0].lower()


def original_languages(info: Mapping[str, Any]) -> frozenset[str]:
    """The languages of the video's original audio, as the engine names them.

    Read from the result's formats: those of the original audio's language
    carry the highest language preference, the engine's reading of
    "original" in an audio track's name; where none does, the default
    audio's carry the next. Empty where no format has a language, as on a
    video with a single audio track.
    """
    formats = info.get("formats") or []
    for preference in (ORIGINAL_PREFERENCE, DEFAULT_PREFERENCE):
        named = frozenset(
            _primary(str(fmt["language"]))
            for fmt in formats
            if isinstance(fmt, Mapping)
            and fmt.get("language")
            and fmt.get("language_preference") == preference
        )
        if named:
            return named
    return frozenset()


def _query(url: str) -> list[tuple[str, str]]:
    return parse_qsl(urlsplit(url).query, keep_blank_values=True)


def _with_query(url: str, query: list[tuple[str, str]]) -> str:
    parts = urlsplit(url)
    return str(
        urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), "")
        )
    )


def _plain(url: str) -> str:
    """The track's address with no form named: YouTube answers in its plain XML."""
    kept = [(k, v) for k, v in _query(url) if k not in ("fmt", "xosf")]
    return _with_query(url, kept)


def _is_translation(url: str) -> bool:
    return any(key == "tlang" for key, _ in _query(url))


def _is_second_listing(language: str, kind: YtSubtitleKind) -> bool:
    """Whether this is the engine's second listing of a generated track.

    The engine lists a generated track twice: under its language, and
    again under that language with ``-orig`` added — one address, one
    track. The second is left out, so that the track is named as a track
    written by hand in that language is, and the two are seen to share it.
    """
    return kind is YtSubtitleKind.ASR and language.endswith("-orig")


def _needs_token(url: str) -> bool:
    return any(
        key == "exp" and flag in value.split(",")
        for key, value in _query(url)
        for flag in TOKEN_FLAGS
    )


def _is_marked_original(track: Track) -> bool:
    """Whether YouTube's mark of the original is on the track's address."""
    return any(
        key == "variant" and value == ORIGINAL_VARIANT
        for key, value in _query(track.url)
    )


def _own_language(
    generated: Sequence[Track], original: Collection[str]
) -> str | None:
    """The language of the video's own generated track, where the result says.

    One language needs no saying. Of several, the original audio's is the
    video's, then the one YouTube marks as the original's. ``None`` where
    there is no generated track, and where several remain and nothing says
    which.
    """
    languages = list(
        dict.fromkeys(_primary(track.language) for track in generated)
    )
    if len(languages) <= 1:
        return languages[0] if languages else None
    named_original = {_primary(language) for language in original}
    by_the_audio = [
        language for language in languages if language in named_original
    ]
    by_the_mark = list(
        dict.fromkeys(
            _primary(track.language)
            for track in generated
            if _is_marked_original(track)
        )
    )
    for named in (by_the_audio, by_the_mark):
        if len(named) == 1:
            return named[0]
    return None


def _in_the_channel_s(
    tracks: Sequence[Track], channel_language: YtLang | None
) -> tuple[str | None, Track | None]:
    """The channel's language, and the first track in it needing no token, where nothing else says which is the video's own.

    The operator's rule: imperfect subtitles in the channel's language are
    better than none, where that language is English or Russian. Where it
    is not, or no track is in it, the verdict names the languages found:
    the first run to meet the video ends failed with it still due, and
    from the second it is shelved.
    """
    found = sorted(
        {
            _primary(track.language)
            for track in tracks
            if track.kind is YtSubtitleKind.ASR
        }
    )
    if channel_language not in (YtLang.EN, YtLang.RU):
        spoken = (
            channel_language.value
            if channel_language is not None
            else "not set"
        )
        raise Verdict(
            f"generated tracks in {', '.join(found)} and nothing names "
            f"the video's own; the channel's language is {spoken}"
        )
    in_it = [
        track
        for track in tracks
        if _primary(track.language) == channel_language.value
    ]
    if not in_it:
        raise Verdict(
            f"generated tracks in {', '.join(found)} and nothing names "
            f"the video's own; no track is in the channel's language, "
            f"{channel_language.value}"
        )
    return channel_language.value, next(
        (track for track in in_it if not _needs_token(track.url)), None
    )


def _original(
    listing: Listing, channel_language: YtLang | None
) -> tuple[str | None, Track | None]:
    """The language of the video's own track, and the best track in it that needs no token.

    One generated track names the language, and a track written by hand in
    it wins over it; of several, ``_own_language`` says which, and where
    nothing does, the channel's language. Without a generated track, the
    first track written by hand is the video's own. ``None`` for the track
    where every one in the language needs a token, and for both where the
    video has no track at all.
    """
    by_hand = [
        track
        for track in listing.tracks
        if track.kind is YtSubtitleKind.MANUAL
    ]
    generated = [
        track for track in listing.tracks if track.kind is YtSubtitleKind.ASR
    ]
    if not generated:
        track = next(
            (track for track in by_hand if not _needs_token(track.url)), None
        )
        return (_primary(track.language) if track else None), track
    language = _own_language(generated, listing.original)
    if language is None:
        return _in_the_channel_s(listing.tracks, channel_language)
    in_the_language = [
        track
        for track in [*by_hand, *generated]
        if _primary(track.language) == language
    ]
    return language, next(
        (track for track in in_the_language if not _needs_token(track.url)),
        None,
    )


def _of(lang: YtSubtitleLang, kind: YtSubtitleKind, track: Track) -> Kept:
    return Kept(
        lang=lang,
        kind=kind,
        language=track.language,
        url=track.url,
        user_agent=track.user_agent,
    )


def _english(listing: Listing, own: str | None) -> Iterator[Kept]:
    """The English tracks the rule would keep, the best first.

    One written by hand in English; the video's own generated one where it
    speaks English, and else the captions of an English dub. ``own`` is the
    original's language, as ``_original`` reads it.
    """
    by_hand = [
        track
        for track in listing.tracks
        if track.kind is YtSubtitleKind.MANUAL
        and _primary(track.language) == YtSubtitleLang.EN.value
    ]
    yield from (
        _of(YtSubtitleLang.EN, YtSubtitleKind.MANUAL, track)
        for track in by_hand
    )
    generated = [
        track
        for track in listing.tracks
        if track.kind is YtSubtitleKind.ASR
        and _primary(track.language) == YtSubtitleLang.EN.value
    ]
    if own == YtSubtitleLang.EN.value:
        yield from (
            _of(YtSubtitleLang.EN, YtSubtitleKind.ASR, track)
            for track in generated
        )
        return
    yield from (
        _of(YtSubtitleLang.EN, YtSubtitleKind.DUB, track)
        for track in generated
    )


def keep(
    listing: Listing, *, channel_language: YtLang | None = None
) -> KeptTracks:
    """The tracks the rule keeps of one video.

    The English one where YouTube has it: the first of ``_english``'s
    candidates that needs no token. And the Russian one, where the
    original is Russian: the video's own track, written by hand over
    generated — and never a Russian dub, so a video that speaks English
    keeps none whatever its channel's language. A track whose address
    marks a token as required is passed over, as the pass has no token to
    offer, and the next in the order is taken.
    """
    own, original = _original(listing, channel_language)
    english = next(
        (
            track
            for track in _english(listing, own)
            if not _needs_token(track.url)
        ),
        None,
    )
    russian = (
        _of(YtSubtitleLang.RU, original.kind, original)
        if original is not None and own == YtSubtitleLang.RU.value
        else None
    )
    return KeptTracks(english=english, russian=russian)


def extract(engine: Any, video_id: str) -> Listing:
    """The tracks YouTube names for the video, in YouTube's order, and the languages of its original audio.

    Blocking: the engine is, and the pass calls this in a thread. Whatever
    the engine raises is classified; nothing is retried here.
    """
    try:
        info = engine.extract_info(
            f"https://www.youtube.com/watch?v={video_id}",
            download=False,
            process=True,
        )
    except Exception as error:
        raise classify(error, video_id) from error
    if not isinstance(info, Mapping):
        raise Failure("the engine returned nothing to read")
    return Listing(tracks_of(info), original_languages(info))


def _milliseconds(value: str | None) -> int:
    if value is None:
        return 0
    try:
        return round(float(value) * 1000)
    except ValueError as error:
        raise Failure("a line of the track has no moment to read") from error


def parse_track(body: bytes) -> list[Line]:
    """The lines of a track in YouTube's plain timed text.

    One ``<text>`` to a line, with ``start`` and ``dur`` in seconds, under
    either root of ``TRACK_ROOTS``. Lines with no text are dropped. A
    track never declares entities, and an answer that does is not read;
    nor is one that is not a track — empty, not XML, or rooted at
    something else — and the failure says which of the three it was.
    """
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise Failure(
            "the track's answer declares entities, which a track never does"
        )
    if not body:
        raise Failure("the track's answer is empty")
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError as error:
        raise Failure(
            "the track's answer is not in the form a track comes in"
        ) from error
    name = root.tag.rpartition("}")[2]
    if name not in TRACK_ROOTS:
        raise Failure(f"the track's answer is not a track but <{name}>")
    lines: list[Line] = []
    for node in root.iter("text"):
        text = (node.text or "").strip()
        if text:
            lines.append(
                Line(
                    start=_milliseconds(node.get("start")),
                    duration=_milliseconds(node.get("dur")),
                    text=text,
                )
            )
    return lines


def track_client(proxy: str) -> httpx.AsyncClient:
    """The client the track is asked with, through the engine's own proxy.

    ``trust_env`` off, so that no variable of the environment names
    another route: one proxy is configured and that is the one way out.
    """
    return httpx.AsyncClient(
        proxy=proxy,
        trust_env=False,
        timeout=settings.youtube_request_timeout_seconds,
    )


async def fetch_track(
    client: httpx.AsyncClient, track: Kept, spent: Spent
) -> list[Line]:
    """The track's lines, from its address.

    One request, through the same proxy the engine used. A 403 or a 429
    is a bot check; any other status, a connection that fails or an
    answer past ``MAX_TRACK_BYTES`` is a failure. The request and the
    bytes are the run's.
    """
    spent.requests += 1
    body = bytearray()
    try:
        async with client.stream(
            "GET", track.url, headers={"User-Agent": track.user_agent}
        ) as response:
            status = response.status_code
            if status in (403, 429):
                raise BotCheck(f"YouTube answered {status} for the track")
            if status != 200:
                raise Failure(f"the track answered {status}")
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > MAX_TRACK_BYTES:
                    raise Failure("the track is larger than any track comes")
    except httpx.HTTPError as error:
        raise Failure(
            f"the track could not be fetched: {type(error).__name__}"
        ) from error
    spent.bytes += len(body)
    return parse_track(bytes(body))
