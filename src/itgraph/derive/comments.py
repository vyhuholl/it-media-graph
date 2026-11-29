"""The top comments of a post or a video, worked out from what is stored.

A ranking and never a table: every caller asks afresh, so a change to the
rule moves no data and refetches nothing. The number and the orders live
here and nowhere else, which is what makes them one rule rather than one
per reader.

On Telegram a comment's standing is what its reader sees: the reactions it
carried when it was read, the oldest first where they tie. On YouTube it
is YouTube's own relevance order, as the reading stored it. The number is
a share of the item's own comment count, clamped — never the channel's
level, which describes the channel and not the post.
"""

import math
from datetime import UTC, datetime
from typing import Any

from itgraph.config import settings
from itgraph.derive.metrics import counters_of

__all__ = ["telegram_order", "top_count", "youtube_order"]


def reaction_total(payload: dict[str, Any]) -> int:
    """Every reaction a comment carried, summed across the emoji.

    Read through the same parser the readings use, so the two never
    disagree about what a reaction is.
    """
    counters = counters_of(payload)
    if counters is None or not counters.reactions:
        return 0
    return sum(counters.reactions.values())


def top_count(total: int) -> int:
    """How many comments the top of an item with ``total`` of them holds.

    ``clamp(ceil(k·C), floor, cap)``, from the settings: a thread of few
    comments is its own top, a thread of many is capped, and the floor
    keeps a quiet post's top worth reading at all.
    """
    if total <= 0:
        return 0
    return max(
        settings.comments_floor,
        min(settings.comments_cap, math.ceil(settings.comments_share * total)),
    )


def telegram_order(payloads: dict[int, dict[str, Any]]) -> list[int]:
    """Comment ids, the top first: reactions, then the older, then the lower id.

    The tie-break is the comment's own id as well as its date: two
    comments inside one second, which a busy thread can hold, come out in
    a stable order either way. A comment whose payload holds no date
    ranks last among its reactions — a date is part of what was read, and
    inventing one would rank it against nothing. A group whose comments
    carry no reactions therefore yields its earliest comments, which is
    what every reader of the thread has seen.
    """
    fallback = datetime.min.replace(tzinfo=UTC)

    def key(comment_id: int) -> tuple[int, datetime, int]:
        payload = payloads[comment_id]
        date = payload.get("date")
        moment = datetime.fromisoformat(str(date)) if date else fallback
        return (-reaction_total(payload), moment, comment_id)

    return sorted(payloads, key=key)


def youtube_order(threads: list[dict[str, Any]]) -> list[str]:
    """Thread ids in YouTube's relevance order, as the reading stored them.

    The position each row was stored with is the order; the ids come
    back in it without YouTube being asked to rank anything again.
    """
    return [thread["id"] for thread in threads]
