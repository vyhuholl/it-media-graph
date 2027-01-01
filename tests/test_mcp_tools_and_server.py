"""End-to-end tests for MCP config, refs, all 10 tools, grants, and HTTP."""

import asyncio
import json
import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import get_args

import httpx
import pytest
from embedfakes import FakeEmbeddingModel, vector
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlalchemy.engine import URL

from itgraph.config import Settings
from itgraph.db.mcp import issue_or_rotate_token
from itgraph.db.models import (
    AlertKind,
    ChannelKind,
    YtAlertKind,
    YtChannelKind,
)
from itgraph.db.session import Database
from itgraph.embed.model import MODEL_KEY
from itgraph.embed.search import Lang, Source
from itgraph.embed.words import lexemes
from itgraph.mcp import tools as mcp_tools
from itgraph.mcp.limits import BusyError, VectorGate
from itgraph.mcp.refs import (
    parse_channel_ref,
    parse_date_window,
    parse_item_ref,
)
from itgraph.mcp.server import McpRuntime, build_mcp_app

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
VEC_HEX = "\\x" + vector(1.0).hex()
SUB_ACTIVE = "fake-srv-sub-active"
SUB_REVOKED = "fake-srv-sub-revoked"
YT_SEED = "UCfakeMcpSeed00000000001"
YT_REJECTED = "UCfakeMcpRej000000000001"
VID_GOOD = "fakeMcpV001"
VID_COVERED = "fakeMcpV002"
VID_REJ = "fakeMcpV003"

