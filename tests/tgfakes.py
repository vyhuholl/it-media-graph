"""Stand-ins for Telethon objects. Nothing here touches a socket."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from telethon.errors import FloodWaitError
from telethon.tl.types import Channel as TLChannel
from telethon.tl.types import User as TLUser
from telethon.tl.types import Username


def tl_channel(
    tg_id: int,
    *,
    username: str | None = None,
    title: str = "",
    megagroup: bool = False,
    usernames: Sequence[Username] | None = None,
) -> TLChannel:
    """A real Telethon ``Channel``, so ``isinstance`` checks are honest.

    Resolution accepts only a genuine ``Channel``; the fake must return
    the real type, not a look-alike, or the acceptance test proves
    nothing. ``usernames`` is the list a channel with several usernames
    carries them by, its main one first.
    """
    return TLChannel(
        id=tg_id,
        title=title,
        photo=None,
        date=datetime(2026, 1, 1, tzinfo=UTC),
        username=username,
        megagroup=megagroup,
        usernames=usernames,
    )


def tl_user(tg_id: int, *, bot: bool = False) -> TLUser:
    """A real Telethon ``User`` — what a mention of a person resolves to."""
    return TLUser(id=tg_id, bot=bot)


class FakeEntity:
    """A Telethon channel, chat or user entity."""

    def __init__(self, record: dict[str, Any]) -> None:
        self.id = record["id"]
        self.title = record["title"]
        # Telethon's basic-group entity has no username attribute at
        # all, so an absent username is absent, not None.
        if record["username"] is not None:
            self.username = record["username"]
        # A channel with several usernames carries them as a list, its
        # main one first.
        if record.get("usernames") is not None:
            self.usernames = [
                Username(
                    one["username"],
                    editable=one.get("editable"),
                    active=one.get("active"),
                )
                for one in record["usernames"]
            ]


class FakeDialog:
    """A ``telethon.tl.custom.Dialog``.

    A supergroup is both a channel and a group, exactly as Telethon
    reports it.
    """

    def __init__(self, record: dict[str, Any]) -> None:
        self.entity = FakeEntity(record)
        self.is_user = record["type"] == "user"
        self.is_group = record["type"] in {"group", "megagroup"}
        self.is_channel = record["type"] in {"channel", "megagroup"}


def message_to_dict() -> dict[str, Any]:
    """A message shaped the way Telethon's ``.to_dict()`` shapes one.

    Synthetic throughout — invented ids, invented text. What it reproduces
    faithfully is the *shape*: the ``_`` type tags, the nesting, and the
    two types the standard JSON encoder rejects. ``date`` is a datetime
    and ``file_reference`` is raw bytes, and both appear at more than one
    depth, including inside a list.
    """
    return {
        "_": "Message",
        "id": 4242,
        "peer_id": {"_": "PeerChannel", "channel_id": 1000000001},
        "date": datetime(2026, 3, 14, 9, 26, 53, tzinfo=UTC),
        "message": "смотрите, что нашли в опенсорсе",
        "out": False,
        "silent": False,
        "views": 1337,
        "edit_date": None,
        # A forward is what the whole graph is built from, and it carries
        # a date of its own.
        "fwd_from": {
            "_": "MessageFwdHeader",
            "date": datetime(2026, 3, 13, 18, 2, 11, tzinfo=UTC),
            "from_id": {"_": "PeerChannel", "channel_id": 1000000002},
            "post_author": None,
        },
        "media": {
            "_": "MessageMediaPhoto",
            "photo": {
                "_": "Photo",
                "id": 5555555555555555555,
                "access_hash": -1234567890123456789,
                "file_reference": b"\x02\x9a\xff\x00binary-ish",
                "date": datetime(2026, 3, 14, 9, 26, 50, tzinfo=UTC),
                "sizes": [
                    {
                        "_": "PhotoStrippedSize",
                        "type": "i",
                        "bytes": b"\x01\x1a",
                    },
                    {"_": "PhotoSize", "type": "m", "w": 320, "h": 240},
                ],
            },
        },
        "entities": [
            {"_": "MessageEntityUrl", "offset": 0, "length": 12},
            {"_": "MessageEntityMention", "offset": 20, "length": 8},
        ],
        "restriction_reason": [],
    }


class FakeMessage:
    """Anything with a ``.to_dict()``, which is all the encoder wants."""

    def __init__(self, payload: dict[str, Any] | None = None) -> None:
        self._payload = payload if payload is not None else message_to_dict()

    def to_dict(self) -> dict[str, Any]:
        return self._payload


class FakeChannel:
    """A resolved channel or chat entity."""

    def __init__(
        self,
        tg_id: int,
        username: str | None = None,
        title: str | None = None,
    ) -> None:
        self.id = tg_id
        self.title = title
        if username is not None:
            self.username = username


class FakeDiscussionPeer:
    """The ``peer_id`` of a thread's root message: the discussion chat."""

    def __init__(self, channel_id: int) -> None:
        self.channel_id = channel_id


