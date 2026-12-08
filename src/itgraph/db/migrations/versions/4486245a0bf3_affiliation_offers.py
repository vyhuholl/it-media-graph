"""affiliation offers

Revision ID: 4486245a0bf3
Revises: c7d38e697506
Create Date: 2026-12-08 01:39:32.319507

A pair of channels that may be one family, offered in the bot as a card
with «Да» and «Нет», and what came of it. `tg_affiliation_offers` and
`yt_affiliation_offers`, one row per pair ever raised.

**Why a table of its own.** The rising offers' shape (`c060371f685d`,
`fe648a4ec45e`), carried over for the same reason: the bot's token may end
up on a machine the operator does not own, and a decision pressed there
must not be a column of `*_affiliation_candidates` — that table's
`decision` is what makes a family, and a leaked token could then confirm
families in the hand-reviewed inventory. A table of its own makes the
grant the boundary: the bot records the decision on its own row, and the
detection pass writes it into the inventory, as it does a rising offer's.

**The row.** The pair with its score when raised, which is the order the
cards go in; the card's delivery, with the id of the message that carried
it — a card is edited after it is sent, when it loses its question; the
decision pressed, with its moment, and whether the detection pass could
apply it. And on the same row the review of a `candidate` of a confirmed
pair: the card the «Да» sends, its delivery, and the decision taken on
it with its application. One review at most belongs to a pair — a shown
pair holds at most one channel that is not a seed — so it has no table
of its own.

**The checks** fail closed, as the rising offers' do: a decision is
timestamped exactly when it is made, and each of the two; a message id
only on a sent card, and each of the two; a review only on a confirmed
pair, and only for one of its channels; a seed with its kind (and on
YouTube its language), a rejection with its reason. The pair is stored
ordered, as the candidates table stores it. One live offer per pair, by a
partial unique index: a withdrawn decision withdraws its offer — the row
stays as a record and stops counting — and the pair is raised again.

No username, no title and nobody who pressed: the bot reads the channels
at sending.

**The grants.** The bot reads both tables and writes only what is its own:
each card's delivery, the channel a review is for, and each decision with
its moment — the rising offers' list, twice, and on YouTube a language,
as `itgraph yt mark` records one. To draw and check a card it also reads
each pair's channels, signals and decision, by column — the operator's
note and the run that measured the pair stay outside the grant — and
YouTube's families view, which it lacked. The channels' identity and
review, YouTube's channel payloads and Telegram's families view were the
bot's already (`c5a30b71e8d4`, `9bd22bfcc8b8`). It still writes no family
and no review: a candidate's `decision` is outside everything granted.
The reader takes the two tables through its default privileges. The
restore closes what would act on the copy (`files/neutralise.sql`).

**The enum.** `yt_command` gains `offer-families`: the unattended
detection's call that buys the payloads of the channels its pairs name,
so their cards are titled. A value of its own, for the reason
`24a189012c7b` gives — a journal row says what spent the unit. Added in
an autocommit block, committed before the rest, as `029cdddf15c6` adds
its kinds: nothing in this revision uses the value.

**The downgrade** drops the two tables and, with them, their grants, and
takes back the rest. The enum's value stays: Postgres has no `DROP VALUE`,
and an unused one strands nothing.
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "4486245a0bf3"
down_revision: str | Sequence[str] | None = "c7d38e697506"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("tg_affiliation_offers", "yt_affiliation_offers")
BOT = "itgraph_bot"
# A live offer: not withdrawn.
LIVE = "withdrawn_at IS NULL"
INDEXES = (
    "undelivered",
    "unapplied",
    "review_undelivered",
    "review_unapplied",
    "pair",
)

# What the bot may write of an offer: the delivery of each card, the
# channel a review is for, and each decision with its moment. Not the
# pair and its score; not whether a decision was applied, which is the
# detection pass's; not a withdrawal, which is a family command's.
BOT_UPDATES = (
    "delivered_at",
    "message_id",
    "attempts",
    "last_error",
    "lost_at",
    "review_channel_id",
    "review_delivered_at",
    "review_message_id",
    "review_attempts",
    "review_last_error",
    "decision",
    "decided_at",
    "review_decision",
    "review_kind",
    "review_reject_reason",
    "review_decided_at",
)
# YouTube's review of a seed carries a language, as `itgraph yt mark`
# records one.
YT_ONLY_UPDATES = ("review_language",)

# What a card reads of a pair: its channels, the signals that proposed it
# and whether it still awaits review. By column — the table also holds the
# operator's note and the run that measured the pair, which the bot has no
# use for.
BOT_READS = {
    "tg_affiliation_candidates": (
        "channel_a",
        "channel_b",
        "score",
        "about_direction",
        "shared_token",
        "shared_token_channels",
        "handle_token",
        "handle_token_channels",
        "out_share",
        "out_share_edges",
        "out_share_src",
        "edges_a_to_b",
        "edges_b_to_a",
        "decision",
    ),
    "yt_affiliation_candidates": (
        "channel_a",
        "channel_b",
        "score",
        "ref_direction",
        "shared_token",
        "shared_token_channels",
        "corroborated_token",
        "corroborated_token_channels",
        "decision",
    ),
}
# Whether two channels are already one family, read before a card goes and
# before one is retired. Telegram's view was the bot's from its role's
# revision; YouTube's was nobody's but the owner's.
YT_FAMILIES_VIEW = "yt_channel_families"


def _create_offers(
    table: str,
    channels: tuple[str, str],
    # A channel's id: a number on Telegram, text on YouTube.
    id_type: sa.types.TypeEngine[Any],
    *,
    decision: str,
    kind: str,
    reason: str,
    # YouTube's review of a seed carries a language; Telegram's does not.
    language: str | None = None,
    # How the pair's order is compared: by bytes on YouTube, whose ids are
    # text (`f6308589c4d1`).
    ordered: str = "channel_a < channel_b",
) -> None:
    """One platform's offers, with their checks and their indexes."""
    channel_table, channel_id = channels

    def typed(name: str) -> postgresql.ENUM:
        return postgresql.ENUM(name=name, create_type=False)

    moment = sa.DateTime(timezone=True)
    seed = "coalesce(review_decision = 'seed', false)"
    review_choice = [f"{seed} = (review_kind IS NOT NULL)"]
    if language is not None:
        review_choice.append(f"{seed} = (review_language IS NOT NULL)")
    review_choice.append(
        "coalesce(review_decision = 'rejected', false)"
        " = (review_reject_reason IS NOT NULL)"
    )

    def check(name: str, condition: str) -> sa.CheckConstraint:
        return sa.CheckConstraint(condition, name=op.f(f"ck_{table}_{name}"))

    def foreign_key(column: str) -> sa.ForeignKeyConstraint:
        return sa.ForeignKeyConstraint(
            [column],
            [f"{channel_table}.{channel_id}"],
            name=op.f(f"fk_{table}_{column}_{channel_table}"),
            ondelete="CASCADE",
        )

    op.create_table(
        table,
        # The pair.
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("channel_a", id_type, nullable=False),
        sa.Column("channel_b", id_type, nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        # The card.
        sa.Column(
            "raised_at",
            moment,
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("delivered_at", moment, nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "attempts", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("lost_at", moment, nullable=True),
        sa.Column("withdrawn_at", moment, nullable=True),
        # The pair's decision.
        sa.Column("decision", typed(decision), nullable=True),
        sa.Column("decided_at", moment, nullable=True),
        sa.Column("applied_at", moment, nullable=True),
        sa.Column("applied", sa.Boolean(), nullable=True),
        # The candidate's card, and its decision.
        sa.Column("review_channel_id", id_type, nullable=True),
        sa.Column("review_delivered_at", moment, nullable=True),
        sa.Column("review_message_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "review_attempts", sa.Integer(), server_default="0", nullable=False
        ),
        sa.Column("review_last_error", sa.Text(), nullable=True),
        sa.Column("review_decision", typed("channel_status"), nullable=True),
        sa.Column("review_kind", typed(kind), nullable=True),
        *(
            [sa.Column("review_language", typed(language), nullable=True)]
            if language is not None
            else []
        ),
        sa.Column("review_reject_reason", typed(reason), nullable=True),
        sa.Column("review_decided_at", moment, nullable=True),
        sa.Column("review_applied_at", moment, nullable=True),
        sa.Column("review_applied", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
        foreign_key("channel_a"),
        foreign_key("channel_b"),
        foreign_key("review_channel_id"),
        check("pair_is_ordered", ordered),
        check(
            "decided_when_decided", "(decision IS NULL) = (decided_at IS NULL)"
        ),
        check(
            "applied_after_decided",
            "(applied_at IS NULL) = (applied IS NULL)"
            " AND (applied_at IS NULL OR decided_at IS NOT NULL)",
        ),
        check(
            "review_is_a_review",
            "review_decision IS NULL OR review_decision <> 'candidate'",
        ),
        # `coalesce`, or a review with no decision would pass holding a
        # kind: a comparison with NULL is NULL, which a check accepts.
        check("review_has_its_choice", " AND ".join(review_choice)),
        check(
            "review_decided_when_decided",
            "(review_decision IS NULL) = (review_decided_at IS NULL)"
            " AND (review_decision IS NULL OR review_channel_id IS NOT NULL)",
        ),
        check(
            "review_applied_after_decided",
            "(review_applied_at IS NULL) = (review_applied IS NULL)"
            " AND (review_applied_at IS NULL OR review_decided_at IS NOT NULL)",
        ),
        check(
            "card_sent_when_delivered",
            "message_id IS NULL OR delivered_at IS NOT NULL",
        ),
        check(
            "review_card_sent_when_delivered",
            "review_message_id IS NULL OR review_delivered_at IS NOT NULL",
        ),
        check(
            "review_after_confirmation",
            "review_channel_id IS NULL OR decision = 'confirmed'",
        ),
        check(
            "review_names_the_pair",
            "review_channel_id IS NULL"
            " OR review_channel_id IN (channel_a, channel_b)",
        ),
    )
    # What the bot asks on every poll, and the detection pass on every
    # run; the unique one holds a pair to one live offer.
    op.create_index(
        f"ix_{table}_undelivered",
        table,
        ["score"],
        unique=False,
        postgresql_where=sa.text(f"delivered_at IS NULL AND {LIVE}"),
    )
    op.create_index(
        f"ix_{table}_unapplied",
        table,
        ["decided_at"],
        unique=False,
        postgresql_where=sa.text(
            "decided_at IS NOT NULL AND applied_at IS NULL"
        ),
    )
    op.create_index(
        f"ix_{table}_review_undelivered",
        table,
        ["review_channel_id"],
        unique=False,
        postgresql_where=sa.text(
            "review_channel_id IS NOT NULL AND review_delivered_at IS NULL"
        ),
    )
    op.create_index(
        f"ix_{table}_review_unapplied",
        table,
        ["review_decided_at"],
        unique=False,
        postgresql_where=sa.text(
            "review_decided_at IS NOT NULL AND review_applied_at IS NULL"
        ),
    )
    op.create_index(
        f"uq_{table}_pair",
        table,
        ["channel_a", "channel_b"],
        unique=True,
        postgresql_where=sa.text(LIVE),
    )


def upgrade() -> None:
    """Upgrade schema."""
    # Committed before the rest, as `029cdddf15c6` adds its kinds: Postgres
    # refuses to let a transaction use a value it added itself.
    with op.get_context().autocommit_block():
        op.execute(
            "ALTER TYPE yt_command ADD VALUE IF NOT EXISTS 'offer-families'"
        )
    _create_offers(
        "tg_affiliation_offers",
        ("tg_channels", "tg_id"),
        sa.BigInteger(),
        decision="tg_affiliation_decision",
        kind="tg_channel_kind",
        reason="tg_reject_reason",
    )
    _create_offers(
        "yt_affiliation_offers",
        ("yt_channels", "channel_id"),
        sa.Text(),
        decision="yt_affiliation_decision",
        kind="yt_channel_kind",
        reason="yt_reject_reason",
        language="yt_lang",
        ordered='(channel_a COLLATE "C") < (channel_b COLLATE "C")',
    )

    telegram, youtube = TABLES
    for table in TABLES:
        op.execute(f"GRANT SELECT ON {table} TO {BOT}")
    op.execute(
        f"GRANT UPDATE ({', '.join(BOT_UPDATES)}) ON {telegram} TO {BOT}"
    )
    op.execute(
        "GRANT UPDATE ("
        f"{', '.join((*BOT_UPDATES, *YT_ONLY_UPDATES))}) ON {youtube} TO {BOT}"
    )
    for table, columns in BOT_READS.items():
        op.execute(f"GRANT SELECT ({', '.join(columns)}) ON {table} TO {BOT}")
    op.execute(f"GRANT SELECT ON {YT_FAMILIES_VIEW} TO {BOT}")


def downgrade() -> None:
    """Downgrade schema.

    The grants on the two tables go with them; the rest is taken back.
    """
    op.execute(f"REVOKE SELECT ON {YT_FAMILIES_VIEW} FROM {BOT}")
    for table, columns in BOT_READS.items():
        op.execute(
            f"REVOKE SELECT ({', '.join(columns)}) ON {table} FROM {BOT}"
        )
    for table in TABLES:
        for index in INDEXES:
            op.drop_index(
                f"{'uq' if index == 'pair' else 'ix'}_{table}_{index}",
                table_name=table,
            )
    for table in TABLES:
        op.drop_table(table)