SEED = f"""
INSERT INTO bot_subscribers (subscriber, chat_id, added_at, started_at, revoked_at, expires_at)
VALUES
  ('{SUB_ACTIVE}', 930001, '2026-12-20 12:00+00', '2026-12-20 12:00+00', NULL, NULL),
  ('{SUB_REVOKED}', 930002, '2026-12-20 12:00+00', '2026-12-20 12:00+00', '2026-12-21 12:00+00', NULL);

INSERT INTO tg_channels (tg_id, username, title, status, kind, lang, discovered_via, kind_note, reject_reason, reject_note)
VALUES
  (201, 'mcp_seed_a', 'Seed A', 'seed', 'personal', 'ru', 'own_subscriptions', 'secret note', NULL, NULL),
  (202, 'mcp_seed_b', 'Seed B', 'seed', 'media', 'ru', 'manual', NULL, NULL, NULL),
  (203, 'mcp_seed_c', 'Seed C', 'seed', 'personal', 'ru', 'manual', NULL, NULL, NULL),
  (204, 'mcp_seed_d', 'Seed D', 'seed', 'personal', 'ru', 'manual', NULL, NULL, NULL),
  (205, 'mcp_vacancies', 'Jobs Feed', 'seed', 'vacancies', 'ru', 'manual', NULL, NULL, NULL),
  (206, NULL, 'Private Seed', 'seed', 'personal', 'ru', 'manual', NULL, NULL, NULL),
  (207, 'mcp_rejected', 'Rejected Ch', 'rejected', 'personal', 'ru', 'manual', NULL, 'not_it', 'private reject');

INSERT INTO tg_affiliation_candidates (channel_a, channel_b, score, decision, decided_at, decision_note)
VALUES
  (201, 202, 0.9, 'confirmed', '2026-12-20 12:00+00', 'hidden note'),
  (203, 204, 0.9, 'confirmed', '2026-12-20 12:00+00', 'hidden note'),
  (201, 207, 0.8, 'pending', NULL, 'unconfirmed secret note');
INSERT INTO affiliation_candidates (tg_channel_id, yt_channel_id, score, decision, decided_at, decision_note)
VALUES (201, '{YT_SEED}', 0.9, 'confirmed', '2026-12-20 12:00+00', 'cross secret note');

INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
VALUES
  -- First in the table and lowest by key, and older: a keyword tie read
  -- in storage or index order stands it above the newer post below that
  -- matched the same word.
  (201, 9, '{{"id": 9, "message": "An older post on leidenalg clustering", "date": "2026-12-01T10:00:00+00:00"}}'),
  (201, 10, '{{"id": 10, "message": "Deep analysis of leidenalg clustering for IT graphs today", "date": "2026-12-21T10:00:00+00:00"}}'),
  (201, 11, '{{"id": 11, "message": "ok", "date": "2026-12-21T11:00:00+00:00"}}'),
  (202, 20, '{{"id": 20, "message": "Another post about distributed systems and Go tools", "date": "2026-12-21T12:00:00+00:00"}}'),
  (205, 30, '{{"id": 30, "message": "Senior leidenalg engineer vacancy remote salary", "date": "2026-12-21T12:00:00+00:00"}}'),
  (206, 40, '{{"id": 40, "message": "Private channel leidenalg discussion post text", "date": "2026-12-21T12:00:00+00:00"}}'),
  (207, 50, '{{"id": 50, "message": "Rejected channel leidenalg post that must stay hidden", "date": "2026-12-21T12:00:00+00:00"}}');

INSERT INTO tg_post_embeddings (channel_id, msg_id, model_key, vec)
VALUES
  (201, 10, '{MODEL_KEY}', '{VEC_HEX}'),
  (201, 11, '{MODEL_KEY}', '{VEC_HEX}'),
  (202, 20, '{MODEL_KEY}', '{VEC_HEX}'),
  (205, 30, '{MODEL_KEY}', '{VEC_HEX}'),
  (206, 40, '{MODEL_KEY}', '{VEC_HEX}'),
  (207, 50, '{MODEL_KEY}', '{VEC_HEX}');

INSERT INTO tg_message_metrics (channel_id, msg_id, observed_at, views, forwards, reactions, comments)
VALUES (201, 10, '2026-12-22 10:00+00', 1200, 30, '{{"👍": 15, "🔥": 5}}', 2);

INSERT INTO tg_comment_threads (channel_id, msg_id, published_at, newest_comments, first_read_at, first_stored)
VALUES (201, 10, '2026-12-21 10:00+00', 2, '2026-12-22 10:00+00', 2);
INSERT INTO tg_raw_comments (channel_id, msg_id, comment_id, read_at, payload)
VALUES
  (201, 10, 1, '2026-12-22 10:00+00', '{{"date": "2026-12-21T10:30:00+00:00", "message": "Great breakdown!", "reactions": {{"results": [{{"count": 4}}]}}}}'),
  (201, 10, 2, '2026-12-22 10:00+00', '{{"date": "2026-12-21T11:00:00+00:00", "message": "Nice point.", "reactions": {{"results": [{{"count": 1}}]}}}}');

INSERT INTO tg_edges (src_channel_id, dst_channel_id, kind, msg_id, dst_msg_id, published_at)
VALUES
  (202, 201, 'forward', 20, 10, '2026-12-21 12:00+00'),
  (203, 201, 'mention', 31, 10, '2026-12-21 13:00+00'),
  (204, 201, 'forward', 41, 10, '2026-12-21 14:00+00'),
  (207, 201, 'forward', 50, 10, '2026-12-21 15:00+00');

INSERT INTO tg_baseline_runs (id, started_at, completed_at, mature_days, min_channel_posts, min_band_samples, channels_in_scope, channels_with_baseline)
VALUES (1, '2026-12-20 00:00+00', '2026-12-20 01:00+00', 7, 5, 5, 10, 5);
INSERT INTO tg_channel_baselines (run_id, channel_id, metric, median, samples, reference)
VALUES (1, 201, 'views', 400.0, 10, 'recent');

-- A Telegram views spike keeps no count and no expectation, as the pass writes it.
INSERT INTO tg_alerts (id, kind, channel_id, msg_id, band, value, observed, expected, raised_at, delivery)
VALUES (1, 'views_spike', 201, 10, 1, 4.8, NULL, NULL, '2026-12-21 15:00+00', 'direct');

INSERT INTO tg_weekly_lists (id, week_start, computed_at, threshold, size, comments_min, posts_scored, channels_above)
VALUES (1, '2026-12-14', '2026-12-21 09:00+00', 3.5, 10, 5, 10, 2);
INSERT INTO tg_weekly_entries (list_id, rank, channel_id, msg_id, scored_at, metric, value, observed, expected, others)
VALUES (1, 1, 201, 10, '2026-12-22 10:00+00', 'views', 4.8, 1200, 400.0, 0);

-- YouTube side
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via, reject_reason, reject_note)
VALUES
  ('{YT_SEED}', 'seed', 'personal', 'en', 'manual', NULL, NULL),
  ('{YT_REJECTED}', 'rejected', NULL, 'en', 'manual', 'not_it', 'hidden yt note');
INSERT INTO yt_raw_channels (channel_id, payload, fetched_at)
VALUES ('{YT_SEED}', '{{"snippet": {{"title": "Seed YT", "customUrl": "@seedyt"}}}}', '2026-12-21 12:00+00');
INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES
  ('{VID_GOOD}', '{{"snippet": {{"channelId": "{YT_SEED}", "title": "Multi-agent systems with leidenalg", "description": "Video description", "publishedAt": "2026-12-20T12:00:00Z"}}, "contentDetails": {{"duration": "PT20M"}}}}', '2026-12-21 12:00+00', '2026-12-20 12:00+00', 'first'),
  ('{VID_COVERED}', '{{"snippet": {{"channelId": "{YT_SEED}", "title": "Covered Video", "description": "Desc", "publishedAt": "2026-12-20T13:00:00Z"}}, "contentDetails": {{"duration": "PT15M"}}}}', '2026-12-21 12:00+00', '2026-12-20 13:00+00', 'first'),
  ('{VID_REJ}', '{{"snippet": {{"channelId": "{YT_REJECTED}", "title": "Hidden leidenalg Video", "description": "Desc", "publishedAt": "2026-12-20T13:00:00Z"}}, "contentDetails": {{"duration": "PT15M"}}}}', '2026-12-21 12:00+00', '2026-12-20 13:00+00', 'first');

INSERT INTO yt_video_embeddings (video_id, model_key, content_hash, vec)
VALUES
  ('{VID_GOOD}', '{MODEL_KEY}', repeat('a', 64), '{VEC_HEX}'),
  ('{VID_COVERED}', '{MODEL_KEY}', repeat('b', 64), '{VEC_HEX}'),
  ('{VID_REJ}', '{MODEL_KEY}', repeat('c', 64), '{VEC_HEX}');

INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
VALUES (
  '{VID_GOOD}', 'en', 'en', 'asr',
  '[{{"start": 0, "duration": 2000, "text": "{"alpha " * 30}"}}, {{"start": 10000, "duration": 2000, "text": "{"beta " * 30}"}}, {{"start": 20000, "duration": 2000, "text": "{"gamma " * 30}"}}]',
  '2026-12-21 12:00+00'
);
INSERT INTO yt_subtitle_embeddings (video_id, lang, track_read_at, model_key)
VALUES ('{VID_GOOD}', 'en', '2026-12-21 12:00+00', '{MODEL_KEY}');
INSERT INTO yt_subtitle_chunk_embeddings (video_id, chunk_no, first_line, last_line, vec)
VALUES ('{VID_GOOD}', 1, 0, 2, '{VEC_HEX}');

INSERT INTO yt_video_summaries (video_id, lang, track_read_at, summarizer_key, text, text_ru, input_tokens, output_tokens, summarized_at, model_key, vec, vec_ru)
VALUES ('{VID_GOOD}', 'en', '2026-12-21 12:00+00', 'fake-model', 'English summary.', 'Русское саммари.', 1, 1, '2026-12-21 12:00+00', '{MODEL_KEY}', '{VEC_HEX}', '{VEC_HEX}');

INSERT INTO yt_raw_video_stats (video_id, observed_at, views, likes, comments)
VALUES
  ('{VID_GOOD}', '2026-12-22 10:00+00', 5000, 300, 1),
  ('{VID_COVERED}', '2026-12-22 10:00+00', 2500, 120, 0);
INSERT INTO yt_comment_reads (video_id, first_read_at, first_stored, first_total)
VALUES ('{VID_GOOD}', '2026-12-22 10:00+00', 1, 1);
INSERT INTO yt_raw_comment_threads (video_id, thread_id, position, read_at, payload)
VALUES ('{VID_GOOD}', 't1', 0, '2026-12-22 10:00+00', '{{"id": "t1", "snippet": {{"topLevelComment": {{"snippet": {{"textDisplay": "Awesome talk!", "likeCount": 12, "publishedAt": "2026-12-21T10:00:00Z", "isVideoAuthor": false}}}}}}}}');

INSERT INTO yt_alerts (id, video_id, scored_at, kind, band, value, expected, raised_at, delivery, route)
VALUES
  (1, '{VID_GOOD}', '2026-12-22 10:00+00', 'views_spike', 1, 3.9, 1000.0, '2026-12-21 12:00+00', 'direct', 'en'),
  (2, '{VID_COVERED}', '2026-12-22 10:00+00', 'views_spike', 1, 3.1, 1000.0, '2026-12-21 12:00+00', 'direct', 'en'),
  (3, '{VID_GOOD}', '2026-12-22 10:00+00', 'comment_spike', 1, 5.2, 0.32, '2026-12-21 13:00+00', NULL, 'en');

INSERT INTO yt_radar_candidates (video_id, alert_id, checked_at, basis, similarity, families, verdict)
VALUES
  ('{VID_GOOD}', 1, '2026-12-21 13:00+00', 'summary', 0.4, 0, 'passed'),
  ('{VID_COVERED}', 2, '2026-12-21 13:00+00', 'summary', 0.9, 2, 'covered');

INSERT INTO yt_weekly_lists (id, week_start, route, computed_at, threshold, size, comments_min, videos_scored, channels_above)
VALUES (1, '2026-12-14', 'en', '2026-12-21 09:00+00', 2.5, 10, 5, 10, 2);
INSERT INTO yt_weekly_entries (list_id, rank, channel_id, video_id, scored_at, metric, value, expected, others)
VALUES (1, 1, '{YT_SEED}', '{VID_GOOD}', '2026-12-22 10:00+00', 'views', 3.9, 1000.0, 0);
"""


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("mcp_server", SEED)