class FakeDiscussionMessage:
    """The lowest-id message of a discussion answer: the thread's root.

    Only what the read reads: the id, and the chat its peer names.
    """

    def __init__(self, msg_id: int, chat_id: int) -> None:
        self.id = msg_id
        self.chat_id = chat_id
        self.peer_id = FakeDiscussionPeer(chat_id)


class FakeDiscussion:
    """The answer to ``messages.getDiscussionMessage``.

    The chats are real Telethon ``Channel`` objects, so the read can
    match on ``.id`` and turn one into an input peer exactly as it does
    against the API.
    """

    def __init__(
        self,
        messages: list[FakeDiscussionMessage],
        chats: list[Any],
    ) -> None:
        self.messages = messages
        self.chats = chats


class FakeReplies:
    """One page of ``messages.getReplies``, newest first."""

    def __init__(self, messages: list[FakeHistoryMessage]) -> None:
        self.messages = messages


class FakeSession:
    """The session file's entity cache, and nothing else.

    Exists because production asks the *session* for a peer, not the
    client. The difference is the whole point of that code: the client
    would go to ``contacts.resolveUsername`` on a miss, and the session
    just says no. A fake that answered on the client would let a
    regression through silently, which is the one thing this cache is
    guarding against.

    Synchronous, like Telethon's bundled SQLite session — the caller
    wraps it in ``maybe_async``, so both shapes work and this is the one
    the real code meets.

    **Keyed by channel id**, like the real entity table, whose username
    column is nullable and empty for any channel that publishes its
    handle through the newer multiple-usernames list. A fake keyed by
    name would answer lookups the real session cannot, which is exactly
    the regression that stranded six channels.
    """

    def __init__(self, cached_peers: dict[int, Any]) -> None:
        self.cached_peers = cached_peers
        self.lookups: list[Any] = []
        self.saves = 0

    def get_input_entity(self, ref: Any) -> Any:
        self.lookups.append(ref)
        if isinstance(ref, str):
            # The real session can answer by name; production deliberately
            # no longer asks that way, so answering here would hide a
            # regression rather than model one.
            raise TypeError(
                "the session is keyed by channel id, not by username"
            )
        key = ref if isinstance(ref, int) else ref.channel_id
        try:
            return self.cached_peers[key]
        except KeyError:
            raise ValueError(f"no cached peer for {key}") from None

    def save(self) -> None:
        """Commit the learned entities. Counted, so a test can prove it ran.

        Synchronous, like Telethon's bundled SQLite session — production
        wraps it in ``maybe_async``, so both shapes work and this is the
        one the real code meets.
        """
        self.saves += 1


class FakeInputPeer:
    """What ``get_input_entity`` answers with: an ``InputPeerChannel``.

    Spells the id ``channel_id``, not ``id``, because that is what
    Telethon's real input peer does — and the difference is not cosmetic
    here. An input peer is the argument that keeps a request from
    reaching ``contacts.resolveUsername``, so a fake that let ``.id``
    work would hide the one shape change the production code makes.
    """

    def __init__(self, channel: FakeChannel) -> None:
        self.channel_id = channel.id
        # Present because a real one carries it; nothing here reads it.
        self.access_hash = -channel.id


