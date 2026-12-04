"""The message that answers an alert with the top comments of its post or
video: what it says, and how it fits one message.

The scenarios of "The Message Names The Post And Links To It", "Each
Comment Is Shown With Its Count And Its Text" and "A Top Too Long For One
Message Goes As One" (alert-comment-followups), over pure functions. The
top is given to the message in the top's order, as the loader works it
out; ids are small and patterned, and no text is a real comment's.
"""

import re
from datetime import UTC, datetime

from itgraph.bot.render import (
    MESSAGE_LIMIT,
    render_tg_top_comments,
    render_yt_top_comments,
    units,
)
from itgraph.db.tg_comments import CommentLine, PostTop
from itgraph.db.yt_comments import ReplyLine, ThreadLine, VideoTop

READ = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
POST_LINK = "https://t.me/fake_followups/700"
VIDEO_LINK = "https://www.youtube.com/watch?v=fakeVid0001"
LEFT_OUT = re.compile(
    r"…из топа не показано ещё (\d+) (комментарий|комментария|комментариев)"
)


def comment(
    number: int, reactions: int, text: str | None = None
) -> CommentLine:
    """A comment as the loader hands it over; no ``text`` is one without."""
    return CommentLine(
        comment_id=number,
        date="2026-11-20T13:00:00+00:00",
        reactions=reactions,
        text=f"a fake comment {number}" if text is None else text,
    )


def top(*comments: CommentLine) -> PostTop:
    return PostTop(
        channel="A Fake Channel",
        published_at=None,
        total=len(comments),
        read_at=READ,
        comments=list(comments),
    )


def thread(
    number: int, likes: int, *, owner: bool = False, text: str | None = None
) -> ThreadLine:
    """A thread whose top-level comment is as said, carrying a reply; no
    ``text`` is a top-level comment without one."""
    return ThreadLine(
        thread_id=f"fakethread{number:04d}",
        date=None,
        likes=likes,
        text=f"a fake comment {number}" if text is None else text,
        by_video_owner=owner,
        replies=[
            ReplyLine(
                date=None,
                likes=1,
                text=f"a fake reply {number}",
                by_video_owner=not owner,
            )
        ],
    )


def video_top(*threads: ThreadLine) -> VideoTop:
    return VideoTop(
        channel="A Fake Channel",
        published_at=None,
        total=len(threads),
        read_at=READ,
        threads=list(threads),
    )


def telegram(
    comments: list[CommentLine], *, username: str | None = "fake_followups"
) -> str:
    return render_tg_top_comments(
        top(*comments),
        channel_title="A Fake Channel",
        channel_username=username,
        msg_id=700,
    )


def video(
    threads: list[ThreadLine], *, title: str | None = "A fake video"
) -> str:
    return render_yt_top_comments(
        video_top(*threads),
        title=title,
        channel_title="A Fake Channel",
        video_id="fakeVid0001",
    )


# --- the post and its link ------------------------------------------------


def test_a_telegram_post() -> None:
    """The heading, the channel and the link; then the comments, most
    reactions first, each with its count and its text in italics."""
    message = telegram([comment(701, 11), comment(702, 5), comment(703, 1)])

    assert message == (
        "👄 <b>Топ комментариев</b> к посту A Fake Channel\n"
        f"{POST_LINK}\n\n"
        "11👍 <i>a fake comment 701</i>\n\n"
        "5👍 <i>a fake comment 702</i>\n\n"
        "1👍 <i>a fake comment 703</i>"
    )


def test_a_youtube_video() -> None:
    """The heading, the video and its channel, the link; then the comments
    in YouTube's order with their likes."""
    message = video([thread(1, 30), thread(2, 3)])

    assert message == (
        "👄 <b>Топ комментариев</b> к видео A fake video — A Fake Channel\n"
        f"{VIDEO_LINK}\n\n"
        "30👍 <i>a fake comment 1</i>\n\n"
        "3👍 <i>a fake comment 2</i>"
    )


def test_a_channel_without_a_username() -> None:
    """The channel is named and no link is given — and a comment without
    text has no link either, so it is left out and counted."""
    message = telegram([comment(701, 11), comment(702, 5, "")], username=None)

    assert message == (
        "👄 <b>Топ комментариев</b> к посту A Fake Channel\n\n"
        "11👍 <i>a fake comment 701</i>\n\n"
        "…из топа не показано ещё 1 комментарий"
    )