def test_config_and_ref_validation() -> None:
    with pytest.raises(PydanticValidationError):
        Settings(mcp_daily_vector_limit=0)
    with pytest.raises(PydanticValidationError):
        Settings(
            mcp_transcript_default_chars=20_000,
            mcp_transcript_max_chars=16_000,
        )
    with pytest.raises(PydanticValidationError):
        Settings(mcp_rate_per_minute=5, mcp_vector_rate_per_minute=6)

    # The schemas' enumerations are the database's own: a value an enum
    # gains reaches the schema, or the test names the alias to extend.
    assert set(get_args(mcp_tools.SourceArg)) == {s.value for s in Source}
    assert set(get_args(mcp_tools.LangArg)) == {lang.value for lang in Lang}
    assert set(get_args(mcp_tools.KindArg)) == (
        {k.value for k in ChannelKind} | {k.value for k in YtChannelKind}
    ) - {ChannelKind.VACANCIES.value}
    assert set(get_args(mcp_tools.SignalArg)) == (
        {k.value for k in AlertKind} | {k.value for k in YtAlertKind}
    )

    assert (
        parse_item_ref("https://t.me/mcp_seed_a/10").username == "mcp_seed_a"
    )
    assert parse_item_ref(f"https://youtu.be/{VID_GOOD}").video_id == VID_GOOD
    assert (
        parse_channel_ref("https://www.youtube.com/@SeedYT").yt_handle
        == "seedyt"
    )
    with pytest.raises(ValueError, match="not both"):
        parse_date_window(days=7, since="2026-12-01", now=NOW)
    with pytest.raises(ValueError, match="precede"):
        parse_date_window(since="2026-12-10", until="2026-12-01", now=NOW)


