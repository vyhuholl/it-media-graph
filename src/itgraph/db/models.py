"""SQLAlchemy models.

Tables land here together with the Alembic revision that creates them —
never one without the other.
"""

import enum
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    false,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, REAL
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Explicit constraint names, so autogenerate emits stable identifiers
# instead of whatever Postgres happened to assign, and downgrades can
# actually find what they drop.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_name)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    """Declarative Base; ``Base.metadata`` is Alembic's target."""

    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# The words of a kind's texts, as an index over the text where it is
# stored — one home of each expression, named by the index below and by
# the search's probe of that kind (`embed.words`), which is what makes
# the planner use the index. PostgreSQL's own text search makes the
# lexemes, with the one `russian` configuration for both scripts. Every
# function here is immutable, as an index's expression must be, and
# nothing beside the texts is ever stored: an index holds a lexeme's row
# ids alone. Written as PostgreSQL names an expression when it reads an
# index back — `alembic check` compares the two as text.
POST_WORDS = "to_tsvector('russian'::regconfig, payload ->> 'message')"
# A video without a description reads as with an empty one.
VIDEO_WORDS = (
    "to_tsvector('russian'::regconfig,"
    " (COALESCE(payload #>> '{snippet,title}'::text[], ''::text) || ' '::text)"
    " || COALESCE(payload #>> '{snippet,description}'::text[], ''::text))"
)
# A summary with the Russian text beside it, where one is stored.
SUMMARY_WORDS = (
    "to_tsvector('russian'::regconfig,"
    " (text || ' '::text) || COALESCE(text_ru, ''::text))"
)
# A track as one text, its first million characters: `track_text` joins
# the lines, and the cut keeps the lexicon far under `to_tsvector`'s
# limit, so a write of any track is never refused.
TRACK_WORDS = (
    "to_tsvector('russian'::regconfig, left(track_text(lines), 1000000))"
)


class ChannelStatus(enum.StrEnum):
    """Where a channel stands in review."""

    CANDIDATE = "candidate"
    SEED = "seed"
    MAYBE = "maybe"
    REJECTED = "rejected"


class ChannelKind(enum.StrEnum):
    """What a channel *is* — not what it writes about.

    A recruiter writing in their own voice is ``PERSONAL``; ``VACANCIES``
    is a feed of listings with no authorial voice. ``MEDIA`` is separate
    from ``COMPANY`` because an outlet behaves as a high-degree hub in
    the graph and a corporate blog does not.
    """

    PERSONAL = "personal"
    AGGREGATOR = "aggregator"
    COMPANY = "company"
    VACANCIES = "vacancies"
    MEDIA = "media"
    COMMUNITY = "community"
    EVENT = "event"


class RejectReason(enum.StrEnum):
    """Why a channel is out of scope.

    Rejections are kept: they are the labelled data the later candidate
    classifier trains on, and they cannot be reconstructed afterwards.
    """

    NOT_IT = "not_it"
    ADJACENT = "adjacent"
    CRYPTO = "crypto"
    INFOBIZ = "infobiz"
    ADS = "ads"
    CONTENT_FARM = "content_farm"
    OTHER_SCENE = "other_scene"


class DiscoverySource(enum.StrEnum):
    """How a channel entered the inventory.

    Only what an import path produces. A value nothing writes is a
    promise made in a type, and a reader cannot tell it from a source
    that quietly stopped working.
    """

    OWN_SUBSCRIPTIONS = "own_subscriptions"
    FORWARD = "forward"
    MENTION = "mention"
    MANUAL = "manual"
    LINKED_CHAT = "linked_chat"
    YOUTUBE_LINK = "youtube_link"


class TgChannelLang(enum.StrEnum):
    """The language a Telegram channel writes in, as its posts say.

    Binary, and worked out from the stored post texts alone by
    ``label_channels`` — never set by a review, as a YouTube channel's is:
    a channel writes in Cyrillic or it does not, and there is no ``other``
    to judge. A channel with no stored text carries none.
    """

    EN = "en"
    RU = "ru"


class EdgeKind(enum.StrEnum):
    """What kind of reference an edge records.

    ``FORWARD`` is a repost carrying the origin channel's id; ``MENTION``
    is a reference by ``@username`` or ``t.me`` link. Both point from the
    referencing channel to the referenced one. Values a later derivation
    might add — a reply, a comment — are not declared here: unlike
    discovery sources, a new edge kind is a new derivation, and it can
    afford the enum migration it comes with.
    """

    FORWARD = "forward"
    MENTION = "mention"


class CollectionCommand(enum.StrEnum):
    """Which networked command a recorded rate limit came from.

    Each command owns the quota-bearing method it spends:
    ``contacts.resolveUsername`` belongs to resolution,
    ``channels.getFullChannel`` to the metadata pass, and a history walk
    is meant to spend neither. That mapping is exactly why the column is
    still worth its width — it is what makes the mapping *checkable*. A
    `ResolveUsernameRequest` filed under ``BACKFILL`` is not a curiosity,
    it is the regression this table exists to catch, and the method name
    alone could never report it.

    ``ADD`` is the one legitimate overlap: it spends
    ``contacts.resolveUsername`` too, because resolving a username is the
    whole of what it does. So that method now reads as expected under two
    commands and as a regression under the other two, and the question
    the column answers changes from "which command spends this method" to
    "which of the two spent today's quota" — which is the question worth
    asking once both are running against the same daily ceiling.

    ``WATCH`` owns no quota-bearing method of its polls or walks. It does
    resolve the head of the rising ranking, under a cap of resolutions in
    24 hours that every command's count towards, so a
    ``ResolveUsernameRequest`` filed under it is expected up to the cap —
    and a leak past it. A ``GetFullChannelRequest`` under it is a leak at
    any count. Unlike a backfill the loop runs indefinitely, so a leak
    would spend the day's quota every day until someone noticed: this is
    the command whose attribution is worth the most.
    """

    BACKFILL = "backfill"
    RESOLVE = "resolve"
    METADATA = "metadata"
    ADD = "add"
    WATCH = "watch"


class ResolutionKind(enum.StrEnum):
    """What a resolution asked by: a channel's id, or a public username."""

    ID = "id"
    USERNAME = "username"


class ResolutionOutcome(enum.StrEnum):
    """What a resolution found. A rate limit is a failure: it was asked."""

    CHANNEL = "channel"
    NOT_CHANNEL = "not_channel"
    FAILED = "failed"


class AlertKind(enum.StrEnum):
    """What an alert is about.

    Only what something can produce. The four spike kinds arrived with
    the scoring pass rather than being declared ahead of it, for the
    reason the cascade change gave: a value nothing can raise is a
    promise made in a type, and a reader cannot tell it from a feature
    that quietly stopped working.

    The four are separate rather than one ``SPIKE`` with a metric column
    because they mean different things — reach, approval, an endorsement
    strong enough to republish, and an argument — and the kind is what a
    later query groups by when asking which of those the operator
    actually found useful.
    """

    REPOST_CASCADE = "repost_cascade"
    VIEWS_SPIKE = "views_spike"
    REACTION_SPIKE = "reaction_spike"
    FORWARD_SPIKE = "forward_spike"
    COMMENT_SPIKE = "comment_spike"


class Metric(enum.StrEnum):
    """The four counters a post is scored on.

    Deliberately not collapsed into one number. Views are reach,
    reactions approval, forwards an endorsement strong enough to
    republish, and comments as often an argument as an interest; each is
    measured against its own baseline because a combined score would
    average away the only distinction worth having.

    The values match the columns of ``tg_message_metrics`` and the fields of
    ``derive.metrics.Counters``, so the three never need translating.
    """

    VIEWS = "views"
    REACTIONS = "reactions"
    FORWARDS = "forwards"
    COMMENTS = "comments"

    def alert_kind(self) -> AlertKind:
        """The alert this metric raises when it is the highest score."""
        return {
            Metric.VIEWS: AlertKind.VIEWS_SPIKE,
            Metric.REACTIONS: AlertKind.REACTION_SPIKE,
            Metric.FORWARDS: AlertKind.FORWARD_SPIKE,
            Metric.COMMENTS: AlertKind.COMMENT_SPIKE,
        }[self]


class AlertDelivery(enum.StrEnum):
    """How an alert reached the operator.

    Distinguished because the two are different products. ``DIRECT`` is a
    message about one post, sent when it happened; ``DIGEST`` is a line
    in a summary, and a reader treats it as a record rather than as news.
    Which one an alert got is also how the cap is accounted for, so it is
    a fact about delivery rather than a display preference.

    ``FOLDED`` is neither: the alert was counted inside its head's
    message rather than sent. Its own value rather than its head's,
    because the cap counts ``DIRECT`` rows — six folds marked direct
    would spend six of the day's messages on one that was sent.
    """

    DIRECT = "direct"
    DIGEST = "digest"
    FOLDED = "folded"


class BaselineReference(enum.StrEnum):
    """What a channel's baseline value is the median *of*.

    ``RECENT`` is the channel's own newest posts at the age the curve is
    normalised to — its eight-hour value, needing no factor. ``MATURE``
    is the median of its settled posts, which the kind's factor scales to
    eight hours; it is the fallback for a channel too quiet to fill a
    recent reference, and it is only as recent as the history it came
    from. Stored rather than inferred, because "scored against what it is
    now" and "scored against what it was" are different claims about the
    same z.
    """

    RECENT = "recent"
    MATURE = "mature"


class BackfillStatus(enum.StrEnum):
    """How far a channel got in the last backfill run.

    ``RUNNING`` left behind by a killed process is not a problem to
    repair: resumption reads the cursor, not the status. It is what
    distinguishes an interrupted channel from one never started.
    """

    PENDING = "pending"
    RUNNING = "running"
    COMPLETE = "complete"
    SKIPPED = "skipped"
    FAILED = "failed"


class FailureKind(enum.StrEnum):
    """Whether a later run should try this channel again.

    ``PERMANENT`` — private, deleted, or the username no longer
    resolves. ``TRANSIENT`` — network, timeout, unexpected server error.
    """

    PERMANENT = "permanent"
    TRANSIENT = "transient"


class AffiliationDecision(enum.StrEnum):
    """What the operator decided about a proposed pair.

    ``PENDING`` is the state detection leaves a pair in, and the only one
    it may write. The other two are reachable solely through the
    confirmation command — the whole point of splitting the two.
    """

    PENDING = "pending"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class CandidateOrigin(enum.StrEnum):
    """Whether a signal proposed this pair or the operator asserted it.

    A pair no signal fired on is still recordable: the operator may
    simply know. Keeping the two apart is what stops such a row from
    reading as evidence the detection found — and what makes "how much
    did the signals actually catch" answerable later.
    """

    SIGNAL = "signal"
    OPERATOR = "operator"


class AboutDirection(enum.StrEnum):
    """Which way a description reference was found, between two channels.

    Named against the pair's stored order — ``A_TO_B`` means the channel
    in ``channel_a`` names the one in ``channel_b`` — because the pair
    itself is unordered and sorted by id, so "source" and "target" would
    mean nothing without the anchor.
    """

    A_TO_B = "a_to_b"
    B_TO_A = "b_to_a"
    MUTUAL = "mutual"


class TokenField(enum.StrEnum):
    """Which of a Telegram channel's two names a shared token sat in.

    A token proposes a pair only between two usernames or between two
    titles, never one against the other, so the evidence of a pair names
    the field it was read in.
    """

    USERNAME = "username"
    TITLE = "title"


class YtRefDirection(enum.StrEnum):
    """Which way a description reference was found, between two channels.

    The same anchor rule ``AboutDirection`` states for Telegram, against
    the pair's lexicographic order: ``A_TO_B`` means the channel in
    ``channel_a`` named the one in ``channel_b``.
    """

    A_TO_B = "a_to_b"
    B_TO_A = "b_to_a"
    MUTUAL = "mutual"


class YtTokenField(enum.StrEnum):
    """Which of a YouTube channel's two names a shared token sat in.

    ``TokenField``'s rule for YouTube, where the username is the handle.
    """

    TITLE = "title"
    HANDLE = "handle"


class DescriptionDirection(enum.StrEnum):
    """Which way a description link was found, between a Telegram channel
    and a YouTube one.

    The platforms' directions are named against a pair's stored order,
    because neither of its two channels has a place of its own. Here each
    side is a platform's, so the direction says which platform's
    description named the other's channel.
    """

    TG_TO_YT = "tg_to_yt"
    YT_TO_TG = "yt_to_tg"
    MUTUAL = "mutual"


class LinkPlace(enum.StrEnum):
    """Where a YouTube channel's link to a Telegram one was written.

    Beside ``DescriptionDirection``, which says which way a link was
    found. A channel's page on YouTube lists links of their own, apart
    from its description, and a link there is read as a description's is.
    """

    DESCRIPTION = "description"
    LISTED = "listed"
    BOTH = "both"


# The shared token's evidence, the same on both candidates tables: its
# three columns are null together, are never set without the token, and
# hold what a count and a share can. A row measured before the columns
# existed keeps its token with nulls in them.
SHARED_TOKEN_EVIDENCE = (
    "(shared_token_field IS NULL) = (shared_token_shared IS NULL)"
    " AND (shared_token_field IS NULL) = (shared_token_coverage IS NULL)"
    " AND (shared_token_field IS NULL OR shared_token IS NOT NULL)"
    " AND (shared_token_shared IS NULL OR shared_token_shared >= 1)"
    " AND (shared_token_coverage IS NULL"
    " OR (shared_token_coverage > 0 AND shared_token_coverage <= 1))"
)

# The shared token's carriers on each platform, on the pairs across the
# platforms: null with the rest of the token's evidence, and at least the
# one channel a token shared by a pair is carried by there.
CARRIERS_EVIDENCE = (
    "(shared_token_field IS NULL) = (shared_token_tg_channels IS NULL)"
    " AND (shared_token_field IS NULL) = (shared_token_yt_channels IS NULL)"
    " AND (shared_token_tg_channels IS NULL OR shared_token_tg_channels >= 1)"
    " AND (shared_token_yt_channels IS NULL OR shared_token_yt_channels >= 1)"
)

# A family's posts and a channel's videos, on the pairs across the
# platforms: each group null together, at least one post and one video,
# no more distinct days than posts, the share and the count through a
# chat within what they can be.
LINK_EVIDENCE = (
    "(link_posts IS NULL) = (link_days IS NULL)"
    " AND (link_posts IS NULL) = (link_share IS NULL)"
    " AND (link_posts IS NULL OR (link_posts >= 1 AND link_days >= 1"
    " AND link_days <= link_posts AND link_share > 0 AND link_share <= 1))"
)
VIDEO_EVIDENCE = (
    "(video_count IS NULL) = (video_chat_count IS NULL)"
    " AND (video_count IS NULL OR (video_count >= 1"
    " AND video_chat_count >= 0 AND video_chat_count <= video_count))"
)


class YtChannelKind(enum.StrEnum):
    """What a YouTube channel *is* — Telegram's rule, YouTube's values.

    ``EVENT`` takes conferences, meetups and communities alike: on YouTube
    all three are archives of talks. ``EDUCATION`` is an institution or a
    course publisher; a person who teaches is ``PERSONAL``. There is no
    podcast — a format, not an identity — and neither vacancies, which
    YouTube hardly has, nor aggregator, which on YouTube is a re-upload
    channel and rejected as a content farm.

    Its own type rather than Telegram's ``channel_kind``: a shared one
    would make these values valid in Telegram review, and removing one
    later would mean recreating a type under the live ``tg_channels`` table.
    """

    PERSONAL = "personal"
    COMPANY = "company"
    MEDIA = "media"
    EVENT = "event"
    EDUCATION = "education"


class YtRejectReason(enum.StrEnum):
    """Why a YouTube channel is out of scope.

    Telegram's reasons less ``other_scene``, which Telegram review never
    used, plus ``CONSUMER_TECH`` — gadget reviews and PC building, which
    every machine-assembled list of "tech YouTubers" carries. Kept for the
    same reason Telegram's are: rejections are labelled data, and they
    cannot be reconstructed afterwards.
    """

    NOT_IT = "not_it"
    ADJACENT = "adjacent"
    CRYPTO = "crypto"
    INFOBIZ = "infobiz"
    ADS = "ads"
    CONTENT_FARM = "content_farm"
    CONSUMER_TECH = "consumer_tech"


class YtDiscoverySource(enum.StrEnum):
    """How a YouTube channel entered the inventory.

    Only what something produces. Unlike Telegram's, this type is not
    shared with a live table, so the mention graph and discovery can add
    their values with the migrations that bring them, at no risk to
    anything running.

    ``TELEGRAM`` is the ranking of the Telegram seeds' links, and only
    that ranking writes it: ``yt add`` has no option that does. The same
    holds for the three queues of YouTube's own: ``MENTION`` (what seeds'
    videos reference), ``FEATURED`` (what seeds list in their channel
    sections) and ``SEARCH`` (what the operator's queries returned) —
    each written by its own ``--add`` alone, so ``discovered_via`` by
    status is the yield of each source. ``CHART`` names a channel the
    removed chart source offered: nothing writes it now, and the
    records written before the removal keep it as their history.
    ``AFFILIATION`` is a channel a confirmed pair across the platforms
    named, written when the pair's confirmation creates its record.
    """

    MANUAL = "manual"
    TELEGRAM = "telegram"
    MENTION = "mention"
    FEATURED = "featured"
    SEARCH = "search"
    CHART = "chart"
    AFFILIATION = "affiliation"


class YtLang(enum.StrEnum):
    """The language a channel speaks, as its reviewer judged it.

    Set by hand: it routes alerts, where a wrong guess is expensive.
    ``OTHER`` is in scope: subject decides, not language.
    """

    EN = "en"
    RU = "ru"
    OTHER = "other"


class YtAlertKind(enum.StrEnum):
    """What a YouTube alert is about: YouTube's three signals.

    No forward, which YouTube does not have. Declared before the scoring
    that will raise them, against ``AlertKind``'s rule, because the
    wording of each is the delivery change's and is tried on synthetic
    alerts before any real one can exist.
    """

    VIEWS_SPIKE = "views_spike"
    LIKE_SPIKE = "like_spike"
    COMMENT_SPIKE = "comment_spike"


class YtMetric(enum.StrEnum):
    """The three counters a video is scored on, each against its own curve.

    YouTube's own type, as ``YtChannelKind`` is: there is no forward, and a
    like is not a reaction. The values match the columns of
    ``yt_raw_video_stats`` and the fields of ``derive.yt_videos.Counters``,
    so the three never need translating.
    """

    VIEWS = "views"
    LIKES = "likes"
    COMMENTS = "comments"

    def alert_kind(self) -> YtAlertKind:
        """The alert this metric raises when it is a video's best score."""
        return {
            YtMetric.VIEWS: YtAlertKind.VIEWS_SPIKE,
            YtMetric.LIKES: YtAlertKind.LIKE_SPIKE,
            YtMetric.COMMENTS: YtAlertKind.COMMENT_SPIKE,
        }[self]


class YtVideoFormat(enum.StrEnum):
    """Which population a video is scored in, by its duration.

    Worked out from the stored payload whenever a video is scored, and
    never stored per video: what is kept under it is a channel's reference
    and a kind's curve, which say nothing of any one video. A broadcast —
    a stream or a premiere — is in neither and is not scored.
    """

    SHORT = "short"
    LONG = "long"


class YtAlertDelivery(enum.StrEnum):
    """How a YouTube alert left the queue.

    Telegram's three, and ``EXCLUDED``: closed unsent because its
    channel's language has no topic. Its own type, so that a Telegram
    alert can never be excluded — ``YtChannelKind``'s reasoning.
    """

    DIRECT = "direct"
    DIGEST = "digest"
    FOLDED = "folded"
    EXCLUDED = "excluded"


class Platform(enum.StrEnum):
    """Whose alerts: a queue, the chat that receives it, the series' label.

    Not a column type. Here beside the queues it names, so that the bot
    and the exporter both read it without one importing the other.
    """

    TELEGRAM = "telegram"
    YOUTUBE = "youtube"


class YtAlertRoute(enum.StrEnum):
    """Which topic of the YouTube chat an alert went to.

    The languages that have one. ``other`` is not a route: an alert about
    a channel in another language is excluded instead.
    """

    EN = "en"
    RU = "ru"


class YtQuotaPool(enum.StrEnum):
    """Which share of the daily quota a request is booked against.

    ``GENERAL`` is every command but the poll loop and search; ``WATCH``
    is the poll loop's alone, the reserve the general cap leaves out;
    ``SEARCH`` is ``search.list``'s, which YouTube charges to a bucket of
    its own outside the daily 10,000. Which one a request books against
    follows from its command, never from a caller's choice — see
    ``db/yt_quota.py``.
    """

    GENERAL = "general"
    WATCH = "watch"
    SEARCH = "search"


class YtQuotaBucket(enum.StrEnum):
    """Which of YouTube's own quotas a request is charged to.

    Not a pool: pools are how itgraph shares a bucket out, buckets are
    what Google counts. Since 2026-06-01 ``search.list`` is charged to a
    bucket of its own and every method itgraph uses besides it to the
    main one, so a ``quotaExceeded`` ends the day for one bucket and
    leaves the other running.
    """

    MAIN = "main"
    SEARCH = "search"


class YtCommand(enum.StrEnum):
    """Which YouTube command made a request.

    Only the commands that make requests. Review, listing and the quota
    report are offline, and a row under one of them would be the
    regression this column exists to show.
    """

    ADD = "add"
    REFRESH = "refresh"
    WATCH = "watch"
    BACKFILL = "backfill"
    TG_LOOKUP = "tg-lookup"
    MENTION_LOOKUP = "mention-lookup"
    SEARCH = "search"
    # The rising selection's one call: the payloads of the channels it
    # offers, so their cards can be titled the day they are sent.
    OFFER = "offer"
    # The unattended affiliation detection's: the payloads of the
    # channels the pairs it raised name, for the same reason.
    OFFER_FAMILIES = "offer-families"
    # The comments of one video, read out of turn by `yt comments
    # --fetch`: a `commentThreads.list` call, from the general pool like
    # the refresh's own readings of comments.
    COMMENTS = "comments"


