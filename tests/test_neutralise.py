"""What a restored copy may hold, on seeded rows of every shape.

`neutralise.sql` and `readback.sql` run here as the restore runs them, as whole
scripts over one connection. An empty table proves nothing, so every statement
has rows to act on, and each removed in turn must fail the read-back.

People in payloads are cleared by the schema's revision, which a restore runs
before neutralising; `clear_people` stands in for it here, with that revision's
own statements. The read-back looks for people by type, so a person at a path no
statement ever named fails it too.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from roleharness import ANSIBLE_DIR
from sqlalchemy.engine import make_url
from tg_people_cases import ALL, CASES, ONE_OF_EACH, Case, newest_rule

from itgraph.db.models import Base
from itgraph.db.session import Database
from itgraph.derive.affiliation_offers import ApplySummary, apply_cross
from itgraph.yt.comments import AUTHOR_FIELDS, strip_authors

FILES = ANSIBLE_DIR / "itgraph" / "files"
NEUTRALISE = (FILES / "neutralise.sql").read_text()
READBACK = (FILES / "readback.sql").read_text()
FIXTURE: dict[str, Any] = json.loads(
    (
        Path(__file__).parent / "fixtures" / "yt_comment_threads.json"
    ).read_text()
)

NOW = datetime(2026, 11, 6, 9, 0, tzinfo=UTC)
SEED_FROM_SUBSCRIPTIONS = 1
REJECTED_FROM_SUBSCRIPTIONS = 2
CANDIDATE_FROM_SUBSCRIPTIONS = 3
MANUAL_SEED = 4
FAKE_USER = 777000111
FAKE_YT = "UCfake" + "0" * 18
FAKE_YT_OTHER = "UCfake" + "1" * 18
# A YouTube channel the inventory does not hold: nothing makes its record
# but a confirmed pair's.
FAKE_YT_OUTSIDE = "UCfake" + "2" * 18
FAKE_VIDEO = "fakeVid0001"


RULE = newest_rule()


def statements() -> list[str]:
    """The script's statements, without comments or the transaction's ends."""
    body = re.sub(r"^--.*$", "", NEUTRALISE, flags=re.MULTILINE)
    parts = [part.strip() for part in body.split(";")]
    return [p for p in parts if p and p not in ("BEGIN", "COMMIT")]


async def connect(database_url: str) -> Any:
    url = make_url(database_url)
    return await asyncpg.connect(
        host=url.host,
        port=url.port,
        user=url.username,
        password=url.password,
        database=url.database,
    )


async def seed(connection: Any) -> None:
    await connection.execute(
        """
        INSERT INTO tg_channels (tg_id, username, status, discovered_via, kind,
                              kind_note, reject_reason, reject_note)
        VALUES
          (1, 'fake_seed_mine', 'seed', 'own_subscriptions', 'personal',
           'a fake note', NULL, NULL),
          (2, 'fake_rejected_mine', 'rejected', 'own_subscriptions', NULL,
           NULL, 'not_it', 'a fake reason'),
          (3, 'fake_candidate_mine', 'candidate', 'own_subscriptions', NULL,
           NULL, NULL, NULL),
          (4, 'fake_seed_other', 'seed', 'manual', 'media',
           NULL, NULL, NULL),
          (5, 'fake_rejected_other', 'rejected', 'forward', NULL,
           NULL, 'not_it', 'a fake reason')
        """
    )
    await connection.execute(
        f"""
        INSERT INTO yt_channels (channel_id, status, reject_reason, reject_note,
                                 kind_note, discovered_via)
        VALUES ('{FAKE_YT}', 'rejected', 'not_it', 'a fake reason',
                'a fake kind note', 'manual')
        """
    )
    await connection.execute(
        """
        INSERT INTO tg_affiliation_candidates (channel_a, channel_b, score,
                                            decision_note)
        VALUES (4, 5, 0.5, 'a fake note on a pair')
        """
    )
    await connection.execute(
        "INSERT INTO tg_pending_mentions (username) VALUES ('fake_person')"
    )
    # A day's rising offers: one not yet sent, one decided and not applied,
    # on channels the restore keeps.
    await connection.execute(
        "INSERT INTO tg_rising_offer_days (day, computed_at, size) "
        "VALUES ($1, $2, 5)",
        NOW.date(),
        NOW,
    )
    await connection.execute(
        "INSERT INTO tg_rising_offers (day, channel_id, rank, families, "
        "families_before, offered_at, delivered_at, decision, kind, "
        "decided_at) VALUES "
        "($1, 5, 1, 2, 0, $2, NULL, NULL, NULL, NULL), "
        "($1, 4, 2, 2, 0, $2, $2, 'seed', 'media', $2)",
        NOW.date(),
        NOW,
    )
    payloads: list[dict[str, Any]] = [
        {
            "id": 10,
            "_": "Message",
            "message": "a public post",
            "views": 123,
            "replies": {
                "replies": 4,
                "recent_repliers": [
                    {"_": "PeerUser", "user_id": FAKE_USER},
                ],
            },
            "reactions": {
                "results": [],
                "recent_reactions": [
                    {"peer_id": {"_": "PeerUser", "user_id": FAKE_USER}},
                ],
            },
            "post_author": "A Fake Author",
            "from_id": {"_": "PeerUser", "user_id": FAKE_USER},
            "entities": [
                {
                    "_": "MessageEntityMentionName",
                    "offset": 0,
                    "length": 1,
                    "user_id": FAKE_USER,
                },
                {"_": "MessageEntityUrl", "offset": 2, "length": 3},
            ],
            "fwd_from": {
                "from_id": {"_": "PeerUser", "user_id": FAKE_USER},
                "from_name": "A Fake Sender",
                "post_author": "Another Fake Author",
            },
        },
        {
            "id": 11,
            "_": "Message",
            "message": "a forward",
            "from_id": {"_": "PeerChannel", "channel_id": 4},
            "entities": [
                {
                    "_": "InputMessageEntityMentionName",
                    "offset": 0,
                    "length": 1,
                    "user_id": {"_": "InputUser", "user_id": FAKE_USER},
                }
            ],
            "fwd_from": {
                "from_id": {"_": "PeerChannel", "channel_id": 4},
                "channel_post": 99,
            },
        },
    ]
    for payload in payloads:
        await connection.execute(
            "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
            "VALUES (4, $1, $2::jsonb)",
            payload["id"],
            json.dumps(payload),
        )
    await connection.execute(
        "INSERT INTO tg_message_metrics (channel_id, msg_id, observed_at, views) "
        "VALUES (4, 10, $1, 123)",
        NOW,
    )
    await connection.execute(
        """
        INSERT INTO tg_alerts (kind, channel_id, msg_id, band, value, raised_at)
        VALUES ('views_spike', 4, 10, 1, 4.2, $1)
        """,
        NOW - timedelta(hours=1),
    )
    # An alert whose message got its top-comments button: the message that
    # carried it is production's chat's, and a copy's chat is another.
    await connection.execute(
        """
        INSERT INTO tg_alerts (kind, channel_id, msg_id, band, value, raised_at,
                              delivered_at, delivery, message_id, comments_button_at)
        VALUES ('reaction_spike', 4, 10, 1, 5.0, $1, $1, 'direct', 7001, $1)
        """,
        NOW - timedelta(minutes=30),
    )
    # A day summary the dump caught half-sent: its marker open.
    await connection.execute(
        "INSERT INTO bot_daily_summaries (destination, day) "
        "VALUES ('telegram', $1)",
        NOW.date(),
    )
    await connection.execute(
        f"INSERT INTO yt_raw_videos (video_id, payload, fetched_at, "
        f"discovered_at, discovered_via) "
        f"VALUES ('{FAKE_VIDEO}', '{{}}', $1, $1, 'count')",
        NOW,
    )
    await connection.execute(
        f"INSERT INTO yt_raw_video_stats (video_id, observed_at, views) "
        f"VALUES ('{FAKE_VIDEO}', $1, 1)",
        NOW,
    )
    await connection.execute(
        f"INSERT INTO yt_alerts (kind, video_id, scored_at, band, value) "
        f"VALUES ('views_spike', '{FAKE_VIDEO}', $1, 1, 4)",
        NOW,
    )
    # YouTube's, carried by a digest's part in production's chat.
    await connection.execute(
        f"INSERT INTO yt_alerts (kind, video_id, scored_at, band, value, "
        f"raised_at, delivered_at, delivery, route, message_id) "
        f"VALUES ('like_spike', '{FAKE_VIDEO}', $1, 1, 5, $1, $1, 'digest', "
        f"'en', 7002)",
        NOW,
    )
    # A weekly list half sent: its first part went, its second did not.
    await connection.execute(
        f"INSERT INTO yt_channels (channel_id, status, kind, lang, "
        f"discovered_via) "
        f"VALUES ('{FAKE_YT_OTHER}', 'seed', 'personal', 'en', 'manual')"
    )
    # A passed radar alert with two copies: one waiting for a subscriber, one
    # sent to another with the id of the message that carried it.
    await connection.execute(
        f"INSERT INTO yt_radar_candidates (video_id, alert_id, checked_at, "
        f"basis, similarity, families, verdict) "
        f"SELECT '{FAKE_VIDEO}', id, $1, 'summary', 0.91, 1, 'passed' "
        f"FROM yt_alerts WHERE video_id = '{FAKE_VIDEO}' ORDER BY id LIMIT 1",
        NOW,
    )
    await connection.execute(
        "INSERT INTO bot_subscribers (subscriber, started_at) "
        "VALUES ('fakehash00000001', $1)",
        NOW,
    )
    await connection.execute(
        "INSERT INTO bot_search_trials (account, used, first_used_at, last_used_at) "
        "VALUES ('fakehash00000002', 3, $1, $1)",
        NOW,
    )
    await connection.execute(
        "INSERT INTO bot_known_chats (chat_id, username, seen_at) "
        "VALUES (700009, 'fakeuser', $1)",
        NOW,
    )
    await connection.execute(
        "INSERT INTO mcp_tokens (subscriber, token_hash, created_at) "
        "VALUES ('fakehash00000001', 'fake-mcp-token-hash-1', $1)",
        NOW,
    )
    await connection.execute(
        "INSERT INTO mcp_usage_days (subscriber, day, read_calls) "
        "VALUES ('fakehash00000001', $1, 3)",
        NOW.date(),
    )
    await connection.execute(
        "INSERT INTO yt_radar_deliveries (video_id, subscriber, passed_at) "
        "VALUES ($1, 'fakehash00000001', $2)",
        FAKE_VIDEO,
        NOW,
    )
    await connection.execute(
        "INSERT INTO yt_radar_deliveries (video_id, subscriber, passed_at, "
        "delivered_at, outcome, message_id, comments_button_at) "
        "VALUES ($1, 'fakehash00000002', $2, $2, 'direct', 7008, $2)",
        FAKE_VIDEO,
        NOW,
    )
    # A YouTube affiliation decision with its note, mirroring the
    # Telegram pair above.
    await connection.execute(
        f"INSERT INTO yt_affiliation_candidates "
        f"(channel_a, channel_b, score, decision, decided_at, decision_note) "
        f"VALUES ('{FAKE_YT}', '{FAKE_YT_OTHER}', 0.5, 'confirmed', $1, "
        f"'a fake note on a YouTube pair')",
        NOW,
    )
    # YouTube's day of rising offers: one not yet sent, one decided and
    # not applied, on channels the restore keeps.
    await connection.execute(
        "INSERT INTO yt_rising_offer_days (day, computed_at, size_links) "
        "VALUES ($1, $2, 3)",
        NOW.date(),
        NOW,
    )
    await connection.execute(
        "INSERT INTO yt_rising_offers (day, channel_id, "
        "discovered_via, topic, offered_at, delivered_at, decision, "
        "decided_at) VALUES "
        f"($1, '{FAKE_YT}', 'telegram', 'en', $2, NULL, NULL, NULL), "
        f"($1, '{FAKE_YT_OTHER}', 'telegram', 'ru', $2, $2, 'maybe', $2)",
        NOW.date(),
        NOW,
    )
    # Possible families, offered in the bot, on either platform: a pair's
    # card on its way out; one sent and decided on but not applied, its
    # candidate's card unsent; and one whose candidate's card went and was
    # decided on, not applied. The latter two are withdrawn, so that they
    # share the first one's pair: one live offer to a pair.
    for table, first, second, language in (
        ("tg_affiliation_offers", "4", "5", False),
        (
            "yt_affiliation_offers",
            f"'{FAKE_YT}'",
            f"'{FAKE_YT_OTHER}'",
            True,
        ),
    ):
        # YouTube's review of a seed carries its language; Telegram's does
        # not.
        column = ", review_language" if language else ""
        blank = ", NULL" if language else ""
        chosen = ", 'en'" if language else ""
        await connection.execute(
            f"INSERT INTO {table} (channel_a, channel_b, score, delivered_at, "
            "message_id, withdrawn_at, decision, decided_at, "
            "review_channel_id, review_delivered_at, review_message_id, "
            f"review_decision, review_kind{column}, review_decided_at) "
            "VALUES "
            f"({first}, {second}, 0.5, NULL, NULL, NULL, NULL, NULL, NULL, "
            f"NULL, NULL, NULL, NULL{blank}, NULL), "
            f"({first}, {second}, 0.5, $1, 7003, $1, 'confirmed', $1, "
            f"{second}, NULL, NULL, NULL, NULL{blank}, NULL), "
            f"({first}, {second}, 0.5, $1, NULL, $1, 'confirmed', $1, "
            f"{second}, $1, 7004, 'seed', 'media'{chosen}, $1)",
            NOW,
        )
    # A pair across the platforms, offered in the bot on a YouTube channel
    # the inventory does not hold: as the two above, and once for each
    # review group — a Telegram candidate's card under one offer, a
    # YouTube one's under another. All but the first are withdrawn, so
    # that they share its pair. The candidate awaits review, with a note.
    await connection.execute(
        "INSERT INTO affiliation_candidates (tg_channel_id, yt_channel_id, "
        "score, decision_note) VALUES (4, $1, 0.5, 'a fake note on a pair "
        "across the platforms')",
        FAKE_YT_OUTSIDE,
    )
    nothing = ", ".join(["NULL"] * 13)
    await connection.execute(
        "INSERT INTO affiliation_offers (tg_channel_id, yt_channel_id, score, "
        "delivered_at, message_id, withdrawn_at, decision, decided_at, "
        "review_tg_channel_id, review_tg_delivered_at, review_tg_message_id, "
        "review_tg_decision, review_tg_kind, review_tg_decided_at, "
        "review_yt_channel_id, review_yt_delivered_at, review_yt_message_id, "
        "review_yt_decision, review_yt_kind, review_yt_language, "
        "review_yt_decided_at) VALUES "
        # A pair's card on its way out.
        f"(4, $2, 0.5, NULL, NULL, NULL, NULL, NULL, {nothing}), "
        # Sent, decided on and not applied; its Telegram candidate's card
        # unsent.
        f"(4, $2, 0.5, $1, 7005, $1, 'confirmed', $1, 4, NULL, NULL, NULL, "
        "NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL), "
        # The same, its YouTube one's: of the channel a confirmation would
        # make the record of.
        f"(5, $2, 0.5, $1, NULL, $1, 'confirmed', $1, NULL, NULL, NULL, NULL, "
        f"NULL, NULL, $2, NULL, NULL, NULL, NULL, NULL, NULL), "
        # The Telegram candidate's card gone and decided on, not applied.
        f"(4, $2, 0.5, $1, NULL, $1, 'confirmed', $1, 4, $1, 7006, 'seed', "
        "'media', $1, NULL, NULL, NULL, NULL, NULL, NULL, NULL), "
        # The YouTube one's.
        f"(5, $2, 0.5, $1, NULL, $1, 'confirmed', $1, NULL, NULL, NULL, NULL, "
        f"NULL, NULL, $2, $1, 7007, 'seed', 'media', 'en', $1)",
        NOW,
        FAKE_YT_OUTSIDE,
    )
    list_id = await connection.fetchval(
        "INSERT INTO yt_weekly_lists (week_start, route, computed_at, "
        "threshold, size, comments_min, videos_scored, channels_above) "
        "VALUES ('2026-10-26', 'en', $1, 2, 10, 10, 2, 2) RETURNING id",
        NOW,
    )
    await connection.execute(
        "INSERT INTO yt_weekly_entries (list_id, rank, channel_id, video_id, "
        "scored_at, metric, value, expected, others, delivered_at) "
        f"VALUES ($1, 1, '{FAKE_YT}', '{FAKE_VIDEO}', $2, 'views', 5, 1, 0, $2), "
        f"($1, 2, '{FAKE_YT_OTHER}', '{FAKE_VIDEO}', $2, 'views', 4, 1, 0, NULL)",
        list_id,
        NOW,
    )
    # Telegram's list, half sent too: a second post of another channel, read.
    await connection.execute(
        "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
        "VALUES (5, 12, $1::jsonb)",
        json.dumps({"id": 12, "_": "Message", "message": "another post"}),
    )
    await connection.execute(
        "INSERT INTO tg_message_metrics (channel_id, msg_id, observed_at, views) "
        "VALUES (5, 12, $1, 45)",
        NOW,
    )
    tg_list = await connection.fetchval(
        "INSERT INTO tg_weekly_lists (week_start, computed_at, threshold, size, "
        "comments_min, posts_scored, channels_above) "
        "VALUES ('2026-10-26', $1, 3.7, 10, 10, 2, 2) RETURNING id",
        NOW,
    )
    await connection.execute(
        "INSERT INTO tg_weekly_entries (list_id, rank, channel_id, msg_id, "
        "scored_at, metric, value, observed, expected, others, delivered_at) "
        "VALUES ($1, 1, 4, 10, $2, 'views', 5, 123, 20, 0, $2), "
        "($1, 2, 5, 12, $2, 'views', 4, 45, 10, 0, NULL)",
        tg_list,
        NOW,
    )
    # Each list's second wind, unsent: a post and a video that sped up.
    await connection.execute(
        "INSERT INTO tg_weekly_revivals (list_id, rank, channel_id, msg_id, "
        "before_at, start_at, end_at, previous_pace, pace, norm, others, "
        "delivered_at) "
        "VALUES ($1, 1, 4, 10, $2, $3, $4, 1, 4, 10, 0, NULL)",
        tg_list,
        NOW - timedelta(days=14),
        NOW - timedelta(days=7),
        NOW,
    )
    await connection.execute(
        f"INSERT INTO yt_raw_video_stats (video_id, observed_at, views) "
        f"VALUES ('{FAKE_VIDEO}', $1, 1)",
        NOW - timedelta(days=7),
    )
    await connection.execute(
        "INSERT INTO yt_weekly_revivals (list_id, rank, channel_id, video_id, "
        "before_at, start_at, end_at, acceleration, share, others, "
        "delivered_at) "
        f"VALUES ($1, 1, '{FAKE_YT}', '{FAKE_VIDEO}', $2, $3, $4, NULL, 1.4, "
        "0, NULL)",
        list_id,
        NOW - timedelta(days=14),
        NOW - timedelta(days=7),
        NOW,
    )


async def clear_people(connection: Any) -> None:
    """What the schema's revision does in a restore, before this file runs.

    The revision names the tables as they were when it ran, before Telegram's
    took `tg_`; a restore runs it there. This schema is at head, so the same
    tables are reached by their names now.
    """
    for statement in RULE.FUNCTIONS:
        await connection.execute(statement)
    for table in RULE.TABLES:
        await connection.execute(
            f"UPDATE tg_{table} SET payload = pg_temp.itgraph_without_people(payload) "
            f"WHERE jsonb_path_exists(payload, '{RULE.NAMES_SOMEONE}')"
        )


async def payload_of(connection: Any, msg_id: int) -> dict[str, Any]:
    raw = await connection.fetchval(
        "SELECT payload FROM tg_raw_messages WHERE msg_id = $1", msg_id
    )
    loaded: dict[str, Any] = json.loads(raw)
    return loaded


async def test_a_seeded_database_fails_the_read_back(
    database: Database, database_url: str
) -> None:
    connection = await connect(database_url)
    try:
        await seed(connection)
        with pytest.raises(asyncpg.RaiseError) as caught:
            await connection.execute(READBACK)
    finally:
        await connection.close()

    message = str(caught.value)
    for named in (
        "channels from the operator's subscriptions",
        "notes on channels",
        "notes on YouTube channels",
        "notes on affiliation decisions",
        "notes on YouTube affiliation decisions",
        "notes on decisions across the platforms",
        "pending mentions",
        "undelivered alerts",
        "undelivered YouTube alerts",
        "undelivered weekly lists",
        "undelivered weekly list entries",
        "undelivered Telegram weekly lists: 1",
        "undelivered Telegram weekly list entries: 1",
        "undelivered Telegram second wind entries: 1",
        "undelivered YouTube second wind entries: 1",
        "undelivered rising offers: 1",
        "unapplied rising decisions: 1",
        "undelivered YouTube rising offers: 1",
        "unapplied YouTube rising decisions: 1",
        "undelivered Telegram family cards: 1",
        "undelivered Telegram candidate cards: 1",
        "undelivered YouTube family cards: 1",
        "undelivered YouTube candidate cards: 1",
        "undelivered cross-platform family cards: 1",
        "undelivered cross-platform Telegram candidate cards: 1",
        "undelivered cross-platform YouTube candidate cards: 1",
        "open day summary markers: 1",
        "undelivered radar alerts: 1",
        "radar subscribers: 1",
        "MCP tokens: 1",
        "MCP usage rows: 1",
        "recorded alert message ids: 1",
        "recorded YouTube alert message ids: 1",
        "recorded radar alert message ids: 1",
        "recorded Telegram family card message ids: 1",
        "recorded Telegram candidate card message ids: 1",
        "recorded YouTube family card message ids: 1",
        "recorded YouTube candidate card message ids: 1",
        "recorded cross-platform family card message ids: 1",
        "recorded cross-platform Telegram candidate card message ids: 1",
        "recorded cross-platform YouTube candidate card message ids: 1",
        "unapplied Telegram family decisions: 2",
        "unapplied Telegram candidate reviews: 1",
        "unapplied YouTube family decisions: 2",
        "unapplied YouTube candidate reviews: 1",
        "unapplied cross-platform family decisions: 4",
        "unapplied cross-platform Telegram candidate reviews: 1",
        "unapplied cross-platform YouTube candidate reviews: 1",
        "users in posts: 2",
        "mentions by id in posts: 2",
        "names in posts: 1",
    ):
        assert named in message, named


async def test_neutralising_passes_the_read_back_and_keeps_what_it_should(
    database: Database, database_url: str
) -> None:
    connection = await connect(database_url)
    try:
        await seed(connection)
        await clear_people(connection)
        await connection.execute(NEUTRALISE)
        await connection.execute(READBACK)

        channels = {
            row["tg_id"]: row
            for row in await connection.fetch(
                "SELECT tg_id, status::text, discovered_via::text, kind::text, "
                "kind_note FROM tg_channels"
            )
        }
        # The seed stays, as another source; what was only read is gone.
        assert set(channels) == {SEED_FROM_SUBSCRIPTIONS, MANUAL_SEED, 5}
        assert channels[1]["discovered_via"] == "manual"
        assert channels[1]["kind"] == "personal"
        assert channels[1]["kind_note"] is None
        # The decision stays, without what was written beside it.
        assert (
            await connection.fetchval(
                "SELECT decision_note FROM tg_affiliation_candidates"
            )
            is None
        )
        # And so does the YouTube one, the same way.
        assert (
            await connection.fetchval(
                "SELECT decision FROM yt_affiliation_candidates"
            )
        ) == "confirmed"
        assert (
            await connection.fetchval(
                "SELECT decision_note FROM yt_affiliation_candidates"
            )
            is None
        )

        first = await payload_of(connection, 10)
        # A text, a counter and a non-person entity are what the copy is for.
        assert first["message"] == "a public post"
        assert first["views"] == 123
        assert first["replies"]["replies"] == 4
        assert [e["_"] for e in first["entities"]] == ["MessageEntityUrl"]
        text = json.dumps(first)
        assert str(FAKE_USER) not in text
        assert "A Fake" not in text
        assert "Another Fake" not in text

        second = await payload_of(connection, 11)
        # A forward from a channel is the graph itself.
        assert second["fwd_from"]["from_id"]["channel_id"] == 4
        assert second["from_id"]["channel_id"] == 4
        assert second["entities"] == []
        assert str(FAKE_USER) not in json.dumps(second)

        assert (
            await connection.fetchval(
                "SELECT count(*) FROM tg_message_metrics"
            )
            == 2
        )
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM tg_alerts WHERE delivered_at IS NULL"
            )
            == 0
        )
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM yt_alerts WHERE delivered_at IS NULL"
            )
            == 0
        )
        # The messages that carried alerts were production's chat's: their
        # ids go, and the moment the bot put a button under one stays.
        for table in ("tg_alerts", "yt_alerts"):
            assert (
                await connection.fetchval(
                    f"SELECT count(*) FROM {table} WHERE message_id IS NOT NULL"
                )
                == 0
            ), table
        assert await connection.fetchval(
            "SELECT comments_button_at FROM tg_alerts "
            "WHERE comments_button_at IS NOT NULL"
        ) == NOW - timedelta(minutes=30)
        # The radar's copies: none waits, the unsent one closed, no message id
        # left, and no subscriber of production's.
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM yt_radar_deliveries "
                "WHERE delivered_at IS NULL OR message_id IS NOT NULL"
            )
            == 0
        )
        assert (
            await connection.fetchval(
                "SELECT outcome FROM yt_radar_deliveries "
                "WHERE subscriber = 'fakehash00000001'"
            )
            == "closed"
        )
        assert (
            await connection.fetchval("SELECT count(*) FROM bot_subscribers")
            == 0
        )
        assert (
            await connection.fetchval("SELECT count(*) FROM bot_search_trials")
            == 0
        )
        assert (
            await connection.fetchval("SELECT count(*) FROM bot_known_chats")
            == 0
        )
        assert (
            await connection.fetchval("SELECT count(*) FROM mcp_tokens") == 0
        )
        assert (
            await connection.fetchval("SELECT count(*) FROM mcp_usage_days")
            == 0
        )
        # The list and both its entries are closed, and kept: the part
        # that went as it was, the rest as if it had.
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM yt_weekly_entries "
                "WHERE delivered_at IS NOT NULL"
            )
            == 2
        )
        assert (
            await connection.fetchval(
                "SELECT delivered_at FROM yt_weekly_entries WHERE rank = 1"
            )
            == NOW
        )
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM yt_weekly_lists WHERE delivered_at IS NULL"
            )
            == 0
        )
        # Telegram's list too, its entries kept with their readings.
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM tg_weekly_entries "
                "WHERE delivered_at IS NOT NULL"
            )
            == 2
        )
        assert (
            await connection.fetchval(
                "SELECT delivered_at FROM tg_weekly_entries WHERE rank = 1"
            )
            == NOW
        )
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM tg_weekly_lists WHERE delivered_at IS NULL"
            )
            == 0
        )
        # Both second winds are closed as if sent, and kept.
        for table in ("tg_weekly_revivals", "yt_weekly_revivals"):
            assert (
                await connection.fetchval(
                    f"SELECT count(*) FROM {table} "
                    "WHERE delivered_at IS NOT NULL"
                )
                == 1
            ), table
        # The offers stay, closed: sent, and not applied in the copy.
        offers = await connection.fetch(
            "SELECT channel_id, delivered_at IS NOT NULL AS sent, applied "
            "FROM tg_rising_offers ORDER BY rank"
        )
        assert [tuple(row) for row in offers] == [
            (5, True, None),
            (4, True, False),
        ]
        # YouTube's too, both closed the same way: the never-decided
        # first (FAKE_YT sorts before FAKE_YT_OTHER).
        yt_offers = await connection.fetch(
            "SELECT delivered_at IS NOT NULL AS sent, applied "
            "FROM yt_rising_offers ORDER BY channel_id"
        )
        assert [tuple(row) for row in yt_offers] == [
            (True, None),
            (True, False),
        ]
        # The possible families' offers stay too, closed: every card of
        # either kind as sent, with no message of production's chat's left
        # to it, and no decision applied in the copy.
        for table in ("tg_affiliation_offers", "yt_affiliation_offers"):
            families = await connection.fetch(
                "SELECT delivered_at IS NOT NULL AS sent, message_id, "
                "review_delivered_at IS NOT NULL AS review_sent, "
                "review_message_id, applied, review_applied "
                f"FROM {table} ORDER BY id"
            )
            assert [tuple(row) for row in families] == [
                (True, None, False, None, None, None),
                (True, None, True, None, False, None),
                (True, None, True, None, False, False),
            ], table
        # A pair across the platforms' offers stay too, closed the same way
        # in both review groups, on a YouTube channel the inventory does
        # not hold.
        across = await connection.fetch(
            "SELECT delivered_at IS NOT NULL AS sent, message_id, applied, "
            "review_tg_delivered_at IS NOT NULL AS tg_sent, "
            "review_tg_message_id, review_tg_applied, "
            "review_yt_delivered_at IS NOT NULL AS yt_sent, "
            "review_yt_message_id, review_yt_applied "
            "FROM affiliation_offers ORDER BY id"
        )
        assert [tuple(row) for row in across] == [
            (True, None, None, False, None, None, False, None, None),
            (True, None, False, True, None, None, False, None, None),
            (True, None, False, False, None, None, True, None, None),
            (True, None, False, True, None, False, False, None, None),
            (True, None, False, False, None, None, True, None, False),
        ]
        # The pair's decision stays, without what was written beside it.
        assert (
            await connection.fetchval(
                "SELECT decision FROM affiliation_candidates"
            )
        ) == "pending"
        assert (
            await connection.fetchval(
                "SELECT decision_note FROM affiliation_candidates"
            )
            is None
        )
        # And the detection pass on the copy applies nothing of what was
        # pressed in production: the channel's record is not made, and no
        # family is recorded.
        assert await apply_cross(database) == ApplySummary(0, 0, 0, 0)
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM yt_channels WHERE channel_id = $1",
                FAKE_YT_OUTSIDE,
            )
            == 0
        )
        assert (
            await connection.fetchval(
                "SELECT decision FROM affiliation_candidates"
            )
        ) == "pending"
        # YouTube data is what the copy is for, as posts are.
        assert (
            await connection.fetchval(
                "SELECT count(*) FROM yt_raw_video_stats"
            )
            == 2
        )
    finally:
        await connection.close()


async def test_neutralising_twice_changes_nothing_more(
    database: Database, database_url: str
) -> None:
    connection = await connect(database_url)
    try:
        await seed(connection)
        await clear_people(connection)
        await connection.execute(NEUTRALISE)
        before = await payload_of(connection, 10)
        await connection.execute(NEUTRALISE)
        await connection.execute(READBACK)
        assert await payload_of(connection, 10) == before
    finally:
        await connection.close()


@pytest.mark.parametrize("left_out", range(len(statements())))
async def test_each_statement_is_needed(
    database: Database, database_url: str, left_out: int
) -> None:
    kept = [s for i, s in enumerate(statements()) if i != left_out]
    connection = await connect(database_url)
    try:
        await seed(connection)
        await clear_people(connection)
        await connection.execute("BEGIN;\n" + ";\n".join(kept) + ";\nCOMMIT;")
        with pytest.raises(asyncpg.RaiseError):
            await connection.execute(READBACK)
    finally:
        await connection.close()


async def test_people_in_payloads_are_not_this_files_to_clear(
    database: Database, database_url: str
) -> None:
    """Neutralising alone leaves them, and the read-back says so."""
    connection = await connect(database_url)
    try:
        await seed(connection)
        await connection.execute(NEUTRALISE)
        with pytest.raises(asyncpg.RaiseError, match="users in posts: 2"):
            await connection.execute(READBACK)
    finally:
        await connection.close()


async def store(connection: Any, payloads: list[dict[str, Any]]) -> None:
    await connection.execute(
        "INSERT INTO tg_channels (tg_id, status, discovered_via) "
        "VALUES (4, 'seed', 'manual')"
    )
    for msg_id, payload in enumerate(payloads, start=1):
        if payload.get("_") == "messages.ChatFull":
            await connection.execute(
                "INSERT INTO tg_raw_channels (channel_id, payload) "
                "VALUES (4, $1::jsonb)",
                json.dumps(payload),
            )
        else:
            await connection.execute(
                "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
                "VALUES (4, $1, $2::jsonb)",
                msg_id,
                json.dumps(payload),
            )


async def test_every_case_reads_back_clean_once_cleared(
    database: Database, database_url: str
) -> None:
    connection = await connect(database_url)
    try:
        await store(connection, [case.cleared for case in ALL])
        await connection.execute(READBACK)
    finally:
        await connection.close()


@pytest.mark.parametrize("case", CASES, ids=[case.name for case in CASES])
async def test_every_case_fails_the_read_back_as_received(
    database: Database, database_url: str, case: Case
) -> None:
    """Each by type, wherever it sits: the paid reactors and a reply to a user
    among them, which no list of paths ever named."""
    connection = await connect(database_url)
    try:
        await store(connection, [case.received])
        with pytest.raises(
            asyncpg.RaiseError, match="a restored copy still holds"
        ):
            await connection.execute(READBACK)
    finally:
        await connection.close()


@pytest.mark.parametrize(
    ("kind", "payload"), ONE_OF_EACH, ids=[kind for kind, _ in ONE_OF_EACH]
)
async def test_each_type_and_field_alone_fails_the_read_back(
    database: Database, database_url: str, kind: str, payload: dict[str, Any]
) -> None:
    connection = await connect(database_url)
    try:
        await store(connection, [payload])
        with pytest.raises(asyncpg.RaiseError, match="in posts: 1"):
            await connection.execute(READBACK)
    finally:
        await connection.close()


async def test_a_person_among_a_channels_users_fails_the_read_back(
    database: Database, database_url: str
) -> None:
    """Bots alone were there when this was measured, and it must stay so."""
    connection = await connect(database_url)
    try:
        await connection.execute(
            "INSERT INTO tg_channels (tg_id, status, discovered_via) "
            "VALUES (4, 'seed', 'manual')"
        )
        await connection.execute(
            "INSERT INTO tg_raw_channels (channel_id, payload) "
            "VALUES (4, $1::jsonb)",
            json.dumps(
                {
                    "users": [
                        {"_": "User", "id": 1, "bot": True},
                        {"_": "User", "id": 2},
                    ]
                }
            ),
        )
        with pytest.raises(
            asyncpg.RaiseError, match="users in channel payloads: 1"
        ):
            await connection.execute(READBACK)
    finally:
        await connection.close()


async def test_youtube_data_in_a_copy_passes_the_read_back(
    database: Database, database_url: str
) -> None:
    connection = await connect(database_url)
    try:
        await connection.execute(
            f"INSERT INTO yt_channels (channel_id, status, discovered_via) "
            f"VALUES ('{FAKE_YT}', 'candidate', 'manual');"
            f"INSERT INTO yt_raw_channels (channel_id, payload, fetched_at) "
            f"VALUES ('{FAKE_YT}', '{{}}', now());"
            "INSERT INTO yt_raw_lookups (kind, value, channel_id, fetched_at) "
            "VALUES ('handle', 'fakehandle', NULL, now())"
        )
        await connection.execute(READBACK)
    finally:
        await connection.close()


def comment_case() -> Case:
    return next(
        case for case in CASES if case.name == "a comment answering another"
    )


async def seed_comments(
    connection: Any, payloads: list[dict[str, Any]]
) -> None:
    """A post and what its thread's read stored of it, as the loop does."""
    await connection.execute(
        "INSERT INTO tg_channels (tg_id, status, discovered_via) "
        "VALUES (4, 'seed', 'manual')"
    )
    await connection.execute(
        "INSERT INTO tg_raw_messages (channel_id, msg_id, payload) "
        "VALUES (4, 10, $1::jsonb)",
        json.dumps({"id": 10, "_": "Message", "message": "a post"}),
    )
    for number, payload in enumerate(payloads, start=700):
        await connection.execute(
            "INSERT INTO tg_raw_comments (channel_id, msg_id, comment_id, "
            "read_at, payload) VALUES (4, 10, $1, $2, $3::jsonb)",
            number,
            NOW,
            json.dumps(payload),
        )