def test_all_ten_tools_under_mcp_role_and_privacy_bounds(
    migrated: URL,
) -> None:
    url_str = migrated.render_as_string(hide_password=False)
    fake_model = FakeEmbeddingModel(query=vector(1.0))

    async def exercise() -> None:
        db = Database(url_str)
        try:
            async with db.session() as session:
                await session.execute(text("SET LOCAL ROLE itgraph_mcp"))

                # 1. search_content (keyword, single word)
                spec = mcp_tools.build_search_spec(limit=10, now=NOW)
                kw_data, _ = await mcp_tools.search_content(
                    session, query="leidenalg", mode="keyword", spec=spec
                )
                kw_refs = {item["ref"] for item in kw_data["items"]}
                assert "tg:201:10" in kw_refs
                assert f"yt:{VID_GOOD}" in kw_refs
                for forbidden in (
                    "tg:201:11",
                    "tg:205:30",
                    "tg:206:40",
                    "tg:207:50",
                    f"yt:{VID_REJ}",
                ):
                    assert forbidden not in kw_refs

                # 1b. search_content (hybrid)
                hyb_data, _ = await mcp_tools.search_content(
                    session,
                    query="leidenalg",
                    mode="hybrid",
                    spec=spec,
                    model=fake_model,  # type: ignore[arg-type]
                )
                hyb_refs = {item["ref"] for item in hyb_data["items"]}
                assert "tg:201:10" in hyb_refs
                assert "tg:201:11" not in hyb_refs
                assert "tg:207:50" not in hyb_refs

                # Each hit carries its latest stored reading under get_item's
                # keys, so engagement is judged where the hit is listed; a hit
                # never read carries null rather than the key's absence.
                hits = {item["ref"]: item for item in hyb_data["items"]}
                assert hits["tg:201:10"]["metrics"] == {
                    "observed_at": "2026-12-22T10:00:00+00:00",
                    "views": 1200,
                    "forwards": 30,
                    "reactions_total": 20,
                    "comments": 2,
                }
                assert hits[f"yt:{VID_GOOD}"]["metrics"] == {
                    "observed_at": "2026-12-22T10:00:00+00:00",
                    "views": 5000,
                    "likes": 300,
                    "comments": 1,
                }
                assert hits["tg:202:20"]["metrics"] is None

                # A video hit says how long the video is, so a fragment match
                # of a long one is read as that; a post has no length to give.
                assert hits[f"yt:{VID_GOOD}"]["duration"] == "PT20M"
                assert "duration" not in hits["tg:201:10"]

                # 2. get_item (TG spread excludes own family & rejected, collapses 203+204)
                item_tg, _ = await mcp_tools.get_item(session, ref="tg:201:10")
                assert item_tg["spread"]["distinct_families"] == 1
                assert len(item_tg["spread"]["carriers"]) == 1
                assert item_tg["alerts"] == [
                    {
                        "signal": "views_spike",
                        "band": 1,
                        "z_score": 4.8,
                        "observed": None,
                        "expected": None,
                        "raised_at": "2026-12-21T15:00:00+00:00",
                    }
                ]

                item_yt, _ = await mcp_tools.get_item(
                    session, ref=f"yt:{VID_GOOD}"
                )
                assert item_yt["summary"]["text_ru"] == "Русское саммари."
                # Every alert of the item, newest first, under one set of
                # keys: a YouTube alert's count is read from the reading it
                # was scored on, where Telegram's other spikes keep none.
                assert item_yt["alerts"] == [
                    {
                        "signal": "comment_spike",
                        "band": 1,
                        "z_score": 5.2,
                        "observed": 1.0,
                        "expected": 0.32,
                        "raised_at": "2026-12-21T13:00:00+00:00",
                    },
                    {
                        "signal": "views_spike",
                        "band": 1,
                        "z_score": 3.9,
                        "observed": 5000.0,
                        "expected": 1000.0,
                        "raised_at": "2026-12-21T12:00:00+00:00",
                    },
                ]

                # The count and expectation an alert did not keep are the
                # weekly entry's, where the item is on a list: read here
                # rather than searched for in get_weekly_top, and kept
                # apart from the alerts as the other measurement it is.
                assert item_tg["weekly"] == {
                    "week_start": "2026-12-14",
                    "rank": 1,
                    "metric": "views",
                    "z_score": 4.8,
                    "observed": 1200.0,
                    "expected": 400.0,
                    "scored_at": "2026-12-22T10:00:00+00:00",
                }
                assert item_yt["weekly"] == {
                    "week_start": "2026-12-14",
                    "rank": 1,
                    "metric": "views",
                    "z_score": 3.9,
                    "observed": 5000.0,
                    "expected": 1000.0,
                    "scored_at": "2026-12-22T10:00:00+00:00",
                }
                unlisted, _ = await mcp_tools.get_item(
                    session, ref="tg:202:20"
                )
                assert unlisted["weekly"] is None
                assert unlisted["alerts"] == []

                # 3. get_video_transcript (sliced)
                tr, _ = await mcp_tools.get_video_transcript(
                    session, video_id=VID_GOOD, max_chars=250
                )
                assert tr["has_more"] is True
                assert tr["next_start_sec"] is not None
                assert len(tr["text"]) <= 250

                # 4. get_top_comments (no PII)
                cm_tg, _ = await mcp_tools.get_top_comments(
                    session, ref="tg:201:10", limit=10
                )
                assert cm_tg["comments"][0]["text"] == "Great breakdown!"
                assert "comment_id" not in cm_tg["comments"][0]
                cm_yt, _ = await mcp_tools.get_top_comments(
                    session, ref=f"yt:{VID_GOOD}", limit=10
                )
                assert cm_yt["threads"][0]["text"] == "Awesome talk!"

                # 5. find_similar (excludes self & non-public)
                (
                    vec,
                    ex_tg,
                    ex_yt,
                    canonical,
                ) = await mcp_tools.resolve_similarity_target(
                    session, ref="tg:201:10"
                )
                sim, _ = await mcp_tools.find_similar(
                    session,
                    target_vector=vec,
                    exclude_tg=ex_tg,
                    exclude_yt=ex_yt,
                    canonical_ref=canonical,
                    spec=spec,
                )
                sim_refs = {i["ref"] for i in sim["items"]}
                assert "tg:201:10" not in sim_refs
                assert "tg:202:20" in sim_refs
                assert "tg:207:50" not in sim_refs

                # 6. get_outliers
                out, _ = await mcp_tools.get_outliers(session, days=7, now=NOW)
                assert {i["ref"] for i in out["items"]} >= {
                    "tg:201:10",
                    f"yt:{VID_GOOD}",
                }
                # An alert in the list is the alert get_item gives, keys and
                # all: highest z first, one entry per alert.
                assert [i["signal"] for i in out["items"]] == [
                    "comment_spike",
                    "views_spike",
                    "views_spike",
                    "views_spike",
                ]
                assert [i["observed"] for i in out["items"]] == [
                    1.0,
                    None,
                    5000.0,
                    2500.0,
                ]
                assert "value" not in out["items"][1]
                for item in out["items"]:
                    assert {
                        "signal",
                        "band",
                        "z_score",
                        "observed",
                        "expected",
                        "raised_at",
                    } <= set(item)

                # 7. get_radar_gaps (passed only)
                gaps, _ = await mcp_tools.get_radar_gaps(session, now=NOW)
                assert [i["ref"] for i in gaps["items"]] == [f"yt:{VID_GOOD}"]

                # 8. get_weekly_top
                wk, _ = await mcp_tools.get_weekly_top(session, limit=10)
                listed = {i["ref"]: i for i in wk["items"]}
                assert set(listed) == {
                    "tg:201:10",
                    f"yt:{VID_GOOD}",
                }
                # One weekly measurement, named the same here as in get_item.
                for ref, item in (
                    ("tg:201:10", item_tg),
                    (f"yt:{VID_GOOD}", item_yt),
                ):
                    assert {
                        key: listed[ref][key] for key in item["weekly"]
                    } == (item["weekly"])

                # 9. get_channel (confirmed family only; no curation notes)
                ch, ch_chain = await mcp_tools.get_channel(
                    session, ref="@mcp_seed_a"
                )
                # What it suggests is a call made as it stands: a search
                # would need a query the channel cannot supply.
                assert ch_chain == [
                    {"tool": "get_item", "args": {"ref": "tg:201:10"}}
                ]
                fam_refs = {m["channel_ref"] for m in ch["family_members"]}
                assert fam_refs == {
                    "@mcp_seed_a",
                    "@mcp_seed_b",
                    f"yt:{YT_SEED}",
                }
                assert "@mcp_rejected" not in fam_refs
                serialized = json.dumps(ch)
                for hidden in (
                    "secret note",
                    "own_subscriptions",
                    "hidden note",
                ):
                    assert hidden not in serialized
                assert ch["recent_outliers"] == [
                    {
                        "ref": "tg:201:10",
                        **item_tg["alerts"][0],
                    }
                ]
                ch_yt, ch_yt_chain = await mcp_tools.get_channel(
                    session, ref=f"yt:{YT_SEED}"
                )
                assert ch_yt_chain == [
                    {"tool": "get_item", "args": {"ref": f"yt:{VID_GOOD}"}}
                ]
                assert [
                    entry["ref"] for entry in ch_yt["recent_outliers"]
                ] == [
                    f"yt:{VID_GOOD}",
                    f"yt:{VID_GOOD}",
                    f"yt:{VID_COVERED}",
                ]
                assert ch_yt["recent_outliers"][0] == {
                    "ref": f"yt:{VID_GOOD}",
                    "title": "Multi-agent systems with leidenalg",
                    **item_yt["alerts"][0],
                }

                # 10. search_channels
                found_ch, _ = await mcp_tools.search_channels(
                    session, has_family=True, limit=10
                )
                found_refs = {c["channel_ref"] for c in found_ch["channels"]}
                assert "@mcp_seed_a" in found_refs
                assert f"yt:{YT_SEED}" in found_refs
                assert "@mcp_rejected" not in found_refs
                assert "@mcp_vacancies" not in found_refs
        finally:
            await db.dispose()

    asyncio.run(exercise())


