"""Reading one post's comment thread, and writing what it holds.

Two requests of our own, each after a gap and each through the flood
handling every other request of this project goes through — which is why
this is not Telethon's ``iter_messages(peer, reply_to=…)``: its iterator
issues its own pages, and a rate limit it met mid-thread would surface
where the failure classifier files it as the channel's fault. The same
mistake twice on the same method is what escalates a limit into a ban.

The thread's root comes from the discussion answer; the chat that answer
names is the peer every page is asked under, learned from the response
and carried by the session as every response's entities are. Nothing
resolves a username: the daily quota is not this pass's to spend.

Every comment is stored through the rule a post goes through, and the
schedule row hears about the read in the same transaction — one commit
for the comments and the stage they belong to, so a thread half read is
stored nowhere and stays due.
"""

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.dialects.postgresql import insert
from telethon import TelegramClient
from telethon.errors import RPCError
from telethon.tl.functions.messages import (
    GetDiscussionMessageRequest,
    GetRepliesRequest,
)
from telethon.utils import get_input_peer

from itgraph.config import settings
from itgraph.db.models import RawComment
from itgraph.db.tg_comments import DuePost, mark_unreadable, record_read
from itgraph.tg.backfill import (
    FloodWaitTooLong,
    cached_peer,
    waiting_out_floods,
)
from itgraph.tg.floods import FloodRecorder
from itgraph.tg.pacing import pace
from itgraph.tg.payload import encode_payload

__all__ = ["ReadOutcome", "read_thread"]

logger = logging.getLogger(__name__)

# Matched by class name, as the failure classifier matches: Telethon
# generates its error classes, and the set moves between versions. A
# chat that answers with one of these will answer with it again — the
# refusal is the chat's, not the post's — so none of the channel's
# posts is asked for again, and nothing is ever joined to ask.
REFUSALS = frozenset(
    {
        "ChannelPrivateError",
        "ChannelForbiddenError",
        "ChatForbiddenError",
        "InputChannelPrivateError",
    }
)

# The post itself is gone, or its thread with it: one empty reading, and
# the post is not asked for again at this age.
POST_GONE = "MsgIdInvalidError"

# The page size a thread is read in, the API's own ceiling.
PAGE = 100


@dataclass(frozen=True, slots=True)
class ReadOutcome:
    """What one thread read amounted to.

    ``halt`` is a rate limit too long to sleep off, which the caller
    answers by sliding the whole schedule; ``refused`` names a chat
    recorded as unreadable, which the caller counts.
    """

    stored: int = 0
    halt: FloodWaitTooLong | None = None
    refused: bool = False


def _is(error: BaseException, names: frozenset[str]) -> bool:
    return type(error).__name__ in names


async def read_thread(
    client: TelegramClient,
    session: Any,
    *,
    post: DuePost,
    recorder: FloodRecorder,
    now: datetime,
) -> ReadOutcome:
    """Read one post's thread whole, and store every comment it held.

    The peer comes from the session and nowhere else, as a poll's does.
    A thread longer than a page is read a page at a time, backwards from
    the lowest id the page before returned, until one comes back short.

    A refusal and a gone post are this function's to record, and neither
    is tried again. Everything else raises as a poll's does for the same
    cause — a peer the session does not hold, a timeout, a rate limit
    too long to sleep off, a server error — and the caller holds the
    post for an hour, as it holds a walk.

    Does not commit. The caller owns the transaction boundary.
    """
    peer = await cached_peer(
        client, tg_id=post.channel_id, username=post.username
    )

    await pace(settings.watch_request_delay)
    try:
        answer = await waiting_out_floods(
            lambda: client(
                GetDiscussionMessageRequest(peer=peer, msg_id=post.msg_id)
            ),
            recorder,
        )
    except RPCError as error:
        return await _refused_or_gone(session, post=post, error=error, now=now)

    root = min(answer.messages, key=lambda message: message.id)
    chat = next(
        chat for chat in answer.chats if chat.id == root.peer_id.channel_id
    )
    chat_peer = get_input_peer(chat)

    payloads: dict[int, dict[str, Any]] = {}
    offset_id = 0
    offset_date: Any = None
    # The offsets are Telethon's own: the oldest message of a page is
    # where the next page starts. The bound is what keeps a page that
    # does not move from being asked for forever — a thread is no longer
    # than the count the schedule last saw, give or take a page for
    # comments written since.
    max_pages = post.newest_comments // PAGE + 3
    pages = 0
    while True:
        await pace(settings.watch_request_delay)
        request = GetRepliesRequest(
            peer=chat_peer,
            msg_id=root.id,
            offset_id=offset_id,
            offset_date=offset_date,
            add_offset=0,
            limit=PAGE,
            max_id=0,
            min_id=0,
            hash=0,
        )

        def ask(request: Any = request) -> Any:
            return client(request)

        try:
            page = await waiting_out_floods(ask, recorder)
        except RPCError as error:
            return await _refused_or_gone(
                session, post=post, error=error, now=now
            )
        for message in page.messages:
            payloads[message.id] = encode_payload(message)
        if len(page.messages) < PAGE:
            break
        oldest = min(page.messages, key=lambda message: message.id)
        pages += 1
        if (offset_id and oldest.id >= offset_id) or pages >= max_pages:
            logger.warning(
                "comments of %d/%d: stopped after %d page(s), %d stored",
                post.channel_id,
                post.msg_id,
                pages,
                len(payloads),
            )
            break
        offset_id = oldest.id
        offset_date = oldest.date

    rows = [
        {
            "channel_id": post.channel_id,
            "msg_id": post.msg_id,
            "comment_id": comment_id,
            "read_at": now,
            "payload": payload,
        }
        for comment_id, payload in payloads.items()
    ]
    if rows:
        statement = (
            insert(RawComment)
            .values(rows)
            .on_conflict_do_nothing(
                index_elements=[
                    RawComment.channel_id,
                    RawComment.msg_id,
                    RawComment.comment_id,
                    RawComment.read_at,
                ]
            )
        )
        await session.execute(statement)
    await record_read(
        session,
        channel_id=post.channel_id,
        msg_id=post.msg_id,
        published_at=post.published_at,
        read_at=now,
        stored=len(rows),
    )
    return ReadOutcome(stored=len(rows))


async def _refused_or_gone(
    session: Any, *, post: DuePost, error: RPCError, now: datetime
) -> ReadOutcome:
    """The two answers that end a post's asking, whatever request said them.

    A refusal records the chat and nothing of the post. A post gone
    records an empty reading, so the schedule's stage is spent and the
    post is not asked for twice at one age.
    """
    if _is(error, REFUSALS):
        logger.info(
            "comments of %d/%d refused: %s",
            post.channel_id,
            post.msg_id,
            type(error).__name__,
        )
        await mark_unreadable(
            session,
            channel_id=post.channel_id,
            reason=type(error).__name__,
            at=now,
        )
        return ReadOutcome(refused=True)
    if _is(error, frozenset({POST_GONE})):
        await record_read(
            session,
            channel_id=post.channel_id,
            msg_id=post.msg_id,
            published_at=post.published_at,
            read_at=now,
            stored=0,
        )
        return ReadOutcome()
    raise error
