"""Asking YouTube for channels: by id, by handle, by legacy name.

All three are ``channels.list``, one unit a call. Ids go fifty to a call;
a handle or a legacy name goes alone, because the API takes one of each.
A lookup asks for a handle's or a legacy name's channel id alone
(``ID_ONLY_PARTS``, ``ID_ONLY_FIELDS``). What comes back is the channel
resource as YouTube sent it — storing it is the caller's business, and
nothing here reads beyond ``id``.
"""

import logging
from collections.abc import Iterable, Sequence
from itertools import batched
from typing import Any

from itgraph.db.models import YtCommand
from itgraph.db.session import Database
from itgraph.db.yt_quota import QuotaError
from itgraph.yt import client as yt_client
from itgraph.yt.client import YouTube
from itgraph.yt.errors import MissingKeyError, YtError

__all__ = [
    "FIELDS",
    "IDS_PER_CALL",
    "ID_ONLY_FIELDS",
    "ID_ONLY_PARTS",
    "PARTS",
    "Resource",
    "buy",
    "by_handle",
    "by_ids",
    "by_username",
]

logger = logging.getLogger(__name__)

Resource = dict[str, Any]

METHOD = "channels.list"

# What review shows, what the poll loop needs — the video count that
# triggers a listing, the uploads playlist it lists — and nothing else.
# The price is per call, not per part, so "greedy when collecting" would
# take everything; the privacy policy lists what is read. `fields` holds
# the request to
# that list inside the parts: a part alone would also bring thumbnails
# and localizations, and the branding, status and topic parts this used
# to ask for brought keywords, banners and flags nothing read and the
# page never mentioned. A field added here is a line added there.
PARTS = "snippet,contentDetails,statistics"
FIELDS = (
    "items(id,"
    "snippet(title,description,customUrl,country,defaultLanguage),"
    "contentDetails/relatedPlaylists/uploads,"
    "statistics(viewCount,subscriberCount,hiddenSubscriberCount,videoCount))"
)

# A lookup of the channel behind a linked handle or legacy name: its id
# and nothing else. The channel is usually outside the inventory, and
# all a lookup needs is which channel it is; should it become a
# candidate, the refresh fetches its data like any record's.
ID_ONLY_PARTS = "id"
ID_ONLY_FIELDS = "items(id)"

# The most `id` takes in one call. `maxResults` is set to the same: it
# defaults to five, and whether it caps an id lookup is not documented —
# so it is made not to matter.
IDS_PER_CALL = 50


def _resources(body: Resource | None) -> dict[str, Resource]:
    """The channels in a response, by id. No ``items`` means none."""
    if body is None:
        return {}
    items: Iterable[Resource] = body.get("items") or ()
    return {item["id"]: item for item in items if "id" in item}


async def by_ids(youtube: YouTube, ids: Sequence[str]) -> dict[str, Resource]:
    """The channels YouTube returns for these ids.

    An id YouTube does not return is absent from the result — that is how
    a channel that is gone shows itself. If a whole call is answered 404,
    which the documentation lists for `id` without saying whether one
    dead id can cause it, each id in it is asked for alone: one dead
    channel must not cost forty-nine live ones their answer.
    """
    found: dict[str, Resource] = {}
    for batch in batched(dict.fromkeys(ids), IDS_PER_CALL):
        body = await youtube.get(
            METHOD,
            {
                "part": PARTS,
                "fields": FIELDS,
                "id": ",".join(batch),
                "maxResults": str(IDS_PER_CALL),
            },
        )
        if body is None and len(batch) > 1:
            for one in batch:
                found |= _resources(
                    await youtube.get(
                        METHOD, {"part": PARTS, "fields": FIELDS, "id": one}
                    )
                )
            continue
        found |= _resources(body)
    return found


async def buy(
    database: Database, ids: Sequence[str], *, command: YtCommand
) -> dict[str, Resource]:
    """The payloads of these channels, bought under ``command``.

    :func:`by_ids` over them all, as the command that raises them runs:
    the rising selection's and the unattended affiliation detection's, so
    a card is titled the day it is sent. Empty, and nothing the matter,
    when no key is configured — a test environment's — or YouTube
    refuses: a card without a title is the fallback, not a reason to lose
    what was raised with the buy, and the refresh fetches the rest.

    Through the client's module, as the refresh does, so a test can put a
    fake API behind the same call the job makes.
    """
    if not ids:
        return {}
    try:
        async with yt_client.youtube(database, command) as client:
            return await by_ids(client, ids)
    except MissingKeyError:
        return {}
    except (QuotaError, YtError) as exc:
        logger.warning(
            "could not buy the payloads of %d channel(s): %s", len(ids), exc
        )
        return {}


async def by_handle(
    youtube: YouTube,
    handle: str,
    *,
    parts: str = PARTS,
    fields: str = FIELDS,
) -> Resource | None:
    """The channel holding this handle, or ``None``."""
    body = await youtube.get(
        METHOD, {"part": parts, "fields": fields, "forHandle": f"@{handle}"}
    )
    return next(iter(_resources(body).values()), None)


async def by_username(
    youtube: YouTube,
    name: str,
    *,
    parts: str = PARTS,
    fields: str = FIELDS,
) -> Resource | None:
    """The channel behind a legacy ``/user/`` name, or ``None``."""
    body = await youtube.get(
        METHOD, {"part": parts, "fields": fields, "forUsername": name}
    )
    return next(iter(_resources(body).values()), None)
