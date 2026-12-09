"""affiliation across the platforms

Revision ID: d15ebddfc7d6
Revises: e33ea1b208af
Create Date: 2026-12-09 05:24:35.944032

A Telegram channel and a YouTube one that may be one family: three tables
of no platform prefix — the pair belongs to neither alone — and one
family over both.

**The tables.** `affiliation_runs` holds a detection run with every
threshold and weight it used and what it could see of each platform.
`affiliation_candidates` holds a pair with its score, its evidence — one
nullable column per signal — and its decision, which is what makes a
family. Its `yt_channel_id` carries no foreign key: a pair may name a
channel the inventory does not hold, and nothing creates its record but a
confirmation. `affiliation_offers` is `4486245a0bf3`'s design — the bot's
card, the decision pressed on it, whether the detection pass applied it —
with the review of a confirmed pair's candidate in **two nullable
groups**, one per platform: the channel under review is of either, and its
kinds and reasons are that platform's types.

**The checks** fail closed, as the platforms' do. A decision is exactly as
timestamped as it is made, on the pair and on each review; a message id
only on a sent card, and on each of the three; at most one review group
started, each by naming a channel of its own side, each on a confirmed
pair and naming a channel of the pair; a seed with its kind (and on
YouTube its language), a rejection with its reason. The evidence is null
in its group or whole: the token's three columns as on both candidates
tables (`e33ea1b208af`) with its carriers on each platform, the posts with
their days and share, the videos with those through a chat. One live offer
per pair, by a partial unique index.

**The enum.** `yt_discovery_source` gains `affiliation`: a channel a
confirmed pair named before the inventory held it. Added in an autocommit
block, committed before the rest, as `029cdddf15c6` adds its kinds:
Postgres refuses to let a transaction use a value it added itself. Four
enum types of no platform are created with the tables and dropped with
them, as `d4a7f2e83c16` does with its own: `drop_table` leaves a type
behind, and the next `upgrade` would then fail on a type that already
exists.

**One family.** `channel_families` is the connected components of the
confirmed pairs of all three candidates tables, keyed `tg:<id>` and
`yt:<id>`. `tg_channel_families` and `yt_channel_families` become its
projections, keeping the columns they had, so every reader of the two sees
a family across the platforms and none changes. A family that stays on
one platform keeps the key it had: its smallest id there is the same
channel's.

**The grants.** The bot reads the offers and the one family view, reads of
a candidate its pair, its signals and its decision by column — the
operator's note and the run that measured the pair stay outside the grant
— and writes only what is its own: each card's delivery, the channel a
review is for, and each decision with its moment. It still writes no
family and no review: a candidate's `decision` is outside everything
granted. The reader takes the three tables through its default
privileges. The restore closes what would act on the copy
(`files/neutralise.sql`).

**The downgrade** drops the three tables and, with them, their grants, and
gives the two views their first definitions back: each platform's own
pairs alone. A channel that a confirmation created under `affiliation`
keeps its record, marked `manual`: a release without the value in its
enum cannot read the row otherwise. The value stays in the type: Postgres
has no `DROP VALUE`, and an unused one strands nothing.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "d15ebddfc7d6"
down_revision: str | Sequence[str] | None = "e33ea1b208af"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

RUNS = "affiliation_runs"
CANDIDATES = "affiliation_candidates"
OFFERS = "affiliation_offers"
BOT = "itgraph_bot"
FAMILIES_VIEW = "channel_families"
# A live offer: not withdrawn.
LIVE = "withdrawn_at IS NULL"
OFFER_INDEXES = (
    "undelivered",
    "unapplied",
    "review_tg_undelivered",
    "review_tg_unapplied",
    "review_yt_undelivered",
    "review_yt_unapplied",
    "pair",
)

# Four enum types of no platform, with their values in the models' order.
ENUMS = (
    ("affiliation_decision", ("pending", "confirmed", "rejected")),
    ("affiliation_origin", ("signal", "operator")),
    (
        "affiliation_description_direction",
        ("tg_to_yt", "yt_to_tg", "mutual"),
    ),
    ("affiliation_token_field", ("username", "title")),
)

# The same SQL as `db/views.py` carries, deliberately: a revision is a
# historical snapshot and must keep working whatever that file becomes.
CHANNEL_FAMILIES_VIEW = """
CREATE VIEW channel_families AS
WITH RECURSIVE edges(channel_id, reached) AS (
    SELECT 'tg:' || tg_channel_id::text, 'yt:' || yt_channel_id
      FROM affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || yt_channel_id, 'tg:' || tg_channel_id::text
      FROM affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'tg:' || channel_a::text, 'tg:' || channel_b::text
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'tg:' || channel_b::text, 'tg:' || channel_a::text
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || channel_a, 'yt:' || channel_b
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT 'yt:' || channel_b, 'yt:' || channel_a
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
),
reach AS (
    SELECT channel_id, reached FROM edges
    UNION
    SELECT r.channel_id, e.reached
      FROM reach r JOIN edges e ON e.channel_id = r.reached
)
SELECT split_part(channel_id, ':', 1) AS platform,
       substr(channel_id, 4) AS channel_id,
       LEAST(MIN(reached COLLATE "C"), channel_id COLLATE "C") AS family_key
  FROM reach
 GROUP BY channel_id
