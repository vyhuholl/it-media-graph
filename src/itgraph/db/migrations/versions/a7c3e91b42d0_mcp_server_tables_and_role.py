"""mcp server tables and role

Revision ID: a7c3e91b42d0
Revises: 5e511321daeb
Create Date: 2026-12-22 05:25:00.000000

Adds ``mcp_tokens`` (SHA-256 hashes of per-subscriber Bearer tokens, one
active row per subscriber via partial unique index) and ``mcp_usage_days``
(daily Moscow-time aggregate call and refusal counters; never query text
or raw tokens). Neither table carries a foreign key to ``bot_subscribers``
(same convention as ``yt_radar_deliveries``), so restore neutralisation
clears each independently.

Creates least-privilege role ``itgraph_mcp`` (``NOLOGIN``; no password in
migration) with read-only access strictly to public analytics tables,
``channel_families`` views (never ``*_affiliation_candidates``), safe
columns on ``tg_channels``, ``yt_channels``, ``yt_raw_videos``, and
``bot_subscribers`` (no ``chat_id``, no ``username``), plus minimal
writes on ``mcp_tokens.last_used_at`` and ``mcp_usage_days``.

Also grants ``itgraph_bot`` token issuance/rotation and read-only daily
call counts, and ``itgraph_metrics`` aggregate MCP columns via
``mcp_active_token_states`` (no access to ``bot_subscribers``,
``mcp_tokens.subscriber``, or ``mcp_tokens.token_hash``).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7c3e91b42d0"
down_revision: str | Sequence[str] | None = "5e511321daeb"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MCP_ROLE = "itgraph_mcp"
BOT_ROLE = "itgraph_bot"
METRICS_ROLE = "itgraph_metrics"

MCP_TOKENS = "mcp_tokens"
MCP_USAGE = "mcp_usage_days"
MCP_ACTIVE_VIEW = "mcp_active_token_states"

# Whole-table SELECTs safe for itgraph_mcp. Never include
# *_affiliation_candidates, *_offers, bot_search_trials, bot_known_chats,
# bot_daily_summaries, yt_quota_*, or tg_pending_*.
MCP_SELECT_TABLES = (
    "tg_raw_messages",
    "tg_post_embeddings",
    "tg_message_metrics",
    "tg_comment_threads",
    "tg_raw_comments",
    "tg_edges",
    "tg_alerts",
    "tg_baseline_runs",
    "tg_channel_baselines",
    "tg_metric_baselines",
    "tg_weekly_lists",
    "tg_weekly_entries",
    "yt_raw_channels",
    "yt_raw_channel_links",
    "yt_video_embeddings",
    "yt_raw_subtitles",
    "yt_subtitle_embeddings",
    "yt_subtitle_chunk_embeddings",
    "yt_video_summaries",
    "yt_comment_reads",
    "yt_raw_comment_threads",
    "yt_raw_video_stats",
    "yt_alerts",
    "yt_baseline_runs",
    "yt_channel_baselines",
    "yt_metric_baselines",
    "yt_radar_candidates",
    "yt_weekly_lists",
    "yt_weekly_entries",
    "channel_families",
    "tg_channel_families",
    "yt_channel_families",
)

# Column-level SELECTs excluding provenance/curation notes and PII.
MCP_SELECT_COLUMNS: dict[str, tuple[str, ...]] = {
    "bot_subscribers": ("subscriber", "expires_at", "revoked_at"),
    "tg_channels": (
        "tg_id",
        "username",
        "title",
        "is_chat",
        "status",
        "kind",
        "lang",
        "linked_to",
    ),
    "yt_channels": ("channel_id", "status", "kind", "lang", "gone_at"),
    "yt_raw_videos": ("video_id", "channel_id", "payload", "fetched_at"),
}


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        MCP_TOKENS,
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("subscriber", sa.Text(), nullable=False),
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{MCP_TOKENS}")),
        sa.UniqueConstraint(
            "token_hash", name=op.f(f"uq_{MCP_TOKENS}_token_hash")
        ),
    )
    op.create_index(
        "uq_mcp_tokens_active_subscriber",
        MCP_TOKENS,
        ["subscriber"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        MCP_USAGE,
        sa.Column("subscriber", sa.Text(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column(
            "vector_calls",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "transcript_calls",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "read_calls",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "vector_refusals",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "transcript_refusals",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "read_refusals",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "busy_refusals",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint(
            "subscriber", "day", name=op.f(f"pk_{MCP_USAGE}")
        ),
    )

    # Create role NOLOGIN; Ansible sets the password out of band.
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_roles WHERE rolname = '{MCP_ROLE}'
            ) THEN
                CREATE ROLE {MCP_ROLE} NOLOGIN;
            END IF;
        END
        $$;
        """
    )
    op.execute(
        f"""
        DO $$
        BEGIN
            EXECUTE format(
                'GRANT CONNECT ON DATABASE %I TO {MCP_ROLE}',
                current_database()
            );
        END
        $$;
        """
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {MCP_ROLE}")

    for table in MCP_SELECT_TABLES:
        op.execute(f"GRANT SELECT ON {table} TO {MCP_ROLE}")
    for table, cols in MCP_SELECT_COLUMNS.items():
        op.execute(
            f"GRANT SELECT ({', '.join(cols)}) ON {table} TO {MCP_ROLE}"
        )

    op.execute(f"GRANT SELECT ON {MCP_TOKENS} TO {MCP_ROLE}")
    op.execute(f"GRANT UPDATE (last_used_at) ON {MCP_TOKENS} TO {MCP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {MCP_USAGE} TO {MCP_ROLE}")

    # Bot issues/rotates tokens and displays today's usage without writes.
    op.execute(f"GRANT SELECT, INSERT ON {MCP_TOKENS} TO {BOT_ROLE}")
    op.execute(f"GRANT UPDATE (revoked_at) ON {MCP_TOKENS} TO {BOT_ROLE}")
    op.execute(f"GRANT USAGE ON SEQUENCE {MCP_TOKENS}_id_seq TO {BOT_ROLE}")
    op.execute(
        "GRANT SELECT (subscriber, day, vector_calls, transcript_calls, "
        f"read_calls) ON {MCP_USAGE} TO {BOT_ROLE}"
    )

    # Metrics reads aggregate MCP state only — never bot_subscribers,
    # mcp_tokens.subscriber, or mcp_tokens.token_hash.
    op.execute(
        f"""
        CREATE VIEW {MCP_ACTIVE_VIEW} AS
        SELECT t.revoked_at AS token_revoked_at,
               s.revoked_at AS subscriber_revoked_at,
               s.expires_at AS subscriber_expires_at
          FROM {MCP_TOKENS} t
          JOIN bot_subscribers s ON s.subscriber = t.subscriber
        """
    )
    op.execute(f"GRANT SELECT ON {MCP_ACTIVE_VIEW} TO {METRICS_ROLE}")
    op.execute(
        f"GRANT SELECT (last_used_at) ON {MCP_TOKENS} TO {METRICS_ROLE}"
    )
    op.execute(f"GRANT SELECT ON {MCP_USAGE} TO {METRICS_ROLE}")


def downgrade() -> None:
    """Downgrade schema."""
    op.execute(f"REVOKE SELECT ON {MCP_USAGE} FROM {METRICS_ROLE}")
    op.execute(
        f"REVOKE SELECT (last_used_at) ON {MCP_TOKENS} FROM {METRICS_ROLE}"
    )
    op.execute(f"REVOKE SELECT ON {MCP_ACTIVE_VIEW} FROM {METRICS_ROLE}")
    op.execute(f"DROP VIEW IF EXISTS {MCP_ACTIVE_VIEW}")
    op.execute(
        "REVOKE SELECT (subscriber, day, vector_calls, transcript_calls, "
        f"read_calls) ON {MCP_USAGE} FROM {BOT_ROLE}"
    )
    op.execute(f"REVOKE USAGE ON SEQUENCE {MCP_TOKENS}_id_seq FROM {BOT_ROLE}")
    op.execute(f"REVOKE UPDATE (revoked_at) ON {MCP_TOKENS} FROM {BOT_ROLE}")
    op.execute(f"REVOKE SELECT, INSERT ON {MCP_TOKENS} FROM {BOT_ROLE}")

    op.execute(f"REVOKE SELECT, INSERT, UPDATE ON {MCP_USAGE} FROM {MCP_ROLE}")
    op.execute(f"REVOKE UPDATE (last_used_at) ON {MCP_TOKENS} FROM {MCP_ROLE}")
    op.execute(f"REVOKE SELECT ON {MCP_TOKENS} FROM {MCP_ROLE}")
    for table, cols in MCP_SELECT_COLUMNS.items():
        op.execute(
            f"REVOKE SELECT ({', '.join(cols)}) ON {table} FROM {MCP_ROLE}"
        )
    for table in MCP_SELECT_TABLES:
        op.execute(f"REVOKE SELECT ON {table} FROM {MCP_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {MCP_ROLE}")
    op.execute(
        f"""
        DO $$
        BEGIN
            EXECUTE format(
                'REVOKE CONNECT ON DATABASE %I FROM {MCP_ROLE}',
                current_database()
            );
        END
        $$;
        """
    )
    op.execute(
        f"""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{MCP_ROLE}')
               AND NOT EXISTS (
                   SELECT 1
                     FROM pg_shdepend d
                     JOIN pg_roles r ON r.oid = d.refobjid
                    WHERE r.rolname = '{MCP_ROLE}'
               ) THEN
                DROP ROLE {MCP_ROLE};
            END IF;
        END
        $$;
        """
    )

    op.drop_table(MCP_USAGE)
    op.drop_index("uq_mcp_tokens_active_subscriber", table_name=MCP_TOKENS)
    op.drop_table(MCP_TOKENS)