class YtSearchType(enum.StrEnum):
    """What a search asks YouTube for.

    ``VIDEO`` is uploads of the last ``youtube_answers_fresh_days``, so
    every channel a result names publishes now; ``CHANNEL`` is channels whose own data matches,
    dormant ones included. Either way only the result's channel id is
    read.
    """

    VIDEO = "video"
    CHANNEL = "channel"


class YtLookupKind(enum.StrEnum):
    """What a lookup asked YouTube about.

    A channel id is not among them: it is its own answer.
    """

    VIDEO = "video"
    HANDLE = "handle"
    LEGACY = "legacy"


class YtDiscoveryPath(enum.StrEnum):
    """How a video was found.

    itgraph's own telemetry, not YouTube's: which path is doing the
    work. The poll loop's three: ``COUNT`` is a channel's video count
    having moved, ``CHECK`` the daily listing made whatever the count
    said, ``FIRST`` a channel's first listing. Videos the check finds
    that the count did not reveal are what the count misses.

    ``BACKFILL`` is the history walk, which is not the loop and is kept
    out of the loop's counts — a year of uploads under any of the three
    would drown the measurement they exist for.
    """

    FIRST = "first"
    COUNT = "count"
    CHECK = "check"
    BACKFILL = "backfill"


class YtPassOutcome(enum.StrEnum):
    """How one pass of the YouTube poll loop ended.

    A pass refused because another was running records nothing: it did
    nothing to record.
    """

    COMPLETE = "complete"
    POOL_SPENT = "pool_spent"
    EXHAUSTED = "exhausted"
    FAILED = "failed"


class YtSubtitleLang(enum.StrEnum):
    """Which track a stored one is: one of the two languages the rule keeps."""

    EN = "en"
    RU = "ru"


class YtSubtitleKind(enum.StrEnum):
    """How a stored track came to be.

    ``manual`` and ``asr`` are the video's own — written by hand, and
    generated from its audio. ``dub`` is the captions of an English dub
    YouTube made of a video in another language. Nothing is stored as
    ``translation``: the pass asks for none. The value stays because the
    column's type in the database holds it — PostgreSQL cannot take a
    value from an enum — and a revision is generated by comparing types.
    """

    MANUAL = "manual"
    ASR = "asr"
    DUB = "dub"
    TRANSLATION = "translation"


class YtSubtitleReading(enum.StrEnum):
    """What a reading of a video's subtitles found.

    ``unreadable`` is YouTube refusing to serve the video to a caller
    that is not signed in — private, removed, age-restricted — or the
    operator skipping one; the video is never asked for again.
    """

    FOUND = "found"
    NONE = "none"
    UNREADABLE = "unreadable"


class YtSubtitleRunOutcome(enum.StrEnum):
    """How one run of the subtitles pass ended.

    ``halted`` is YouTube's bot check, a 429 or a 403, or videos refused
    in a row from three channels: the newest run that ended so and was
    not resumed keeps every later run from making a request.
    """

    COMPLETE = "complete"
    HALTED = "halted"
    FAILED = "failed"


class YtSummaryRunOutcome(enum.StrEnum):
    """How one run of the summaries pass ended.

    ``rate_limited`` is the provider's 429: the run waits until the
    moment it recorded, and no later run asks before it. ``halted`` is a
    key the provider refuses, a forbidden one, or a code that names the
    account, its plan or its key: the newest run that ended so and was
    not resumed keeps every later run from making a request.
    """

    COMPLETE = "complete"
    RATE_LIMITED = "rate_limited"
    HALTED = "halted"
    FAILED = "failed"


class YtRequestOutcome(enum.StrEnum):
    """What came of a booked request.

    No value — NULL — means the outcome was never learned: the process
    died or the connection broke after the units were booked. That is
    recorded as itself rather than as a failure, because Google may well
    have answered and charged.
    """

    OK = "ok"
    NOT_FOUND = "not_found"
    QUOTA_EXCEEDED = "quota_exceeded"
    ERROR = "error"


class YtRadarBasis(enum.StrEnum):
    """What a radar candidate was judged by.

    ``SUMMARY`` where a summary of its video was stored, the blend of it and
    the title; ``TITLE`` where the video left the urgent queue without one,
    or waited past the maximum age, the title with description alone under
    the stricter threshold.
    """

    SUMMARY = "summary"
    TITLE = "title"


class YtRadarVerdict(enum.StrEnum):
    """What the radar found about a candidate's Russian coverage.

    ``PASSED`` where at most the allowed families held a close post, so the
    video is worth a subscriber's attention; ``COVERED`` where more did.
    Recorded once and never revised.
    """

    PASSED = "passed"
    COVERED = "covered"


class YtRadarDeliveryOutcome(enum.StrEnum):
    """How one subscriber's copy of a radar alert left its queue.

    ``DIRECT``: sent as one message to that subscriber's private chat.
    ``CLOSED``: closed unsent, because the subscriber blocked the bot or a
    restored copy must send nothing. A copy with no outcome is still
    waiting, or has failed an attempt.
    """

    DIRECT = "direct"
    CLOSED = "closed"


def _pg_enum(members: type[enum.Enum], name: str) -> Enum:
    """A Postgres enum storing member *values*, not member names."""
    return Enum(
        members,
        name=name,
        values_callable=lambda enum_class: [
            member.value for member in enum_class
        ],
    )


class Channel(Base):
    """One Telegram channel or chat, and the review it has had.

    Identity is the Telegram id in the bare form Telethon exposes as
    ``entity.id``, without the ``-100`` prefix some Bot API contexts use:
    the prefixed form is the same channel under a different
    representation, and mixing the two silently doubles the row.
    """

    __tablename__ = "tg_channels"
    __table_args__ = (
        CheckConstraint(
            "(status = 'rejected') = (reject_reason IS NOT NULL)",
            name="rejected_has_reason",
        ),
    )

    tg_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    username: Mapped[str | None] = mapped_column(Text)
    title: Mapped[str | None] = mapped_column(Text)

    # A fact about the entity, not a label: a community's discussion
    # group is both a chat and, say, company-run. The comments phase
    # reads this column, which is why chats are imported now.
    is_chat: Mapped[bool] = mapped_column(server_default=false())

    status: Mapped[ChannelStatus] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status"),
        server_default=ChannelStatus.CANDIDATE.value,
    )
    reject_reason: Mapped[RejectReason | None] = mapped_column(
        _pg_enum(RejectReason, "tg_reject_reason")
    )
    reject_note: Mapped[str | None] = mapped_column(Text)

    kind: Mapped[ChannelKind | None] = mapped_column(
        _pg_enum(ChannelKind, "tg_channel_kind")
    )
    kind_note: Mapped[str | None] = mapped_column(Text)

    # The language its stored post texts give it, and nothing else's to
    # write: `label_channels` sets it from the raw layer, the embedding
    # job on each of its runs. None where no text is stored.
    lang: Mapped[TgChannelLang | None] = mapped_column(
        _pg_enum(TgChannelLang, "tg_channel_lang")
    )

    discovered_via: Mapped[DiscoverySource] = mapped_column(
        _pg_enum(DiscoverySource, "tg_discovery_source")
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Whether a channel still needs a decision is `reviewed_at IS NULL`,
    # never a combination of empty label columns.
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    linked_to: Mapped[int | None] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="SET NULL"), nullable=True
    )

    # No family column. Which channels share an author is the transitive
    # closure of the confirmed pairs in `tg_affiliation_candidates`, read
    # through the `tg_channel_families` view — see `db/tg_affiliation.py`. It
    # was a column once, pointing at a "canonical" channel every member
    # named, and that shape could not hold what the data turned out to
    # be: the pairs among one author's channels form an arbitrary graph,
    # not a star, so which family came out depended on the order the
    # pairs were confirmed in and some groups could not be assembled at
    # all. Deriving it also removes the drift a stored summary of the
    # pairs invited, and with it the one invariant this project had to
    # enforce in application code because a CHECK could not see it.

    # Resolution state. A channel discovered by forward carries only its
    # id; `itgraph tg resolve` fills in username and title from Telegram and
    # stamps `resolved_at`. `resolved_at IS NULL` is the whole "still
    # needs resolving" predicate — the same shape `reviewed_at` uses for
    # review. Attempts are counted so a cache miss (see the resolve pass)
    # is retried on demand rather than treated as a permanent verdict.
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    resolve_attempts: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    resolve_last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    resolve_last_error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"Channel(tg_id={self.tg_id}, username={self.username!r}, "
            f"status={self.status.value!r})"
        )


class RawMessage(Base):
    """One message exactly as Telegram sent it.

    Immutable by construction: the first fetch of a message id wins, and
    nothing downstream may write here. Everything derived — forwards,
    mentions, links, language — is computed from ``payload`` and must
    stay re-runnable from it, because re-fetching history is the
    expensive operation this table exists to avoid.
    """

    __tablename__ = "tg_raw_messages"
    __table_args__ = (
        Index(
            "ix_tg_raw_messages_words",
            text(POST_WORDS),
            postgresql_using="gin",
        ),
    )

    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    # Message ids are per-channel, so neither half identifies a row alone.
    msg_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )

    # jsonb, not json: key order and whitespace are worth nothing here,
    # and containment queries over several hundred thousand rows are.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"RawMessage(channel_id={self.channel_id}, msg_id={self.msg_id})"
        )


class RawChannel(Base):
    """The latest ``GetFullChannelRequest`` payload for one channel.

    The freshest payload wins, unlike ``RawMessage``: a description and a
    linked discussion chat change over time, and what a reader wants is
    the current state. Keeping every version would be a time series, and
    that is a separate table on a separate cadence.
    """

    __tablename__ = "tg_raw_channels"

    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"RawChannel(channel_id={self.channel_id})"


class MessageMetric(Base):
    """What one message's counters were at one moment.

    The raw layer for numbers that move. ``RawMessage`` cannot hold them:
    it is immutable by construction and the first fetch of a message id
    wins, which is right for a message body and useless for a counter.
    So engagement lives here, as observations — append-only, one row per
    message per reading, and never rewritten. A snapshot is a fact about
    a moment; correcting it later would be inventing a different moment.

    The samples are **irregular by design**. Suspend, quiet hours and
    rate limits all cost readings, and a missed one is dropped rather
    than taken late — a sample due at post-age 30 minutes and read at
    post-age 8 hours is not a late reading of the early curve, it is a
    different measurement wearing its name. So a consumer must read the
    age from ``observed_at`` minus the post's publication date, and never
    from which sample in the schedule this was supposed to be. That is
    the one assumption a scoring pass could make silently and be wrong
    about everywhere.

    **NULL is not zero.** A channel with reactions switched off publishes
    no reactions object at all, which is a different fact from a post
    nobody reacted to, and dividing by a baseline built from the two
    conflated is how a vacancy feed ends up looking like the most-loved
    channel in the inventory. ``notebooks/anomalous_posts.py`` has to
    rebuild that distinction per channel because the single snapshot it
    reads lost it; here it survives from the source.

    **Reactions stay per emoji and no total is stored.** A sum is a
    derived measure, and this is an observation table — the same trade
    ``Edge`` refuses when it carries two dates and declines to store the
    interval between them. The breakdown is also worth more than the sum:
    a post accumulating 🤡 and one accumulating ❤️ are opposite events
    that a total reports identically.

    The foreign key onto ``tg_raw_messages`` is load-bearing rather than
    decorative: it makes a snapshot of a message the raw layer does not
    hold impossible, which pins the write order — payload first, snapshot
    second, one transaction. It references that table's primary key, so
    it costs no index of its own.
    """

    __tablename__ = "tg_message_metrics"
    __table_args__ = (
        ForeignKeyConstraint(
            ["channel_id", "msg_id"],
            ["tg_raw_messages.channel_id", "tg_raw_messages.msg_id"],
            ondelete="CASCADE",
        ),
        # The alert pass reads "every snapshot since I last ran", and the
        # primary key's leftmost column is the channel, so no prefix of it
        # can serve that query.
        Index("ix_tg_message_metrics_observed_at", "observed_at"),
    )

    channel_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    msg_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True
    )

    views: Mapped[int | None] = mapped_column(Integer)
    forwards: Mapped[int | None] = mapped_column(Integer)
    # One entry per reaction, keyed by the emoji or custom-emoji id the
    # payload names. Absent means the channel publishes no reactions;
    # empty means it does and nobody has.
    reactions: Mapped[dict[str, int] | None] = mapped_column(JSONB)
    comments: Mapped[int | None] = mapped_column(Integer)

    def __repr__(self) -> str:
        return (
            f"MessageMetric(channel_id={self.channel_id}, "
            f"msg_id={self.msg_id}, observed_at={self.observed_at!r})"
        )


class CommentThread(Base):
    """A post seen with comments, and how far its comments have been read.

    The comments schedule, as ``PollState`` is the polls': one row per
    post, written where the loop learns that the post has comments and
    read on every idle turn — so whether a post is due is one indexed
    row, never a scan of the raw layer. The two pairs of columns are the
    record of each of the two readings, a reading that stored nothing
    included; a reading taken at or after the second age fills both.

    ``last_attempt_at`` holds a failure that was nobody's refusal back
    for an hour, as a walk is held, so one unreachable post is not asked
    for on every tick.
    """

    __tablename__ = "tg_comment_threads"
    __table_args__ = (
        ForeignKeyConstraint(
            ["channel_id", "msg_id"],
            ["tg_raw_messages.channel_id", "tg_raw_messages.msg_id"],
            ondelete="CASCADE",
        ),
        Index("ix_tg_comment_threads_published_at", "published_at"),
    )

    channel_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    msg_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The newest count a reading reported, kept so a post whose comments
    # are all gone is not asked for.
    newest_comments: Mapped[int] = mapped_column(Integer)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    first_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    first_stored: Mapped[int | None] = mapped_column(Integer)
    second_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    second_stored: Mapped[int | None] = mapped_column(Integer)

    def __repr__(self) -> str:
        return f"CommentThread(channel_id={self.channel_id}, msg_id={self.msg_id})"


class RawComment(Base):
    """One comment of a post's thread, as it stood at one reading.

    A reading, as ``MessageMetric`` is: never updated, so a thread read
    twice keeps both its readings and the top is worked out from the
    newest. The key ends in ``read_at`` for that reason — the same
    comment, read again, is another row. The payload is a ``Message``
    that has had what names a person removed, as a post's is; the id of
    the comment it answers is in it, under ``reply_to``.

    The foreign key onto ``tg_raw_messages`` makes a comment of a message
    the raw layer does not hold impossible, so it references that table's
    primary key and costs no index of its own.
    """

    __tablename__ = "tg_raw_comments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["channel_id", "msg_id"],
            ["tg_raw_messages.channel_id", "tg_raw_messages.msg_id"],
            ondelete="CASCADE",
        ),
    )

    channel_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    msg_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    # An id in the discussion chat, where comments are messages.
    comment_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    read_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True
    )

    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)

    def __repr__(self) -> str:
        return (
            f"RawComment(channel_id={self.channel_id}, msg_id={self.msg_id}, "
            f"comment_id={self.comment_id})"
        )


class UnreadableChat(Base):
    """A channel whose discussion chat refused to be read, and why.

    Written once, on the first refusal, and never asked again: a private
    group that will not show its thread to this account will not on the
    next post either, and asking every post of it spends requests to
    learn the same answer. ``reason`` is the error's class name and
    nothing of the chat's. Nothing joins anything to make the list
    shorter.
    """

    __tablename__ = "tg_unreadable_chats"

    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    refused_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"UnreadableChat(channel_id={self.channel_id})"


class BackfillState(Base):
    """How far history collection got on one channel, and why it stopped.

    ``oldest_fetched_id`` is what a resumed run reads; it advances in the
    same transaction as the batch it describes, so it is never ahead of
    the stored rows. ``newest_fetched_id`` is the high-water mark that
    incremental collection will read — recorded now to avoid migrating a
    per-channel table later.
    """

    __tablename__ = "tg_backfill_state"

    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )

    oldest_fetched_id: Mapped[int | None] = mapped_column(BigInteger)
    newest_fetched_id: Mapped[int | None] = mapped_column(BigInteger)

    # The depth this channel is complete to. Stored rather than only
    # applied, so re-running with an earlier cutoff resumes instead of
    # silently deciding there is nothing left to do.
    cutoff_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    status: Mapped[BackfillStatus] = mapped_column(
        _pg_enum(BackfillStatus, "tg_backfill_status"),
        server_default=BackfillStatus.PENDING.value,
    )
    failure_kind: Mapped[FailureKind | None] = mapped_column(
        _pg_enum(FailureKind, "tg_failure_kind")
    )
    failure_detail: Mapped[str | None] = mapped_column(Text)

    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
    )

    def __repr__(self) -> str:
        return (
            f"BackfillState(channel_id={self.channel_id}, "
            f"status={self.status.value!r}, "
            f"oldest_fetched_id={self.oldest_fetched_id})"
        )


class PollState(Base):
    """When one channel is next due to be polled, and why then.

    Timing only. The *position* — how far collection has got in this
    channel — stays on ``BackfillState.newest_fetched_id``, which has
    been recorded since the backfill change as the high-water mark that
    incremental collection would read. The poll loop is that reader, and
    it reads it in place: one fact, one table, no copy to drift.

    This is deliberately not a column on ``BackfillState``, even though
    both tables are keyed by channel and both describe collection.
    ``BackfillStatus`` has terminal values — ``COMPLETE``, and a channel
    capped for good — and polling has no terminal state at all. A single
    status column meaning both "this walk is over" and "this channel is
    checked forever" is where the confusion would start, and it would
    start silently.

    A channel with no row here is due immediately, which is what makes
    the table seed itself: the first pass over the inventory is the
    seeding pass, and nothing has to backfill it.
    """

    __tablename__ = "tg_poll_state"

    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )

    # The loop's one access path: what is due, oldest first.
    due_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True
    )
    last_polled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # Cached, not measured per tick: it is an input to a schedule, not a
    # number anyone reads, and recomputing it every time the loop looked
    # at a channel would cost more in queries than the polling costs in
    # requests.
    posts_per_day: Mapped[float | None] = mapped_column(Float)
    posts_per_day_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # How many consecutive polls found nothing new, and the last error if
    # the poll failed outright. Both lengthen the interval; a poll that
    # succeeds resets them. A channel that has gone quiet and a channel
    # that is broken are backed off the same way and recorded
    # differently, because only one of them is worth reporting.
    consecutive_empty: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"PollState(channel_id={self.channel_id}, due_at={self.due_at!r})"
        )


class Edge(Base):
    """One observed reference from one channel to another.

    An observation, not an aggregate: a channel that reposts another ten
    times is ten rows, each carrying the message it came from and when it
    was published. Weights, decay and clustering are computed from these
    rows and never stored here — that is the analysis this table feeds,
    not part of it.

    Where the payload names the referenced *post* — a forward's original
    message id, a ``t.me/name/123`` link — it is carried too, alongside
    the referenced post's own publication date. The interval between the
    two dates (how fast the post travelled) is a subtraction over two
    columns and is deliberately not stored: it would be the first derived
    measure to live in the observation table.

    The natural key is ``(src, msg_id, kind, dst, dst_msg_id)``: one
    message can forward from a channel and also mention it, and two links
    to different posts of the same channel are two references, but the
    same message referencing the same post the same way twice is one edge.
    ``dst_msg_id`` is nullable — a plain mention or a forward that names no
    original post has nothing to put there — so the constraint declares
    ``NULLS NOT DISTINCT``: without it Postgres would treat two such edges
    as distinct and every re-run would insert the mention again, since
    ``ON CONFLICT DO NOTHING`` never fires on a conflict Postgres does not
    consider one. Rows are inserted with ``ON CONFLICT DO NOTHING``, so
    re-deriving over unchanged raw data writes nothing.

    Only channel ids appear here. A user's id is not even in the raw
    layer: the collector removes it before storing (``tg/payload.py``), and
    derivation reads channel peers alone — that is what keeps this table
    safe to visualize and share.
    """

    __tablename__ = "tg_edges"
    __table_args__ = (
        UniqueConstraint(
            "src_channel_id",
            "msg_id",
            "kind",
            "dst_channel_id",
            "dst_msg_id",
            name="uq_tg_edges_reference",
            postgresql_nulls_not_distinct=True,
        ),
        # Every post-level question filters on the referenced post — which
        # channel, which message. A composite index serves that pair; its
        # leftmost prefix also covers `dst_channel_id` alone, so it is
        # explicitly named to sit alongside the single-column index the
        # foreign key already needs rather than collide with it.
        Index(
            "ix_tg_edges_dst_channel_id_dst_msg_id",
            "dst_channel_id",
            "dst_msg_id",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    src_channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"), index=True
    )
    dst_channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[EdgeKind] = mapped_column(_pg_enum(EdgeKind, "tg_edge_kind"))

    # The referencing message, in the raw layer's per-channel numbering,
    # and its publication date — every time-decayed analysis reads this.
    msg_id: Mapped[int] = mapped_column(BigInteger)
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True
    )

    # The referenced post, where the payload names one: its per-channel id
    # and its original publication date. Both nullable — a plain mention
    # and a forward naming no original post leave them empty.
    dst_msg_id: Mapped[int | None] = mapped_column(BigInteger)
    dst_published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # The album group of the *referencing* message, carried so a forwarded
    # album can later be counted as one event. Only meaningful together
    # with the channel — group on `(src_channel_id, grouped_id)`, never on
    # `grouped_id` alone. Stored, never applied: collapsing an album is a
    # counting decision that belongs to analysis, not to derivation.
    grouped_id: Mapped[int | None] = mapped_column(BigInteger)

    derived_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"Edge(src={self.src_channel_id}, dst={self.dst_channel_id}, "
            f"kind={self.kind.value!r}, msg_id={self.msg_id})"
        )


