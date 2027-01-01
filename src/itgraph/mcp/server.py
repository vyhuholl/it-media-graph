"""Streamable HTTP MCP server, Bearer auth middleware, and tool wiring.

Serves ``POST``/``GET``/``DELETE`` ``/mcp`` (stateless JSON Streamable HTTP)
and ``GET /healthz`` (database-free liveness/readiness probe). Every ``/mcp``
request authenticates ``Authorization: Bearer <token>`` against SHA-256
digests in ``mcp_tokens`` joined with ``bot_subscribers``.

Query text and raw Bearer tokens are never written to the database or logs.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Annotated, Any

import uvicorn
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import ToolAnnotations
from pydantic import Field
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from itgraph.config import settings
from itgraph.db.mcp import (
    McpBucket,
    QuotaState,
    record_busy_refusal,
    record_quota_refusal,
    resolve_token,
    spend_quota,
    touch_token,
)
from itgraph.db.session import Database
from itgraph.embed.model import MODEL_KEY, EmbeddingModel
from itgraph.mcp import tools as mcp_tools
from itgraph.mcp.limits import (
    BurstError,
    BurstLimiter,
    BusyError,
    VectorGate,
)
from itgraph.mcp.refs import parse_date_window

__all__ = ["McpRuntime", "build_mcp_app", "serve_mcp"]

logger = logging.getLogger(__name__)

_CURRENT_SUBSCRIBER: ContextVar[str | None] = ContextVar(
    "itgraph_mcp_subscriber", default=None
)

# What a tool's schema says of an argument a client would otherwise guess:
# the values an enumerated one takes and the bounds of a counted one, so the
# valid call is read from ``tools/list`` and the invalid one is refused by
# the schema itself, before any quota is touched.
Limit = Annotated[
    int,
    Field(
        ge=1, le=mcp_tools.MAX_LIST_LIMIT, description="Items to return, 1–25."
    ),
]
Source = Annotated[
    mcp_tools.SourceArg,
    Field(description="Platform: tg (Telegram), yt (YouTube), or all."),
]
Lang = Annotated[
    mcp_tools.LangArg, Field(description="Channel language: ru, en, or all.")
]
Kind = Annotated[
    mcp_tools.KindArg | None,
    Field(
        description=(
            "The channel's kind, not its platform: Telegram has personal, "
            "media, company, community, aggregator, event; YouTube has "
            "personal, media, company, event, education. The platform is source."
        )
    ),
]
Signal = Annotated[
    mcp_tools.SignalArg | None,
    Field(
        description=(
            "Alert signal: a spike in views, reactions, forwards or comments "
            "(Telegram), in views, likes or comments (YouTube), or a "
            "repost_cascade (Telegram)."
        )
    ),
]
Days = Annotated[
    int | None,
    Field(
        ge=0,
        description="How many days back from now to look; omit for no lower bound.",
    ),
]
Since = Annotated[
    str | None,
    Field(
        description=(
            "Only items published at or after this date (YYYY-MM-DD) or "
            "moment (ISO 8601); not together with days. Hits are ranked by "
            "relevance, not date: without a window an older post wholly about "
            "the query outranks a recent mention, so pass since or days for "
            "recent posts."
        )
    ),
]
Until = Annotated[
    str | None,
    Field(
        description=(
            "Only items published before the end of this date or moment; "
            "not together with days."
        )
    ),
]
Channel = Annotated[
    str | None,
    Field(
        description=(
            "One channel alone: @username, tg:<channel_id>, yt:UC…, "
            "yt:@handle, or a channel URL."
        )
    ),
]
ItemRef = Annotated[
    str,
    Field(
        description=(
            "Item reference: tg:<channel_id>:<msg_id>, yt:<video_id>, "
            "or a t.me/YouTube post URL, as other tools return it."
        )
    ),
]
Mode = Annotated[
    mcp_tools.ModeArg,
    Field(
        description=(
            "hybrid ranks by meaning fused with keyword matches and spends "
            "vector quota; keyword matches the query's words only and spends "
            "read quota."
        )
    ),
]
Query = Annotated[
    str,
    Field(
        description=(
            "What to search for, in Russian or English: a topic, a question "
            "or a few words."
        )
    ),
]
HasFamily = Annotated[
    bool | None,
    Field(
        description=(
            "Keep only channels with a confirmed family (true) or without "
            "one (false); omit for both."
        )
    ),
]
_READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)
_ALTERNATIVES: dict[McpBucket, str] = {
    McpBucket.VECTOR: (
        "Use search_content(mode='keyword'), get_outliers, or get_radar_gaps."
    ),
    McpBucket.TRANSCRIPT: (
        "Use get_item to read stored summaries or get_top_comments."
    ),
    McpBucket.READ: "Retry after the midnight MSK quota reset.",
}


def _spends(runtime: McpRuntime, bucket: McpBucket) -> str:
    return f"1 `{bucket.value}` unit ({runtime.daily_limits[bucket]} a day)"


def _limits(runtime: McpRuntime) -> str:
    """The sentence every tool description ends with.

    Read from the runtime's own limits, so a deployment that changed them
    is described as it runs. Stated in each description because that is
    what a client reads before its first call; a limit met as a refusal
    is a limit learned too late.
    """
    burst = runtime.burst
    return (
        "Limits are one subscriber's, over all their sessions, and reset at "
        "00:00 MSK; at most "
        f"{burst.total_per_minute} calls a rolling minute, "
        f"{burst.vector_per_minute} of them searches by meaning. A call "
        "refused for a limit, invalid or finding nothing spends nothing, "
        "and `quota` in every response shows what is left of the day and "
        "of the minute."
    )


class McpRuntime:
    """Shared runtime dependencies for one ``itgraph mcp`` server process."""

    def __init__(
        self,
        database_url: str,
        *,
        model_factory: Callable[[], EmbeddingModel] | None = None,
        clock: Callable[[], datetime] | None = None,
        daily_vector_limit: int | None = None,
        daily_transcript_limit: int | None = None,
        daily_read_limit: int | None = None,
        rate_per_minute: int | None = None,
        vector_rate_per_minute: int | None = None,
        max_concurrent_vector: int | None = None,
        vector_wait_seconds: float | None = None,
        statement_timeout_ms: int | None = None,
        model_key: str = MODEL_KEY,
    ) -> None:
        self.database_url = database_url
        self.database = Database(
            database_url,
            statement_timeout_ms=(
                settings.mcp_statement_timeout_ms
                if statement_timeout_ms is None
                else statement_timeout_ms
            ),
        )
        self._model_factory = model_factory or (
            lambda: EmbeddingModel.load(settings.embed_model_dir)
        )
        self._model: EmbeddingModel | None = None
        self.clock = clock or (lambda: datetime.now(UTC))
        self.model_key = model_key
        self.statement_timeout_ms = (
            settings.mcp_statement_timeout_ms
            if statement_timeout_ms is None
            else statement_timeout_ms
        )
        self.daily_limits: dict[McpBucket, int] = {
            McpBucket.VECTOR: (
                settings.mcp_daily_vector_limit
                if daily_vector_limit is None
                else daily_vector_limit
            ),
            McpBucket.TRANSCRIPT: (
                settings.mcp_daily_transcript_limit
                if daily_transcript_limit is None
                else daily_transcript_limit
            ),
            McpBucket.READ: (
                settings.mcp_daily_read_limit
                if daily_read_limit is None
                else daily_read_limit
            ),
        }
        self.burst = BurstLimiter(
            total_per_minute=(
                settings.mcp_rate_per_minute
                if rate_per_minute is None
                else rate_per_minute
            ),
            vector_per_minute=(
                settings.mcp_vector_rate_per_minute
                if vector_rate_per_minute is None
                else vector_rate_per_minute
            ),
        )
        self.vector_gate = VectorGate(
            max_concurrent=(
                settings.mcp_max_concurrent_vector
                if max_concurrent_vector is None
                else max_concurrent_vector
            ),
            wait_seconds=(
                settings.mcp_vector_wait_seconds
                if vector_wait_seconds is None
                else vector_wait_seconds
            ),
        )

    def _get_model(self) -> EmbeddingModel:
        if self._model is None:
            self._model = self._model_factory()
        return self._model

    def run_vector_in_thread[T](
        self,
        work: Callable[[Database, EmbeddingModel | None], Awaitable[T]],
        *,
        needs_model: bool,
    ) -> Awaitable[T]:
        """Run CPU-heavy numpy scans on a worker thread with its own loop."""

        def runner() -> T:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                model = self._get_model() if needs_model else None

                async def inner() -> T:
                    db = Database(
                        self.database_url,
                        statement_timeout_ms=self.statement_timeout_ms,
                    )
                    try:
                        return await work(db, model)
                    finally:
                        await db.dispose()

                return loop.run_until_complete(inner())
            finally:
                asyncio.set_event_loop(None)
                loop.close()

        return asyncio.to_thread(runner)

    async def dispose(self) -> None:
        await self.database.dispose()


def _format_quota_error(state: QuotaState) -> str:
    reset_msk = state.resets_at.isoformat()
    return (
        f"Daily {state.bucket.value} quota exhausted "
        f"({state.used}/{state.limit}). Resets at 00:00 MSK ({reset_msk}). "
        f"{_ALTERNATIVES[state.bucket]}"
    )


def _envelope(
    runtime: McpRuntime,
    subscriber: str,
    data: dict[str, Any],
    quota: QuotaState,
    recommended_chain: list[dict[str, Any]],
) -> dict[str, Any]:
    """A tool's answer: its data, what the calls cost, and where to go next.

    ``quota`` carries the rolling minute beside the day. The day's counters
    alone let a caller pace a batch towards a per-minute refusal it cannot
    see coming, and the minute's are not the caller's own to count: the
    limits are one subscriber's, over every session of theirs.
    """
    used, vector_used = runtime.burst.usage(subscriber)
    return {
        "data": data,
        "quota": {
            "bucket": quota.bucket.value,
            "used": quota.used,
            "limit": quota.limit,
            "resets_at": quota.resets_at.isoformat(),
            "minute": {
                "used": used,
                "limit": runtime.burst.total_per_minute,
                "vector_used": vector_used,
                "vector_limit": runtime.burst.vector_per_minute,
            },
        },
        "recommended_chain": recommended_chain,
    }


def _require_subscriber() -> str:
    sub = _CURRENT_SUBSCRIBER.get()
    if not sub:
        raise ToolError("Unauthenticated MCP request")
    return sub


async def _execute_tool(
    runtime: McpRuntime,
    *,
    tool_name: str,
    bucket: McpBucket,
    precheck: Callable[[], Awaitable[None]] | None = None,
    work: Callable[[], Awaitable[tuple[dict[str, Any], list[dict[str, Any]]]]],
) -> dict[str, Any]:
    subscriber = _require_subscriber()
    now = runtime.clock()
    started = asyncio.get_running_loop().time()
    outcome = "ok"
    try:
        if precheck is not None:
            await precheck()

        runtime.burst.check_and_record(
            subscriber, is_vector=(bucket is McpBucket.VECTOR)
        )

        limit = runtime.daily_limits[bucket]
        if bucket is McpBucket.VECTOR:
            async with runtime.vector_gate.slot():
                async with runtime.database.session() as session:
                    quota = await spend_quota(
                        session,
                        subscriber=subscriber,
                        bucket=bucket,
                        limit=limit,
                        now=now,
                    )
                    if quota is None:
                        current = await record_quota_refusal(
                            session,
                            subscriber=subscriber,
                            bucket=bucket,
                            limit=limit,
                            now=now,
                        )
                        outcome = "quota"
                        raise ToolError(_format_quota_error(current))
                data, chain = await work()
        else:
            async with runtime.database.session() as session:
                quota = await spend_quota(
                    session,
                    subscriber=subscriber,
                    bucket=bucket,
                    limit=limit,
                    now=now,
                )
                if quota is None:
                    current = await record_quota_refusal(
                        session,
                        subscriber=subscriber,
                        bucket=bucket,
                        limit=limit,
                        now=now,
                    )
                    outcome = "quota"
                    raise ToolError(_format_quota_error(current))
            data, chain = await work()

        return _envelope(runtime, subscriber, data, quota, chain)
    except BusyError as exc:
        outcome = "busy"
        async with runtime.database.session() as session:
            await record_busy_refusal(session, subscriber=subscriber, now=now)
        raise ToolError(str(exc)) from exc
    except BurstError as exc:
        outcome = "burst"
        raise ToolError(str(exc)) from exc
    except (mcp_tools.ValidationError, mcp_tools.ItemNotFound) as exc:
        outcome = "invalid"
        raise ToolError(str(exc)) from exc
    except ToolError:
        raise
    except Exception:
        outcome = "error"
        logger.exception("MCP tool %s failed unexpectedly", tool_name)
        raise ToolError(
            f"Tool '{tool_name}' failed unexpectedly. Please retry later."
        ) from None
    finally:
        elapsed_ms = int((asyncio.get_running_loop().time() - started) * 1000)
        logger.info(
            "mcp_tool=%s bucket=%s outcome=%s elapsed_ms=%d",
            tool_name,
            bucket.value,
            outcome,
            elapsed_ms,
        )


def _extract_bearer(header: str | None) -> str | None:
    if not header:
        return None
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer":
        return None
    cleaned = token.strip()
    return cleaned or None


class _BearerAuthMiddleware:
    """ASGI middleware authenticating ``/mcp`` and leaving ``/healthz`` open."""

    def __init__(self, app: ASGIApp, runtime: McpRuntime) -> None:
        self._app = app
        self._runtime = runtime

    async def __call__(
        self, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path != "/mcp" and not path.startswith("/mcp/"):
            await self._app(scope, receive, send)
            return

        auth_header: str | None = None
        for key, value in scope.get("headers", ()):
            if key.lower() == b"authorization":
                auth_header = value.decode("latin-1")
                break
        raw_token = _extract_bearer(auth_header)
        if raw_token is None:
            response = JSONResponse(
                {"error": "Missing or malformed Authorization: Bearer token"},
                status_code=401,
            )
            await response(scope, receive, send)
            return

        now = self._runtime.clock()
        async with self._runtime.database.session() as session:
            resolved = await resolve_token(
                session, raw_token=raw_token, now=now
            )
            if resolved is None:
                response = JSONResponse(
                    {"error": "Invalid or revoked MCP token"},
                    status_code=401,
                )
                await response(scope, receive, send)
                return
            if not resolved.active:
                response = JSONResponse(
                    {"error": "Active subscription required for MCP access"},
                    status_code=403,
                )
                await response(scope, receive, send)
                return
            await touch_token(
                session,
                token_id=resolved.token_id,
                last_used_at=resolved.last_used_at,
                now=now,
            )

        token_ctx = _CURRENT_SUBSCRIBER.set(resolved.subscriber)
        try:
            await self._app(scope, receive, send)
        finally:
            _CURRENT_SUBSCRIBER.reset(token_ctx)


def _register_tools(mcp: MCPServer[Any], runtime: McpRuntime) -> None:
    limits = _limits(runtime)
    read_note = f"A call spends {_spends(runtime, McpBucket.READ)}. {limits}"
    vector_note = (
        f"A call spends {_spends(runtime, McpBucket.VECTOR)}. {limits}"
    )
    transcript_note = (
        f"A call spends {_spends(runtime, McpBucket.TRANSCRIPT)}. {limits}"
    )
    search_note = (
        "A call spends "
        f"{_spends(runtime, McpBucket.VECTOR)} in hybrid mode and "
        f"{_spends(runtime, McpBucket.READ)} in keyword mode. {limits}"
    )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Search public Telegram posts and YouTube videos (mode: hybrid "
            "or keyword). In hybrid mode items are ranked by meaning and by "
            "words together, so one that also matched a query word stands "
            "above a semantically closer one: `score` is the similarity "
            "(0–1) of the item's best matching text and need not decrease "
            "down the list — read the order, not the score, and sort by "
            "score yourself for pure semantic order. `match_source` says "
            "why an item ranked: `meaning` by its vector alone, or a "
            "`keyword:` or `hybrid:` prefix with the text matched — `title`, "
            "`summary`, `summary_ru`, `subtitle`. Each item carries its "
            "latest stored metrics with the moment they were read "
            "(`observed_at`), under get_item's keys. A YouTube hit found "
            "through its subtitles (`at_sec` set) is one matching fragment "
            "at `at_sec` of a video `duration` long: a long video can match "
            "on one aside, so read around `at_sec` with get_video_transcript "
            "before judging it. In "
            "keyword mode each word of the query is matched on its own — "
            "any of them, not all; `score` is the summed weight of the "
            "words an item matched and not its relevance, so equal scores "
            "mean the same words matched and the newer item stands first. "
            "`matched_words` names the words an item matched, where it "
            f"matched any. {search_note}"
        ),
    )
    async def search_content(
        query: Query,
        mode: Mode = "hybrid",
        source: Source = "all",
        lang: Lang = "all",
        days: Days = None,
        since: Since = None,
        until: Until = None,
        kind: Kind = None,
        channel: Channel = None,
        limit: Limit = 10,
    ) -> dict[str, Any]:
        mode_norm = mode.strip().lower()
        if mode_norm not in {"hybrid", "keyword"}:
            raise ToolError(
                f"Invalid mode {mode!r}: expected 'hybrid' or 'keyword'"
            )
        bucket = McpBucket.VECTOR if mode_norm == "hybrid" else McpBucket.READ
        try:
            spec = mcp_tools.build_search_spec(
                source=source,
                lang=lang,
                days=days,
                since=since,
                until=until,
                kind=kind,
                channel=channel,
                limit=limit,
                now=runtime.clock(),
            )
        except mcp_tools.ValidationError as exc:
            raise ToolError(str(exc)) from exc

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            if mode_norm == "keyword":
                async with runtime.database.session() as session:
                    return await mcp_tools.search_content(
                        session,
                        query=query,
                        mode="keyword",
                        spec=spec,
                        model_key=runtime.model_key,
                    )

            async def inner(
                db: Database, model: EmbeddingModel | None
            ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
                async with db.session() as session:
                    return await mcp_tools.search_content(
                        session,
                        query=query,
                        mode="hybrid",
                        spec=spec,
                        model=model,
                        model_key=runtime.model_key,
                    )

            return await runtime.run_vector_in_thread(inner, needs_model=True)

        async def precheck() -> None:
            if not query.strip() or sum(1 for ch in query if ch.isalnum()) < 2:
                raise mcp_tools.ValidationError(
                    "query must contain at least 2 alphanumeric characters"
                )

        return await _execute_tool(
            runtime,
            tool_name="search_content",
            bucket=bucket,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Get a public Telegram post (with spread) or YouTube video "
            "(with summary). `metrics` is the latest reading of the item "
            "with the moment it was taken, `observed_at`: readings are taken "
            "on a fixed schedule of ages after publication and stop at the "
            "last, so an old `observed_at` means no newer reading exists and "
            "the counts are final — and it does not say how many the item "
            "had when an alert was raised. `baseline_medians` are the "
            "channel's reference "
            "medians from the latest baseline run, and `{}` for a channel "
            "with too few settled posts to measure one — then there is no "
            "norm to divide by, and an item is judged by an alert's or a "
            "weekly entry's `expected` where it has one, or by absolute "
            "counts against other channels; an alert's `expected` is "
            "that reference grown to the item's age when the alert was "
            "scored — a post an hour old is expected at a fraction of its "
            "settled count — so the two differ by design, and `expected` is "
            "the one the z_score was measured against. `alerts` lists every "
            "alert raised for the item "
            "and not folded into another post's, newest first, each with "
            "`signal`, `band` (1 for a spike; the number of families for a "
            "repost_cascade), `z_score`, `observed`, `expected` and "
            "`raised_at`: `observed` and `expected` are the count and the "
            "expectation the alert was scored against where these were "
            "recorded — a comment spike's, and a YouTube alert's count read "
            "from the reading it was scored on — and null otherwise, the "
            "same keys wherever an alert appears. `weekly` is the item's "
            "entry on a stored weekly list where it has one, another "
            "measurement kept apart from the alerts: the item's best score "
            "over every reading of its week with the count and expectation "
            "it was scored against, so its `z_score` and `observed` differ "
            f"from an alert's by design. `spread` (Telegram) counts the "
            "public channels of the index that forwarded or mentioned the "
            "post, as distinct families outside the post's own — "
            "`metrics.forwards` is Telegram's total, and neither holds "
            "copies pasted without a forward mark nor own-family reposts: "
            "find_similar finds those, copies and reposts ranking closest. "
            f"{read_note}"
        ),
    )
    async def get_item(ref: ItemRef) -> dict[str, Any]:
        cached: dict[str, Any] = {}

        async def fetch_once() -> None:
            async with runtime.database.session() as session:
                cached["result"] = await mcp_tools.get_item(session, ref=ref)

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            result: tuple[dict[str, Any], list[dict[str, Any]]] = cached[
                "result"
            ]
            return result

        return await _execute_tool(
            runtime,
            tool_name="get_item",
            bucket=McpBucket.READ,
            precheck=fetch_once,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Read a time-bounded slice of a public YouTube video's stored "
            f"transcript. {transcript_note}"
        ),
    )
    async def get_video_transcript(
        video_id: Annotated[
            str,
            Field(
                description="YouTube video id, yt:<video_id>, or a video URL."
            ),
        ],
        start_sec: Annotated[
            int, Field(ge=0, description="First second to read.")
        ] = 0,
        end_sec: Annotated[
            int | None,
            Field(description="Last second to read; omit for the end."),
        ] = None,
        max_chars: Annotated[
            int | None,
            Field(
                ge=1,
                le=settings.mcp_transcript_max_chars,
                description=(
                    "Characters to return at most "
                    f"(default {settings.mcp_transcript_default_chars})."
                ),
            ),
        ] = None,
    ) -> dict[str, Any]:
        cached: dict[str, Any] = {}

        async def precheck() -> None:
            async with runtime.database.session() as session:
                cached["result"] = await mcp_tools.get_video_transcript(
                    session,
                    video_id=video_id,
                    start_sec=start_sec,
                    end_sec=end_sec,
                    max_chars=max_chars,
                )

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            result: tuple[dict[str, Any], list[dict[str, Any]]] = cached[
                "result"
            ]
            return result

        return await _execute_tool(
            runtime,
            tool_name="get_video_transcript",
            bucket=McpBucket.TRANSCRIPT,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Get top comments for a public post or video (no personal data). "
            f"{read_note}"
        ),
    )
    async def get_top_comments(
        ref: ItemRef,
        limit: Annotated[
            int,
            Field(
                ge=1,
                le=mcp_tools.MAX_COMMENTS_LIMIT,
                description="How many, 1–50.",
            ),
        ] = 20,
    ) -> dict[str, Any]:
        cached: dict[str, Any] = {}

        async def precheck() -> None:
            async with runtime.database.session() as session:
                cached["result"] = await mcp_tools.get_top_comments(
                    session, ref=ref, limit=limit
                )

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            result: tuple[dict[str, Any], list[dict[str, Any]]] = cached[
                "result"
            ]
            return result

        return await _execute_tool(
            runtime,
            tool_name="get_top_comments",
            bucket=McpBucket.READ,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Find public posts and videos similar to an existing stored item. "
            "Each item carries its latest stored metrics under get_item's "
            f"keys. {vector_note}"
        ),
    )
    async def find_similar(
        ref: ItemRef,
        source: Source = "all",
        lang: Lang = "all",
        days: Days = None,
        limit: Limit = 10,
    ) -> dict[str, Any]:
        try:
            spec = mcp_tools.build_search_spec(
                source=source,
                lang=lang,
                days=days,
                limit=limit,
                now=runtime.clock(),
            )
        except mcp_tools.ValidationError as exc:
            raise ToolError(str(exc)) from exc
        resolved_target: dict[str, Any] = {}

        async def precheck() -> None:
            async with runtime.database.session() as session:
                resolved_target[
                    "val"
                ] = await mcp_tools.resolve_similarity_target(
                    session, ref=ref, model_key=runtime.model_key
                )

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            vec, ex_tg, ex_yt, canonical = resolved_target["val"]

            async def inner(
                db: Database, _model: EmbeddingModel | None
            ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
                async with db.session() as session:
                    return await mcp_tools.find_similar(
                        session,
                        target_vector=vec,
                        exclude_tg=ex_tg,
                        exclude_yt=ex_yt,
                        canonical_ref=canonical,
                        spec=spec,
                        model_key=runtime.model_key,
                    )

            return await runtime.run_vector_in_thread(inner, needs_model=False)

        return await _execute_tool(
            runtime,
            tool_name="find_similar",
            bucket=McpBucket.VECTOR,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Get recent viral alert heads measured against each channel's "
            "baseline: each item's z_score is the one at the reading that "
            "first crossed, when the alert was raised, and is not comparable "
            "with get_weekly_top's, a later measurement. Not filtered by "
            "topic — search_content finds a topic's posts. Each item is one "
            f"alert under the keys get_item gives an alert. {read_note}"
        ),
    )
    async def get_outliers(
        source: Source = "all",
        lang: Lang = "all",
        days: Days = 30,
        kind: Kind = None,
        signal: Signal = None,
        limit: Limit = 10,
    ) -> dict[str, Any]:
        async def precheck() -> None:
            try:
                parse_date_window(
                    days=days, since=None, until=None, now=runtime.clock()
                )
            except ValueError as exc:
                raise mcp_tools.ValidationError(str(exc)) from exc

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            async with runtime.database.session() as session:
                return await mcp_tools.get_outliers(
                    session,
                    source=source,
                    lang=lang,
                    days=days,
                    kind=kind,
                    signal=signal,
                    limit=limit,
                    now=runtime.clock(),
                )

        return await _execute_tool(
            runtime,
            tool_name="get_outliers",
            bucket=McpBucket.READ,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Get EN YouTube outlier videos with no RU Telegram counterpart "
            "yet. Not filtered by topic — search_content finds a topic's "
            f"videos. {read_note}"
        ),
    )
    async def get_radar_gaps(
        days: Days = None, limit: Limit = 10
    ) -> dict[str, Any]:
        async def precheck() -> None:
            try:
                parse_date_window(
                    days=days, since=None, until=None, now=runtime.clock()
                )
            except ValueError as exc:
                raise mcp_tools.ValidationError(str(exc)) from exc

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            async with runtime.database.session() as session:
                return await mcp_tools.get_radar_gaps(
                    session, days=days, limit=limit, now=runtime.clock()
                )

        return await _execute_tool(
            runtime,
            tool_name="get_radar_gaps",
            bucket=McpBucket.READ,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Get a stored weekly top (default: the latest ended week): each "
            "platform's channels whose best post of the week scored at least "
            "the alert threshold, one entry a channel, ranked by `z_score` — "
            "the item's best score over every reading of its week, taken when "
            "the week was scored. It is another measurement from an alert's "
            "z_score, the one at the reading that first crossed, and usually "
            "the larger: the two are not mixed. An entry's `observed` divided "
            f"by its `expected` says how many times the norm it went. A week's "
            "list holds at most "
            f"{settings.weekly_list_size} entries on Telegram and "
            f"{settings.youtube_weekly_list_size} on YouTube, so a larger "
            "`limit` returns at most that many; `week`, a Monday, names "
            f"another week. Not filtered by topic. {read_note}"
        ),
    )
    async def get_weekly_top(
        source: Source = "all",
        lang: Lang = "all",
        week: Annotated[
            str | None,
            Field(
                description="A week by its Monday, YYYY-MM-DD; omit for the latest."
            ),
        ] = None,
        limit: Limit = 10,
    ) -> dict[str, Any]:
        cached: dict[str, Any] = {}

        async def precheck() -> None:
            async with runtime.database.session() as session:
                cached["result"] = await mcp_tools.get_weekly_top(
                    session, source=source, lang=lang, week=week, limit=limit
                )

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            result: tuple[dict[str, Any], list[dict[str, Any]]] = cached[
                "result"
            ]
            return result

        return await _execute_tool(
            runtime,
            tool_name="get_weekly_top",
            bucket=McpBucket.READ,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Get a public seed channel profile, baselines, confirmed family, "
            "and citations. `family_members` are the channels the operator "
            "confirmed to share an author with this one, across both "
            "platforms — the channel asked for among them — and not the "
            "channels that cite or repost it: that neighbourhood is "
            "`top_incoming_citations` and `top_outgoing_citations` (Telegram) "
            "and find_similar over its posts, and a channel with no family "
            "can still be a citation partner. `recent_outliers` are the "
            "channel's latest alerts, one entry an alert. `baseline_medians` "
            "is `{}` for a channel with "
            "too few settled posts to measure a baseline, which leaves no "
            "norm of its own to divide an item's counts by. "
            f"{read_note}"
        ),
    )
    async def get_channel(
        ref: Annotated[
            str,
            Field(
                description=(
                    "Channel reference: @username, tg:<channel_id>, yt:UC…, "
                    "yt:@handle, or a channel URL, as other tools return it."
                )
            ),
        ],
    ) -> dict[str, Any]:
        cached: dict[str, Any] = {}

        async def precheck() -> None:
            async with runtime.database.session() as session:
                cached["result"] = await mcp_tools.get_channel(
                    session, ref=ref
                )

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            result: tuple[dict[str, Any], list[dict[str, Any]]] = cached[
                "result"
            ]
            return result

        return await _execute_tool(
            runtime,
            tool_name="get_channel",
            bucket=McpBucket.READ,
            precheck=precheck,
            work=work,
        )

    @mcp.tool(
        annotations=_READ_ONLY,
        description=(
            "Discover public seed Telegram and YouTube channels by name, "
            "kind, or family. The two platforms' matches are interleaved, so "
            "neither is cut out of a small limit by the other, and "
            "`truncated` is true when more channels matched than returned. "
            f"{read_note}"
        ),
    )
    async def search_channels(
        query: Annotated[
            str | None,
            Field(
                description=(
                    "A case-insensitive substring of the channel's title or "
                    "handle. A short query matches unrelated names — go "
                    "matches Google — so use a specific word; omit to list "
                    "channels by the other filters."
                )
            ),
        ] = None,
        source: Source = "all",
        lang: Lang = "all",
        kind: Kind = None,
        has_family: HasFamily = None,
        limit: Limit = 10,
    ) -> dict[str, Any]:
        cached: dict[str, Any] = {}

        async def precheck() -> None:
            async with runtime.database.session() as session:
                cached["result"] = await mcp_tools.search_channels(
                    session,
                    query=query,
                    source=source,
                    lang=lang,
                    kind=kind,
                    has_family=has_family,
                    limit=limit,
                )

        async def work() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            result: tuple[dict[str, Any], list[dict[str, Any]]] = cached[
                "result"
            ]
            return result

        return await _execute_tool(
            runtime,
            tool_name="search_channels",
            bucket=McpBucket.READ,
            precheck=precheck,
            work=work,
        )


def build_mcp_app(runtime: McpRuntime) -> ASGIApp:
    """Build the stateless Streamable HTTP Starlette app with Bearer auth."""
    mcp: MCPServer[Any] = MCPServer(
        name="itgraph",
        title="it-media-graph MCP",
        instructions=(
            "Read-only research intelligence over curated public IT Telegram "
            "channels and YouTube channels. Start with search_content, "
            "get_outliers, or get_radar_gaps, then drill down using "
            "recommended_chain. Every call answers {data, quota, "
            "recommended_chain}: the quota is one subscriber's, over all "
            "their sessions, and shows the rolling minute beside the day."
        ),
    )

    async def healthz(_request: Request) -> Response:
        return PlainTextResponse("ok\n")

    _register_tools(mcp, runtime)
    app: Starlette = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False
        ),
        host="0.0.0.0",
    )
    app.router.routes.append(Route("/healthz", healthz, methods=["GET"]))
    return _BearerAuthMiddleware(app, runtime)


async def serve_mcp(runtime: McpRuntime, *, host: str, port: int) -> None:
    """Run uvicorn serving the MCP ASGI app until terminated."""
    config = uvicorn.Config(
        build_mcp_app(runtime),
        host=host,
        port=port,
        access_log=False,
        log_level="info",
    )
    server = uvicorn.Server(config)
    await server.serve()