def test_a_video_without_a_title_and_without_a_stored_channel() -> None:
    """Named as a video without a title, with no channel beside it; the
    link is still the video's."""
    message = render_yt_top_comments(
        video_top(thread(1, 30)),
        title=None,
        channel_title=None,
        video_id="fakeVid0001",
    )

    assert message.startswith(
        f"👄 <b>Топ комментариев</b> к видео без названия\n{VIDEO_LINK}\n\n"
    )


# --- each comment ---------------------------------------------------------


def test_a_comment_without_reactions() -> None:
    """No count before its text."""
    message = telegram([comment(701, 0)])

    assert message.endswith("\n\n<i>a fake comment 701</i>")


def test_a_comment_without_text_on_telegram() -> None:
    """Its count and a link to the comment, in the post's thread, and no
    italics."""
    message = telegram([comment(701, 11, "")])

    assert message.endswith(f"\n\n11👍 {POST_LINK}?comment=701")


def test_a_comment_without_text_or_reactions_on_telegram() -> None:
    message = telegram([comment(701, 0, "")])

    assert message.endswith(f"\n\n{POST_LINK}?comment=701")


def test_a_comment_without_text_on_youtube() -> None:
    message = video([thread(1, 3, owner=True, text="")])

    assert message.endswith(f"\n\n3👍 {VIDEO_LINK}&lc=fakethread0001")


def test_a_comment_with_markup_in_its_text() -> None:
    """The message is HTML: a `<` or `&` in a comment or a title would be
    refused by Telegram on every attempt."""
    message = render_tg_top_comments(
        top(comment(701, 5, "if a < b && c > d")),
        channel_title="Dev & Ops",
        channel_username="fake_followups",
        msg_id=700,
    )

    assert "к посту Dev &amp; Ops\n" in message
    assert message.endswith("\n\n5👍 <i>if a &lt; b &amp;&amp; c &gt; d</i>")


def test_a_thread_with_replies() -> None:
    """The top-level comment as any other, with no mark; neither reply."""
    message = video([thread(1, 30, owner=True), thread(2, 3)])

    assert "30👍 <i>a fake comment 1</i>" in message
    assert "fake reply" not in message
    assert "author" not in message.lower()


# --- what fits one message ------------------------------------------------


def test_fifty_comments_go_as_one_message() -> None:
    """Whole and in order as many as fit; the last line counts the rest."""
    comments = [
        comment(700 + n, 50 - n, f"comment {n} " + "слово " * 20)
        for n in range(50)
    ]

    message = telegram(comments)

    assert units(message) <= MESSAGE_LIMIT
    whole = [c for c in comments if f"<i>{c.text}</i>" in message]
    # The first of the top, whole and in order, and nothing after a gap.
    assert whole == comments[: len(whole)]
    assert 0 < len(whole) < 50
    shown = message.count("👍 <i>")
    # One more than the whole ones: the first that did not fit, cut.
    assert shown in (len(whole), len(whole) + 1)
    (last,) = message.rsplit("\n\n", 1)[1:]
    counted = LEFT_OUT.fullmatch(last)
    assert counted is not None, last
    assert int(counted[1]) == 50 - shown


def test_one_comment_longer_than_a_message() -> None:
    """Shown cut at its end, and the message stays within the limit."""
    message = telegram([comment(701, 5, "слово " * 1500), comment(702, 1)])

    assert units(message) <= MESSAGE_LIMIT
    assert "5👍 <i>слово" in message
    assert message.index("…</i>") < message.index("…из топа")
    assert "<i>a fake comment 702</i>" not in message
    assert message.endswith("…из топа не показано ещё 1 комментарий")


def test_a_cut_comment_never_splits_an_entity() -> None:
    """The text is cut before it is escaped: every entity in what is shown
    is whole, wherever the cut fell."""
    message = telegram([comment(701, 5, "<&>" * 3000)])

    assert units(message) <= MESSAGE_LIMIT
    body = message.rsplit("\n\n", 1)[1]
    assert body.startswith("5👍 <i>&lt;&amp;&gt;")
    assert body.endswith("…</i>")
    assert "&amp;" in body
    assert re.search(r"&(?!amp;|lt;|gt;|quot;)", body) is None


def test_a_top_of_one_comment_has_no_last_line() -> None:
    message = telegram([comment(701, 5)])

    assert "не показано" not in message
    assert message.endswith("<i>a fake comment 701</i>")


def test_a_top_of_one_comment_cut_has_no_last_line_either() -> None:
    """Nothing is left out after the last comment, so nothing is counted."""
    message = telegram([comment(701, 5, "слово " * 1500)])

    assert units(message) <= MESSAGE_LIMIT
    assert "не показано" not in message
    assert message.endswith("…</i>")