class FakeFullChannel:
    """A ``messages.ChatFull``, as ``GetFullChannelRequest`` returns one.

    The response already carries the linked chat in ``chats``, which is
    why resolving the link costs no second request.
    """

    def __init__(
        self,
        channel: FakeChannel,
        *,
        linked_chat: FakeChannel | None = None,
        about: str = "",
    ) -> None:
        self.full_chat = FakeChannelFull(
            channel.id,
            linked_chat_id=None if linked_chat is None else linked_chat.id,
            about=about,
        )
        self.chats = [channel] + ([linked_chat] if linked_chat else [])
        self.users: list[Any] = []

    def to_dict(self) -> dict[str, Any]:
        return {
            "_": "messages.ChatFull",
            "full_chat": {
                "_": "ChannelFull",
                "id": self.full_chat.id,
                "about": self.full_chat.about,
                "linked_chat_id": self.full_chat.linked_chat_id,
                "participants_count": 4321,
                # Both types the plain JSON encoder rejects, so the
                # metadata path exercises the encoder for real.
                "chat_photo": {
                    "_": "Photo",
                    "date": datetime(2026, 1, 9, 7, 0, tzinfo=UTC),
                    "file_reference": b"\x00\xc3reference",
                },
            },
            "chats": [
                {
                    "_": "Channel",
                    "id": chat.id,
                    "title": chat.title,
                    "username": getattr(chat, "username", None),
                }
                for chat in self.chats
            ],
            "users": [],
        }


class FakeChannelFull:
    """The ``full_chat`` half of the response."""

    def __init__(
        self, tg_id: int, *, linked_chat_id: int | None, about: str
    ) -> None:
        self.id = tg_id
        self.linked_chat_id = linked_chat_id
        self.about = about


class FakeHistoryMessage:
    """A message as ``iter_messages`` yields it.

    The counters are **mutable and read at ``to_dict`` time**, which is
    the whole point of them being here. Everything the watch loop exists
    to measure is a number that changes between one reading of a message
    and the next, and a fake whose numbers were fixed at construction
    could not express that — a test would be asserting that two
    identical readings are identical.

    ``reactions`` is given as a plain ``{emoji: count}`` mapping and
    expanded into Telegram's shape on the way out, because the shape is
    what production parses and the mapping is what a test wants to write.
    ``None`` means the channel publishes no reactions at all, which is a
    different fact from an empty mapping.
    """

    def __init__(
        self,
        msg_id: int,
        date: datetime,
        text: str = "",
        *,
        views: int | None = None,
        forwards: int | None = None,
        reactions: dict[str, int] | None = None,
        comments: int | None = None,
    ) -> None:
        self.id = msg_id
        self.date = date
        self.message = text
        self.views = views
        self.forwards = forwards
        self.reactions = reactions
        self.comments = comments

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "_": "Message",
            "id": self.id,
            "date": self.date,
            "message": self.message,
            "peer_id": {"_": "PeerChannel", "channel_id": 1000000001},
            "views": self.views,
            "forwards": self.forwards,
            # Absent as JSON null, exactly as a stored payload has it —
            # the shape that makes "reactions off" and "nobody reacted"
            # distinguishable, and the one that trips a naive parser.
            "reactions": None,
            "replies": None,
        }
        if self.reactions is not None:
            payload["reactions"] = {
                "_": "MessageReactions",
                "results": [
                    {
                        "_": "ReactionCount",
                        "count": count,
                        "reaction": {
                            "_": "ReactionEmoji",
                            "emoticon": emoticon,
                        },
                    }
                    for emoticon, count in self.reactions.items()
                ],
            }
        if self.comments is not None:
            payload["replies"] = {
                "_": "MessageReplies",
                "replies": self.comments,
                "comments": True,
                "channel_id": 666000000001,
            }
        return payload