"""
TG_CHANNEL_FAMILIES_VIEW = """
CREATE OR REPLACE VIEW tg_channel_families AS
SELECT channel_id::bigint AS channel_id,
       MIN(channel_id::bigint) OVER (PARTITION BY family_key) AS family_key
  FROM channel_families WHERE platform = 'tg'
"""
YT_CHANNEL_FAMILIES_VIEW = """
CREATE OR REPLACE VIEW yt_channel_families AS
SELECT channel_id,
       MIN(channel_id COLLATE "C")
           OVER (PARTITION BY family_key) AS family_key
  FROM channel_families WHERE platform = 'yt'
"""

# What the bot may write of an offer: the delivery of each card, the
# channel a review is for, and each decision with its moment —
# `4486245a0bf3`'s list, for three cards. Not the pair and its score; not
# whether a decision was applied, which is the detection pass's; not a
# withdrawal, which a family command's.
BOT_UPDATES = (
    "delivered_at",
    "message_id",
    "attempts",
    "last_error",
    "lost_at",
    "decision",
    "decided_at",
    "review_tg_channel_id",
    "review_tg_delivered_at",
    "review_tg_message_id",
    "review_tg_attempts",
    "review_tg_last_error",
    "review_tg_decision",
    "review_tg_kind",
    "review_tg_reject_reason",
    "review_tg_decided_at",
    "review_yt_channel_id",
    "review_yt_delivered_at",
    "review_yt_message_id",
    "review_yt_attempts",
    "review_yt_last_error",
    "review_yt_decision",
    "review_yt_kind",
    "review_yt_language",
    "review_yt_reject_reason",
    "review_yt_decided_at",
)
# What a card reads of a pair: its channels, the signals that proposed it
# and whether it still awaits review. By column — the table also holds the
# operator's note and the run that measured the pair, which the bot has no
# use for.
BOT_READS = (
    "tg_channel_id",
    "yt_channel_id",
    "score",
    "description_direction",
    "same_handle",
    "same_title",
    "shared_token",
    "shared_token_field",
    "shared_token_shared",
    "shared_token_coverage",
    "shared_token_tg_channels",
    "shared_token_yt_channels",
    "link_posts",
    "link_days",
    "link_share",
    "video_count",
    "video_chat_count",
    "decision",
)

# The two views as they were before, each over its own platform's pairs
# alone: what the downgrade gives back.
FIRST_TELEGRAM_FAMILIES = """
CREATE OR REPLACE VIEW tg_channel_families AS
WITH RECURSIVE linked AS (
    SELECT channel_a AS channel_id, channel_b AS reached
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT channel_b AS channel_id, channel_a AS reached
      FROM tg_affiliation_candidates WHERE decision = 'confirmed'
),
reach AS (
    SELECT channel_id, reached FROM linked
    UNION
    SELECT r.channel_id, l.reached
      FROM reach r JOIN linked l ON l.channel_id = r.reached
)
SELECT channel_id, LEAST(MIN(reached), channel_id) AS family_key
  FROM reach
 GROUP BY channel_id
"""
FIRST_YOUTUBE_FAMILIES = """
CREATE OR REPLACE VIEW yt_channel_families AS
WITH RECURSIVE linked AS (
    SELECT channel_a AS channel_id, channel_b AS reached
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
    UNION
    SELECT channel_b AS channel_id, channel_a AS reached
      FROM yt_affiliation_candidates WHERE decision = 'confirmed'
),
reach AS (
    SELECT channel_id, reached FROM linked
    UNION
    SELECT r.channel_id, l.reached
      FROM reach r JOIN linked l ON l.channel_id = r.reached
)
SELECT channel_id,
       LEAST(MIN(reached COLLATE "C"), channel_id COLLATE "C") AS family_key
  FROM reach
 GROUP BY channel_id