class PendingMention(Base):
    """A username mentioned somewhere, not yet a channel in the inventory.

    A forward names an id, which is a channel's primary key, so its row is
    created in the same pass. A mention names only a ``@username``, which
    resolves to no id without a Telegram lookup — so it waits here,
    keyed by the normalized username, until ``itgraph tg resolve`` turns it
    into a channel. The *next* derivation run then writes the edge.

    This keeps unresolved state out of ``tg_edges``: the table analysis reads
    never carries a half-known endpoint that every consumer would have to
    filter out.
    """

    __tablename__ = "tg_pending_mentions"

    # Lowercased, without the leading `@` — the same normalization the
    # channel lookup uses, so a username here and a username there agree.
    username: Mapped[str] = mapped_column(Text, primary_key=True)

    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    last_error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"PendingMention(username={self.username!r})"


class PendingMentionSource(Base):
    """One channel that mentioned one pending username.

    A set of pairs rather than a counter on ``PendingMention``, and the
    reason is idempotence. Derivation must be re-runnable — a second pass
    over unchanged raw messages writes nothing — and an increment always
    writes. A pair inserted ``ON CONFLICT DO NOTHING`` cannot double-count
    however many times the pass repeats, and the count falls out of a
    ``COUNT(*)``: the composite primary key already makes it distinct, so
    nothing has to ask for ``DISTINCT``.

    What it buys is an ordering. Every pending username costs one
    ``contacts.resolveUsername``, the scarcest request in the project, and
    87% of them are mentioned by exactly one channel — degree-one vertices
    in a graph about who talks to whom. Resolving by weight of evidence
    spends a two-week queue's worth of quota on the two days that matter.

    No foreign key onto ``tg_channels``: those rows are never deleted, so the
    constraint could never fire, and it would make truncation
    order-dependent for nothing. The one onto ``tg_pending_mentions`` earns
    its place — that table *is* truncated, and its rows *are* deleted the
    moment a username resolves.
    """

    __tablename__ = "tg_pending_mention_sources"

    username: Mapped[str] = mapped_column(
        ForeignKey("tg_pending_mentions.username", ondelete="CASCADE"),
        primary_key=True,
    )
    # The channel whose message carried the mention. Not a foreign key —
    # see the class docstring.
    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # When the channel first and last mentioned the name: the publication
    # times of those messages, kept as the least and the greatest by every
    # derivation. What lets the rising ranking apply its window to a name
    # the inventory does not hold yet. Null until a derivation has seen the
    # source, which the first one after the revision does for every row.
    first_referenced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    last_referenced_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return (
            f"PendingMentionSource(username={self.username!r}, "
            f"channel_id={self.channel_id})"
        )


class PendingLinkSource(Base):
    """One YouTube channel whose link parked one pending username.

    The link's counterpart of ``PendingMentionSource``: a pair set rather
    than a counter, for the idempotence a derivation needs. Apart from it
    because that table's ``channel_id`` is a Telegram channel, which the
    rising ranking joins on to count families — a YouTube channel is not
    one, and a linked name has no Telegram evidence at all. What the row
    buys is the order: a name with a link source is taken before any that
    is mentioned alone.

    The foreign key onto ``tg_pending_mentions`` earns its place as that
    table's does: the row goes when the name resolves, and a rebuild
    empties the table with the queue.
    """

    __tablename__ = "tg_pending_link_sources"

    username: Mapped[str] = mapped_column(
        ForeignKey("tg_pending_mentions.username", ondelete="CASCADE"),
        primary_key=True,
    )
    # A YouTube channel that leaves the inventory takes its link sources
    # with it; the name stays pending as what else mentions it.
    yt_channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )

    def __repr__(self) -> str:
        return (
            f"PendingLinkSource(username={self.username!r}, "
            f"yt_channel_id={self.yt_channel_id!r})"
        )


class AffiliationRun(Base):
    """One affiliation detection run, and the parameters it used.

    Every threshold and weight is a column here rather than on each
    candidate, because a run produces on the order of a hundred pairs and
    copying twelve numbers onto each of them stores the same fact a
    hundred times. A candidate points back at the run it was last
    measured by, which is what makes "under which thresholds was this
    proposed" answerable without re-running detection — and what
    distinguishes a proposal from before a threshold changed from one
    after.

    The coverage columns are here for the same reason they are printed: a
    signal that could speak about 40% of the inventory and found little
    is not the same result as one that looked everywhere and found
    little, and only the denominator tells them apart.
    """

    __tablename__ = "tg_affiliation_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ran_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Thresholds, in the order the signals are described in the spec.
    min_out_edges: Mapped[int] = mapped_column(Integer)
    max_share_min: Mapped[float] = mapped_column(Float)
    min_token_length: Mapped[int] = mapped_column(Integer)
    max_token_channels: Mapped[int] = mapped_column(Integer)
    min_mutual_edges: Mapped[int] = mapped_column(Integer)

    # The named-handle signal's own cap, and its weight below. **Nullable
    # where every other parameter here is not**, and the asymmetry is a
    # statement rather than an oversight: a run recorded before that
    # signal existed genuinely had no such parameter, and a server
    # default would claim it ran under one it never saw.
    max_handle_token_channels: Mapped[int | None] = mapped_column(Integer)
    # Nullable for the same reason: a run recorded before the shared
    # token was gated by its coverage of the names had no such minimum.
    min_token_coverage: Mapped[float | None] = mapped_column(Float)

    # Which edge kinds the two edge-based signals counted. Text rather
    # than the enum: an array of a Postgres enum is awkward to migrate,
    # and this column is read by a human, not joined on.
    edge_kinds: Mapped[list[str]] = mapped_column(ARRAY(Text))

    weight_about: Mapped[float] = mapped_column(Float)
    weight_token: Mapped[float] = mapped_column(Float)
    weight_share: Mapped[float] = mapped_column(Float)
    weight_mutual: Mapped[float] = mapped_column(Float)
    # Nullable for the same reason as the cap above.
    weight_handle: Mapped[float | None] = mapped_column(Float)

    # What the run could see. `refs_outside_inventory` counts handles
    # parsed out of descriptions that name no channel the inventory
    # holds — mostly an author's uncollected channels and personal
    # accounts, and a discovery lead rather than a failure.
    channels_scored: Mapped[int] = mapped_column(Integer)
    with_description: Mapped[int] = mapped_column(Integer)
    refs_outside_inventory: Mapped[int] = mapped_column(Integer)

    def __repr__(self) -> str:
        return f"AffiliationRun(id={self.id}, ran_at={self.ran_at!r})"


class AffiliationCandidate(Base):
    """Two channels that may share an author, and why anyone thinks so.

    A proposal, never a conclusion — until the operator confirms it, at
    which point **this table is the family**. Detection writes rows here
    and may write nothing else; only the confirmation command sets
    ``decision``. That split is the whole design: no threshold on this
    data separates an author's second channel from a close collaborator,
    so the ranking exists to order a human's attention, not to replace
    it.

    The confirmed rows are also the sole record of who shares an author.
    A family is a connected component of them, read through the
    ``tg_channel_families`` view; nothing stores membership separately, so
    nothing can disagree with the pairs. Merging two families is
    therefore one confirmed row, and splitting one is the removal of a
    row — neither is an operation anything has to implement.

    The pair is unordered and stored once, with ``channel_a <
    channel_b``. Sorting by id rather than by whichever signal fired
    first is what makes the primary key do the deduplication: two signals
    reaching the same pair from opposite directions produce one row
    whatever order they run in.

    Evidence gets one nullable column per signal rather than a JSONB
    document. The raw layer is where documents belong; everything derived
    here has explicit columns, as ``tg_edges`` does. A fifth signal costs a
    migration, which is the same trade ``EdgeKind`` makes and for the
    same reason — a new signal is a deliberate change and can afford one.

    Re-running detection refreshes ``score``, every evidence column and
    ``run_id``, and touches none of the decision columns. That is what
    lets a threshold be re-tried as often as the operator likes without
    ever costing a review already done.
    """

    __tablename__ = "tg_affiliation_candidates"
    __table_args__ = (
        # The unordered pair, made canonical. Without this a pair could
        # be stored twice, once each way round, and the primary key
        # would deduplicate neither.
        CheckConstraint("channel_a < channel_b", name="pair_is_ordered"),
        # A decision is exactly as timestamped as it is made: pending
        # rows carry no date, decided ones must.
        CheckConstraint(
            "(decision = 'pending') = (decided_at IS NULL)",
            name="decided_has_timestamp",
        ),
        # The shared token's three columns are one piece of evidence:
        # null together, never set without the token, and within what a
        # count and a share can be. A row measured before they existed
        # keeps its token with nulls here.
        CheckConstraint(SHARED_TOKEN_EVIDENCE, name="shared_token_evidence"),
        # The ranking is the table's one access path.
        Index("ix_tg_affiliation_candidates_score", "score"),
    )

    channel_a: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    channel_b: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )

    score: Mapped[float] = mapped_column(Float)
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("tg_affiliation_runs.id", ondelete="SET NULL")
    )

    # --- evidence, one group per signal; null means it did not fire ---

    # Which channel's description named which. `MUTUAL` is the strongest
    # single piece of evidence in the whole design and also the rarest —
    # a reference found one way is not weakened by a return link that
    # could not be checked, because most targets have no stored
    # description to check.
    about_direction: Mapped[AboutDirection | None] = mapped_column(
        _pg_enum(AboutDirection, "tg_about_direction")
    )

    # The token the two names share — in their usernames or in their
    # titles, never one against the other — how many rare tokens they
    # share there, and how much of each name the recorded one is. How
    # many channels carry it travels with it as what the cap admitted,
    # and weighs nothing: measured on 2026-12-08, a token on two channels
    # was decided 15 : 25 and one on three 20 : 49.
    shared_token: Mapped[str | None] = mapped_column(Text)
    shared_token_channels: Mapped[int | None] = mapped_column(Integer)
    shared_token_field: Mapped[TokenField | None] = mapped_column(
        _pg_enum(TokenField, "tg_token_field")
    )
    shared_token_shared: Mapped[int | None] = mapped_column(Integer)
    shared_token_coverage: Mapped[float | None] = mapped_column(Float)

    # The handle a channel signed its own work with, and how many
    # channels carry it as a username token. Both values repeat across
    # every pair of one group, and that is the point: grouping the review
    # list is then a `GROUP BY` over rows the reader already has. A table
    # of groups would be the alternative, and a worse one — a group has
    # no attributes beyond these two, decisions are per-pair so it would
    # carry no decision column, and a stored membership can disagree with
    # the pairs, which is the failure `tg_channel_families` exists to make
    # impossible.
    handle_token: Mapped[str | None] = mapped_column(Text)
    handle_token_channels: Mapped[int | None] = mapped_column(Integer)

    # The concentration signal: what share of one channel's outgoing
    # edges went to the other, the denominator that share was taken over,
    # and which of the two was the concentrated one — the signal is
    # directional even though the pair is not.
    out_share: Mapped[float | None] = mapped_column(Float)
    out_share_edges: Mapped[int | None] = mapped_column(Integer)
    out_share_src: Mapped[int | None] = mapped_column(BigInteger)

    # Edge counts each way, against the pair's stored order.
    edges_a_to_b: Mapped[int | None] = mapped_column(Integer)
    edges_b_to_a: Mapped[int | None] = mapped_column(Integer)

    # --- the review ---

    decision: Mapped[AffiliationDecision] = mapped_column(
        _pg_enum(AffiliationDecision, "tg_affiliation_decision"),
        server_default=AffiliationDecision.PENDING.value,
    )
    origin: Mapped[CandidateOrigin] = mapped_column(
        _pg_enum(CandidateOrigin, "tg_candidate_origin"),
        server_default=CandidateOrigin.SIGNAL.value,
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    decision_note: Mapped[str | None] = mapped_column(Text)

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"AffiliationCandidate(a={self.channel_a}, b={self.channel_b}, "
            f"score={self.score:.3f}, decision={self.decision.value!r})"
        )


class AffiliationOffer(Base):
    """A pair offered in the bot as a possible family, and what came of it.

    One row per pair ever offered: raised by the unattended detection the
    moment a pair awaits review with a seed on a side, sent as a card with
    «Да» and «Нет», decided there, and the decision written into the
    inventory by the detection pass — never by the bot, whose role stops
    at this table. No username, no title and nobody who pressed; the bot
    reads the channels at sending.

    The row also carries the review of a ``candidate`` of a confirmed
    pair — a card of its own, sent at the «Да», with the buttons of a
    rising card. A shown pair holds at most one channel that is not a
    seed, so the review has no table of its own.

    A withdrawn decision withdraws the offer: the row stays and stops
    counting, so the pair can be raised again.
    """

    __tablename__ = "tg_affiliation_offers"
    __table_args__ = (
        CheckConstraint("channel_a < channel_b", name="pair_is_ordered"),
        CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)",
            name="decided_when_decided",
        ),
        CheckConstraint(
            "(applied_at IS NULL) = (applied IS NULL)"
            " AND (applied_at IS NULL OR decided_at IS NOT NULL)",
            name="applied_after_decided",
        ),
        CheckConstraint(
            "review_decision IS NULL OR review_decision <> 'candidate'",
            name="review_is_a_review",
        ),
        # `coalesce`, or a card with no decision would pass holding a
        # kind: a comparison with NULL is NULL, which a check accepts.
        CheckConstraint(
            "coalesce(review_decision = 'seed', false)"
            " = (review_kind IS NOT NULL)"
            " AND coalesce(review_decision = 'rejected', false)"
            " = (review_reject_reason IS NOT NULL)",
            name="review_has_its_choice",
        ),
        CheckConstraint(
            "(review_decision IS NULL) = (review_decided_at IS NULL)"
            " AND (review_decision IS NULL OR review_channel_id IS NOT NULL)",
            name="review_decided_when_decided",
        ),
        CheckConstraint(
            "(review_applied_at IS NULL) = (review_applied IS NULL)"
            " AND (review_applied_at IS NULL"
            " OR review_decided_at IS NOT NULL)",
            name="review_applied_after_decided",
        ),
        CheckConstraint(
            "message_id IS NULL OR delivered_at IS NOT NULL",
            name="card_sent_when_delivered",
        ),
        CheckConstraint(
            "review_message_id IS NULL OR review_delivered_at IS NOT NULL",
            name="review_card_sent_when_delivered",
        ),
        CheckConstraint(
            "review_channel_id IS NULL OR decision = 'confirmed'",
            name="review_after_confirmation",
        ),
        CheckConstraint(
            "review_channel_id IS NULL"
            " OR review_channel_id IN (channel_a, channel_b)",
            name="review_names_the_pair",
        ),
        # What the bot asks on every poll, and the detection pass on
        # every run.
        Index(
            "ix_tg_affiliation_offers_undelivered",
            "score",
            postgresql_where=text(
                "delivered_at IS NULL AND withdrawn_at IS NULL"
            ),
        ),
        Index(
            "ix_tg_affiliation_offers_unapplied",
            "decided_at",
            postgresql_where=text(
                "decided_at IS NOT NULL AND applied_at IS NULL"
            ),
        ),
        Index(
            "ix_tg_affiliation_offers_review_undelivered",
            "review_channel_id",
            postgresql_where=text(
                "review_channel_id IS NOT NULL AND review_delivered_at IS NULL"
            ),
        ),
        Index(
            "ix_tg_affiliation_offers_review_unapplied",
            "review_decided_at",
            postgresql_where=text(
                "review_decided_at IS NOT NULL AND review_applied_at IS NULL"
            ),
        ),
        # One live offer per pair; a withdrawn one frees the pair.
        Index(
            "uq_tg_affiliation_offers_pair",
            "channel_a",
            "channel_b",
            unique=True,
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_a: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    channel_b: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    # The pair's score when it was raised: the order the cards go in.
    score: Mapped[float] = mapped_column(Float)
    raised_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # The bot's delivery of the pair's card.
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    # When a sent card lost its question — the pair decided some other
    # way, or its channels made one family through other pairs — and its
    # buttons went.
    lost_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # The decision pressed, as `itgraph family` records it.
    decision: Mapped[AffiliationDecision | None] = mapped_column(
        _pg_enum(AffiliationDecision, "tg_affiliation_decision")
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # The detection pass's: when it looked, and whether the pair still
    # awaited review so that the decision could land.
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    applied: Mapped[bool | None] = mapped_column()

    # The candidate's card and its review, as `itgraph tg mark` records
    # one; the same delivery, decision and application as above.
    review_channel_id: Mapped[int | None] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    review_delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_message_id: Mapped[int | None] = mapped_column(BigInteger)
    review_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    review_last_error: Mapped[str | None] = mapped_column(Text)
    review_decision: Mapped[ChannelStatus | None] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status")
    )
    review_kind: Mapped[ChannelKind | None] = mapped_column(
        _pg_enum(ChannelKind, "tg_channel_kind")
    )
    review_reject_reason: Mapped[RejectReason | None] = mapped_column(
        _pg_enum(RejectReason, "tg_reject_reason")
    )
    review_decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_applied: Mapped[bool | None] = mapped_column()

    def __repr__(self) -> str:
        return (
            f"AffiliationOffer(id={self.id}, a={self.channel_a}, "
            f"b={self.channel_b}, decision={self.decision!r})"
        )


class Alert(Base):
    """One thing worth telling the operator, and whether they were told.

    The interface between detection and delivery, and deliberately the
    *only* one: a pass writes rows here and a bot reads them, so either
    can move to another machine without the other changing. They will not
    always be on one machine — the collector needs a residential IP and a
    Bot API token does not — and a function call would have to become a
    table later, at a moment when something else is also changing.

    **The unique constraint is the escalation logic.** A post reaching
    two families raises one row; the same post reaching three raises a
    second, because the tuple differs; a post standing still raises
    nothing more, because it does not. There is therefore no "have I
    already said this" flag and no counter to get wrong, and a re-run
    cannot double-send. Anything added beside this constraint to track
    what was already raised is duplicating it.

    **What is stored is what it took to decide, not what will be shown.**
    No rendered message, no copy of which channels carried the post —
    that is a query over ``tg_edges`` at rendering time, and storing it
    would put a derived measure in an observation table, the trade
    ``Edge`` already refuses when it carries two dates and declines to
    store the interval between them. ``value`` is the exception and
    earns it: it is the number that crossed the threshold, and a replay
    at another threshold has to compare against something that does not
    move.

    The visible consequence is that a digest read in the morning shows
    fresher numbers than the moment the alert was raised. That is
    intended. The question a reader has is how far a post went, not how
    far it had gone when a scheduled job noticed.

    Evidence as nullable per-kind columns was the alternative, following
    ``AffiliationCandidate``, and it is right there and wrong here: the
    scoring change brings three rate-based kinds with four numbers each,
    and a table with fourteen mostly-null columns would describe the
    union of its producers rather than what an alert is.

    **A spike can be folded into another.** When a whole channel's
    audience grows at once, every recent post crosses together; the first
    becomes the *head* and the rest point at it through ``folded_into``.
    A fold is a row rather than an absence because the unique constraint
    is what stops a post being raised twice: a folded post is still
    inside the scoring window when the fold window closes, and without
    its row the next pass would raise it as a new head. The bot never
    sends a fold; it counts them into the head's message and marks them
    ``FOLDED`` once the head has gone out.

    **The bot keeps two facts of its own on the row.** ``message_id`` is
    the message that carried the alert — its own, or the digest's part —
    written as the alert is marked delivered, because an edit of that
    message needs its id and the Bot API gives a bot no way to read one
    back. ``comments_button_at`` is when the top-comments button was put
    under that message; it stays null under an alert carried by a digest
    and under one whose message the chat no longer holds. Neither is what
    will be shown: an id and a moment, like ``delivered_at``.
    """

    __tablename__ = "tg_alerts"
    __table_args__ = (
        # An alert about a post nothing collected should not be
        # representable. Same composite key `MessageMetric` references,
        # so it costs no index of its own.
        ForeignKeyConstraint(
            ["channel_id", "msg_id"],
            ["tg_raw_messages.channel_id", "tg_raw_messages.msg_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "kind",
            "channel_id",
            "msg_id",
            "band",
            name="uq_tg_alerts_post_band",
        ),
        # The bot's one access path, asked on every tick forever: what is
        # still outstanding. Partial, because the answer is almost always
        # a handful of rows out of everything ever raised.
        Index(
            "ix_tg_alerts_undelivered",
            "raised_at",
            postgresql_where=text("delivered_at IS NULL"),
        ),
        # The head's message counts its folds, and settling them is a
        # join on it. Partial, because almost every alert is not a fold.
        Index(
            "ix_tg_alerts_folded_into",
            "folded_into",
            postgresql_where=text("folded_into IS NOT NULL"),
        ),
        CheckConstraint("folded_into <> id", name="not_folded_into_itself"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    kind: Mapped[AlertKind] = mapped_column(
        _pg_enum(AlertKind, "tg_alert_kind")
    )

    channel_id: Mapped[int] = mapped_column(BigInteger)
    msg_id: Mapped[int] = mapped_column(BigInteger)

    # Which configured threshold tier this crossed, and what the measure
    # actually was. The band is what makes escalation a row rather than a
    # decision; the value is what a replay compares against.
    band: Mapped[int] = mapped_column(Integer)
    value: Mapped[float] = mapped_column(Float)

    # For a comment spike, the count that crossed and the expectation it
    # was scored against. A z does not give the count back, and the next
    # baseline run would give another expectation, so what decided it is
    # kept with it. Null for every other kind, whose message says how far
    # past normal in words rather than in numbers.
    observed: Mapped[float | None] = mapped_column(Float)
    expected: Mapped[float | None] = mapped_column(Float)

    raised_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Null until it has actually been sent. Never set in the same
    # transaction as the send is attempted: see `db/tg_alerts.py` for why
    # at-least-once is the honest guarantee here.
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    delivery: Mapped[AlertDelivery | None] = mapped_column(
        _pg_enum(AlertDelivery, "tg_alert_delivery")
    )

    # When the bot set it aside for the digest: raised in quiet hours, or
    # past the day's cap. Null for an alert the direct path may still
    # send. A held alert is claimed by the digest alone, so a night's
    # worth of them never stands at the head of what the direct path
    # claims — before this column, ten did and blocked every direct send.
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Null for a fold, for one never sent, and for every alert sent before
    # the id was kept.
    message_id: Mapped[int | None] = mapped_column(BigInteger)

    # Written on the alert whose message got its top-comments button, once
    # it is put or given up: each alert sent on its own about a post gets
    # a button under its own message, so the mark is the alert's and not
    # the post's.
    comments_button_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)

    # The head this spike was told through, or null for an alert that is
    # a message of its own. Written by the pass, never by the bot — the
    # same split as every other column here. Cascading, because a head
    # and its folds are one event.
    folded_into: Mapped[int | None] = mapped_column(
        ForeignKey("tg_alerts.id", ondelete="CASCADE")
    )

    def __repr__(self) -> str:
        return (
            f"Alert(kind={self.kind.value!r}, channel_id={self.channel_id}, "
            f"msg_id={self.msg_id}, band={self.band})"
        )


class BaselineRun(Base):
    """One refresh of the baselines, and the parameters it used.

    The same arrangement ``AffiliationRun`` uses, for the same reason: a
    refresh produces hundreds of channel medians and a few dozen curve
    points, and copying the parameters onto each would store one fact a
    thousand times. Everything a refresh writes points back here, so
    "under which parameters was this scored" is answerable without
    recomputing anything.

    It is also what makes a refresh *replace* rather than accumulate.
    Reading baselines means reading the newest completed run; the older
    rows stay, so a threshold argued about next month can be compared
    against the baselines it was actually arguing with rather than
    against whatever has been recomputed since.

    ``completed_at`` is null until the refresh finishes. A run that died
    half way leaves an incomplete set that nothing will read, rather than
    a set of medians for some channels and curves fitted without them.
    """

    __tablename__ = "tg_baseline_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # How old a post must be for its counters to count as settled, and
    # how many such posts a channel needs before it has a median worth
    # dividing by. At 30 posts, 465 of 544 channels qualify.
    mature_days: Mapped[int] = mapped_column(Integer)
    min_channel_posts: Mapped[int] = mapped_column(Integer)
    # Below this a curve band or a spread is left unfitted rather than
    # fitted thinly: an absent band is a gap, a band fitted on four
    # observations is a wrong number.
    min_band_samples: Mapped[int] = mapped_column(Integer)
    # Below this many distinct posts a band keeps no spread of its own and
    # is divided by the pooled one. Null on a run made before the floor
    # existed: those fitted band spreads on readings alone, and a server
    # default would claim they ran under a rule they never saw.
    min_band_spread_posts: Mapped[int | None] = mapped_column(Integer)
    # How a channel's recent reference was taken: over its newest this
    # many posts, needing at least the minimum, none older than the cap.
    # Null on a run made before recent references existed, for the same
    # reason as the floor above.
    recent_posts: Mapped[int | None] = mapped_column(Integer)
    recent_min_posts: Mapped[int | None] = mapped_column(Integer)
    recent_max_days: Mapped[int | None] = mapped_column(Integer)

    # What the refresh could see. The denominator matters for the same
    # reason it does in `AffiliationRun`: a channel with no baseline and
    # a channel with a quiet week are different facts.
    channels_in_scope: Mapped[int] = mapped_column(Integer)
    channels_with_baseline: Mapped[int] = mapped_column(Integer)

    def __repr__(self) -> str:
        return f"BaselineRun(id={self.id}, started_at={self.started_at!r})"


class ChannelBaseline(Base):
    """What one channel's post normally reaches, per metric.

    The median rather than the mean, and for the reason every baseline in
    this project is a median: one viral post moves a mean, and the viral
    post is the thing being measured — a baseline the outlier drags
    upward hides the next outlier.

    ``reference`` says what it is a median of: the channel's newest posts
    at eight hours, or its settled posts, which only become an eight-hour
    figure through the kind's factor. The same column holds both because
    the scoring lookup is the same; the two mean different things and the
    row says which.

    ``samples`` travels with it because a median over thirty posts and
    one over three hundred are not the same claim, and the run that
    scored a post has to be able to say which it had.
    """

    __tablename__ = "tg_channel_baselines"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("tg_baseline_runs.id", ondelete="CASCADE"), primary_key=True
    )
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    metric: Mapped[Metric] = mapped_column(
        _pg_enum(Metric, "tg_metric"), primary_key=True
    )

    median: Mapped[float] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer)
    reference: Mapped[BaselineReference] = mapped_column(
        _pg_enum(BaselineReference, "baseline_reference")
    )

    def __repr__(self) -> str:
        return (
            f"ChannelBaseline(channel_id={self.channel_id}, "
            f"metric={self.metric.value!r}, median={self.median})"
        )


class MetricBaseline(Base):
    """How a metric behaves on a kind of channel: the join, and the ruler.

    ``factor`` is what relates a curve normalised to the eight-hour
    reading to a median computed over thirty days. Without it the two
    halves of the estimate are in different units and their product means
    nothing. Measured per metric and never shared: 0.44 for views against
    1.00 for comments, because views keep trickling for weeks while a
    comment happens when somebody reads the post.

    ``spread`` is the dispersion of ``log(actual / expected)`` once the
    curve and the factor have done their work — the number that decides
    what a threshold means. Stored rather than written into the code
    because it differs by more than it looks: 0.38 for views against 1.01
    for comments, and again by kind, from 0.26 on aggregators to 0.37 on
    personal channels. A constant in the source would apply one metric's
    shape to another and quietly outlive the measurement it came from.

    It is now the **fallback**, not the ruler: the dispersion is measured
    per age band on ``CurvePoint``, because it is not constant across a
    post's life — 1.18 at fifteen minutes against 0.98 at eight hours.
    This figure is what a band too thin to measure its own falls back to.
    A counted metric stores none here: its ruler is the ``dispersion``,
    and a log spread it would never read was fitted for it until it
    stopped.

    ``dispersion`` is comments' ruler instead: a count zero in half its
    readings has no logarithm worth a spread, so comments are scored as a
    negative binomial, and this is its dispersion for the kind, fitted by
    maximum likelihood. Null for every other metric, and for a run measured
    before comments were counted, which then scores no comments at all.

    ``borrowed`` records that this kind could not be fitted and took the
    curve pooled across all kinds. It is not the "no partial baselines"
    rule being relaxed — that rule forbids mixing measured and assumed
    *silently*. A borrowed curve that travels with the fact that it was
    borrowed can be reported, queried and withdrawn once the kind has
    data of its own; without the flag it would be indistinguishable from
    a measurement, which is the thing actually forbidden.
    """

    __tablename__ = "tg_metric_baselines"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("tg_baseline_runs.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[ChannelKind] = mapped_column(
        _pg_enum(ChannelKind, "tg_channel_kind"), primary_key=True
    )
    metric: Mapped[Metric] = mapped_column(
        _pg_enum(Metric, "tg_metric"), primary_key=True
    )

    factor: Mapped[float] = mapped_column(Float)
    # A counted metric stores none: its ruler is the dispersion beside.
    spread: Mapped[float | None] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer)
    dispersion: Mapped[float | None] = mapped_column(Float)

    borrowed: Mapped[bool] = mapped_column(
        Boolean, server_default=false(), default=False
    )

    def __repr__(self) -> str:
        return (
            f"MetricBaseline(kind={self.kind.value!r}, "
            f"metric={self.metric.value!r}, spread={self.spread}"
            f"{', borrowed' if self.borrowed else ''})"
        )