def test_keyword_ties_go_to_the_newer_item_and_name_their_words(
    migrated: URL,
) -> None:
    """Items matching the same words weigh the same: the newer stands first,
    and a hit names which words it matched, which its score cannot say."""
    url_str = migrated.render_as_string(hide_password=False)

    async def exercise() -> None:
        db = Database(url_str)
        try:
            async with db.session() as session:
                spec = mcp_tools.build_search_spec(
                    source="tg", limit=10, now=NOW
                )
                one, _ = await mcp_tools.search_content(
                    session, query="leidenalg", mode="keyword", spec=spec
                )
                older, newer = "tg:201:9", "tg:201:10"
                assert [item["ref"] for item in one["items"]] == [newer, older]
                assert len({item["score"] for item in one["items"]}) == 1
                assert one["items"][0]["matched_words"] == ["leidenalg"]

                # Two words, each matched by a different post: the hit says
                # which word it was that matched, in the query's order.
                words = await lexemes(session, "leidenalg distributed")
                assert len(words) == 2
                two, _ = await mcp_tools.search_content(
                    session,
                    query="leidenalg distributed",
                    mode="keyword",
                    spec=spec,
                )
                by_ref = {item["ref"]: item for item in two["items"]}
                assert by_ref[newer]["matched_words"] == [words[0]]
                assert by_ref["tg:202:20"]["matched_words"] == [words[1]]
        finally:
            await db.dispose()

    asyncio.run(exercise())


