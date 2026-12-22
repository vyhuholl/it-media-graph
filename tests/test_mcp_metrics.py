"""Durable MCP Prometheus series served by ``itgraph-metrics``."""

from datetime import UTC, datetime, timedelta

from itgraph.db.mcp import msk_day
from itgraph.db.models import BotSubscriber, McpToken, McpUsageDay
from itgraph.db.session import Database
from itgraph.metrics.series import read_families, render

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
SUB_ACTIVE = "fake-metrics-sub-active"
SUB_EXPIRED = "fake-metrics-sub-expired"
FAKE_HASH_1 = "fake-metrics-token-hash-one"
FAKE_HASH_2 = "fake-metrics-token-hash-two"


async def test_mcp_series_reflect_current_msk_day_and_hide_sensitive_fields(
    database: Database,
) -> None:
    today = msk_day(NOW)
    yesterday = today - timedelta(days=1)
    async with database.session() as session:
        session.add_all(
            [
                BotSubscriber(
                    subscriber=SUB_ACTIVE, chat_id=910001, added_at=NOW
                ),
                BotSubscriber(
                    subscriber=SUB_EXPIRED,
                    chat_id=910002,
                    added_at=NOW,
                    expires_at=NOW - timedelta(hours=1),
                ),
                McpToken(
                    subscriber=SUB_ACTIVE,
                    token_hash=FAKE_HASH_1,
                    created_at=NOW - timedelta(days=1),
                    last_used_at=NOW - timedelta(minutes=5),
                ),
                McpToken(
                    subscriber=SUB_EXPIRED,
                    token_hash=FAKE_HASH_2,
                    created_at=NOW - timedelta(days=2),
                    last_used_at=NOW - timedelta(hours=2),
                ),
                McpUsageDay(
                    subscriber=SUB_ACTIVE,
                    day=today,
                    vector_calls=7,
                    transcript_calls=3,
                    read_calls=19,
                    vector_refusals=2,
                    transcript_refusals=0,
                    read_refusals=1,
                    busy_refusals=4,
                    updated_at=NOW,
                ),
                McpUsageDay(
                    subscriber=SUB_ACTIVE,
                    day=yesterday,
                    vector_calls=99,
                    updated_at=NOW - timedelta(days=1),
                ),
            ]
        )

    async with database.session() as session:
        body = render(await read_families(session, now=NOW))

    assert "itgraph_mcp_active_tokens 1.0" in body
    assert 'itgraph_mcp_calls_today{bucket="vector"} 7.0' in body
    assert 'itgraph_mcp_calls_today{bucket="transcript"} 3.0' in body
    assert 'itgraph_mcp_calls_today{bucket="read"} 19.0' in body
    assert 'itgraph_mcp_quota_refusals_today{bucket="vector"} 2.0' in body
    assert 'itgraph_mcp_quota_refusals_today{bucket="transcript"} 0.0' in body
    assert 'itgraph_mcp_quota_refusals_today{bucket="read"} 1.0' in body
    assert "itgraph_mcp_busy_refusals_today 4.0" in body
    expected_ts = (NOW - timedelta(minutes=5)).timestamp()
    assert f"itgraph_mcp_last_call_timestamp_seconds {expected_ts}" in body

    for secret in (
        FAKE_HASH_1,
        FAKE_HASH_2,
        SUB_ACTIVE,
        SUB_EXPIRED,
        "910001",
        "910002",
    ):
        assert secret not in body