async def test_a_comment_that_names_someone_fails_the_read_back(
    database: Database, database_url: str
) -> None:
    connection = await connect(database_url)
    try:
        await seed_comments(connection, [comment_case().received])
        with pytest.raises(asyncpg.RaiseError, match="users in comments: 1"):
            await connection.execute(READBACK)
    finally:
        await connection.close()


async def test_a_comment_cleared_by_the_revision_passes_the_read_back(
    database: Database, database_url: str
) -> None:
    """The revision's own SQL clears a comment exactly as the rule does."""
    connection = await connect(database_url)
    try:
        await seed_comments(connection, [comment_case().received])
        for statement in RULE.FUNCTIONS:
            await connection.execute(statement)
        await connection.execute(
            "UPDATE tg_raw_comments SET payload = "
            "pg_temp.itgraph_without_people(payload) "
            f"WHERE jsonb_path_exists(payload, '{RULE.NAMES_SOMEONE}')"
        )
        await connection.execute(READBACK)
    finally:
        await connection.close()


async def test_a_youtube_thread_names_its_authors_until_the_rule_runs(
    database: Database, database_url: str
) -> None:
    connection = await connect(database_url)
    try:
        await connection.execute(
            f"INSERT INTO yt_raw_videos (video_id, payload, fetched_at, "
            f"discovered_at, discovered_via) "
            f"VALUES ('{FAKE_VIDEO}', '{{}}', $1, $1, 'count')",
            NOW,
        )
        for position, thread in enumerate(FIXTURE["threads"]):
            await connection.execute(
                "INSERT INTO yt_raw_comment_threads (video_id, thread_id, "
                "position, read_at, payload) "
                "VALUES ($1, $2, $3, $4, $5::jsonb)",
                FAKE_VIDEO,
                thread["id"],
                position,
                NOW,
                json.dumps(thread),
            )
        with pytest.raises(
            asyncpg.RaiseError,
            match="YouTube comment authors in YouTube comment threads: 2",
        ):
            await connection.execute(READBACK)
        for thread in FIXTURE["threads"]:
            await connection.execute(
                "UPDATE yt_raw_comment_threads SET payload = $3::jsonb "
                "WHERE video_id = $1 AND thread_id = $2",
                FAKE_VIDEO,
                thread["id"],
                json.dumps(strip_authors(thread)),
            )
        await connection.execute(READBACK)
    finally:
        await connection.close()


def test_the_read_back_holds_the_authors_fields_to_the_rule() -> None:
    for field in AUTHOR_FIELDS:
        assert field in READBACK, field


def test_every_note_a_person_wrote_is_neutralised() -> None:
    """A table that gains a note fails here until the restore clears it."""
    notes = {
        (table.name, column.name)
        for table in Base.metadata.tables.values()
        for column in table.columns
        if column.name.endswith("_note")
    }
    assert notes
    for table, column in notes:
        assert f"UPDATE {table} SET {column} = NULL" in NEUTRALISE, column
        assert f"FROM {table}" in READBACK, table


def test_every_table_is_vacuumed() -> None:
    """Deleting a channel cascades into tables the script never names."""
    tasks = (ANSIBLE_DIR / "itgraph" / "tasks" / "restore.yml").read_text()
    assert "'VACUUM (FULL)'] }}" in tasks