def test_channel_search_cuts_no_platform_first_and_says_when_cut(
    migrated: URL,
) -> None:
    """Telegram's matches were listed before YouTube's and the whole cut to
    the limit, so a small limit never showed a YouTube channel; and nothing
    said a cut had happened."""
    url_str = migrated.render_as_string(hide_password=False)

    async def exercise() -> None:
        db = Database(url_str)
        try:
            async with db.session() as session:
                few, _ = await mcp_tools.search_channels(session, limit=2)
                assert [c["platform"] for c in few["channels"]] == ["tg", "yt"]
                assert few["truncated"] is True
                all_, _ = await mcp_tools.search_channels(session, limit=10)
                assert [c["platform"] for c in all_["channels"]] == [
                    "tg",
                    "yt",
                    "tg",
                    "tg",
                    "tg",
                ]
                assert all_["truncated"] is False
        finally:
            await db.dispose()

    asyncio.run(exercise())


def test_a_filter_naming_no_kind_or_signal_is_refused_not_answered_empty(
    migrated: URL,
) -> None:
    """The tools' own boundary: a wrong `kind` or `signal` is an error, never an empty list."""
    url_str = migrated.render_as_string(hide_password=False)

    async def exercise() -> None:
        db = Database(url_str)
        try:
            async with db.session() as session:
                with pytest.raises(
                    mcp_tools.ValidationError, match="channel's type"
                ):
                    await mcp_tools.get_outliers(session, kind="tg", now=NOW)
                with pytest.raises(
                    mcp_tools.ValidationError, match="channel's type"
                ):
                    mcp_tools.build_search_spec(kind="post", now=NOW)
                with pytest.raises(
                    mcp_tools.ValidationError, match="Invalid signal 'viral'"
                ):
                    await mcp_tools.get_outliers(
                        session, signal="viral", now=NOW
                    )
                with pytest.raises(
                    mcp_tools.ValidationError, match="Vacancy feeds"
                ):
                    await mcp_tools.search_channels(session, kind="vacancies")
                # A kind that is one filters by the channel's type, on both platforms.
                kept, _ = await mcp_tools.get_outliers(
                    session, kind="personal", now=NOW
                )
                assert {item["ref"] for item in kept["items"]} == {
                    "tg:201:10",
                    f"yt:{VID_GOOD}",
                    f"yt:{VID_COVERED}",
                }
                media, _ = await mcp_tools.get_outliers(
                    session, kind="media", now=NOW
                )
                assert media["items"] == []
        finally:
            await db.dispose()

    asyncio.run(exercise())


