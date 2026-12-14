"""One video's comments: the rule about an author, and the request that reads them.

What is stored of a comment is its text, its counts and its dates, and one
boolean of the project's own: whether the video's own channel wrote it. The
mark is decided from two channel ids — a channel is not a person by this
project's rule, and the video's channel is already stored — and everything
that names the author is then made null, the video's own channel included.
``authorChannelId`` is the one author field the request names, because the
mark cannot be decided without it; the display name, the avatar and the
channel URL are never asked for at all.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from itgraph.config import settings
from itgraph.db.models import YtCommand, YtRawVideo
from itgraph.db.session import Database
from itgraph.db.yt_comments import record_video_read, store_threads
from itgraph.db.yt_videos import YtVideoLookupError, remove_videos
from itgraph.derive.yt_videos import moment_of
from itgraph.yt import client as yt_client
from itgraph.yt.backfill import Clock
from itgraph.yt.client import YouTube
from itgraph.yt.errors import ApiError

__all__ = [
    "AUTHOR_FIELDS",
    "COMMENTS_DISABLED",
    "FORBIDDEN",
    "THREAD_FIELDS",
    "FetchedComments",
    "VideoComments",
    "fetch_video_comments",
    "read_video_comments",
    "strip_authors",
]

# What names a comment's author. Four fields, wherever YouTube puts them;
# ``authorChannelId`` is asked for, and goes with the rest once the mark
# is read off it.
AUTHOR_FIELDS = (
    "authorDisplayName",
    "authorProfileImageUrl",
    "authorChannelUrl",
    "authorChannelId",
)

# What one request for a video's comments names — no more than what a
# stored comment holds, and the author's channel id only because the
# mark cannot be decided without it. A name YouTube does not know fails
# the whole request, so a test holds this string to the fixture answer.
THREAD_FIELDS = (
    "items(id,snippet(totalReplyCount,"
    "topLevelComment(snippet(channelId,textDisplay,likeCount,publishedAt,"
    "updatedAt,parentId,authorChannelId))),"
    "replies/comments(snippet(channelId,textDisplay,likeCount,publishedAt,"
    "updatedAt,parentId,authorChannelId))),"
    "pageInfo/totalResults"
)

# YouTube's answer when a video's comments are turned off: a failure the
# step records as an empty reading rather than one it stops for.
COMMENTS_DISABLED = "commentsDisabled"

# YouTube's answer when it will not give a video's threads to this caller.
# A members-only video is one: the Data API returns the video as any other,
# with a comment count of its own, so nothing tells it off beforehand.
FORBIDDEN = "forbidden"


@dataclass(frozen=True, slots=True)
class VideoComments:
    """One video's threads, in YouTube's order, with YouTube's own count.

    ``total`` is the thread count YouTube reports — the count the
    worked-out top is a share of — and ``threads`` the at most ``cap``
    the page held, cleaned of every author.
    """

    threads: list[dict[str, Any]]
    total: int


async def read_video_comments(
    youtube: YouTube, *, video_id: str, cap: int
) -> VideoComments | None:
    """One video's comments: the first page of its threads, top first.

    ``None`` when YouTube no longer returns the video — the caller
    removes it as any other request removes it. An answer of no threads
    is a `VideoComments` of none: a video whose comments are turned off,
    and one whose threads YouTube will not give, never reach here, the
    request having failed with its own reason.
    """
    params = {
        "part": "snippet,replies",
        "videoId": video_id,
        "maxResults": str(cap),
        "order": "relevance",
        "textFormat": "plainText",
        "fields": THREAD_FIELDS,
    }
    body = await youtube.get("commentThreads.list", params)
    if body is None:
        return None
    threads = [strip_authors(thread) for thread in body.get("items") or []]
    total = int((body.get("pageInfo") or {}).get("totalResults") or 0)
    return VideoComments(threads=threads, total=total)


def _comments(thread: dict[str, Any]) -> list[dict[str, Any]]:
    """Every comment of a thread: the top level, then the replies."""
    snippet = thread.get("snippet")
    top = snippet.get("topLevelComment") if isinstance(snippet, dict) else None
    replies = thread.get("replies")
    rest = replies.get("comments") or [] if isinstance(replies, dict) else []
    return [comment for comment in (top, *rest) if isinstance(comment, dict)]


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class FetchedComments:
    """What one out-of-turn read of a video's comments did.

    ``withheld`` names YouTube's reason where it would not give the
    threads: the reading is recorded empty, and the command does not
    fail. ``removed`` is a video YouTube no longer returns, deleted here
    as any other request deletes one.
    """

    video_id: str
    stored: int = 0
    total: int = 0
    withheld: str | None = None
    removed: bool = False

    def line(self) -> str:
        if self.removed:
            return f"{self.video_id}: YouTube no longer returns it; removed"
        if self.withheld is not None:
            return (
                f"{self.video_id}: YouTube will not give its comments "
                f"({self.withheld}); recorded as an empty reading"
            )
        return (
            f"{self.video_id}: stored {self.stored} of {self.total} thread(s)"
        )


async def fetch_video_comments(
    database: Database,
    video_id: str,
    *,
    clock: Clock = _now,
) -> FetchedComments:
    """One stored video's top comment threads, read out of turn.

    What ``yt comments --fetch`` runs, and what a caller such as the topic
    radar invokes for one video. The first relevance-ordered page is read
    whatever the video's age, the backfill switch and the day's comment
    ceiling; the general pool's cap and a day YouTube declared over still
    hold it, as they hold every request. A video YouTube no longer
    returns is removed. Comments it withholds are recorded as an empty
    reading, as the scheduled step records them.

    The reading is an urgent one: before the first age it spends no age,
    so the scheduled 7-day and 28-day readings still run; past one, it
    fills that age too.

    ``YtVideoLookupError`` is raised where the video is not stored, before
    any request. ``MissingKeyError`` and the ledger's errors are raised as
    by any other request.
    """
    async with database.session() as session:
        video = await session.get(YtRawVideo, video_id)
    if video is None:
        raise YtVideoLookupError(f"no video {video_id} is stored")
    snippet = video.payload.get("snippet")
    published_at = moment_of(
        snippet.get("publishedAt") if isinstance(snippet, dict) else None
    )
    if published_at is None:
        raise YtVideoLookupError(
            f"{video_id}: its publication moment is not stored"
        )

    read_at = clock()
    withheld: str | None = None
    async with yt_client.youtube(database, YtCommand.COMMENTS) as youtube:
        try:
            found = await read_video_comments(
                youtube, video_id=video_id, cap=settings.comments_cap
            )
        except ApiError as error:
            if error.reason not in (COMMENTS_DISABLED, FORBIDDEN):
                raise
            withheld = error.reason
            found = VideoComments(threads=[], total=0)

    if found is None:
        async with database.session() as session:
            await remove_videos(session, [video_id])
        return FetchedComments(video_id=video_id, removed=True)

    async with database.session() as session:
        stored = (
            0
            if withheld is not None
            else await store_threads(
                session,
                video_id=video_id,
                threads=found.threads,
                read_at=read_at,
            )
        )
        await record_video_read(
            session,
            video_id=video_id,
            published_at=published_at,
            read_at=read_at,
            stored=stored,
            total=found.total,
            urgent=True,
        )
    return FetchedComments(
        video_id=video_id,
        stored=stored,
        total=found.total,
        withheld=withheld,
    )


def strip_authors(thread: dict[str, Any]) -> dict[str, Any]:
    """A thread whose comments carry the author's mark and nothing of the author.

    The mark is set only where ``authorChannelId`` still holds an id to
    read it off, so a thread cleaned once comes through a second cleaning
    unchanged — the author's own mark survives, as the rule says it must.

    In place, on the thread as the response carried it: the dict is
    freshly parsed from one answer and shared with nobody.
    """
    for comment in _comments(thread):
        snippet = comment.get("snippet")
        if not isinstance(snippet, dict):
            continue
        author = snippet.get("authorChannelId")
        author_id = author.get("value") if isinstance(author, dict) else None
        if author_id is not None:
            snippet["by_video_owner"] = author_id == snippet.get("channelId")
            for field in AUTHOR_FIELDS:
                snippet[field] = None
    return thread