class FakeMessageWith(FakeHistoryMessage):
    """A history message whose payload carries some fields of its own.

    How a test puts people into a post: the fields are laid over what
    ``FakeHistoryMessage`` writes, so counters and dates behave as there.
    """

    def __init__(
        self,
        msg_id: int,
        date: datetime,
        fields: dict[str, Any],
        **kwargs: Any,
    ) -> None:
        super().__init__(msg_id, date, f"post {msg_id}", **kwargs)
        self.fields = fields

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), **self.fields}


class FakeServiceMessage:
    """A ``MessageService`` — an event, not a post.

    Has a date and an id like anything else in a history window, and no
    counters at all. The loop must store it and snapshot nothing.
    """

    def __init__(self, msg_id: int, date: datetime) -> None:
        self.id = msg_id
        self.date = date

    def to_dict(self) -> dict[str, Any]:
        return {
            "_": "MessageService",
            "id": self.id,
            "date": self.date,
            "action": {"_": "MessageActionChatEditPhoto"},
        }


def history(
    count: int,
    *,
    newest_id: int = 1000,
    newest: datetime | None = None,
    step_days: int = 1,
) -> list[FakeHistoryMessage]:
    """``count`` messages, newest first, one every ``step_days``."""
    start = newest or datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    return [
        FakeHistoryMessage(
            newest_id - index,
            start - timedelta(days=index * step_days),
            f"post {newest_id - index}",
        )
        for index in range(count)
    ]