def test_http_auth_tools_list_quota_busy_and_no_query_leak(
    migrated: URL, caplog: pytest.LogCaptureFixture
) -> None:
    url_str = migrated.render_as_string(hide_password=False)

    async def issue_tokens() -> tuple[str, str]:
        db = Database(url_str)
        try:
            async with db.session() as session:
                active = await issue_or_rotate_token(
                    session, subscriber=SUB_ACTIVE, at=NOW
                )
                revoked = await issue_or_rotate_token(
                    session, subscriber=SUB_REVOKED, at=NOW
                )
                return active.raw_token, revoked.raw_token
        finally:
            await db.dispose()

    active_tok, revoked_tok = asyncio.run(issue_tokens())
    distinctive_query = "leidenalg unique-probe-token-phrase"

    async def exercise() -> None:
        runtime = McpRuntime(
            url_str,
            model_factory=lambda: FakeEmbeddingModel(query=vector(1.0)),  # type: ignore[arg-type,return-value]
            clock=lambda: NOW,
            daily_vector_limit=1,
            daily_transcript_limit=5,
            daily_read_limit=10,
            rate_per_minute=20,
            vector_rate_per_minute=6,
            max_concurrent_vector=1,
        )
        app = build_mcp_app(runtime)
        # Run Starlette lifespan cleanly for StreamableHTTPSessionManager.
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with (
            app._app.router.lifespan_context(app._app),  # type: ignore[attr-defined]
            httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client,
        ):
            # /healthz works unauthenticated.
            hz = await client.get("/healthz")
            assert hz.status_code == 200

            # Missing / invalid token -> 401; revoked subscriber -> 403.
            payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
            assert (await client.post("/mcp", json=payload)).status_code == 401
            assert (
                await client.post(
                    "/mcp",
                    json=payload,
                    headers={"Authorization": "Bearer itg_fake-unknown"},
                )
            ).status_code == 401
            assert (
                await client.post(
                    "/mcp",
                    json=payload,
                    headers={"Authorization": f"Bearer {revoked_tok}"},
                )
            ).status_code == 403

            headers = {
                "Authorization": f"Bearer {active_tok}",
                "Accept": "application/json, text/event-stream",
            }
            init = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                },
            )
            assert init.status_code == 200

            listed = await client.post(
                "/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            )
            assert listed.status_code == 200
            names = {t["name"] for t in listed.json()["result"]["tools"]}
            assert names == {
                "search_content",
                "get_item",
                "get_video_transcript",
                "get_top_comments",
                "find_similar",
                "get_outliers",
                "get_radar_gaps",
                "get_weekly_top",
                "get_channel",
                "search_channels",
            }

            # A client reads from the schema what it may pass: the values of
            # an enumerated argument and the bounds of a counted one.
            schema = {
                tool["name"]: tool["inputSchema"]["properties"]
                for tool in listed.json()["result"]["tools"]
            }
            search = schema["search_content"]
            assert search["source"]["enum"] == ["tg", "yt", "all"]
            assert search["lang"]["enum"] == ["ru", "en", "all"]
            assert search["mode"]["enum"] == ["hybrid", "keyword"]
            assert search["limit"]["minimum"] == 1
            assert search["limit"]["maximum"] == 25
            assert search["days"]["anyOf"][0]["minimum"] == 0
            kinds = search["kind"]["anyOf"][0]["enum"]
            assert {"personal", "community", "education"} <= set(kinds)
            assert "vacancies" not in kinds
            signals = schema["get_outliers"]["signal"]["anyOf"][0]["enum"]
            assert {"views_spike", "reaction_spike", "like_spike"} <= set(
                signals
            )
            assert schema["get_top_comments"]["limit"]["maximum"] == 50

            # A client reads from the descriptions what a call costs and how
            # many may come — the limits this runtime runs with, not defaults.
            described = {
                tool["name"]: tool["description"]
                for tool in listed.json()["result"]["tools"]
            }
            assert (
                "`vector` unit (1 a day) in hybrid mode"
                in described["search_content"]
            )
            assert (
                "`read` unit (10 a day) in keyword mode"
                in described["search_content"]
            )
            assert described["get_item"].count("`read` unit (10 a day)") == 1
            assert (
                "`transcript` unit (5 a day)"
                in described["get_video_transcript"]
            )
            assert "`vector` unit (1 a day)" in described["find_similar"]
            for description in described.values():
                assert (
                    "at most 20 calls a rolling minute, 6 of them"
                    in description
                )
                assert "over all their sessions" in description

            # First hybrid call succeeds (1/1 vector).
            call_ok = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "search_content",
                        "arguments": {
                            "query": distinctive_query,
                            "mode": "hybrid",
                        },
                    },
                },
            )
            assert call_ok.status_code == 200
            body_ok = call_ok.json()["result"]
            assert not body_ok.get("isError")
            structured = body_ok["structuredContent"]
            assert structured["quota"]["bucket"] == "vector"
            assert structured["quota"]["used"] == 1
            assert structured["quota"]["limit"] == 1
            # The rolling minute is shown beside the day.
            assert structured["quota"]["minute"] == {
                "used": 1,
                "limit": 20,
                "vector_used": 1,
                "vector_limit": 6,
            }
            assert isinstance(structured["recommended_chain"], list)

            # Second hybrid call on a fresh runtime (restart!) still fails.
            await runtime.dispose()
            runtime2 = McpRuntime(
                url_str,
                model_factory=lambda: FakeEmbeddingModel(query=vector(1.0)),  # type: ignore[arg-type,return-value]
                clock=lambda: NOW,
                daily_vector_limit=1,
            )
            app2 = build_mcp_app(runtime2)
            transport2 = httpx.ASGITransport(app=app2)  # type: ignore[arg-type]
            async with (
                app2._app.router.lifespan_context(app2._app),  # type: ignore[attr-defined]
                httpx.AsyncClient(
                    transport=transport2, base_url="http://testserver"
                ) as client2,
            ):
                call_refused = await client2.post(
                    "/mcp",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "search_content",
                            "arguments": {
                                "query": "another query",
                                "mode": "hybrid",
                            },
                        },
                    },
                )
                err_result = call_refused.json()["result"]
                assert err_result["isError"] is True
                msg = err_result["content"][0]["text"]
                assert "vector" in msg
                assert "1/1" in msg
                assert "keyword" in msg

                # Validation error spends no read quota.
                bad = await client2.post(
                    "/mcp",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 5,
                        "method": "tools/call",
                        "params": {
                            "name": "search_content",
                            "arguments": {
                                "query": "leidenalg",
                                "mode": "keyword",
                                "limit": 99,
                            },
                        },
                    },
                )
                assert bad.json()["result"]["isError"] is True
                assert (
                    "less than or equal to 25"
                    in bad.json()["result"]["content"][0]["text"]
                )

                # A value outside an enumeration is refused the same way:
                # a kind is a channel's type, so "tg" is not one.
                for tool, arguments, valid in (
                    (
                        "get_outliers",
                        {"source": "youtube"},
                        "'tg', 'yt' or 'all'",
                    ),
                    (
                        "search_content",
                        {
                            "query": "leidenalg",
                            "kind": "tg",
                            "mode": "keyword",
                        },
                        "'personal', 'aggregator', 'company'",
                    ),
                ):
                    wrong = await client2.post(
                        "/mcp",
                        headers=headers,
                        json={
                            "jsonrpc": "2.0",
                            "id": 7,
                            "method": "tools/call",
                            "params": {"name": tool, "arguments": arguments},
                        },
                    )
                    refused = wrong.json()["result"]
                    assert refused["isError"] is True
                    assert valid in refused["content"][0]["text"]

                # Keyword still works even with vector quota exhausted!
                kw = await client2.post(
                    "/mcp",
                    headers=headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 6,
                        "method": "tools/call",
                        "params": {
                            "name": "search_content",
                            "arguments": {
                                "query": "leidenalg",
                                "mode": "keyword",
                            },
                        },
                    },
                )
                kw_res = kw.json()["result"]
                assert not kw_res.get("isError")
                assert kw_res["structuredContent"]["quota"]["bucket"] == "read"
                assert kw_res["structuredContent"]["quota"]["used"] == 1
            await runtime2.dispose()

        # Verify logs and DB hold neither raw token nor query phrase.
        for record in caplog.records:
            assert active_tok not in record.getMessage()
            assert distinctive_query not in record.getMessage()

    with caplog.at_level(logging.INFO):
        asyncio.run(exercise())