class CurvePoint(Base):
    """One point of a growth curve: the fraction reached by an age band.

    A fraction of the post's own eight-hour reading, which is what takes
    channel size out of the shape — a channel reaching two hundred
    readers and one reaching two hundred thousand say the same thing
    about "half way by two hours".

    Bands rather than exact ages because samples are irregular by design:
    quiet hours, a suspended laptop and a rate limit all move a reading
    away from its scheduled offset, and a curve fitted on exact ages
    would have almost no data.

    ``spread`` is this band's own dispersion of ``log(actual/expected)``.
    It lives here rather than on ``MetricBaseline`` because a band's
    shape and a band's noise are two facts about the same band, and
    keeping them apart would let a run store one without the other.
    ``NULL`` means the band had too few residuals to measure its own and
    the metric's pooled figure applies — absent rather than copied, so
    "not measured here" stays legible after the fact.
    """

    __tablename__ = "tg_curve_points"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("tg_baseline_runs.id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[ChannelKind] = mapped_column(
        _pg_enum(ChannelKind, "tg_channel_kind"), primary_key=True
    )
    metric: Mapped[Metric] = mapped_column(
        _pg_enum(Metric, "tg_metric"), primary_key=True
    )
    band: Mapped[str] = mapped_column(Text, primary_key=True)

    fraction: Mapped[float] = mapped_column(Float)
    spread: Mapped[float | None] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer)

    def __repr__(self) -> str:
        return (
            f"CurvePoint(kind={self.kind.value!r}, "
            f"metric={self.metric.value!r}, band={self.band!r}, "
            f"fraction={self.fraction})"
        )


class FloodEvent(Base):
    """One rate limit the collector saw, and what caused it.

    Written because the question this answers is always asked after the
    fact — usually a day later, often about a run nobody was watching. A
    log line answers it only for someone who was already reading the log.

    A row is **not** proof that a request reached Telegram. Telethon keeps
    its own per-method ledger of outstanding waits and refuses a method
    that is still under one, and that refusal arrives as the same
    ``FloodWaitError`` as a real limit. Nothing on the exception marks
    which is which, so this table does not pretend to know; a reader who
    assumes every row cost a request will overcount what a run spent.

    Only long waits land here. Telethon sleeps through anything under
    ``flood_sleep_threshold`` itself, so a rising rate of *short* waits —
    the early warning that throttling has begun — is invisible from this
    table.
    """

    __tablename__ = "tg_flood_events"
    __table_args__ = (
        # The two questions asked of this table: what happened lately, and
        # how often this particular method.
        Index("ix_tg_flood_events_occurred_at", "occurred_at"),
        Index("ix_tg_flood_events_method", "method"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # The innermost request class name, unwrapped from Telegram's
    # invocation wrappers, or `unknown` for a limit that named no request.
    method: Mapped[str] = mapped_column(Text)
    seconds: Mapped[int] = mapped_column(Integer)

    command: Mapped[CollectionCommand] = mapped_column(
        _pg_enum(CollectionCommand, "tg_collection_command")
    )

    # Nullable: a limit hit during resolution, or before a walk starts,
    # belongs to no channel.
    channel_id: Mapped[int | None] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="SET NULL")
    )

    halted: Mapped[bool] = mapped_column(server_default=false())

    def __repr__(self) -> str:
        return f"FloodEvent(method={self.method!r}, seconds={self.seconds})"


class Resolution(Base):
    """One resolution of a channel's id or a username, by any command.

    What the poll loop's cap is read from: resolutions in the last 24
    hours, `itgraph tg resolve`'s, `itgraph tg add`'s and its own alike, since
    the quota they spend is the account's. Written with the answer, in the
    transaction that records it.

    It holds no username and no id. A name can be a person's, and nothing
    here needs to know which name was asked — only when, by whom, and
    what came back.
    """

    __tablename__ = "tg_resolutions"
    __table_args__ = (Index("ix_tg_resolutions_requested_at", "requested_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    command: Mapped[CollectionCommand] = mapped_column(
        _pg_enum(CollectionCommand, "tg_collection_command")
    )
    kind: Mapped[ResolutionKind] = mapped_column(
        _pg_enum(ResolutionKind, "tg_resolution_kind")
    )
    outcome: Mapped[ResolutionOutcome] = mapped_column(
        _pg_enum(ResolutionOutcome, "tg_resolution_outcome")
    )

    def __repr__(self) -> str:
        return (
            f"Resolution(command={self.command}, kind={self.kind}, "
            f"outcome={self.outcome})"
        )


class RisingOfferDay(Base):
    """One day's selection of Telegram's rising channels, an empty one too.

    The day is the Moscow date it was computed on, and one is computed
    once. A row with no offer is what tells "nothing rose" from "the
    pass did not run".
    """

    __tablename__ = "tg_rising_offer_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # `rising_offers_per_day` when it was computed.
    size: Mapped[int] = mapped_column(Integer)


class RisingOffer(Base):
    """A rising channel offered for review in the bot, and what came of it.

    A channel is offered once, ever. The row holds the ranking's numbers
    as they stood, the bot's delivery and the decision pressed — never a
    name, a title or who pressed; the bot reads the channel at sending.
    The detection pass applies the decision to the inventory and says
    here whether it could.
    """

    __tablename__ = "tg_rising_offers"
    __table_args__ = (
        UniqueConstraint("channel_id", name="uq_tg_rising_offers_channel"),
        CheckConstraint(
            "decision IS NULL OR decision <> 'candidate'",
            name="decision_is_a_review",
        ),
        # `coalesce`, or an offer with no decision would pass holding a
        # kind: a comparison with NULL is NULL, which a check accepts.
        CheckConstraint(
            "coalesce(decision = 'seed', false) = (kind IS NOT NULL)"
            " AND coalesce(decision = 'rejected', false)"
            " = (reject_reason IS NOT NULL)",
            name="decision_has_its_choice",
        ),
        CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)",
            name="decided_when_decided",
        ),
        CheckConstraint(
            "(applied_at IS NULL) = (applied IS NULL)"
            " AND (applied_at IS NULL OR decided_at IS NOT NULL)",
            name="applied_after_decided",
        ),
        # What the bot asks on every poll, and the detection pass on
        # every run.
        Index(
            "ix_tg_rising_offers_undelivered",
            "day",
            "rank",
            postgresql_where=text("delivered_at IS NULL"),
        ),
        Index(
            "ix_tg_rising_offers_unapplied",
            "decided_at",
            postgresql_where=text(
                "decided_at IS NOT NULL AND applied_at IS NULL"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day: Mapped[date] = mapped_column(
        ForeignKey("tg_rising_offer_days.day", ondelete="CASCADE")
    )
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    rank: Mapped[int] = mapped_column(Integer)
    # The ranking's numbers when it was offered.
    families: Mapped[int] = mapped_column(Integer)
    families_before: Mapped[int] = mapped_column(Integer)
    first_in_window: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    offered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # The bot's delivery.
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)

    # The decision pressed, as `itgraph tg mark` would record it.
    decision: Mapped[ChannelStatus | None] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status")
    )
    kind: Mapped[ChannelKind | None] = mapped_column(
        _pg_enum(ChannelKind, "tg_channel_kind")
    )
    reject_reason: Mapped[RejectReason | None] = mapped_column(
        _pg_enum(RejectReason, "tg_reject_reason")
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # The detection pass's: when it looked, and whether the channel was
    # still a candidate or a maybe so that the decision could land.
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    applied: Mapped[bool | None] = mapped_column()

    def __repr__(self) -> str:
        return (
            f"RisingOffer(day={self.day}, rank={self.rank}, "
            f"decision={self.decision})"
        )


class YtChannel(Base):
    """One YouTube channel, and the review it has had.

    Holds nothing read from the API. Title, handle, description and
    statistics live only in ``YtRawChannel.payload``, which every refresh
    replaces; a copy here — the way Telegram's ``tg_channels`` keeps
    ``username`` and ``title`` — would be a second place to keep current.
    What is here is the operator's: the review, the provenance, and the
    channel id, kept for as long as the record.
    """

    __tablename__ = "yt_channels"
    __table_args__ = (
        # The shape YouTube's ids have, not one it documents. A real id
        # that fails this fails the first import loudly, and the check is
        # relaxed by migration — better than a typo stored as a channel.
        CheckConstraint(
            "channel_id ~ '^UC[0-9A-Za-z_-]{22}$'", name="id_shape"
        ),
        CheckConstraint(
            "(status = 'rejected') = (reject_reason IS NOT NULL)",
            name="rejected_has_reason",
        ),
        # Stricter than Telegram, which defaults a seed's kind to
        # `personal`. Most YouTube review happens in a file, where an
        # empty column is a slip rather than a choice; and the language
        # is what routes an alert.
        CheckConstraint(
            "status <> 'seed' OR (kind IS NOT NULL AND lang IS NOT NULL)",
            name="seed_is_labelled",
        ),
    )

    channel_id: Mapped[str] = mapped_column(Text, primary_key=True)

    # Telegram's type, deliberately: status is a workflow whose values the
    # code filters on, and it means the same thing on both platforms.
    status: Mapped[ChannelStatus] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status"),
        server_default=ChannelStatus.CANDIDATE.value,
    )
    kind: Mapped[YtChannelKind | None] = mapped_column(
        _pg_enum(YtChannelKind, "yt_channel_kind")
    )
    kind_note: Mapped[str | None] = mapped_column(Text)
    reject_reason: Mapped[YtRejectReason | None] = mapped_column(
        _pg_enum(YtRejectReason, "yt_reject_reason")
    )
    reject_note: Mapped[str | None] = mapped_column(Text)
    lang: Mapped[YtLang | None] = mapped_column(_pg_enum(YtLang, "yt_lang"))

    discovered_via: Mapped[YtDiscoverySource] = mapped_column(
        _pg_enum(YtDiscoverySource, "yt_discovery_source")
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # Whether a channel still needs a decision is `reviewed_at IS NULL`,
    # as on Telegram.
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # When YouTube stopped returning the channel. Its payload is removed
    # at the same moment; the record and the review stay. Cleared if the
    # channel comes back.
    gone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return (
            f"YtChannel(channel_id={self.channel_id!r}, "
            f"status={self.status.value!r})"
        )


class YtRawChannel(Base):
    """The latest channel resource YouTube returned, and when.

    The one place what YouTube said about a channel is kept: a refresh
    replaces the row, and a channel YouTube stops returning loses it.
    Never versioned: the latest fetch is what is wanted.

    The opposite of ``RawMessage`` on purpose. There the first fetch wins
    because re-fetching is expensive; here fetching the whole inventory
    again costs about ten units.
    """

    __tablename__ = "yt_raw_channels"
    __table_args__ = (
        # The question asked of this table: which payloads are due for a
        # refresh.
        Index("ix_yt_raw_channels_fetched_at", "fetched_at"),
    )

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"YtRawChannel(channel_id={self.channel_id!r})"


class YtRawChannelLink(Base):
    """The links a channel's page on YouTube's site lists, and when.

    The «Links» block of a channel, which the Data API does not carry:
    each link's title and address as the page gave them, in its order —
    or, where YouTube would not serve the page, its reason, and never
    both. Read once: a channel with a row is not asked again, and
    reading it again on a schedule is a decision of its own. ``bytes``
    is what the page cost, counted in the month's budget of the exit
    beside the runs of the subtitles pass.
    """

    __tablename__ = "yt_raw_channel_links"
    __table_args__ = (
        CheckConstraint("num_nonnulls(links, refused) = 1", name="reading"),
    )

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    # A refusal leaves this SQL NULL, not JSON's `null`: set plainly, a
    # JSON column keeps the JSON one, which the check counts as a reading.
    links: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True)
    )
    refused: Mapped[str | None] = mapped_column(Text)
    bytes: Mapped[int] = mapped_column(BigInteger)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        # No link: a title or an address must not reach a log.
        return f"YtRawChannelLink(channel_id={self.channel_id!r})"


class YtChannelLinkFailure(Base):
    """A channel whose page the reader of channel links could not read.

    One row a channel, once a run has ended failed on its page: how many
    runs, and what the last one said. A reading is what YouTube said, and
    this is what the reader could not — neither ``links`` nor ``refused``
    of a reading is its place. At three the channel is shelved: not due,
    and counted in every run's line until an owner's statement deletes
    the row. A refusal and a halt are not failures and are never counted
    here.
    """

    __tablename__ = "yt_channel_link_failures"
    __table_args__ = (CheckConstraint("attempts >= 1", name="counted"),)

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    attempts: Mapped[int] = mapped_column(Integer)
    last_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str] = mapped_column(Text)

    def __repr__(self) -> str:
        # No error: it may quote a page.
        return f"YtChannelLinkFailure(channel_id={self.channel_id!r})"


class YtChannelPoll(Base):
    """Where the poll loop stands with one channel's uploads.

    Ours, and holds nothing YouTube said: times, a flag and a failure
    count. The channel's video count, which decides whether its uploads
    are listed, stays in ``YtRawChannel.payload`` — a copy here would be
    a statistic outside the one place statistics may live.

    ``list_owed`` is what makes a moved count survive a pass that stops
    halfway. It is set in the transaction that replaces the payload and
    cleared only once the videos the listing revealed are stored, so a
    pass dying in between lists the channel again rather than finding
    the new count already "seen".
    """

    __tablename__ = "yt_channel_polls"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    # The last listing that succeeded, for any reason. NULL is a channel
    # never listed: its next listing is its first.
    listed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    list_owed: Mapped[bool] = mapped_column(server_default=false())
    # The last listing tried, successful or not; with the failure count
    # it is what a failing channel's backoff counts from.
    attempted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"YtChannelPoll(channel_id={self.channel_id!r})"


