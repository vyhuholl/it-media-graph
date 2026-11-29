"""A YouTube comment names its author, and the thread is stored without them.

The fixture is one synthetic thread, in the shape ``commentThreads.list``
returns: a top-level comment by a stranger, a reply by a stranger, and a
reply by the video's own channel. Every name, id and URL is spelled to
look it.
"""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from ytfakes import FakeYouTube

from itgraph.db.session import Database
from itgraph.yt.comments import AUTHOR_FIELDS, strip_authors

FIXTURE: dict[str, Any] = json.loads(
    (
        Path(__file__).parent / "fixtures" / "yt_comment_threads.json"
    ).read_text()
)
OWNER = FIXTURE["video_channel_id"]
STRANGER = "UCfake" + "1" * 18


def comments(thread: dict[str, Any]) -> list[dict[str, Any]]:
    """Every comment of a thread: the top level, then the replies."""
    top = thread["snippet"]["topLevelComment"]
    replies = (thread.get("replies") or {}).get("comments") or []
    return [top, *replies]


def test_every_author_field_is_gone_and_the_text_is_not() -> None:
    thread = strip_authors(copy.deepcopy(FIXTURE["threads"][0]))
    original = FIXTURE["threads"][0]
    for stored, received in zip(comments(thread), comments(original)):
        snippet = stored["snippet"]
        received_snippet = received["snippet"]
        for field in AUTHOR_FIELDS:
            assert snippet[field] is None, field
        for kept in ("textDisplay", "likeCount", "publishedAt", "updatedAt"):
            assert snippet[kept] == received_snippet[kept], kept


def test_the_authors_own_reply_is_marked_and_nobody_else_is() -> None:
    thread = strip_authors(copy.deepcopy(FIXTURE["threads"][0]))
    marks = [
        (comment["id"], comment["snippet"].get("by_video_owner"))
        for comment in comments(thread)
    ]
    assert marks == [
        ("UgzfakeComment0001", False),
        ("UgzfakeComment0001.fakeReply0001", False),
        ("UgzfakeComment0001.fakeReply0002", True),
    ]


def test_no_author_remains_anywhere_in_the_stored_thread() -> None:
    thread = strip_authors(copy.deepcopy(FIXTURE["threads"][0]))
    stored = json.dumps(thread)
    assert "A Fake Stranger" not in stored
    assert "The Fake Video Owner" not in stored
    assert "example.org" not in stored
    assert STRANGER not in stored
    # The video's own channel stays: it is a channel, not a person.
    assert OWNER in stored


def test_removing_twice_changes_nothing() -> None:
    once = strip_authors(copy.deepcopy(FIXTURE["threads"][0]))
    assert strip_authors(once) == once


def test_a_thread_without_authors_comes_back_equal() -> None:
    thread = strip_authors(copy.deepcopy(FIXTURE["threads"][0]))
    assert strip_authors(thread) == thread


# --- the request ---------------------------------------------------------


import httpx
from ytfakes import no_sleep, use_key

from itgraph.db.models import YtCommand
from itgraph.yt.client import youtube
from itgraph.yt.comments import (
    COMMENTS_DISABLED,
    THREAD_FIELDS,
    read_video_comments,
)
from itgraph.yt.errors import ApiError

VIDEO = "fakeVid0001"
OWNER = FIXTURE["video_channel_id"]
STRANGER = "UCfake" + "1" * 18


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    use_key(monkeypatch)


def a_comment(number: int, *, author: str = STRANGER) -> dict[str, Any]:
    """A comment resource as `fields` leaves it, with every author field."""
    return {
        "kind": "youtube#comment",
        "id": f"fakecomment{number:04d}",
        "snippet": {
            "channelId": OWNER,
            "videoId": VIDEO,
            "textDisplay": f"a fake comment {number}",
            "authorDisplayName": "A Fake Stranger",
            "authorProfileImageUrl": "https://example.org/fake/a.png",
            "authorChannelUrl": f"https://www.youtube.com/channel/{author}",
            "authorChannelId": {"value": author},
            "likeCount": 5,
            "publishedAt": "2026-11-05T09:00:00Z",
            "updatedAt": "2026-11-05T09:00:00Z",
        },
    }