class FakeTelegramClient:
    """A client that yields a fixed dialog list.

    Optionally also resolves usernames, answers requests and serves
    history, for the collection paths. ``resolved`` records every
    username asked for and ``windows`` every history request, so a test
    can assert what the walker actually spent.
    """

    def __init__(
        self,
        records: list[dict[str, Any]] | None = None,
        *,
        entities: dict[str, FakeChannel] | None = None,
        entities_by_id: dict[int, Any] | None = None,
        full_channels: dict[int, FakeFullChannel] | None = None,
        histories: dict[int, list[FakeHistoryMessage]] | None = None,
        flood_on_window: dict[int, int] | None = None,
        flood_on_request: dict[int, int] | None = None,
        resolve_floods: dict[str | int, int] | None = None,
        raises: BaseException | None = None,
        raises_for: dict[int, BaseException] | None = None,
        cached_peers: dict[int, Any] | None = None,
        flood_request: Any = None,
        connected: bool = True,
        connect_failures: int = 0,
        hangs: bool = False,
        hang_on_window: set[int] | None = None,
        disconnect_after: int | None = None,
        discussions: dict[int, dict[int, FakeDiscussionMessage]] | None = None,
        threads: dict[int, dict[int, list[FakeHistoryMessage]]] | None = None,
    ) -> None:
        # The comments read: each post's thread root in its discussion
        # chat, and each discussion chat's thread as pages of history —
        # newest first, read backwards from an offset like the real one.
        self.discussions = discussions or {}
        self.threads = threads or {}
        # What a raised FloodWaitError names as its cause. `None` is the
        # shape a rate limit that named no request has; a test that cares
        # about the recorded method passes a real one.
        self.flood_request = flood_request
        self.records = records or []
        self.entities = entities or {}
        # What the session file could answer without a network call.
        # Defaults to everything this client knows, which is the normal
        # case; pass `{}` for a session that has never seen the channel.
        self.session = FakeSession(
            {
                channel.id: FakeInputPeer(channel)
                for channel in (entities or {}).values()
            }
            if cached_peers is None
            else cached_peers
        )
        # Resolution by id reaches here: a channel discovered by forward
        # is looked up through a `PeerChannel`, keyed by its channel id.
        self.entities_by_id = entities_by_id or {}
        self.full_channels = full_channels or {}
        self.histories = histories or {}
        # window index -> seconds to claim the flood will last
        self.flood_on_window = flood_on_window or {}
        # channel id -> seconds, for the metadata request. Fires once,
        # so a wait short enough to sleep off is followed by a success
        # and a wait long enough to halt still only happens once.
        self.flood_on_request = flood_on_request or {}
        self._flooded_requests: set[int] = set()
        # lookup key (username or id) -> seconds to flood, once, before
        # the retry succeeds.
        self.resolve_floods = resolve_floods or {}
        self._flooded: set[str | int] = set()
        self.raises = raises
        # Per-channel, for the history walk. A walk no longer looks a
        # channel up before reading it, so "this channel is unreachable"
        # can only be said at the point history is asked for — which is
        # also where Telegram would say it.
        self.raises_for = raises_for or {}
        self.resolved: list[str | int] = []
        self.requests: list[Any] = []
        self.windows: list[tuple[int, int, int]] = []
        self.downloads: list[Any] = []
        # Connection state, modelled the way Telethon models it: a flag
        # the client reports, not a probe of a socket. `connected=False`
        # is a client whose reconnection attempts have been abandoned —
        # the state the loop has to notice, because a request issued in
        # it fails instantly rather than waiting.
        self.connected = connected
        self.connect_failures = connect_failures
        # Every history request never answers, or only the ones at these
        # window indices — the second is how a test says "it wedged once
        # and then recovered" without depending on a clock.
        self.hangs = hangs
        self.hang_on_window = hang_on_window or set()
        # Drop the connection *between* polls, after this many windows
        # have been served. The real shape of a mid-batch loss: the poll
        # that was in flight succeeded, and the next one has nothing to
        # travel over.
        self.disconnect_after = disconnect_after
        self.connects = 0
        self.disconnects = 0

    def is_connected(self) -> bool:
        """A flag read, like Telethon's. Never a network call."""
        return self.connected

    async def connect(self) -> None:
        """Re-establish the connection, failing the first N attempts."""
        self.connects += 1
        if self.connect_failures > 0:
            self.connect_failures -= 1
            raise ConnectionError("connection to Telegram failed")
        self.connected = True

    async def disconnect(self) -> None:
        self.disconnects += 1
        self.connected = False

    async def download_media(self, *args: Any, **kwargs: Any) -> None:
        """Never called. Recorded so a test can prove it never was."""
        self.downloads.append(args)

    def iter_messages(
        self, entity: Any, *, limit: int = 100, offset_id: int = 0
    ) -> AsyncIterator[FakeHistoryMessage]:
        # An input peer, so `channel_id` — the walk is handed exactly what
        # the session cache answered with, and nothing converts it.
        channel_id = entity.channel_id
        index = len(self.windows)
        self.windows.append((channel_id, offset_id, limit))
        flood_seconds = self.flood_on_window.get(index)

        async def walk() -> AsyncIterator[FakeHistoryMessage]:
            # What Telethon does with a request on a client that has
            # stopped trying to connect: refuses it outright. Modelled
            # because the loop's reason for checking `is_connected`
            # first is that this failure is instant and would otherwise
            # be recorded against every channel in the batch.
            if not self.connected:
                raise ConnectionError(
                    "Cannot send requests while disconnected"
                )
            # A request that is accepted and then neither answers nor
            # fails: the shape of the bug the deadline exists for — the
            # request sat in Telethon's send queue, which nothing drains
            # and nothing fails, while the caller awaited it for days.
            if self.hangs or index in self.hang_on_window:
                await asyncio.Event().wait()
            if flood_seconds is not None:
                raise FloodWaitError(
                    request=self.flood_request, capture=flood_seconds
                )
            # Where a channel now turns out to be unreachable. The walk
            # used to find out from the metadata request that opened it;
            # with that gone, the first history request is what discovers
            # a private or deleted channel — one request either way.
            error = self.raises_for.get(channel_id, self.raises)
            if error is not None:
                raise error
            messages = self.histories.get(channel_id, [])
            # offset_id 0 means "from the newest"; otherwise strictly
            # older than it, the way Telegram walks backwards.
            older = [m for m in messages if offset_id == 0 or m.id < offset_id]
            for message in older[:limit]:
                yield message
            if (
                self.disconnect_after is not None
                and len(self.windows) >= self.disconnect_after
            ):
                self.connected = False

        return walk()

    def iter_dialogs(self) -> AsyncIterator[FakeDialog]:
        async def dialogs() -> AsyncIterator[FakeDialog]:
            for record in self.records:
                yield FakeDialog(record)

        return dialogs()

    async def get_entity(self, ref: Any) -> Any:
        # A username is a str; a channel id arrives as a `PeerChannel`
        # (or a bare int). The key is what a test asserts was asked for.
        if isinstance(ref, str | int):
            key: str | int = ref
        else:
            key = ref.channel_id
        self.resolved.append(key)

        flood = self.resolve_floods.get(key)
        if flood is not None and key not in self._flooded:
            self._flooded.add(key)
            raise FloodWaitError(request=self.flood_request, capture=flood)

        if self.raises is not None:
            raise self.raises

        if isinstance(ref, str):
            try:
                return self.entities[ref]
            except KeyError:
                raise ValueError(f"no entity @{ref}") from None
        try:
            return self.entities_by_id[key]
        except KeyError:
            raise ValueError(f"no entity for id {key}") from None

    # Deliberately no `get_input_entity` on the client. Telethon's goes to
    # the network on a cache miss, which is the request a history walk
    # must never make — so production asks `client.session` instead, and
    # a fake that offered the client method would quietly accept the
    # mistake it exists to catch.

    @property
    def cached_peers(self) -> dict[int, Any]:
        """What the session file holds, by channel id. `= {}` is cold."""
        return self.session.cached_peers

    @cached_peers.setter
    def cached_peers(self, peers: dict[int, Any]) -> None:
        self.session.cached_peers = peers

    @property
    def input_entities(self) -> list[Any]:
        """Peer lookups, recorded apart from ``resolved``.

        The whole point of the cached path is that it is *not* a
        `contacts.resolveUsername`; a test that cannot tell the two apart
        cannot show the walk stayed off the quota.
        """
        return self.session.lookups

    async def __call__(self, request: Any) -> Any:
        self.requests.append(request)
        name = type(request).__name__

        if name == "GetDiscussionMessageRequest":
            # The caller names the post's channel; the answer names the
            # discussion chat, the way Telegram answers it.
            channel_id = request.peer.channel_id
            seconds = self.flood_on_request.get(channel_id)
            if (
                seconds is not None
                and channel_id not in self._flooded_requests
            ):
                self._flooded_requests.add(channel_id)
                raise FloodWaitError(
                    request=self.flood_request, capture=seconds
                )
            error = self.raises_for.get(channel_id, self.raises)
            if error is not None:
                raise error
            root = self.discussions.get(channel_id, {}).get(request.msg_id)
            if root is None:
                raise LookupError(
                    f"no discussion for {channel_id}/{request.msg_id}"
                )
            chat = TLChannel(
                id=root.chat_id,
                access_hash=-root.chat_id,
                title=f"fake chat {root.chat_id}",
                photo=None,
                date=None,
            )
            return FakeDiscussion(messages=[root], chats=[chat])

        if name == "GetRepliesRequest":
            channel_id = request.peer.channel_id
            seconds = self.flood_on_request.get(channel_id)
            if (
                seconds is not None
                and channel_id not in self._flooded_requests
            ):
                self._flooded_requests.add(channel_id)
                raise FloodWaitError(
                    request=self.flood_request, capture=seconds
                )
            error = self.raises_for.get(channel_id, self.raises)
            if error is not None:
                raise error
            thread = self.threads.get(channel_id, {}).get(request.msg_id, [])
            if request.offset_id:
                older = [m for m in thread if m.id < request.offset_id]
            else:
                older = list(thread)
            return FakeReplies(messages=older[: request.limit])

        # `request.channel` is the input peer the caller passed straight
        # through. Keying on `.id` would accept a resolved entity too,
        # and accepting one is what production must no longer do.
        channel_id = request.channel.channel_id

        seconds = self.flood_on_request.get(channel_id)
        if seconds is not None and channel_id not in self._flooded_requests:
            self._flooded_requests.add(channel_id)
            raise FloodWaitError(request=self.flood_request, capture=seconds)

        # A channel the inventory holds but this pass must not touch:
        # a KeyError here would turn a scope regression into a test
        # error, where it belongs.
        if channel_id not in self.full_channels:
            raise LookupError(f"{channel_id} is out of the fake's scope")
        return self.full_channels[channel_id]