class YtRawVideo(Base):
    """The latest video resource YouTube returned, with the loop's schedule.

    Replaced by every reading, deleted the moment YouTube stops
    returning the video. Everything the loop works out from it — when the
    video is due, when and how it was found — is kept in the same row and
    goes with it.

    ``channel_id`` is generated from the payload by Postgres rather than
    written beside it, so the two cannot disagree; a video reassigned to
    another channel moves with its next fetch. No foreign key: the new
    channel need not be in the inventory.
    """

    __tablename__ = "yt_raw_videos"
    __table_args__ = (
        # The shape video ids have, not one the reference documents.
        CheckConstraint("video_id ~ '^[0-9A-Za-z_-]{11}$'", name="id_shape"),
        Index("ix_yt_raw_videos_fetched_at", "fetched_at"),
        Index("ix_yt_raw_videos_channel_id", "channel_id"),
        Index(
            "ix_yt_raw_videos_words", text(VIDEO_WORDS), postgresql_using="gin"
        ),
        # Finished videos stay and are never due; the index holds only
        # those still being read.
        Index(
            "ix_yt_raw_videos_due_at",
            "due_at",
            postgresql_where=text("due_at IS NOT NULL"),
        ),
    )

    video_id: Mapped[str] = mapped_column(Text, primary_key=True)
    channel_id: Mapped[str | None] = mapped_column(
        Text,
        Computed("payload #>> '{snippet,channelId}'", persisted=True),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    discovered_via: Mapped[YtDiscoveryPath] = mapped_column(
        _pg_enum(YtDiscoveryPath, "yt_discovery_path")
    )
    # When the video is next read or, while its broadcast has not
    # started, next asked about. NULL: finished — past the horizon, given
    # up, or moved to a channel nobody watches.
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"YtRawVideo(video_id={self.video_id!r})"


class YtRawVideoStat(Base):
    """One reading of one video's counters, at one moment.

    Append-only, never updated: the YouTube counterpart of
    ``MessageMetric``. Counters only: the title is the video's, and lives
    in its payload.

    ``bigint``, because view counts pass 2³¹. NULL is absent — a counter
    YouTube did not report — and never zero.
    """

    __tablename__ = "yt_raw_video_stats"
    __table_args__ = (
        Index("ix_yt_raw_video_stats_observed_at", "observed_at"),
    )

    # A reading of a video that is gone is a statistic of nothing: it
    # goes with the video.
    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True
    )
    views: Mapped[int | None] = mapped_column(BigInteger)
    likes: Mapped[int | None] = mapped_column(BigInteger)
    comments: Mapped[int | None] = mapped_column(BigInteger)

    def __repr__(self) -> str:
        return (
            f"YtRawVideoStat(video_id={self.video_id!r}, "
            f"observed_at={self.observed_at})"
        )


class YtRawCommentThread(Base):
    """A video's comment thread as its newest reading held it.

    Kept the way YouTube's raw layer keeps everything: replaced by a
    later read and gone with the video. One row per thread — its
    top-level comment with the replies the page carried — because that is
    the unit YouTube ranks and shows. ``position`` is its place in
    YouTube's relevance order at that reading. The payload has had every
    author removed and carries, in each comment, whether the video's own
    channel wrote it.
    """

    __tablename__ = "yt_raw_comment_threads"

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    thread_id: Mapped[str] = mapped_column(Text, primary_key=True)
    position: Mapped[int] = mapped_column(Integer)
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)

    def __repr__(self) -> str:
        return f"YtRawCommentThread(video_id={self.video_id!r})"


class YtCommentRead(Base):
    """A video's two readings of its comments, and what each held.

    ``CommentThread``'s shape for YouTube: one row per video, each reading
    in a pair of columns of its own. ``stored`` is how many threads the
    reading kept; ``total`` is how many YouTube said the video has — the
    count the worked-out top is a share of, which is a comment reading's
    to hold and is copied nowhere else. A reading taken at or after the
    second age fills both.

    The ``urgent_*`` columns hold a reading taken out of turn, before
    any age is due — by ``yt comments --fetch``, for a video just alerted
    about. It spends no age: the scheduled readings still run, and one
    taken past an age fills that age too, so the same threads are not
    asked for twice. The newest of the three is what
    ``yt_raw_comment_threads`` holds.
    """

    __tablename__ = "yt_comment_reads"

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    first_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    first_stored: Mapped[int | None] = mapped_column(Integer)
    first_total: Mapped[int | None] = mapped_column(Integer)
    second_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    second_stored: Mapped[int | None] = mapped_column(Integer)
    second_total: Mapped[int | None] = mapped_column(Integer)
    urgent_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    urgent_stored: Mapped[int | None] = mapped_column(Integer)
    urgent_total: Mapped[int | None] = mapped_column(Integer)

    def __repr__(self) -> str:
        return f"YtCommentRead(video_id={self.video_id!r})"


class YtRawSubtitle(Base):
    """A video's caption tracks, as lines: the English one, and the Russian
    one where the video is Russian.

    Kept the way YouTube's raw layer keeps everything: a track is replaced
    by a later reading only with a better one — written by hand over any
    other, the original's generated over an English dub's captions — and
    is gone with its video.
    ``lang`` is which track it is and ``language`` how YouTube named it.
    Each line holds its ``start`` and ``duration`` in milliseconds and its
    ``text``; nothing else of what YouTube answered is stored, no address
    of the track and nothing of the channel.
    """

    __tablename__ = "yt_raw_subtitles"
    __table_args__ = (
        Index(
            "ix_yt_raw_subtitles_words",
            text(TRACK_WORDS),
            postgresql_using="gin",
        ),
    )

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    lang: Mapped[YtSubtitleLang] = mapped_column(
        _pg_enum(YtSubtitleLang, "yt_subtitle_lang"), primary_key=True
    )
    language: Mapped[str] = mapped_column(Text)
    kind: Mapped[YtSubtitleKind] = mapped_column(
        _pg_enum(YtSubtitleKind, "yt_subtitle_kind")
    )
    lines: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"YtRawSubtitle(video_id={self.video_id!r}, lang={self.lang!r})"


class YtSubtitleRead(Base):
    """A video's two readings of its subtitles, and what each found.

    ``YtCommentRead``'s shape: one row per video, each reading in a pair
    of columns of its own, and a reading taken at or after the second
    age fills both. ``failures`` counts the times YouTube was asked and
    the pass failed for a reason that is not YouTube's answer — nothing
    is ever marked by one; a video that has failed is only read after
    those that have not. ``verdict_failures`` counts those of them in
    which the pass could not say which track is the video's own: from
    the second the video is shelved, asked again only at the second age
    and after everything else due. ``last_attempt_at`` is the last time
    YouTube was asked for the video, whatever came of it: what the daily
    ceiling counts. ``reason`` is YouTube's for a video it will not
    serve, or the operator's for one skipped by hand.

    The ``urgent_*`` columns hold a reading taken out of turn, before
    the first age — by ``yt subtitles --fetch``, or from the urgent
    queue. It spends no age unless it finds the video unplayable, which
    is final as a first reading's refusal is; one taken past an age
    fills that age too, so the same track is not asked for twice.
    """

    __tablename__ = "yt_subtitle_reads"
    __table_args__ = (
        Index("ix_yt_subtitle_reads_last_attempt_at", "last_attempt_at"),
    )

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    first_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    first_outcome: Mapped[YtSubtitleReading | None] = mapped_column(
        _pg_enum(YtSubtitleReading, "yt_subtitle_reading")
    )
    second_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    second_outcome: Mapped[YtSubtitleReading | None] = mapped_column(
        _pg_enum(YtSubtitleReading, "yt_subtitle_reading")
    )
    urgent_read_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    urgent_outcome: Mapped[YtSubtitleReading | None] = mapped_column(
        _pg_enum(YtSubtitleReading, "yt_subtitle_reading")
    )
    failures: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    verdict_failures: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    reason: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"YtSubtitleRead(video_id={self.video_id!r})"


class YtSubtitleRun(Base):
    """What one run of ``yt subtitles`` did, and how it ended.

    Written once, at the run's end, so a process killed part way leaves
    no row. ``halted`` with no ``resumed_at`` is the state that keeps
    every later run from making a request. What it spent — videos,
    requests, bytes — is what the ceilings and the budget are counted
    from, and is the pass's and the operator's to read: the exporter is
    granted the moments and the outcome alone.
    """

    __tablename__ = "yt_subtitle_runs"
    __table_args__ = (Index("ix_yt_subtitle_runs_started_at", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[YtSubtitleRunOutcome] = mapped_column(
        _pg_enum(YtSubtitleRunOutcome, "yt_subtitle_run_outcome")
    )
    videos_due: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    videos_read: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    found: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    none: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    unreadable: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    requests: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    bytes: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    error: Mapped[str | None] = mapped_column(Text)
    resumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return f"YtSubtitleRun(started_at={self.started_at})"


class YtUrgentVideo(Base):
    """A video queued to be enriched out of turn, and when it was queued.

    The urgent queue: one row a video, holding nothing but its id and the
    moment it was queued, which is the order the passes take them in. A
    row is put there by whoever wants a video's subtitles and summary
    before its age — a video just alerted about — and is taken out by the
    passes themselves once each has done its part, or by a fetch by hand.
    Nothing of the video is kept here: the id alone, and a video YouTube
    stops returning takes its row with it.

    The index is the queue's order, oldest first.
    """

    __tablename__ = "yt_urgent_videos"
    __table_args__ = (
        Index("ix_yt_urgent_videos_queued_at", "queued_at", "video_id"),
    )

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    queued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"YtUrgentVideo(video_id={self.video_id!r})"


class YtRawLookup(Base):
    """Which channel YouTube said a linked name belongs to, and when.

    The answer to ``videos.list`` or ``channels.list``. A name answered
    within ``youtube_answers_fresh_days`` is not asked again; an older
    answer is not read, and is replaced by the next run that needs it. ``channel_id`` NULL is YouTube having named
    no channel — remembered, so a dead video linked in an old post is
    not paid for on every run.

    No foreign key: the channels behind linked names are almost never in
    the inventory. Nothing joined from these answers — which Telegram
    families link which channel — is stored anywhere; it is worked out
    on reading.
    """

    __tablename__ = "yt_raw_lookups"
    __table_args__ = (
        CheckConstraint(
            "channel_id IS NULL OR channel_id ~ '^UC[0-9A-Za-z_-]{22}$'",
            name="channel_shape",
        ),
        CheckConstraint(
            "kind <> 'video' OR value ~ '^[0-9A-Za-z_-]{11}$'",
            name="video_shape",
        ),
        Index("ix_yt_raw_lookups_fetched_at", "fetched_at"),
    )

    kind: Mapped[YtLookupKind] = mapped_column(
        _pg_enum(YtLookupKind, "yt_lookup_kind"), primary_key=True
    )
    # A video id keeps its case; a handle is `normalize_handle`'s; a
    # legacy name is lowercased.
    value: Mapped[str] = mapped_column(Text, primary_key=True)
    channel_id: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        # No `value`: a handle or a legacy name must not reach a log.
        return (
            f"YtRawLookup(kind={self.kind.value!r}, "
            f"channel_id={self.channel_id!r})"
        )


class YtRawChannelSections(Base):
    """One reading of a seed's channel sections, and when it was taken.

    API data — ``channelSections.list`` trimmed to each section's listed
    channel ids, the section's type deliberately not read: the probe of
    2026-11-01 got lowercase and undocumented types back, and the
    reference says ``contentDetails.channels`` is the featured channels
    whatever the type. Every fetch appends a reading and nothing is
    replaced or removed, so the history is the raw layer's and an
    appearance can be read from any two consecutive readings however much
    later the second comes. A seed with no sections is stored with an
    empty ``items``, so it is not asked again before the sections age.

    Kept when its channel stops being a seed — nothing reads it then.
    What is worked out from it — which seeds feature which channel, and
    when a channel appeared — is never stored.
    """

    __tablename__ = "yt_raw_channel_sections"
    __table_args__ = (
        Index("ix_yt_raw_channel_sections_fetched_at", "fetched_at"),
    )

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), primary_key=True
    )

    def __repr__(self) -> str:
        return f"YtRawChannelSections(channel_id={self.channel_id!r})"


class YtAffiliationRun(Base):
    """One YouTube affiliation detection run, and the parameters it used.

    ``tg_affiliation_runs`' shape, minus the columns of the two signals
    the YouTube corpus cannot support (see ``yt/affiliation/signals.py``
    for the measurement) and plus ``with_payload``: a YouTube channel's
    title and description exist only while its payload does, so the
    denominator of every coverage number is the payloads, not the
    inventory.
    """

    __tablename__ = "yt_affiliation_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ran_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Thresholds, in the order the signals are described in the spec.
    min_token_length: Mapped[int] = mapped_column(Integer)
    max_token_channels: Mapped[int] = mapped_column(Integer)
    max_corroborated_channels: Mapped[int] = mapped_column(Integer)
    # Nullable as Telegram's: a run recorded before the shared token was
    # gated by its coverage of the names had no such minimum.
    min_token_coverage: Mapped[float | None] = mapped_column(Float)

    weight_reference: Mapped[float] = mapped_column(Float)
    weight_group: Mapped[float] = mapped_column(Float)
    weight_token: Mapped[float] = mapped_column(Float)

    # What the run could see. `refs_outside_inventory` counts handles and
    # channel ids parsed out of descriptions that name no channel the
    # inventory holds — discovery leads, not failures.
    channels_scored: Mapped[int] = mapped_column(Integer)
    with_payload: Mapped[int] = mapped_column(Integer)
    with_description: Mapped[int] = mapped_column(Integer)
    refs_outside_inventory: Mapped[int] = mapped_column(Integer)

    def __repr__(self) -> str:
        return f"YtAffiliationRun(id={self.id}, ran_at={self.ran_at!r})"


class YtAffiliationCandidate(Base):
    """Two channels that may share an owner, and why anyone thinks so.

    ``tg_affiliation_candidates`' design carried over whole: a proposal
    never a conclusion, the confirmed rows the sole record of who shares
    an owner, the family read through the ``yt_channel_families`` view,
    and the pair unordered and stored once — lexicographically ordered,
    because YouTube channel ids are text. Evidence is one nullable column
    per signal; what YouTube said stays in ``yt_raw_*`` and is joined at
    read time, so no title, handle or description text is copied here.

    Three signals, three evidence groups: which way a description
    reference was found, the shared token — read in the titles or in the
    handles, and gated by how much of each name it is — and the token a
    reference between carriers corroborated.
    """

    __tablename__ = "yt_affiliation_candidates"
    __table_args__ = (
        # The unordered pair, made canonical. Collated to "C" because
        # the order it guards is Python's code-point order, the one
        # `ordered()` stores pairs in: under a linguistic collation
        # (the working database's en_US.utf8) "UCB…" < "UCa…" is true
        # while code points say otherwise, and roughly a fifth of real
        # id pairs disagree — enough that one insert in hundreds is
        # refused by the very code that ordered it.
        CheckConstraint(
            '(channel_a COLLATE "C") < (channel_b COLLATE "C")',
            name="pair_is_ordered",
        ),
        # A decision is exactly as timestamped as it is made.
        CheckConstraint(
            "(decision = 'pending') = (decided_at IS NULL)",
            name="decided_has_timestamp",
        ),
        # Telegram's rule, on the same three columns.
        CheckConstraint(SHARED_TOKEN_EVIDENCE, name="shared_token_evidence"),
        # The ranking is the table's one access path.
        Index("ix_yt_affiliation_candidates_score", "score"),
    )

    channel_a: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    channel_b: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )

    score: Mapped[float] = mapped_column(Float)
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("yt_affiliation_runs.id", ondelete="SET NULL")
    )

    # --- evidence, one group per signal; null means it did not fire ---

    ref_direction: Mapped[YtRefDirection | None] = mapped_column(
        _pg_enum(YtRefDirection, "yt_ref_direction")
    )
    # ``tg_affiliation_candidates``'s shared token, the handle standing
    # for the username.
    shared_token: Mapped[str | None] = mapped_column(Text)
    shared_token_channels: Mapped[int | None] = mapped_column(Integer)
    shared_token_field: Mapped[YtTokenField | None] = mapped_column(
        _pg_enum(YtTokenField, "yt_token_field")
    )
    shared_token_shared: Mapped[int | None] = mapped_column(Integer)
    shared_token_coverage: Mapped[float | None] = mapped_column(Float)
    corroborated_token: Mapped[str | None] = mapped_column(Text)
    corroborated_token_channels: Mapped[int | None] = mapped_column(Integer)

    # --- the review ---

    decision: Mapped[AffiliationDecision] = mapped_column(
        _pg_enum(AffiliationDecision, "yt_affiliation_decision"),
        server_default=AffiliationDecision.PENDING.value,
    )
    origin: Mapped[CandidateOrigin] = mapped_column(
        _pg_enum(CandidateOrigin, "yt_candidate_origin"),
        server_default=CandidateOrigin.SIGNAL.value,
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    decision_note: Mapped[str | None] = mapped_column(Text)

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"YtAffiliationCandidate(a={self.channel_a!r}, "
            f"b={self.channel_b!r}, "
            f"score={self.score:.3f}, decision={self.decision.value!r})"
        )


class YtAffiliationOffer(Base):
    """A pair offered in the bot as a possible family, and what came of it.

    ``AffiliationOffer``'s design carried over whole: one row per pair
    ever offered, the bot's delivery of the pair's card, the decision
    pressed, the detection pass's application of it, and the review of a
    ``candidate`` of a confirmed pair — a seed's carrying a language, as
    ``itgraph yt mark`` records one. Ids rather than channels' numbers,
    and the pair ordered as the candidates table orders it.
    """

    __tablename__ = "yt_affiliation_offers"
    __table_args__ = (
        CheckConstraint(
            '(channel_a COLLATE "C") < (channel_b COLLATE "C")',
            name="pair_is_ordered",
        ),
        CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)",
            name="decided_when_decided",
        ),
        CheckConstraint(
            "(applied_at IS NULL) = (applied IS NULL)"
            " AND (applied_at IS NULL OR decided_at IS NOT NULL)",
            name="applied_after_decided",
        ),
        CheckConstraint(
            "review_decision IS NULL OR review_decision <> 'candidate'",
            name="review_is_a_review",
        ),
        CheckConstraint(
            "coalesce(review_decision = 'seed', false)"
            " = (review_kind IS NOT NULL)"
            " AND coalesce(review_decision = 'seed', false)"
            " = (review_language IS NOT NULL)"
            " AND coalesce(review_decision = 'rejected', false)"
            " = (review_reject_reason IS NOT NULL)",
            name="review_has_its_choice",
        ),
        CheckConstraint(
            "(review_decision IS NULL) = (review_decided_at IS NULL)"
            " AND (review_decision IS NULL OR review_channel_id IS NOT NULL)",
            name="review_decided_when_decided",
        ),
        CheckConstraint(
            "(review_applied_at IS NULL) = (review_applied IS NULL)"
            " AND (review_applied_at IS NULL"
            " OR review_decided_at IS NOT NULL)",
            name="review_applied_after_decided",
        ),
        CheckConstraint(
            "message_id IS NULL OR delivered_at IS NOT NULL",
            name="card_sent_when_delivered",
        ),
        CheckConstraint(
            "review_message_id IS NULL OR review_delivered_at IS NOT NULL",
            name="review_card_sent_when_delivered",
        ),
        CheckConstraint(
            "review_channel_id IS NULL OR decision = 'confirmed'",
            name="review_after_confirmation",
        ),
        CheckConstraint(
            "review_channel_id IS NULL"
            " OR review_channel_id IN (channel_a, channel_b)",
            name="review_names_the_pair",
        ),
        Index(
            "ix_yt_affiliation_offers_undelivered",
            "score",
            postgresql_where=text(
                "delivered_at IS NULL AND withdrawn_at IS NULL"
            ),
        ),
        Index(
            "ix_yt_affiliation_offers_unapplied",
            "decided_at",
            postgresql_where=text(
                "decided_at IS NOT NULL AND applied_at IS NULL"
            ),
        ),
        Index(
            "ix_yt_affiliation_offers_review_undelivered",
            "review_channel_id",
            postgresql_where=text(
                "review_channel_id IS NOT NULL AND review_delivered_at IS NULL"
            ),
        ),
        Index(
            "ix_yt_affiliation_offers_review_unapplied",
            "review_decided_at",
            postgresql_where=text(
                "review_decided_at IS NOT NULL AND review_applied_at IS NULL"
            ),
        ),
        Index(
            "uq_yt_affiliation_offers_pair",
            "channel_a",
            "channel_b",
            unique=True,
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_a: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE")
    )
    channel_b: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE")
    )
    score: Mapped[float] = mapped_column(Float)
    raised_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    lost_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    decision: Mapped[AffiliationDecision | None] = mapped_column(
        _pg_enum(AffiliationDecision, "yt_affiliation_decision")
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    applied: Mapped[bool | None] = mapped_column()

    review_channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE")
    )
    review_delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_message_id: Mapped[int | None] = mapped_column(BigInteger)
    review_attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    review_last_error: Mapped[str | None] = mapped_column(Text)
    review_decision: Mapped[ChannelStatus | None] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status")
    )
    review_kind: Mapped[YtChannelKind | None] = mapped_column(
        _pg_enum(YtChannelKind, "yt_channel_kind")
    )
    review_language: Mapped[YtLang | None] = mapped_column(
        _pg_enum(YtLang, "yt_lang")
    )
    review_reject_reason: Mapped[YtRejectReason | None] = mapped_column(
        _pg_enum(YtRejectReason, "yt_reject_reason")
    )
    review_decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_applied: Mapped[bool | None] = mapped_column()

    def __repr__(self) -> str:
        return f"YtAffiliationOffer(id={self.id}, decision={self.decision!r})"


class CrossAffiliationRun(Base):
    """One detection run over the pairs across the platforms, and the
    parameters it used.

    The platforms' runs tables' shape: every threshold and weight is a
    column here rather than on each candidate, and a candidate points back
    at the run that last measured it. The coverage counts each platform
    apart, and what the two signals that read behaviour could see: the
    posts that link YouTube, those of them that name no channel, and the
    videos carrying a Telegram link.
    """

    __tablename__ = "affiliation_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ran_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # Thresholds, in the order the signals are described in the spec.
    min_token_length: Mapped[int] = mapped_column(Integer)
    max_token_channels: Mapped[int] = mapped_column(Integer)
    min_token_coverage: Mapped[float] = mapped_column(Float)
    min_link_posts: Mapped[int] = mapped_column(Integer)
    min_link_days: Mapped[int] = mapped_column(Integer)
    min_link_share: Mapped[float] = mapped_column(Float)
    min_videos: Mapped[int] = mapped_column(Integer)

    weight_description: Mapped[float] = mapped_column(Float)
    weight_same_handle: Mapped[float] = mapped_column(Float)
    weight_title: Mapped[float] = mapped_column(Float)
    weight_token: Mapped[float] = mapped_column(Float)
    weight_links: Mapped[float] = mapped_column(Float)
    weight_videos: Mapped[float] = mapped_column(Float)

    # What the run could see. `refs_outside_inventory` counts the handles
    # and the links in descriptions, on either platform, that name no
    # channel the inventory holds.
    tg_channels: Mapped[int] = mapped_column(Integer)
    tg_with_description: Mapped[int] = mapped_column(Integer)
    yt_channels: Mapped[int] = mapped_column(Integer)
    yt_with_payload: Mapped[int] = mapped_column(Integer)
    yt_with_description: Mapped[int] = mapped_column(Integer)
    posts_linking: Mapped[int] = mapped_column(Integer)
    posts_naming_no_channel: Mapped[int] = mapped_column(Integer)
    refs_outside_inventory: Mapped[int] = mapped_column(Integer)
    videos_read: Mapped[int] = mapped_column(Integer)

    def __repr__(self) -> str:
        return f"CrossAffiliationRun(id={self.id}, ran_at={self.ran_at!r})"