def test_burst_and_busy_refusals_spend_no_daily_quota(
    migrated: URL,
) -> None:
    """In-memory burst limits and vector concurrency caps leave daily counters untouched."""
    from itgraph.db.mcp import today_usage

    url_str = migrated.render_as_string(hide_password=False)

    async def exercise() -> None:
        db = Database(url_str)
        try:
            async with db.session() as session:
                active = await issue_or_rotate_token(
                    session, subscriber=SUB_ACTIVE, at=NOW
                )
                active_tok = active.raw_token
                before = await today_usage(
                    session, subscriber=SUB_ACTIVE, now=NOW
                )
                before_busy = (
                    await session.execute(
                        text(
                            "SELECT COALESCE(busy_refusals, 0) FROM mcp_usage_days "
                            "WHERE subscriber = :sub"
                        ),
                        {"sub": SUB_ACTIVE},
                    )
                ).scalar() or 0
        finally:
            await db.dispose()

        # 1. Burst limit: total 1/min, daily read limit 10.
        runtime = McpRuntime(
            url_str,
            model_factory=lambda: FakeEmbeddingModel(query=vector(1.0)),  # type: ignore[arg-type,return-value]
            clock=lambda: NOW,
            daily_read_limit=10,
            rate_per_minute=1,
            vector_rate_per_minute=1,
        )
        app = build_mcp_app(runtime)
        headers = {
            "Authorization": f"Bearer {active_tok}",
            "Accept": "application/json, text/event-stream",
        }
        transport = httpx.ASGITransport(app=app)  # type: ignore[arg-type]
        async with (
            app._app.router.lifespan_context(app._app),  # type: ignore[attr-defined]
            httpx.AsyncClient(
                transport=transport, base_url="http://testserver"
            ) as client,
        ):
            first = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "search_content",
                        "arguments": {"query": "leidenalg", "mode": "keyword"},
                    },
                },
            )
            assert not first.json()["result"].get("isError")

            second = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "search_content",
                        "arguments": {"query": "leidenalg", "mode": "keyword"},
                    },
                },
            )
            assert second.json()["result"]["isError"] is True
            assert (
                "per minute"
                in second.json()["result"]["content"][0]["text"].lower()
            )
        await runtime.dispose()

        # 2. Vector concurrency cap: pre-acquire the sole slot so next hybrid call hits busy.
        runtime_busy = McpRuntime(
            url_str,
            model_factory=lambda: FakeEmbeddingModel(query=vector(1.0)),  # type: ignore[arg-type,return-value]
            clock=lambda: NOW,
            daily_vector_limit=10,
            max_concurrent_vector=1,
            vector_wait_seconds=0.05,
        )
        # A scan the gate let through before took seven seconds by its clock.
        moment = [0.0]
        runtime_busy.vector_gate = VectorGate(
            max_concurrent=1, wait_seconds=0.05, clock=lambda: moment[0]
        )
        async with runtime_busy.vector_gate.slot():
            moment[0] = 7.0
        app_busy = build_mcp_app(runtime_busy)
        transport_busy = httpx.ASGITransport(app=app_busy)  # type: ignore[arg-type]
        async with (
            runtime_busy.vector_gate.slot(),
            app_busy._app.router.lifespan_context(app_busy._app),  # type: ignore[attr-defined]
            httpx.AsyncClient(
                transport=transport_busy, base_url="http://testserver"
            ) as client,
        ):
            busy = await client.post(
                "/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "search_content",
                        "arguments": {"query": "leidenalg", "mode": "hybrid"},
                    },
                },
            )
            refused = busy.json()["result"]
            assert refused["isError"] is True
            message = refused["content"][0]["text"]
            assert "busy" in message.lower()
            # The refusal says how long to wait: what a search took here.
            assert "Retry in about 7 s" in message
            assert "mode='keyword'" in message
        await runtime_busy.dispose()

        # Before any scan has finished there is no figure to give.
        unmeasured = str(BusyError(typical_seconds=None))
        assert "busy" in unmeasured
        assert "once the running searches return" in unmeasured
        assert "about" not in unmeasured

        db = Database(url_str)
        try:
            async with db.session() as session:
                usage = await today_usage(
                    session, subscriber=SUB_ACTIVE, now=NOW
                )
                busy_refusals = (
                    await session.execute(
                        text(
                            "SELECT busy_refusals FROM mcp_usage_days "
                            "WHERE subscriber = :sub"
                        ),
                        {"sub": SUB_ACTIVE},
                    )
                ).scalar_one()
        finally:
            await db.dispose()
        assert usage.read_calls == before.read_calls + 1
        assert usage.vector_calls == before.vector_calls
        assert busy_refusals == before_busy + 1

    asyncio.run(exercise())
