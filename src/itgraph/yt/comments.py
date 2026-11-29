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
from typing import Any

from itgraph.yt.client import YouTube

__all__ = [
    "AUTHOR_FIELDS",
    "COMMENTS_DISABLED",
    "FORBIDDEN",
    "THREAD_FIELDS",
    "VideoComments",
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