class CrossAffiliationCandidate(Base):
    """A Telegram channel and a YouTube one that may share an author, and
    why anyone thinks so.

    The platforms' candidates tables' design carried over: a proposal
    never a conclusion, the confirmed rows among the families of both
    platforms through the ``channel_families`` view, and evidence one
    nullable column per signal. No prefix, by the naming rule: the pair
    belongs to neither platform alone. Two columns name it rather than a
    platform-blind pair — a foreign key and plain joins now, and a third
    platform reshapes one small table then.

    ``yt_channel_id`` has no foreign key: a pair may name a channel the
    inventory does not hold, known through a lookup in date, and nothing
    creates its record but a confirmation. What YouTube said stays in
    ``yt_raw_*``: no username, handle, title or description is copied
    here.
    """

    __tablename__ = "affiliation_candidates"
    __table_args__ = (
        # The shape YouTube's ids have, as `yt_channels` checks it: a pair
        # naming a channel the inventory does not hold still names a
        # channel.
        CheckConstraint(
            "yt_channel_id ~ '^UC[0-9A-Za-z_-]{22}$'", name="id_shape"
        ),
        # A decision is exactly as timestamped as it is made.
        CheckConstraint(
            "(decision = 'pending') = (decided_at IS NULL)",
            name="decided_has_timestamp",
        ),
        CheckConstraint(
            f"{SHARED_TOKEN_EVIDENCE} AND {CARRIERS_EVIDENCE}",
            name="shared_token_evidence",
        ),
        CheckConstraint(LINK_EVIDENCE, name="link_evidence"),
        CheckConstraint(VIDEO_EVIDENCE, name="video_evidence"),
        # The two flags are null where their signal did not fire, and
        # true where it did; a pair is never proposed by a name that
        # differs.
        CheckConstraint(
            "same_handle IS NOT FALSE AND same_title IS NOT FALSE",
            name="names_are_evidence",
        ),
        # The ranking is the table's one access path.
        Index("ix_affiliation_candidates_score", "score"),
    )

    tg_channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    yt_channel_id: Mapped[str] = mapped_column(Text, primary_key=True)

    score: Mapped[float] = mapped_column(Float)
    run_id: Mapped[int | None] = mapped_column(
        ForeignKey("affiliation_runs.id", ondelete="SET NULL")
    )

    # --- evidence, one group per signal; null means it did not fire ---

    # Which platform's description named the other's channel.
    description_direction: Mapped[DescriptionDirection | None] = mapped_column(
        _pg_enum(DescriptionDirection, "affiliation_description_direction")
    )
    # Where the YouTube channel's link was, where its side named the
    # Telegram one: in its description, among the links its page lists,
    # or both.
    youtube_link_place: Mapped[LinkPlace | None] = mapped_column(
        _pg_enum(LinkPlace, "affiliation_link_place")
    )
    # The same handle — a Telegram username and a YouTube one — and the
    # same title.
    same_handle: Mapped[bool | None] = mapped_column()
    same_title: Mapped[bool | None] = mapped_column()
    # The token the two names share, in their usernames — Telegram's
    # against YouTube's handle — or in their titles; how many rare tokens
    # they share there; how much of each name the recorded one is; and how
    # many channels carry it on each platform apart.
    shared_token: Mapped[str | None] = mapped_column(Text)
    shared_token_field: Mapped[TokenField | None] = mapped_column(
        _pg_enum(TokenField, "affiliation_token_field")
    )
    shared_token_shared: Mapped[int | None] = mapped_column(Integer)
    shared_token_coverage: Mapped[float | None] = mapped_column(Float)
    shared_token_tg_channels: Mapped[int | None] = mapped_column(Integer)
    shared_token_yt_channels: Mapped[int | None] = mapped_column(Integer)
    # The Telegram family's own posts linking the channel: how many, on
    # how many distinct days, and what share of the family's named links.
    link_posts: Mapped[int | None] = mapped_column(Integer)
    link_days: Mapped[int | None] = mapped_column(Integer)
    link_share: Mapped[float | None] = mapped_column(Float)
    # The YouTube channel's stored videos linking the Telegram channel,
    # and how many of them through its discussion chat.
    video_count: Mapped[int | None] = mapped_column(Integer)
    video_chat_count: Mapped[int | None] = mapped_column(Integer)

    # --- the review ---

    decision: Mapped[AffiliationDecision] = mapped_column(
        _pg_enum(AffiliationDecision, "affiliation_decision"),
        server_default=AffiliationDecision.PENDING.value,
    )
    origin: Mapped[CandidateOrigin] = mapped_column(
        _pg_enum(CandidateOrigin, "affiliation_origin"),
        server_default=CandidateOrigin.SIGNAL.value,
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    decision_note: Mapped[str | None] = mapped_column(Text)

    detected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"CrossAffiliationCandidate(tg={self.tg_channel_id}, "
            f"yt={self.yt_channel_id!r}, score={self.score:.3f}, "
            f"decision={self.decision.value!r})"
        )