"""


def typed(name: str) -> postgresql.ENUM:
    return postgresql.ENUM(name=name, create_type=False)


def check(table: str, name: str, condition: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))


def _create_runs() -> None:
    integer = sa.Integer()
    weight = sa.Float()
    op.create_table(
        RUNS,
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column(
            "ran_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        # The thresholds, then the weights, each in its signals' order.
        sa.Column("min_token_length", integer, nullable=False),
        sa.Column("max_token_channels", integer, nullable=False),
        sa.Column("min_token_coverage", weight, nullable=False),
        sa.Column("min_link_posts", integer, nullable=False),
        sa.Column("min_link_days", integer, nullable=False),
        sa.Column("min_link_share", weight, nullable=False),
        sa.Column("min_videos", integer, nullable=False),
        sa.Column("weight_description", weight, nullable=False),
        sa.Column("weight_same_handle", weight, nullable=False),
        sa.Column("weight_title", weight, nullable=False),
        sa.Column("weight_token", weight, nullable=False),
        sa.Column("weight_links", weight, nullable=False),
        sa.Column("weight_videos", weight, nullable=False),
        # What the run could see, each platform apart.
        sa.Column("tg_channels", integer, nullable=False),
        sa.Column("tg_with_description", integer, nullable=False),
        sa.Column("yt_channels", integer, nullable=False),
        sa.Column("yt_with_payload", integer, nullable=False),
        sa.Column("yt_with_description", integer, nullable=False),
        sa.Column("posts_linking", integer, nullable=False),
        sa.Column("posts_naming_no_channel", integer, nullable=False),
        sa.Column("refs_outside_inventory", integer, nullable=False),
        sa.Column("videos_read", integer, nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{RUNS}")),
    )


def _create_candidates() -> None:
    moment = sa.DateTime(timezone=True)
    integer = sa.Integer()
    number = sa.Float()
    no_token = "shared_token_field IS NULL"
    op.create_table(
        CANDIDATES,
        # The pair: a channel of each platform, and no order to keep.
        sa.Column(
            "tg_channel_id",
            sa.BigInteger(),
            autoincrement=False,
            nullable=False,
        ),
        sa.Column("yt_channel_id", sa.Text(), nullable=False),
        sa.Column("score", number, nullable=False),
        sa.Column("run_id", sa.BigInteger(), nullable=True),
        # --- evidence, one group per signal; null means it did not fire ---
        sa.Column(
            "description_direction",
            typed("affiliation_description_direction"),
            nullable=True,
        ),
        sa.Column("same_handle", sa.Boolean(), nullable=True),
        sa.Column("same_title", sa.Boolean(), nullable=True),
        sa.Column("shared_token", sa.Text(), nullable=True),
        sa.Column(
            "shared_token_field",
            typed("affiliation_token_field"),
            nullable=True,
        ),
        sa.Column("shared_token_shared", integer, nullable=True),
        sa.Column("shared_token_coverage", number, nullable=True),
        sa.Column("shared_token_tg_channels", integer, nullable=True),
        sa.Column("shared_token_yt_channels", integer, nullable=True),
        sa.Column("link_posts", integer, nullable=True),
        sa.Column("link_days", integer, nullable=True),
        sa.Column("link_share", number, nullable=True),
        sa.Column("video_count", integer, nullable=True),
        sa.Column("video_chat_count", integer, nullable=True),
        # --- the review ---
        sa.Column(
            "decision",
            typed("affiliation_decision"),
            server_default="pending",
            nullable=False,
        ),
        sa.Column(
            "origin",
            typed("affiliation_origin"),
            server_default="signal",
            nullable=False,
        ),
        sa.Column("decided_at", moment, nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column(
            "detected_at",
            moment,
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "tg_channel_id", "yt_channel_id", name=op.f(f"pk_{CANDIDATES}")
        ),
        sa.ForeignKeyConstraint(
            ["tg_channel_id"],
            ["tg_channels.tg_id"],
            name=op.f(f"fk_{CANDIDATES}_tg_channel_id_tg_channels"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["run_id"],
            [f"{RUNS}.id"],
            name=op.f(f"fk_{CANDIDATES}_run_id_{RUNS}"),
            ondelete="SET NULL",
        ),
        # The shape YouTube's ids have, as `yt_channels` checks it: a pair
        # naming a channel the inventory does not hold still names a channel.
        check(
            CANDIDATES, "id_shape", r"yt_channel_id ~ '^UC[0-9A-Za-z_-]{22}$'"
        ),
        # A decision is exactly as timestamped as it is made.
        check(
            CANDIDATES,
            "decided_has_timestamp",
            "(decision = 'pending') = (decided_at IS NULL)",
        ),
        # The two flags are null where their signal did not fire, and true
        # where it did: a pair is never proposed by a name that differs.
        check(
            CANDIDATES,
            "names_are_evidence",
            "same_handle IS NOT FALSE AND same_title IS NOT FALSE",
        ),
        # The token's evidence, as on both candidates tables, with the
        # channels that carry it on each platform apart.
        check(
            CANDIDATES,
            "shared_token_evidence",
            f"({no_token}) = (shared_token_shared IS NULL)"
            f" AND ({no_token}) = (shared_token_coverage IS NULL)"
            f" AND ({no_token} OR shared_token IS NOT NULL)"
            " AND (shared_token_shared IS NULL OR shared_token_shared >= 1)"
            " AND (shared_token_coverage IS NULL"
            " OR (shared_token_coverage > 0 AND shared_token_coverage <= 1))"
            f" AND ({no_token}) = (shared_token_tg_channels IS NULL)"
            f" AND ({no_token}) = (shared_token_yt_channels IS NULL)"
            " AND (shared_token_tg_channels IS NULL"
            " OR shared_token_tg_channels >= 1)"
            " AND (shared_token_yt_channels IS NULL"
            " OR shared_token_yt_channels >= 1)",
        ),
        check(
            CANDIDATES,
            "link_evidence",
            "(link_posts IS NULL) = (link_days IS NULL)"
            " AND (link_posts IS NULL) = (link_share IS NULL)"
            " AND (link_posts IS NULL OR (link_posts >= 1 AND link_days >= 1"
            " AND link_days <= link_posts AND link_share > 0"
            " AND link_share <= 1))",
        ),
        check(
            CANDIDATES,
            "video_evidence",
            "(video_count IS NULL) = (video_chat_count IS NULL)"
            " AND (video_count IS NULL OR (video_count >= 1"
            " AND video_chat_count >= 0 AND video_chat_count <= video_count))",
        ),
    )
    # The ranking is the table's one access path.
    op.create_index(
        f"ix_{CANDIDATES}_score", CANDIDATES, ["score"], unique=False
    )


def _create_offers() -> None:
    moment = sa.DateTime(timezone=True)

    def delivery(prefix: str) -> list[sa.Column[Any]]:
        """A card's delivery: when it was sent, by which message, and the
        attempts and the error while it is not."""
        return [
            sa.Column(f"{prefix}delivered_at", moment, nullable=True),
            sa.Column(f"{prefix}message_id", sa.BigInteger(), nullable=True),
            sa.Column(
                f"{prefix}attempts",
                sa.Integer(),
                server_default="0",
                nullable=False,
            ),
            sa.Column(f"{prefix}last_error", sa.Text(), nullable=True),
        ]

    def application(prefix: str) -> list[sa.Column[Any]]:
        """Whether the detection pass applied a decision, and when."""
        return [
            sa.Column(f"{prefix}applied_at", moment, nullable=True),
            sa.Column(f"{prefix}applied", sa.Boolean(), nullable=True),
        ]

    def review(platform: str, kind: str, reason: str) -> list[sa.Column[Any]]:
        """One platform's review group, under `review_<platform>_`."""
        # A channel's id: a number on Telegram, text on YouTube — the
        # pair's own column's type, which the review names.
        id_type = sa.BigInteger() if platform == "tg" else sa.Text()
        return [
            sa.Column(f"review_{platform}_channel_id", id_type, nullable=True),
            *delivery(f"review_{platform}_"),
            sa.Column(
                f"review_{platform}_decision",
                typed("channel_status"),
                nullable=True,
            ),
            sa.Column(f"review_{platform}_kind", typed(kind), nullable=True),
            *(
                [
                    sa.Column(
                        f"review_{platform}_language",
                        typed("yt_lang"),
                        nullable=True,
                    )
                ]
                if platform == "yt"
                else []
            ),
            sa.Column(
                f"review_{platform}_reject_reason",
                typed(reason),
                nullable=True,
            ),
            sa.Column(f"review_{platform}_decided_at", moment, nullable=True),
            *application(f"review_{platform}_"),
        ]

    def review_checks(platform: str) -> list[sa.CheckConstraint]:
        """The review's checks, each named for its group."""
        p = f"review_{platform}_"
        seed = f"coalesce({p}decision = 'seed', false)"
        choice = [f"{seed} = ({p}kind IS NOT NULL)"]
        if platform == "yt":
            choice.append(f"{seed} = ({p}language IS NOT NULL)")
        choice.append(
            f"coalesce({p}decision = 'rejected', false)"
            f" = ({p}reject_reason IS NOT NULL)"
        )
        return [
            check(
                OFFERS,
                f"{p}is_a_review",
                f"{p}decision IS NULL OR {p}decision <> 'candidate'",
            ),
            # `coalesce`, or a review with no decision would pass holding
            # a kind: a comparison with NULL is NULL, which a check accepts.
            check(OFFERS, f"{p}has_its_choice", " AND ".join(choice)),
            check(
                OFFERS,
                f"{p}decided_when_decided",
                f"({p}decision IS NULL) = ({p}decided_at IS NULL)"
                f" AND ({p}decision IS NULL OR {p}channel_id IS NOT NULL)",
            ),
            check(
                OFFERS,
                f"{p}applied_after_decided",
                f"({p}applied_at IS NULL) = ({p}applied IS NULL)"
                f" AND ({p}applied_at IS NULL OR {p}decided_at IS NOT NULL)",
            ),
            check(
                OFFERS,
                f"{p}card_sent_when_delivered",
                f"{p}message_id IS NULL OR {p}delivered_at IS NOT NULL",
            ),
            check(
                OFFERS,
                f"{p}after_confirmation",
                f"{p}channel_id IS NULL OR decision = 'confirmed'",
            ),
            check(
                OFFERS,
                f"{p}names_the_pair",
                f"{p}channel_id IS NULL OR {p}channel_id = {platform}_channel_id",
            ),
        ]

    op.create_table(
        OFFERS,
        # The pair.
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("tg_channel_id", sa.BigInteger(), nullable=False),
        sa.Column("yt_channel_id", sa.Text(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        # The pair's card, and its decision.
        sa.Column(
            "raised_at",
            moment,
            server_default=sa.text("now()"),
            nullable=False,
        ),
        *delivery(""),
        # A card the bot can no longer edit, and an offer a family command
        # took back.
        sa.Column("lost_at", moment, nullable=True),
        sa.Column("withdrawn_at", moment, nullable=True),
        sa.Column("decision", typed("affiliation_decision"), nullable=True),
        sa.Column("decided_at", moment, nullable=True),
        *application(""),
        # The candidate's card, and its decision: one group per platform.
        *review("tg", "tg_channel_kind", "tg_reject_reason"),
        *review("yt", "yt_channel_kind", "yt_reject_reason"),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{OFFERS}")),
        sa.ForeignKeyConstraint(
            ["tg_channel_id"],
            ["tg_channels.tg_id"],
            name=op.f(f"fk_{OFFERS}_tg_channel_id_tg_channels"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["review_tg_channel_id"],
            ["tg_channels.tg_id"],
            name=op.f(f"fk_{OFFERS}_review_tg_channel_id_tg_channels"),
            ondelete="CASCADE",
        ),
        # The pair's YouTube side has no foreign key, for the candidates
        # table's reason; its shape is still a channel's.
        check(OFFERS, "id_shape", r"yt_channel_id ~ '^UC[0-9A-Za-z_-]{22}$'"),
        check(
            OFFERS,
            "decided_when_decided",
            "(decision IS NULL) = (decided_at IS NULL)",
        ),
        check(
            OFFERS,
            "applied_after_decided",
            "(applied_at IS NULL) = (applied IS NULL)"
            " AND (applied_at IS NULL OR decided_at IS NOT NULL)",
        ),
        # One review at most, and each group started by naming its
        # channel: nothing of a review is written for no channel.
        check(
            OFFERS,
            "one_review",
            "review_tg_channel_id IS NULL OR review_yt_channel_id IS NULL",
        ),
        check(
            OFFERS,
            "review_started_by_its_channel",
            "(review_tg_channel_id IS NOT NULL"
            " OR review_tg_delivered_at IS NULL)"
            " AND (review_yt_channel_id IS NOT NULL"
            " OR review_yt_delivered_at IS NULL)",
        ),
        check(
            OFFERS,
            "card_sent_when_delivered",
            "message_id IS NULL OR delivered_at IS NOT NULL",
        ),
        *review_checks("tg"),
        *review_checks("yt"),
    )
    # What the bot asks on every poll, and the detection pass on every
    # run; the unique one holds a pair to one live offer.
    op.create_index(
        f"ix_{OFFERS}_undelivered",
        OFFERS,
        ["score"],
        unique=False,
        postgresql_where=sa.text(f"delivered_at IS NULL AND {LIVE}"),
    )
    op.create_index(
        f"ix_{OFFERS}_unapplied",
        OFFERS,
        ["decided_at"],
        unique=False,
        postgresql_where=sa.text(
            "decided_at IS NOT NULL AND applied_at IS NULL"
        ),
    )
    for platform in ("tg", "yt"):
        p = f"review_{platform}_"
        op.create_index(
            f"ix_{OFFERS}_{p}undelivered",
            OFFERS,
            [f"{p}channel_id"],
            unique=False,
            postgresql_where=sa.text(
                f"{p}channel_id IS NOT NULL AND {p}delivered_at IS NULL"
            ),
        )
        op.create_index(
            f"ix_{OFFERS}_{p}unapplied",
            OFFERS,
            [f"{p}decided_at"],
            unique=False,
            postgresql_where=sa.text(
                f"{p}decided_at IS NOT NULL AND {p}applied_at IS NULL"
            ),
        )
    op.create_index(
        f"uq_{OFFERS}_pair",
        OFFERS,
        ["tg_channel_id", "yt_channel_id"],
        unique=True,
        postgresql_where=sa.text(LIVE),
    )


def upgrade() -> None:
    """Upgrade schema."""
    # Committed before the rest, as `029cdddf15c6` adds its kinds: Postgres
    # refuses to let a transaction use a value it added itself.
    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE yt_discovery_source ADD VALUE IF NOT EXISTS 'affiliation'"
        )
    for name, values in ENUMS:
        postgresql.ENUM(*values, name=name).create(
            op.get_bind(), checkfirst=True
        )
    _create_runs()
    _create_candidates()
    _create_offers()

    # One family over both platforms; the two views become its projections.
    op.execute(CHANNEL_FAMILIES_VIEW)
    op.execute(TG_CHANNEL_FAMILIES_VIEW)
    op.execute(YT_CHANNEL_FAMILIES_VIEW)

    op.execute(f"GRANT SELECT ON {OFFERS} TO {BOT}")
    op.execute(f"GRANT UPDATE ({', '.join(BOT_UPDATES)}) ON {OFFERS} TO {BOT}")
    op.execute(
        f"GRANT SELECT ({', '.join(BOT_READS)}) ON {CANDIDATES} TO {BOT}"
    )
    op.execute(f"GRANT SELECT ON {FAMILIES_VIEW} TO {BOT}")


def downgrade() -> None:
    """Downgrade schema.

    The grants on the three tables go with them, and the one family
    view's with the view.
    """
    # The projections first: they read the view that goes next.
    op.execute(FIRST_TELEGRAM_FAMILIES)
    op.execute(FIRST_YOUTUBE_FAMILIES)
    op.execute(f"DROP VIEW {FAMILIES_VIEW}")
    for index in OFFER_INDEXES:
        op.drop_index(
            f"{'uq' if index == 'pair' else 'ix'}_{OFFERS}_{index}",
            table_name=OFFERS,
        )
    op.drop_table(OFFERS)
    op.drop_index(f"ix_{CANDIDATES}_score", table_name=CANDIDATES)
    op.drop_table(CANDIDATES)
    op.drop_table(RUNS)
    # A record a confirmation created is kept, under a value the release
    # before this one holds. The value itself stays in the type.
    op.execute(
        "UPDATE yt_channels SET discovered_via = 'manual'"
        " WHERE discovered_via = 'affiliation'"
    )
    for name, _values in ENUMS:
        postgresql.ENUM(name=name).drop(op.get_bind(), checkfirst=True)