def a_thread(
    number: int, *, replies: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    thread: dict[str, Any] = {
        "kind": "youtube#commentThread",
        "id": f"fakethread{number:04d}",
        "snippet": {
            "channelId": OWNER,
            "videoId": VIDEO,
            "topLevelComment": a_comment(number),
            "totalReplyCount": len(replies or []),
            "isPublic": True,
        },
    }
    if replies is not None:
        thread["replies"] = {"comments": replies}
    return thread


def a_body(threads: list[dict[str, Any]], *, total: int) -> dict[str, Any]:
    return {"items": threads, "pageInfo": {"totalResults": total}}


async def read(database: Database, fake: FakeYouTube, *, cap: int = 50):
    async with youtube(
        database, YtCommand.REFRESH, transport=fake.transport(), sleep=no_sleep
    ) as connected:
        return await read_video_comments(connected, video_id=VIDEO, cap=cap)


async def test_one_request_asks_relevance_and_the_declared_fields(
    database: Database,
) -> None:
    fake = FakeYouTube(comment_threads={VIDEO: a_body([a_thread(1)], total=1)})
    await read(database, fake)

    calls = fake.calls("commentThreads")
    assert len(calls) == 1
    asked = calls[0]
    assert asked["order"] == "relevance"
    assert asked["textFormat"] == "plainText"
    assert asked["maxResults"] == "50"
    assert asked["part"] == "snippet,replies"
    assert asked["videoId"] == VIDEO
    assert asked["fields"] == THREAD_FIELDS


def test_every_comment_field_named_is_on_the_privacy_page() -> None:
    page = (Path(__file__).parent.parent / "docs" / "privacy.html").read_text()
    comments = page[page.index("The comments of those videos") :]
    comments = comments[: comments.index("</li>")]
    declared = {
        "textDisplay": "its text",
        "likeCount": "its like count",
        "publishedAt": "its dates",
        "updatedAt": "its dates",
        "channelId": "the id of the channel that made the video",
        "parentId": "the id of the comment it answers",
        "authorChannelId": "the author's channel id",
    }
    for field, phrase in declared.items():
        assert field in THREAD_FIELDS, field
        assert phrase in comments, phrase


async def test_a_video_with_more_threads_than_a_page_keeps_one_page(
    database: Database,
) -> None:
    threads = [a_thread(number) for number in range(50)]
    fake = FakeYouTube(comment_threads={VIDEO: a_body(threads, total=240)})
    found = await read(database, fake)
    assert found is not None
    assert len(found.threads) == 50
    assert found.total == 240
    assert len(fake.calls("commentThreads")) == 1


async def test_a_thread_keeps_the_replies_its_page_carries(
    database: Database,
) -> None:
    threads = [
        a_thread(
            1,
            replies=[a_comment(9001, author=OWNER), a_comment(9002)],
        )
    ]
    fake = FakeYouTube(comment_threads={VIDEO: a_body(threads, total=40)})
    found = await read(database, fake)
    assert found is not None
    stored = json.dumps(found.threads)
    assert "fakecomment9001" in stored
    assert found.threads[0]["snippet"]["totalReplyCount"] == 2


async def test_a_video_youtube_no_longer_returns_answers_none(
    database: Database,
) -> None:
    fake = FakeYouTube()
    fake.queued = [httpx.Response(404, json={"error": {"code": 404}})]
    assert await read(database, fake) is None


async def test_comments_turned_off_arrive_as_their_own_failure(
    database: Database,
) -> None:
    from ytfakes import error_body

    fake = FakeYouTube()
    fake.queued = [
        httpx.Response(403, json=error_body(403, COMMENTS_DISABLED))
    ]
    with pytest.raises(ApiError) as caught:
        await read(database, fake)
    assert caught.value.reason == COMMENTS_DISABLED