class CrossAffiliationOffer(Base):
    """A pair across the platforms offered in the bot as a possible family,
    and what came of it.

    ``AffiliationOffer``'s design carried over: one row per pair ever
    offered, the bot's delivery of the pair's card, the decision pressed,
    the detection pass's application of it. The pair's YouTube side has no
    foreign key here either, for the candidates table's reason: its card
    is sent, and its decision applied, whatever the inventory holds.

    The review sits on the row in **two nullable groups**, one per
    platform: the channel a confirmed pair reviews is of either, and its
    kinds and reasons are that platform's types. At most one group is
    ever started — a shown pair holds at most one channel that is not a
    seed — and each names a channel of its own side.
    """

    __tablename__ = "affiliation_offers"
    __table_args__ = (
        CheckConstraint(
            "yt_channel_id ~ '^UC[0-9A-Za-z_-]{22}$'", name="id_shape"
        ),
        CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)",
            name="decided_when_decided",
        ),
        CheckConstraint(
            "(applied_at IS NULL) = (applied IS NULL)"
            " AND (applied_at IS NULL OR decided_at IS NOT NULL)",
            name="applied_after_decided",
        ),
        # One review at most, and each group started by naming its
        # channel: nothing of a review is written for no channel.
        CheckConstraint(
            "review_tg_channel_id IS NULL OR review_yt_channel_id IS NULL",
            name="one_review",
        ),
        CheckConstraint(
            "(review_tg_channel_id IS NOT NULL OR review_tg_delivered_at IS NULL)"
            " AND (review_yt_channel_id IS NOT NULL"
            " OR review_yt_delivered_at IS NULL)",
            name="review_started_by_its_channel",
        ),
        CheckConstraint(
            "review_tg_decision IS NULL OR review_tg_decision <> 'candidate'",
            name="review_tg_is_a_review",
        ),
        CheckConstraint(
            "review_yt_decision IS NULL OR review_yt_decision <> 'candidate'",
            name="review_yt_is_a_review",
        ),
        # `coalesce`, or a card with no decision would pass holding a
        # kind: a comparison with NULL is NULL, which a check accepts.
        CheckConstraint(
            "coalesce(review_tg_decision = 'seed', false)"
            " = (review_tg_kind IS NOT NULL)"
            " AND coalesce(review_tg_decision = 'rejected', false)"
            " = (review_tg_reject_reason IS NOT NULL)",
            name="review_tg_has_its_choice",
        ),
        CheckConstraint(
            "coalesce(review_yt_decision = 'seed', false)"
            " = (review_yt_kind IS NOT NULL)"
            " AND coalesce(review_yt_decision = 'seed', false)"
            " = (review_yt_language IS NOT NULL)"
            " AND coalesce(review_yt_decision = 'rejected', false)"
            " = (review_yt_reject_reason IS NOT NULL)",
            name="review_yt_has_its_choice",
        ),
        CheckConstraint(
            "(review_tg_decision IS NULL) = (review_tg_decided_at IS NULL)"
            " AND (review_tg_decision IS NULL OR review_tg_channel_id IS NOT NULL)",
            name="review_tg_decided_when_decided",
        ),
        CheckConstraint(
            "(review_yt_decision IS NULL) = (review_yt_decided_at IS NULL)"
            " AND (review_yt_decision IS NULL OR review_yt_channel_id IS NOT NULL)",
            name="review_yt_decided_when_decided",
        ),
        CheckConstraint(
            "(review_tg_applied_at IS NULL) = (review_tg_applied IS NULL)"
            " AND (review_tg_applied_at IS NULL OR review_tg_decided_at IS NOT NULL)",
            name="review_tg_applied_after_decided",
        ),
        CheckConstraint(
            "(review_yt_applied_at IS NULL) = (review_yt_applied IS NULL)"
            " AND (review_yt_applied_at IS NULL OR review_yt_decided_at IS NOT NULL)",
            name="review_yt_applied_after_decided",
        ),
        CheckConstraint(
            "message_id IS NULL OR delivered_at IS NOT NULL",
            name="card_sent_when_delivered",
        ),
        CheckConstraint(
            "review_tg_message_id IS NULL OR review_tg_delivered_at IS NOT NULL",
            name="review_tg_card_sent_when_delivered",
        ),
        CheckConstraint(
            "review_yt_message_id IS NULL OR review_yt_delivered_at IS NOT NULL",
            name="review_yt_card_sent_when_delivered",
        ),
        CheckConstraint(
            "review_tg_channel_id IS NULL OR decision = 'confirmed'",
            name="review_tg_after_confirmation",
        ),
        CheckConstraint(
            "review_yt_channel_id IS NULL OR decision = 'confirmed'",
            name="review_yt_after_confirmation",
        ),
        CheckConstraint(
            "review_tg_channel_id IS NULL OR review_tg_channel_id = tg_channel_id",
            name="review_tg_names_the_pair",
        ),
        CheckConstraint(
            "review_yt_channel_id IS NULL OR review_yt_channel_id = yt_channel_id",
            name="review_yt_names_the_pair",
        ),
        Index(
            "ix_affiliation_offers_undelivered",
            "score",
            postgresql_where=text(
                "delivered_at IS NULL AND withdrawn_at IS NULL"
            ),
        ),
        Index(
            "ix_affiliation_offers_unapplied",
            "decided_at",
            postgresql_where=text(
                "decided_at IS NOT NULL AND applied_at IS NULL"
            ),
        ),
        Index(
            "ix_affiliation_offers_review_tg_undelivered",
            "review_tg_channel_id",
            postgresql_where=text(
                "review_tg_channel_id IS NOT NULL"
                " AND review_tg_delivered_at IS NULL"
            ),
        ),
        Index(
            "ix_affiliation_offers_review_tg_unapplied",
            "review_tg_decided_at",
            postgresql_where=text(
                "review_tg_decided_at IS NOT NULL"
                " AND review_tg_applied_at IS NULL"
            ),
        ),
        Index(
            "ix_affiliation_offers_review_yt_undelivered",
            "review_yt_channel_id",
            postgresql_where=text(
                "review_yt_channel_id IS NOT NULL"
                " AND review_yt_delivered_at IS NULL"
            ),
        ),
        Index(
            "ix_affiliation_offers_review_yt_unapplied",
            "review_yt_decided_at",
            postgresql_where=text(
                "review_yt_decided_at IS NOT NULL"
                " AND review_yt_applied_at IS NULL"
            ),
        ),
        # One live offer per pair; a withdrawn one frees the pair.
        Index(
            "uq_affiliation_offers_pair",
            "tg_channel_id",
            "yt_channel_id",
            unique=True,
            postgresql_where=text("withdrawn_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    tg_channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    yt_channel_id: Mapped[str] = mapped_column(Text)
    # The pair's score when it was raised: the order the cards go in.
    score: Mapped[float] = mapped_column(Float)
    raised_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    # The bot's delivery of the pair's card.
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    # When a sent card lost its question — the pair decided some other
    # way, or its channels made one family through other pairs — and its
    # buttons went.
    lost_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # The decision pressed, as `itgraph family` records it.
    decision: Mapped[AffiliationDecision | None] = mapped_column(
        _pg_enum(AffiliationDecision, "affiliation_decision")
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # The detection pass's: when it looked, and whether the pair still
    # awaited review so that the decision could land.
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    applied: Mapped[bool | None] = mapped_column()

    # The review of a channel of the pair, as `itgraph tg mark` records
    # one: the card, its delivery, the decision and its application. No
    # foreign key on the YouTube side's channel, for the pair's reason.
    review_tg_channel_id: Mapped[int | None] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    review_tg_delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_tg_message_id: Mapped[int | None] = mapped_column(BigInteger)
    review_tg_attempts: Mapped[int] = mapped_column(
        Integer, server_default="0"
    )
    review_tg_last_error: Mapped[str | None] = mapped_column(Text)
    review_tg_decision: Mapped[ChannelStatus | None] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status")
    )
    review_tg_kind: Mapped[ChannelKind | None] = mapped_column(
        _pg_enum(ChannelKind, "tg_channel_kind")
    )
    review_tg_reject_reason: Mapped[RejectReason | None] = mapped_column(
        _pg_enum(RejectReason, "tg_reject_reason")
    )
    review_tg_decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_tg_applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_tg_applied: Mapped[bool | None] = mapped_column()

    # ...and as `itgraph yt mark` records one, a seed's with its language.
    review_yt_channel_id: Mapped[str | None] = mapped_column(Text)
    review_yt_delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_yt_message_id: Mapped[int | None] = mapped_column(BigInteger)
    review_yt_attempts: Mapped[int] = mapped_column(
        Integer, server_default="0"
    )
    review_yt_last_error: Mapped[str | None] = mapped_column(Text)
    review_yt_decision: Mapped[ChannelStatus | None] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status")
    )
    review_yt_kind: Mapped[YtChannelKind | None] = mapped_column(
        _pg_enum(YtChannelKind, "yt_channel_kind")
    )
    review_yt_language: Mapped[YtLang | None] = mapped_column(
        _pg_enum(YtLang, "yt_lang")
    )
    review_yt_reject_reason: Mapped[YtRejectReason | None] = mapped_column(
        _pg_enum(YtRejectReason, "yt_reject_reason")
    )
    review_yt_decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_yt_applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    review_yt_applied: Mapped[bool | None] = mapped_column()

    def __repr__(self) -> str:
        return (
            f"CrossAffiliationOffer(id={self.id}, tg={self.tg_channel_id}, "
            f"yt={self.yt_channel_id!r}, decision={self.decision!r})"
        )


class YtSearchQuery(Base):
    """A search query the operator has asked, and when.

    The operator's own data — the words typed and when they were first
    asked, nothing YouTube returned — so it is kept for as long as the
    database lives and goes into the daily inventory dump: which queries
    were tried is what steers the next round. Whether a query may be
    asked again is *not* read from here but from the runs in date, which
    a restore empties: a moment kept on the query would skip a query
    whose answer the restore threw away.
    """

    __tablename__ = "yt_search_queries"
    __table_args__ = (UniqueConstraint("query", "type"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # Trimmed and its whitespace collapsed; letter case kept.
    query: Mapped[str] = mapped_column(Text)
    type: Mapped[YtSearchType] = mapped_column(
        _pg_enum(YtSearchType, "yt_search_type")
    )
    first_asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        # No `query`: logs name searches by id.
        return f"YtSearchQuery(id={self.id}, type={self.type.value!r})"


class YtSearchRun(Base):
    """One search of one query: when, bounded how, and how many pages.

    A query is not asked again while a run of it is younger than
    ``youtube_answers_fresh_days``, and only such runs feed the search
    queue.
    """

    __tablename__ = "yt_search_runs"
    __table_args__ = (Index("ix_yt_search_runs_asked_at", "asked_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    query_id: Mapped[int] = mapped_column(
        ForeignKey("yt_search_queries.id", ondelete="CASCADE")
    )
    asked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The `publishedAfter` a video search sent; NULL for a channel search.
    published_after: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    pages: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    def __repr__(self) -> str:
        return f"YtSearchRun(id={self.id}, query_id={self.query_id})"


class YtRawSearchResult(Base):
    """One search result: which channel it belongs to, at which position.

    The channel id of a result and YouTube's order; goes with its run.
    Nothing else of the result is read: no title, no video id.
    """

    __tablename__ = "yt_raw_search_results"
    __table_args__ = (
        CheckConstraint(
            "channel_id ~ '^UC[0-9A-Za-z_-]{22}$'", name="channel_shape"
        ),
        CheckConstraint("position >= 1", name="position_from_one"),
    )

    run_id: Mapped[int] = mapped_column(
        ForeignKey("yt_search_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # 1-based across every page of the run, in YouTube's order.
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[str] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"YtRawSearchResult(run_id={self.run_id}, "
            f"position={self.position})"
        )


class YtWatchPass(Base):
    """What one pass of the YouTube poll loop did, and what it could not.

    A pass is a oneshot under a timer, so there is no running process to
    ask what it last did; this is where `yt watch-status` reads it from.
    Counts of the loop's own work and its error, no API data.
    """

    __tablename__ = "yt_watch_passes"
    __table_args__ = (Index("ix_yt_watch_passes_started_at", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[YtPassOutcome] = mapped_column(
        _pg_enum(YtPassOutcome, "yt_pass_outcome")
    )
    channels: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    listed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    list_failures: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    new_videos: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    readings: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    removed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    deferred_checks: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    deferred_readings: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"YtWatchPass(started_at={self.started_at}, "
            f"outcome={self.outcome.value!r})"
        )


class YtRefreshRun(Base):
    """What one run of `yt refresh` did, and how it ended.

    The refresh is a daily job whose last steps take the late readings of
    past uploads and the comments due that day; a run that stops there
    for quota leaves no other trace. This row is what the monitoring
    reads: a newest complete run that is old is a refresh that has stopped
    doing its work. Written once, at the run's end, so a process killed
    part way leaves no row and does not count as complete. Counts of its
    own work and its error, no API data.
    """

    __tablename__ = "yt_refresh_runs"
    __table_args__ = (Index("ix_yt_refresh_runs_started_at", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[YtPassOutcome] = mapped_column(
        _pg_enum(YtPassOutcome, "yt_pass_outcome")
    )
    late_due: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    late_read: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    comments_due: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    comments_read: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    # How many of the step's videos YouTube would not give the threads
    # of — recorded as empty readings, so counted apart from the reads.
    comments_refused: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"YtRefreshRun(started_at={self.started_at}, "
            f"outcome={self.outcome.value!r})"
        )


class YtLookupRun(Base):
    """What one run of `yt rising-lookups` did, and how it ended.

    ``YtRefreshRun``'s shape for the scheduled lookup pass: a run is a
    daily job, its two passes can each stop at their own bound without
    failing anything a cluster would notice, and this row is what says
    whether the run happened at all. Written once, at the run's end, so a
    process killed part way leaves no row; an empty run — nothing to look
    up — is recorded like any other, which is what keeps quiet and broken
    distinguishable. Counts of its own work and its error, no API data.
    """

    __tablename__ = "yt_lookup_runs"
    __table_args__ = (Index("ix_yt_lookup_runs_started_at", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[YtPassOutcome] = mapped_column(
        _pg_enum(YtPassOutcome, "yt_pass_outcome")
    )
    # Each pass's spend, and what it left: how many requests it made and
    # how many names still awaited a lookup after it. A pass that could
    # not start records its zeros.
    tg_requests: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    tg_awaiting: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    mention_requests: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    mention_awaiting: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"YtLookupRun(started_at={self.started_at}, "
            f"outcome={self.outcome.value!r})"
        )


class YtAlert(Base):
    """One thing worth telling the YouTube chat about a video.

    Telegram's ``Alert`` with a video for a post, in a table of its own:
    ``tg_alerts`` references ``tg_raw_messages``, and an alert about something
    Telegram never collected should stay unrepresentable there.

    **It lives as long as the reading it was scored on.** The reading is
    a row of ``yt_raw_video_stats``, which goes with its video's payload,
    so a video YouTube stops returning takes its alerts at once.

    **It copies nothing YouTube said.** No title, channel name or count:
    the message reads them from where they are stored when it is sent,
    and the count that crossed is read back through ``scored_at``.
    ``value`` and ``expected`` are itgraph's own numbers.

    Where it goes is the channel's language at the moment of sending, not
    of raising: ``route`` records where it went, and is written by the bot.
    """

    __tablename__ = "yt_alerts"
    __table_args__ = (
        ForeignKeyConstraint(
            ["video_id", "scored_at"],
            ["yt_raw_video_stats.video_id", "yt_raw_video_stats.observed_at"],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "kind", "video_id", "band", name="uq_yt_alerts_video_band"
        ),
        # What the bot asks on every tick: what is still outstanding.
        Index(
            "ix_yt_alerts_undelivered",
            "raised_at",
            postgresql_where=text("delivered_at IS NULL"),
        ),
        Index(
            "ix_yt_alerts_folded_into",
            "folded_into",
            postgresql_where=text("folded_into IS NOT NULL"),
        ),
        CheckConstraint("folded_into <> id", name="not_folded_into_itself"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[YtAlertKind] = mapped_column(
        _pg_enum(YtAlertKind, "yt_alert_kind")
    )
    video_id: Mapped[str] = mapped_column(Text)
    # The moment of the reading it was scored on: a pointer into
    # `yt_raw_video_stats`, never a copy of what that reading says.
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    band: Mapped[int] = mapped_column(Integer)
    value: Mapped[float] = mapped_column(Float)
    # A comment spike's expectation, as Telegram's keeps one.
    expected: Mapped[float | None] = mapped_column(Float)
    raised_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    held_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    delivery: Mapped[YtAlertDelivery | None] = mapped_column(
        _pg_enum(YtAlertDelivery, "yt_alert_delivery")
    )
    route: Mapped[YtAlertRoute | None] = mapped_column(
        _pg_enum(YtAlertRoute, "yt_alert_route")
    )
    # The bot's, as Telegram's ``Alert`` keeps them: the message that
    # carried the alert, and when the top-comments button was put under it.
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    comments_button_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    # When a summary of the video was written into the message that
    # carried the alert — or that was given up, the chat no longer holding
    # the message. YouTube's alone: a post has no summary.
    summary_added_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    folded_into: Mapped[int | None] = mapped_column(
        ForeignKey("yt_alerts.id", ondelete="CASCADE")
    )

    def __repr__(self) -> str:
        return (
            f"YtAlert(kind={self.kind.value!r}, video_id={self.video_id!r}, "
            f"band={self.band})"
        )


class YtRadarCandidate(Base):
    """A long English video that alerted, waiting to be judged for coverage.

    One row a video, naming whichever of its alerts came first: an alert
    raised later about the same video finds the row and adds nothing. It is
    written in the transaction that writes the alert, and the video is put
    in ``yt_urgent_videos`` with it, so the passes enrich it out of turn.

    A candidate is judged once, and the verdict is never revised. The
    columns of the judgement stay null until then: ``basis`` what it was
    judged by, ``similarity`` its best likeness to a Russian post,
    ``families`` how many independent families held a close one, and
    ``verdict`` what was concluded. ``checked_at`` is the moment of the
    check.

    Both keys cascade: a video YouTube stops returning takes its candidate
    with it, and a trigger alert that goes alone takes the candidate whose
    message could no longer be drawn.
    """

    __tablename__ = "yt_radar_candidates"
    __table_args__ = (
        # What the radar pass asks every fifteen minutes: what is still
        # waiting for a verdict.
        Index(
            "ix_yt_radar_candidates_verdict",
            "verdict",
            postgresql_where=text("verdict IS NULL"),
        ),
    )

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    alert_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("yt_alerts.id", ondelete="CASCADE")
    )
    checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    basis: Mapped[YtRadarBasis | None] = mapped_column(
        _pg_enum(YtRadarBasis, "yt_radar_basis")
    )
    similarity: Mapped[float | None] = mapped_column(REAL)
    families: Mapped[int | None] = mapped_column(Integer)
    verdict: Mapped[YtRadarVerdict | None] = mapped_column(
        _pg_enum(YtRadarVerdict, "yt_radar_verdict")
    )

    def __repr__(self) -> str:
        return f"YtRadarCandidate(video_id={self.video_id!r})"


class YtRadarDelivery(Base):
    """One subscriber's copy of a passed radar alert, and how it was sent.

    A table of its own because a copy's state is the subscriber's: the alert
    queue keeps one route and one message to an alert, and this has one copy
    each for every subscriber. ``subscriber`` is a key of
    ``bot_subscribers`` and not a chat id; no foreign key, because a copy
    outlives nothing of the subscriber it was made for and is closed when
    they are.

    ``passed_at`` is carried from the candidate, so the exporter reads one
    table under its grant, as it reads the alert queues'. ``attempts`` and
    ``last_error`` are a failed send's; ``delivered_at``, ``outcome`` and
    ``message_id`` are a sent or closed copy's; ``comments_button_at`` is
    when the top-comments button was put under its message. A copy is
    claimed before it is sent and marked after, so one the bot died between
    the two is sent again rather than dropped.

    Both partial indexes are the questions the bot asks: what is still
    outstanding, and which sent message is due a button.
    """

    __tablename__ = "yt_radar_deliveries"
    __table_args__ = (
        Index(
            "ix_yt_radar_deliveries_undelivered",
            "passed_at",
            postgresql_where=text("delivered_at IS NULL"),
        ),
        Index(
            "ix_yt_radar_deliveries_button",
            "delivered_at",
            postgresql_where=text(
                "delivered_at IS NOT NULL AND comments_button_at IS NULL"
            ),
        ),
    )

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_radar_candidates.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    subscriber: Mapped[str] = mapped_column(Text, primary_key=True)
    passed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    outcome: Mapped[YtRadarDeliveryOutcome | None] = mapped_column(
        _pg_enum(YtRadarDeliveryOutcome, "yt_radar_delivery")
    )
    message_id: Mapped[int | None] = mapped_column(BigInteger)
    comments_button_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return (
            f"YtRadarDelivery(video_id={self.video_id!r}, "
            f"subscriber={self.subscriber!r})"
        )


class BotDailySummary(Base):
    """Which day's closing summary a destination has been sent.

    The day is the quiet window's complement — ``[quiet_to, next
    quiet_from)`` in the destination's zone — and its label is the date
    the window starts on. A row is opened when the day's summary begins
    going out and closed once every part has; an open row is a summary
    interrupted part-way, which the next pass resends whole, and which a
    restore closes so that no copy finishes a day production left
    half-sent.

    In the database rather than the bot's memory because the summary's
    input — delivered alerts — never empties: memory would resend
    yesterday's summary on every restart, and restarts are what deploys
    do. The write is the bot's alone; a quiet day, which sends nothing,
    leaves no row.
    """

    __tablename__ = "bot_daily_summaries"

    destination: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BotSubscriber(Base):
    """One private chat with a subscription managed in PostgreSQL.

    ``subscriber`` stays the unkeyed blake2b hash of ``chat_id`` (16 bytes
    as hex) so ``yt_radar_deliveries`` keeps its key unchanged.
    ``chat_id`` is nullable only until the one-time startup bootstrap
    backfills legacy hash-only rows. ``username`` is lowercased without a
    leading ``@`` and refreshed from private-chat updates. ``started_at``
    is null until the chat sends ``/start``; ``stopped_at`` records that
    Telegram said the user blocked the bot; ``hot_topics_off_at`` records
    that the subscriber turned the hot-topic alerts off from the keyboard,
    a choice of their own that ``/start`` and a renewed subscription keep.
    ``expires_at`` is null for an unlimited subscription or the UTC instant
    of ``00:00 Europe/Moscow`` after its last active day; ``revoked_at``
    records manual removal.
    """

    __tablename__ = "bot_subscribers"

    subscriber: Mapped[str] = mapped_column(Text, primary_key=True)
    chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(Text)
    added_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    stopped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    hot_topics_off_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    last_day_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    expired_notified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return f"BotSubscriber(subscriber={self.subscriber!r})"


class BotKnownChat(Base):
    """Private chats seen by the bot, enabling ``@username`` lookup.

    Updated on private-chat updates without storing message bodies, query
    text, or any link to ``bot_search_trials``. ``username`` is lowercased
    without ``@`` and intentionally non-unique so recycled usernames do
    not fail upserts; ambiguous lookups surface candidate IDs to the admin.
    """

    __tablename__ = "bot_known_chats"

    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(Text, index=True)
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:
        return f"BotKnownChat(chat_id={self.chat_id!r})"


class BotSearchTrial(Base):
    """A private chat's trial searches, counted under a keyed hash.

    ``account`` is blake2b of the chat's id keyed with a secret the bot
    alone holds — never the id, an ``@username`` or a query's text — where
    ``bot_subscribers`` keys the same hash unkeyed. ``used`` is the queries
    spent, and is never reset: a listed chat searches without a count and
    writes no row, and a chat taken off the list finds its count again.
    ``first_used_at`` and ``last_used_at`` are the moments of its first
    and latest spent query; ``access_requested_at`` is when its
    early-access application reached the operator — one an account.
    """

    __tablename__ = "bot_search_trials"

    account: Mapped[str] = mapped_column(Text, primary_key=True)
    used: Mapped[int] = mapped_column(SmallInteger)
    first_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    access_requested_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return f"BotSearchTrial(account={self.account!r}, used={self.used})"


class McpToken(Base):
    """One subscriber's personal MCP Bearer token, stored as a SHA-256 hash.

    ``subscriber`` matches ``bot_subscribers.subscriber`` without a foreign
    key (same convention as ``yt_radar_deliveries``) so restore scripts
    neutralise each table independently. At most one unrevoked token may
    exist per subscriber. No raw token, ``chat_id``, or ``@username`` lives
    here.
    """

    __tablename__ = "mcp_tokens"
    __table_args__ = (
        Index(
            "uq_mcp_tokens_active_subscriber",
            "subscriber",
            unique=True,
            postgresql_where=text("revoked_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=True
    )
    subscriber: Mapped[str] = mapped_column(Text, nullable=False)
    token_hash: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return f"McpToken(id={self.id!r}, subscriber={self.subscriber!r})"


class McpUsageDay(Base):
    """Per-subscriber daily MCP counters for one Europe/Moscow calendar day.

    Holds aggregate call and refusal counts only — never query text or raw
    tokens. ``subscriber`` matches ``bot_subscribers.subscriber`` without a
    foreign key so restore neutralisation clears this table independently.
    """

    __tablename__ = "mcp_usage_days"

    subscriber: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[date] = mapped_column(Date, primary_key=True)
    vector_calls: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    transcript_calls: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    read_calls: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    vector_refusals: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    transcript_refusals: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    read_refusals: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    busy_refusals: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"McpUsageDay(subscriber={self.subscriber!r}, day={self.day!r})"


class YtBaselineRun(Base):
    """One refresh of YouTube's baselines, and the parameters it used.

    Telegram's ``BaselineRun`` for videos: everything a refresh writes
    points here, the newest *completed* run is what scoring reads, and an
    interrupted one is never read. Older runs stay, so a threshold argued
    about later can be held against the baselines it was argued with.

    The three channel counts are the run's own, and are what the shared
    monitoring reads of it — no reference, curve or factor.
    """

    __tablename__ = "yt_baseline_runs"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # How far back videos are read for the curves, and how a channel's
    # references were taken: its settled videos inside [mature_days,
    # mature_max_days] of age, at least min_channel_videos of them; its own
    # newest recent_videos, at least recent_min_videos, none older than
    # recent_max_days.
    window_days: Mapped[int] = mapped_column(Integer)
    mature_days: Mapped[int] = mapped_column(Integer)
    mature_max_days: Mapped[int] = mapped_column(Integer)
    min_channel_videos: Mapped[int] = mapped_column(Integer)
    recent_videos: Mapped[int] = mapped_column(Integer)
    recent_min_videos: Mapped[int] = mapped_column(Integer)
    recent_max_days: Mapped[int] = mapped_column(Integer)
    # Below these a band is not fitted, or keeps no spread of its own.
    min_band_samples: Mapped[int] = mapped_column(Integer)
    min_band_spread_posts: Mapped[int] = mapped_column(Integer)

    channels_in_scope: Mapped[int] = mapped_column(Integer)
    channels_with_baseline: Mapped[int] = mapped_column(Integer)
    channels_on_fallback: Mapped[int] = mapped_column(Integer)

    def __repr__(self) -> str:
        return f"YtBaselineRun(id={self.id}, started_at={self.started_at!r})"


class YtChannelBaseline(Base):
    """What one channel's videos of one format normally reach, per metric.

    ``reference`` says what it is a median of: the channel's own newest
    videos at a day old, or its settled videos, which become a day's figure
    only through the kind's factor — Telegram's type, whose two values mean
    the same here. For comments it is a mean, zeros kept.

    An itgraph number about a channel, derived from readings and refitted
    from them, as an alert's expectation is; it copies nothing YouTube said
    about any one video.
    """

    __tablename__ = "yt_channel_baselines"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("yt_baseline_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    format: Mapped[YtVideoFormat] = mapped_column(
        _pg_enum(YtVideoFormat, "yt_video_format"), primary_key=True
    )
    metric: Mapped[YtMetric] = mapped_column(
        _pg_enum(YtMetric, "yt_metric"), primary_key=True
    )

    median: Mapped[float] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer)
    reference: Mapped[BaselineReference] = mapped_column(
        _pg_enum(BaselineReference, "baseline_reference")
    )

    def __repr__(self) -> str:
        return (
            f"YtChannelBaseline(channel_id={self.channel_id!r}, "
            f"format={self.format.value!r}, metric={self.metric.value!r})"
        )


class YtMetricBaseline(Base):
    """How a metric behaves on a kind of channel in one format.

    Telegram's ``MetricBaseline`` with the format beside the kind: the
    factor joining a day's value to a settled median, the pooled spread a
    thin band falls back to, a counted metric's dispersion, and whether the
    fit was borrowed from the format's pool because the kind was too thin.
    """

    __tablename__ = "yt_metric_baselines"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("yt_baseline_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    kind: Mapped[YtChannelKind] = mapped_column(
        _pg_enum(YtChannelKind, "yt_channel_kind"), primary_key=True
    )
    format: Mapped[YtVideoFormat] = mapped_column(
        _pg_enum(YtVideoFormat, "yt_video_format"), primary_key=True
    )
    metric: Mapped[YtMetric] = mapped_column(
        _pg_enum(YtMetric, "yt_metric"), primary_key=True
    )

    factor: Mapped[float] = mapped_column(Float)
    # A counted metric stores none: its ruler is the dispersion beside.
    spread: Mapped[float | None] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer)
    dispersion: Mapped[float | None] = mapped_column(Float)
    borrowed: Mapped[bool] = mapped_column(
        Boolean, server_default=false(), default=False
    )

    def __repr__(self) -> str:
        return (
            f"YtMetricBaseline(kind={self.kind.value!r}, "
            f"format={self.format.value!r}, metric={self.metric.value!r})"
        )


class YtCurvePoint(Base):
    """One point of a YouTube growth curve: the fraction reached by a band.

    A fraction of the video's own value at a day old, and past it more than
    one: YouTube's views still grow at a week. ``spread`` is the band's own
    dispersion, ``NULL`` where too few videos were seen to measure it.
    """

    __tablename__ = "yt_curve_points"

    run_id: Mapped[int] = mapped_column(
        ForeignKey("yt_baseline_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    kind: Mapped[YtChannelKind] = mapped_column(
        _pg_enum(YtChannelKind, "yt_channel_kind"), primary_key=True
    )
    format: Mapped[YtVideoFormat] = mapped_column(
        _pg_enum(YtVideoFormat, "yt_video_format"), primary_key=True
    )
    metric: Mapped[YtMetric] = mapped_column(
        _pg_enum(YtMetric, "yt_metric"), primary_key=True
    )
    band: Mapped[str] = mapped_column(Text, primary_key=True)

    fraction: Mapped[float] = mapped_column(Float)
    spread: Mapped[float | None] = mapped_column(Float)
    samples: Mapped[int] = mapped_column(Integer)

    def __repr__(self) -> str:
        return (
            f"YtCurvePoint(kind={self.kind.value!r}, "
            f"format={self.format.value!r}, metric={self.metric.value!r}, "
            f"band={self.band!r})"
        )


class YtWeeklyList(Base):
    """One language's list of what took off in one week, and its delivery.

    The week is that of the videos' publication, Monday to Monday in the
    readers' zone, and ``week_start`` its Monday. The language is the one
    the channels were labelled with when the list was computed: a list
    does not move between topics once it exists, unlike an alert, which
    is routed when sent.

    **It holds nothing YouTube said, and no video.** Its moments, the
    parameters it was computed with, itgraph's own counts, and how its
    delivery went; what it lists is in ``yt_weekly_entries``, which go
    with their readings while the list stays.
    """

    __tablename__ = "yt_weekly_lists"
    __table_args__ = (
        UniqueConstraint(
            "week_start", "route", name="uq_yt_weekly_lists_week"
        ),
        # What the bot asks on every tick: what is still to send.
        Index(
            "ix_yt_weekly_lists_undelivered",
            "week_start",
            postgresql_where=text("delivered_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    week_start: Mapped[date] = mapped_column(Date)
    route: Mapped[YtAlertRoute] = mapped_column(
        _pg_enum(YtAlertRoute, "yt_alert_route")
    )
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # What it was computed with: the floor a video's best score had to
    # reach, how many channels it could hold, the comment minimum.
    threshold: Mapped[float] = mapped_column(Float)
    size: Mapped[int] = mapped_column(Integer)
    comments_min: Mapped[int] = mapped_column(Integer)
    # itgraph's counts of that language's week: the videos scored, and the
    # channels with a video at or above the floor, listed or not.
    videos_scored: Mapped[int] = mapped_column(Integer)
    channels_above: Mapped[int] = mapped_column(Integer)
    # The second wind section (`add-second-wind`): whether it was switched
    # on when the list was computed — the bot sends it only then — and the
    # thresholds it was computed with, on or off.
    second_wind_shown: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false")
    )
    second_wind_acceleration: Mapped[float | None] = mapped_column(Float)
    second_wind_norm_share: Mapped[float | None] = mapped_column(Float)
    second_wind_size: Mapped[int | None] = mapped_column(Integer)

    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return (
            f"YtWeeklyList(week_start={self.week_start!r}, "
            f"route={self.route.value!r})"
        )


class YtWeeklyEntry(Base):
    """One channel on a weekly list: its best video of the week.

    **It lives as long as the reading its score came from**, as an alert
    does: a video YouTube stops returning takes its entries with it, and
    the list is sent without them.

    **It copies nothing YouTube said.** ``value`` is the score, ``expected``
    what the reading was scored against, ``others`` how many more of the
    channel's videos of that week reached the floor — itgraph's numbers.
    The title, the channel's name, the counts and the format are read from
    the stored payloads and readings when the list is sent.
    """

    __tablename__ = "yt_weekly_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["video_id", "scored_at"],
            ["yt_raw_video_stats.video_id", "yt_raw_video_stats.observed_at"],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "list_id", "channel_id", name="uq_yt_weekly_entries_channel"
        ),
    )

    list_id: Mapped[int] = mapped_column(
        ForeignKey("yt_weekly_lists.id", ondelete="CASCADE"),
        primary_key=True,
    )
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE")
    )
    video_id: Mapped[str] = mapped_column(Text)
    # The moment of the reading its score came from: a pointer into
    # `yt_raw_video_stats`, never a copy of what that reading says.
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    metric: Mapped[YtMetric] = mapped_column(_pg_enum(YtMetric, "yt_metric"))
    value: Mapped[float] = mapped_column(Float)
    expected: Mapped[float] = mapped_column(Float)
    others: Mapped[int] = mapped_column(Integer)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return (
            f"YtWeeklyEntry(list_id={self.list_id}, rank={self.rank}, "
            f"video_id={self.video_id!r})"
        )


class WeeklyList(Base):
    """Telegram's list of what took off in one week, and its delivery.

    The week is that of the posts' publication, Monday to Monday in the
    readers' zone, and ``week_start`` its Monday. One list a week: the
    channels carry no language, and the list goes to the one alert chat.

    **It holds no text and no channel name.** Its moments, the parameters
    it was computed with, itgraph's own counts, and how its delivery went;
    what it lists is in ``tg_weekly_entries``, which go with their readings
    while the list stays.
    """

    __tablename__ = "tg_weekly_lists"
    __table_args__ = (
        UniqueConstraint("week_start", name="uq_tg_weekly_lists_week"),
        # What the bot asks on every tick: what is still to send.
        Index(
            "ix_tg_weekly_lists_undelivered",
            "week_start",
            postgresql_where=text("delivered_at IS NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    week_start: Mapped[date] = mapped_column(Date)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # What it was computed with: the alerts' threshold a post's best score
    # had to reach, how many channels it could hold, the comment minimum.
    threshold: Mapped[float] = mapped_column(Float)
    size: Mapped[int] = mapped_column(Integer)
    comments_min: Mapped[int] = mapped_column(Integer)
    # itgraph's counts of the week: the posts scored, and the channels
    # with a post at or above the threshold, listed or not.
    posts_scored: Mapped[int] = mapped_column(Integer)
    channels_above: Mapped[int] = mapped_column(Integer)
    # The second wind section (`add-second-wind`): whether it was switched
    # on when the list was computed — the bot sends it only then — and the
    # thresholds it was computed with, on or off.
    second_wind_shown: Mapped[bool] = mapped_column(
        Boolean, server_default=text("false")
    )
    second_wind_acceleration: Mapped[float | None] = mapped_column(Float)
    second_wind_norm_share: Mapped[float | None] = mapped_column(Float)
    second_wind_size: Mapped[int | None] = mapped_column(Integer)

    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    last_error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"WeeklyList(week_start={self.week_start!r})"


class WeeklyEntry(Base):
    """One channel on Telegram's weekly list: its best post of the week.

    **It lives as long as the reading its score came from**, a row of
    ``tg_message_metrics``, which goes only with its channel.

    ``value`` is the score, ``observed`` the count of the reading scored
    on the entry's signal and ``expected`` what it was scored against —
    kept beside each other, as a Telegram comment alert keeps them, so the
    bot reads no snapshot. ``others`` is how many more of the channel's
    posts that week reached the threshold. The post's text and the
    channel's name are read from the raw layer when the list is sent.
    """

    __tablename__ = "tg_weekly_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["channel_id", "msg_id", "scored_at"],
            [
                "tg_message_metrics.channel_id",
                "tg_message_metrics.msg_id",
                "tg_message_metrics.observed_at",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "list_id", "channel_id", name="uq_tg_weekly_entries_channel"
        ),
    )

    list_id: Mapped[int] = mapped_column(
        ForeignKey("tg_weekly_lists.id", ondelete="CASCADE"),
        primary_key=True,
    )
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    msg_id: Mapped[int] = mapped_column(BigInteger)
    # The moment of the reading its score came from: a pointer into
    # `tg_message_metrics`.
    scored_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    metric: Mapped[Metric] = mapped_column(_pg_enum(Metric, "tg_metric"))
    value: Mapped[float] = mapped_column(Float)
    observed: Mapped[float] = mapped_column(Float)
    expected: Mapped[float] = mapped_column(Float)
    others: Mapped[int] = mapped_column(Integer)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return (
            f"WeeklyEntry(list_id={self.list_id}, rank={self.rank}, "
            f"msg_id={self.msg_id})"
        )


class WeeklyRevival(Base):
    """One channel in the second wind section of Telegram's weekly list.

    An older post whose views sped up this week: ``pace`` is its views a
    day this week, between the readings at ``start_at`` and ``end_at``;
    ``previous_pace`` the same the week before, from ``before_at`` — NULL
    where it did not grow then; ``norm`` its channel's eight-hour views
    when the list was computed. ``others`` is how many more of the
    channel's posts qualified. It goes with the reading that ends its week.
    """

    __tablename__ = "tg_weekly_revivals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["channel_id", "msg_id", "end_at"],
            [
                "tg_message_metrics.channel_id",
                "tg_message_metrics.msg_id",
                "tg_message_metrics.observed_at",
            ],
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "list_id", "channel_id", name="uq_tg_weekly_revivals_channel"
        ),
    )

    list_id: Mapped[int] = mapped_column(
        ForeignKey("tg_weekly_lists.id", ondelete="CASCADE"),
        primary_key=True,
    )
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[int] = mapped_column(
        ForeignKey("tg_channels.tg_id", ondelete="CASCADE")
    )
    msg_id: Mapped[int] = mapped_column(BigInteger)
    before_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    previous_pace: Mapped[float | None] = mapped_column(Float)
    pace: Mapped[float] = mapped_column(Float)
    norm: Mapped[float] = mapped_column(Float)
    others: Mapped[int] = mapped_column(Integer)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return (
            f"WeeklyRevival(list_id={self.list_id}, rank={self.rank}, "
            f"msg_id={self.msg_id})"
        )


class YtWeeklyRevival(Base):
    """One channel in the second wind section of a YouTube weekly list.

    An older long-form video whose views sped up this week. **It copies
    nothing YouTube said**: the moments of the three readings its paces
    were measured between, and itgraph's two multiples — ``acceleration``,
    this week's pace over the last's, NULL where it did not grow then, and
    ``share``, a week at this pace over the channel's day-old norm. The
    views are read from those readings when the list is sent. It goes with
    the readings that start and end its week.
    """

    __tablename__ = "yt_weekly_revivals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["video_id", "start_at"],
            ["yt_raw_video_stats.video_id", "yt_raw_video_stats.observed_at"],
            ondelete="CASCADE",
            name="fk_yt_weekly_revivals_start",
        ),
        ForeignKeyConstraint(
            ["video_id", "end_at"],
            ["yt_raw_video_stats.video_id", "yt_raw_video_stats.observed_at"],
            ondelete="CASCADE",
            name="fk_yt_weekly_revivals_end",
        ),
        UniqueConstraint(
            "list_id", "channel_id", name="uq_yt_weekly_revivals_channel"
        ),
    )

    list_id: Mapped[int] = mapped_column(
        ForeignKey("yt_weekly_lists.id", ondelete="CASCADE"),
        primary_key=True,
    )
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE")
    )
    video_id: Mapped[str] = mapped_column(Text)
    before_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    acceleration: Mapped[float | None] = mapped_column(Float)
    share: Mapped[float] = mapped_column(Float)
    others: Mapped[int] = mapped_column(Integer)
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return (
            f"YtWeeklyRevival(list_id={self.list_id}, rank={self.rank}, "
            f"video_id={self.video_id!r})"
        )


class YtBackfillWalk(Base):
    """Where the history walk stands with one channel, and what it saw.

    Ours: times, flags and counts of the walk's own work and of what the
    API did — never a title, a date or a count YouTube returned. The
    depth a capped walk actually reached is the oldest stored video's
    publication date, read from that video and never copied here.
    """

    __tablename__ = "yt_backfill_walks"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE"),
        primary_key=True,
    )
    # The moment the depth was counted back to: the walk's start less the
    # configured depth. Ours, not a video's date.
    cutoff: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # NULL: the walk did not end, and the channel is walked again from
    # its newest page.
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    # Listed to the end of the playlist rather than to the depth.
    whole: Mapped[bool] = mapped_column(server_default=false())
    pages: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    videos: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Items dated later than one listed before them: the undocumented
    # newest-first order, checked rather than trusted.
    out_of_order: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    # Items the listing gave no publication time.
    undated: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # Listed videos YouTube did not return when asked for by id.
    unreturned: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    capped: Mapped[bool] = mapped_column(server_default=false())
    consecutive_failures: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    last_error: Mapped[str | None] = mapped_column(Text)

    def __repr__(self) -> str:
        return f"YtBackfillWalk(channel_id={self.channel_id!r})"


class YtQuotaDay(Base):
    """How many units one pool has booked on one quota day.

    The counter a booking is made against, with a conditional ``UPDATE``
    that refuses to pass the cap — which is what keeps two processes
    inside it without a lock. The day is the Pacific date, Google's, not
    ours; see ``itgraph.yt_quota``.
    """

    __tablename__ = "yt_quota_days"
    __table_args__ = (
        CheckConstraint("spent >= 0", name="spent_is_not_negative"),
    )

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    pool: Mapped[YtQuotaPool] = mapped_column(
        _pg_enum(YtQuotaPool, "yt_quota_pool"), primary_key=True
    )
    spent: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    def __repr__(self) -> str:
        return (
            f"YtQuotaDay(day={self.day}, pool={self.pool.value!r}, "
            f"spent={self.spent})"
        )


class YtQuotaExhausted(Base):
    """A quota day YouTube declared over with ``quotaExceeded``, per bucket.

    One row ends the day for every pool charged to that bucket: the main
    bucket's for the general pool and the poll loop alike, the search
    bucket's for search alone. Our counts decide who may spend what;
    Google's decides whether anyone can, and when the two disagree Google
    is right.
    """

    __tablename__ = "yt_quota_exhausted"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    bucket: Mapped[YtQuotaBucket] = mapped_column(
        _pg_enum(YtQuotaBucket, "yt_quota_bucket"),
        primary_key=True,
        server_default=YtQuotaBucket.MAIN.value,
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    command: Mapped[YtCommand] = mapped_column(
        _pg_enum(YtCommand, "yt_command")
    )

    def __repr__(self) -> str:
        return (
            f"YtQuotaExhausted(day={self.day}, bucket={self.bucket.value!r})"
        )


class YtRequest(Base):
    """One booked request: who made it, what it cost, what came of it.

    Written in the same transaction as the booking and before the request
    is sent, so a request can never have been paid for without a row
    saying so. The outcome is filled in afterwards; a process killed in
    between leaves it NULL, which is the honest answer.

    Holds no API data — the method name and the units, never what came
    back.
    """

    __tablename__ = "yt_requests"
    __table_args__ = (Index("ix_yt_requests_day", "day"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    day: Mapped[date] = mapped_column(Date)
    pool: Mapped[YtQuotaPool] = mapped_column(
        _pg_enum(YtQuotaPool, "yt_quota_pool")
    )
    command: Mapped[YtCommand] = mapped_column(
        _pg_enum(YtCommand, "yt_command")
    )
    # `channels.list`, as the API reference names it.
    method: Mapped[str] = mapped_column(Text)
    units: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[YtRequestOutcome | None] = mapped_column(
        _pg_enum(YtRequestOutcome, "yt_request_outcome")
    )

    def __repr__(self) -> str:
        return (
            f"YtRequest(method={self.method!r}, units={self.units}, "
            f"outcome={self.outcome})"
        )


class YtRisingOfferDay(Base):
    """One day's selection of YouTube's rising channels, an empty one too.

    Telegram's day, with its size: how much the ranking could fill is
    part of what the day says.
    """

    __tablename__ = "yt_rising_offer_days"

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # `youtube_rising_link_offers_per_day` when it was computed.
    size_links: Mapped[int] = mapped_column(Integer)


class YtRisingOffer(Base):
    """A rising YouTube channel offered for review in the bot, and what
    came of it.

    Telegram's offer, plus the evidence the ranking counted for the
    channel, the discovery source the record it created carries, and
    the topic its card goes to. A seed's decision here carries a
    language, as ``itgraph yt mark`` records one. As on Telegram: a
    channel is offered once, ever, nobody who pressed is recorded, and
    the bot reads the channel at sending, never here.
    """

    __tablename__ = "yt_rising_offers"
    __table_args__ = (
        UniqueConstraint("channel_id", name="uq_yt_rising_offers_channel"),
        CheckConstraint(
            "decision IS NULL OR decision <> 'candidate'",
            name="decision_is_a_review",
        ),
        CheckConstraint(
            "coalesce(decision = 'seed', false) = (kind IS NOT NULL)"
            " AND coalesce(decision = 'seed', false)"
            " = (language IS NOT NULL)"
            " AND coalesce(decision = 'rejected', false)"
            " = (reject_reason IS NOT NULL)",
            name="decision_has_its_choice",
        ),
        CheckConstraint(
            "(decision IS NULL) = (decided_at IS NULL)",
            name="decided_when_decided",
        ),
        CheckConstraint(
            "(applied_at IS NULL) = (applied IS NULL)"
            " AND (applied_at IS NULL OR decided_at IS NOT NULL)",
            name="applied_after_decided",
        ),
        # What the bot asks on every poll, and the detection pass on
        # every run.
        Index(
            "ix_yt_rising_offers_undelivered",
            "day",
            "id",
            postgresql_where=text("delivered_at IS NULL"),
        ),
        Index(
            "ix_yt_rising_offers_unapplied",
            "decided_at",
            postgresql_where=text(
                "decided_at IS NOT NULL AND applied_at IS NULL"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    day: Mapped[date] = mapped_column(
        ForeignKey("yt_rising_offer_days.day", ondelete="CASCADE")
    )
    channel_id: Mapped[str] = mapped_column(
        ForeignKey("yt_channels.channel_id", ondelete="CASCADE")
    )
    # The evidence the ranking counted for the channel.
    families: Mapped[int | None] = mapped_column(Integer)
    families_before: Mapped[int | None] = mapped_column(Integer)
    first_in_window: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    # The discovery source the record was created with: the strongest
    # of the evidence's sources.
    discovered_via: Mapped[YtDiscoverySource] = mapped_column(
        _pg_enum(YtDiscoverySource, "yt_discovery_source")
    )
    # Where the card goes: the English default — its payload's
    # language, once one is stored, may still move it at sending.
    topic: Mapped[YtAlertRoute] = mapped_column(
        _pg_enum(YtAlertRoute, "yt_alert_route")
    )
    offered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # The bot's delivery.
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)

    # The decision pressed, as `itgraph yt mark` would record it.
    decision: Mapped[ChannelStatus | None] = mapped_column(
        _pg_enum(ChannelStatus, "channel_status")
    )
    kind: Mapped[YtChannelKind | None] = mapped_column(
        _pg_enum(YtChannelKind, "yt_channel_kind")
    )
    language: Mapped[YtLang | None] = mapped_column(
        _pg_enum(YtLang, "yt_lang")
    )
    reject_reason: Mapped[YtRejectReason | None] = mapped_column(
        _pg_enum(YtRejectReason, "yt_reject_reason")
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    # The detection pass's: when it looked, and whether the channel was
    # still a candidate or a maybe so that the decision could land.
    applied_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    applied: Mapped[bool | None] = mapped_column()

    def __repr__(self) -> str:
        return f"YtRisingOffer(day={self.day}, decision={self.decision})"


class TgPostEmbedding(Base):
    """One Telegram text of the raw layer, as one model saw it.

    Pure derivation, re-runnable from ``tg_raw_messages`` at any time —
    a restore without these rows is completed by one ``itgraph embed``
    run. The text is immutable in the raw layer (the first fetch wins),
    so it is embedded once: no hash column, and a future Telegram
    deletion path would add its own rule then.

    ``vec`` is the model's output as float16 little-endian bytes; the
    dimension is the named model's business, so nothing here checks a
    length — ``model_key`` owns it, and a model change is a re-embed of
    every row, never a migration.
    """

    __tablename__ = "tg_post_embeddings"
    __table_args__ = (
        # References the raw table's primary key, so it costs no index
        # of its own — the same load-bearing shape `MessageMetric`'s
        # takes.
        ForeignKeyConstraint(
            ["channel_id", "msg_id"],
            ["tg_raw_messages.channel_id", "tg_raw_messages.msg_id"],
            ondelete="CASCADE",
        ),
    )

    channel_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    # Message ids are per-channel, so neither half identifies a row alone.
    msg_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )

    model_key: Mapped[str] = mapped_column(Text)
    vec: Mapped[bytes] = mapped_column(LargeBinary)
    embedded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"TgPostEmbedding(channel_id={self.channel_id}, "
            f"msg_id={self.msg_id}, model_key={self.model_key!r})"
        )


class YtVideoEmbedding(Base):
    """One YouTube video's title and description, as one model saw them.

    The raw layer is refreshed, not frozen: a payload is overwritten
    when YouTube says something new, so the embedding carries a
    ``content_hash`` of the joined text it was made from, and the job
    re-embeds a video whose refreshed text hashes differently — still
    one row per video. The foreign key cascades like
    ``YtRawVideoStat``'s: a video YouTube stops returning takes its
    embedding with it.
    """

    __tablename__ = "yt_video_embeddings"

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )

    model_key: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(Text)
    # The rest is `TgPostEmbedding`'s shape: fp16 little-endian bytes,
    # the dimension named by the model.
    vec: Mapped[bytes] = mapped_column(LargeBinary)
    embedded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"YtVideoEmbedding(video_id={self.video_id!r}, "
            f"model_key={self.model_key!r})"
        )


class YtSubtitleEmbedding(Base):
    """A video's subtitles as one model saw them: one row a video.

    A pure derivation of ``yt_raw_subtitles``, re-runnable at any time —
    a restore without these rows is completed by one ``itgraph embed``
    run. The row is a video's, and not each track's, because a video is
    chunked from one track: its English one where one is stored, otherwise
    its Russian one. It names which — ``lang``, with the reading's time,
    ``track_read_at`` — in place of the ``content_hash`` the video's
    title-and-description embedding carries: a stored track changes only
    when a later reading replaces it with a better one, its lines and its
    time together, so the time names the content, and the job chunks the
    video again where the two disagree. A track with nothing to say has
    its row and no chunk, so that the job does not select it for ever.

    The row carries no vector and no model of a chunk's: ``model_key`` is
    the video's, every chunk of the video having been made under it. Both
    keys cascade — a video YouTube stops returning takes its tracks, this
    row and its chunks, and a track removed on its own takes this row and
    its chunks with it.
    """

    __tablename__ = "yt_subtitle_embeddings"
    __table_args__ = (
        # To the track, both of its keys: the row says which reading of
        # which of a video's tracks its chunks were made from.
        ForeignKeyConstraint(
            ["video_id", "lang"],
            ["yt_raw_subtitles.video_id", "yt_raw_subtitles.lang"],
            ondelete="CASCADE",
        ),
    )

    video_id: Mapped[str] = mapped_column(Text, primary_key=True)
    lang: Mapped[YtSubtitleLang] = mapped_column(
        _pg_enum(YtSubtitleLang, "yt_subtitle_lang")
    )
    track_read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    model_key: Mapped[str] = mapped_column(Text)
    embedded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    def __repr__(self) -> str:
        return (
            f"YtSubtitleEmbedding(video_id={self.video_id!r}, "
            f"lang={self.lang!r}, model_key={self.model_key!r})"
        )


class YtSubtitleChunkEmbedding(Base):
    """One chunk of a video's subtitles — a run of its track's lines — as
    one vector.

    ``first_line`` and ``last_line`` are the run's positions in the
    track's ``lines``. A chunk's time is the start of its first line and
    its text is its lines joined, both read from ``yt_raw_subtitles`` when
    a result line is printed and copied here never: what YouTube said
    lives in ``yt_raw_*`` and nowhere else. ``vec`` is every embedding
    table's float16 little-endian bytes, and the model's name is the
    video's row's, in ``YtSubtitleEmbedding``.
    """

    __tablename__ = "yt_subtitle_chunk_embeddings"

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_subtitle_embeddings.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    # Numbered from 1, in the track's order.
    chunk_no: Mapped[int] = mapped_column(
        Integer, primary_key=True, autoincrement=False
    )
    first_line: Mapped[int] = mapped_column(Integer)
    last_line: Mapped[int] = mapped_column(Integer)
    vec: Mapped[bytes] = mapped_column(LargeBinary)

    def __repr__(self) -> str:
        return (
            f"YtSubtitleChunkEmbedding(video_id={self.video_id!r}, "
            f"chunk_no={self.chunk_no})"
        )


class YtVideoSummary(Base):
    """A video's subtitles as a model summarized them: one row a video.

    A derivation of a stored track, and one that is not free to make
    again — quota on a free model, money on a paid one — so, unlike the
    embeddings, it stays in every dump. The row names the track it was
    made from as ``YtSubtitleEmbedding`` does — ``lang``, with the time
    of the reading, since a stored track changes only with its reading —
    and the model that wrote it in ``summarizer_key``: the pass compares
    the three, and a video is summarized again where they disagree.

    ``text`` is the summary, in the language of the track. ``text_ru`` is
    the same in Russian, where the track was English and the model gave
    it: written for readers who write in Russian and shown to them, and
    embedded beside the summary for the search as ``vec_ru``. A summary
    made from a Russian track has none, and so no second vector.

    The vectors are the row's own, and absent until ``itgraph embed``
    makes them. A summary changes only by being replaced, whole, in one
    write, and that write clears both vectors with it; so the embedding
    job selects the rows whose vector of either text is missing or of
    another model, and no hash is needed. A due summary is embedded whole:
    both vectors under one ``model_key`` and one ``embedded_at``. The
    radar compares by ``vec`` — the summary in the language of the track
    — and never by ``vec_ru``. ``model_key`` is the embedding model's
    name, as on every embedding table; the summarizer's is
    ``summarizer_key``.
    """

    __tablename__ = "yt_video_summaries"
    __table_args__ = (
        # To the track, by both of its keys: the row says which reading
        # of which of a video's tracks it was made from.
        ForeignKeyConstraint(
            ["video_id", "lang"],
            ["yt_raw_subtitles.video_id", "yt_raw_subtitles.lang"],
            ondelete="CASCADE",
        ),
        Index(
            "ix_yt_video_summaries_words",
            text(SUMMARY_WORDS),
            postgresql_using="gin",
        ),
    )

    video_id: Mapped[str] = mapped_column(Text, primary_key=True)
    lang: Mapped[YtSubtitleLang] = mapped_column(
        _pg_enum(YtSubtitleLang, "yt_subtitle_lang")
    )
    track_read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    summarizer_key: Mapped[str] = mapped_column(Text)
    text: Mapped[str] = mapped_column(Text)
    # The same in Russian where the track was English: shown to readers
    # who write in Russian, and embedded in ``vec_ru`` beside the summary.
    text_ru: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    summarized_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The embedding's: fp16 little-endian bytes, the dimension named by
    # the model — none until the embedding job makes it. ``vec`` is made
    # from ``text`` and ``vec_ru`` from ``text_ru``, none where none is
    # stored; one model key and one moment name them both.
    vec: Mapped[bytes | None] = mapped_column(LargeBinary)
    vec_ru: Mapped[bytes | None] = mapped_column(LargeBinary)
    model_key: Mapped[str | None] = mapped_column(Text)
    embedded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return (
            f"YtVideoSummary(video_id={self.video_id!r}, "
            f"summarizer_key={self.summarizer_key!r})"
        )


class YtSummaryRead(Base):
    """A video's attempts to be summarized, under one track and one model.

    One row a video, as ``YtSubtitleRead`` is. It names the track and the
    model its counts are about — ``lang``, ``track_read_at`` and
    ``summarizer_key`` — because a failure made against one track says
    nothing about the next, nor about another model's chances: the
    selection joins on the three, so a row of another track or model
    counts as no row, and nothing is reset when a track is replaced.

    ``failures`` counts the route's failures — a timeout, a connection
    that fails, a 5xx — and from the second the video is refused.
    ``refused_at`` and ``reason`` hold a refusal: the provider's, for a
    request it will not take, or the pass's own, for a track too long or
    with nothing to say; never a person's words. ``last_attempt_at`` is
    when the pass last asked the provider for the video, whatever came of
    it: what the day's ceiling counts. A video that gets its summary keeps
    its row with neither a failure nor a refusal, for that count.
    """

    __tablename__ = "yt_summary_reads"
    __table_args__ = (
        Index("ix_yt_summary_reads_last_attempt_at", "last_attempt_at"),
    )

    video_id: Mapped[str] = mapped_column(
        ForeignKey("yt_raw_videos.video_id", ondelete="CASCADE"),
        primary_key=True,
    )
    lang: Mapped[YtSubtitleLang] = mapped_column(
        _pg_enum(YtSubtitleLang, "yt_subtitle_lang")
    )
    track_read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    summarizer_key: Mapped[str] = mapped_column(Text)
    failures: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    refused_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    reason: Mapped[str | None] = mapped_column(Text)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return f"YtSummaryRead(video_id={self.video_id!r})"


class YtSummaryRun(Base):
    """What one run of the summaries pass did, and how it ended.

    Written once, at the run's end, so a process killed part way leaves
    no row — and its tokens uncounted: the budget is a sum over the last
    thirty days, so it is counted a run at a time here, as the subtitles'
    bytes are, and what a killed run spent is at most its bound of
    requests. ``wait_until`` is set by a run that ended on the provider's
    429: no run makes a request before it. The exporter reads of a run
    its moments and its outcome alone.
    """

    __tablename__ = "yt_summary_runs"
    __table_args__ = (Index("ix_yt_summary_runs_started_at", "started_at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[YtSummaryRunOutcome] = mapped_column(
        _pg_enum(YtSummaryRunOutcome, "yt_summary_run_outcome")
    )
    videos_due: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    videos_summarized: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    videos_refused: Mapped[int] = mapped_column(
        Integer, server_default=text("0")
    )
    requests: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    input_tokens: Mapped[int] = mapped_column(
        BigInteger, server_default=text("0")
    )
    output_tokens: Mapped[int] = mapped_column(
        BigInteger, server_default=text("0")
    )
    error: Mapped[str | None] = mapped_column(Text)
    wait_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    resumed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )

    def __repr__(self) -> str:
        return f"YtSummaryRun(id={self.id!r}, outcome={self.outcome!r})"
