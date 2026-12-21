"""The revision behind a search that finds words too, on a database the
migrations built.

Four indexes over the stored texts, and the function the track's is built
on — and nothing stored. What is under test here is that the search's own
probes, the statements `embed.words` issues, are answered from each index:
after the upgrade, each probe's plan is a bitmap index scan naming its
index, its heap blocks exact and no row removed by a recheck. The bot
runs them under its grants — the probe of a summary reads the two texts
the bot already held. The revision goes down and up again, the indexes
and the function with it and no grant touched; and the models declare the
indexes as the revision makes them, which `alembic check` reads.

A small corpus is sown beside the four rows that hold the words, and the
planner is let see it: with four rows alone it would rather walk the
primary key and filter, whatever is switched off. Sequential scans are
put off for the plan alone, as production's sizes already make the index
the cheaper road. Ids are small and patterned, and every word made up: no
real channel, video or word is here.
"""

import asyncio
import json
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from conftest import alembic, as_role, run_as
from sqlalchemy import TextClause, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from itgraph.embed.words import _PROBES, held

BOT = "itgraph_bot"
# The head before the indexes: one step down takes them.
BEFORE = "89088ecce922"
REVISION = "1fee5fa05968"

MODEL = "fake-model"
CHANNEL = 9100000001
VIDEO = "fk000000001"
# Each kind's made-up word, and the index the revision builds for it.
WORD_OF = {
    "telegram": "floopar",
    "titles": "quiblix",
    "summaries": "zarnoth",
    "tracks": "vexlorn",
}
INDEX_OF = {
    "telegram": "ix_tg_raw_messages_words",
    "titles": "ix_yt_raw_videos_words",
    "summaries": "ix_yt_video_summaries_words",
    "tracks": "ix_yt_raw_subtitles_words",
}
# The posts sown with a vector, in the kept channels.
POSTS = 201

# Twenty channels of ten ordinary posts, a hundred videos with a
# description, thirty of them a track and twenty a summary — and in the
# first row of each kind, a made-up word.
SEED = """
INSERT INTO tg_channels (tg_id, username, status, discovered_via)
SELECT 9100000000 + g, 'fake_words_' || g, 'seed', 'manual'
  FROM generate_series(1, 20) g;
INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
SELECT 9100000000 + (g % 20) + 1, g / 20 + 1,
       jsonb_build_object('id', g,
         'message', 'an ordinary post about nothing in particular number ' || g,
         'date', '2026-12-20T12:00:00+00:00')
  FROM generate_series(1, 200) g;
INSERT INTO tg_post_embeddings (channel_id, msg_id, model_key, vec)
SELECT channel_id, msg_id, 'fake-model', decode('3c00', 'hex') FROM tg_raw_messages;
INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
VALUES (9100000001, 999,
        '{"id": 999, "message": "A post about floopar.", "date": "2026-12-20T12:00:00+00:00"}');
INSERT INTO tg_post_embeddings (channel_id, msg_id, model_key, vec)
VALUES (9100000001, 999, 'fake-model', decode('3c00', 'hex'));
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('UCfakeWords0000000000000', 'seed', 'personal', 'en', 'manual');
INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
SELECT 'fk' || lpad(g::text, 9, '0'),
       jsonb_build_object('snippet', jsonb_build_object(
         'title', CASE WHEN g = 1 THEN 'A video about quiblix'
                       ELSE 'An ordinary video number ' || g END,
         'description', '', 'channelId', 'UCfakeWords0000000000000',
         'publishedAt', '2026-12-20T12:00:00Z')),
       '2026-12-21 12:00+00', '2026-12-21 12:00+00', 'count'
  FROM generate_series(1, 100) g;
INSERT INTO yt_video_embeddings (video_id, model_key, content_hash, vec)
SELECT video_id, 'fake-model', 'fake-hash', decode('3c00', 'hex') FROM yt_raw_videos;
INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
SELECT v.video_id, 'en', 'en', 'asr',
       (SELECT jsonb_agg(jsonb_build_object('start', i * 1000, 'duration', 1000,
                      'text', 'an ordinary spoken line number ' || i))
          FROM generate_series(1, 60) i)
       || CASE WHEN v.video_id = 'fk000000001'
               THEN '[{"start": 61000, "duration": 1000, "text": "an invented line about vexlorn"}]'::jsonb
               ELSE '[]'::jsonb END,
       '2026-12-21 12:00+00'
  FROM yt_raw_videos v ORDER BY v.video_id LIMIT 30;
INSERT INTO yt_subtitle_embeddings (video_id, lang, track_read_at, model_key)
SELECT video_id, 'en', '2026-12-21 12:00+00', 'fake-model' FROM yt_raw_subtitles;
INSERT INTO yt_video_summaries (video_id, lang, track_read_at, summarizer_key, text,
                                text_ru, input_tokens, output_tokens, summarized_at,
                                model_key, vec)
SELECT video_id, 'en', '2026-12-21 12:00+00', 'fake-summarizer',
       CASE WHEN video_id = 'fk000000001' THEN 'An invented summary about zarnoth.'
            ELSE 'An ordinary invented summary.' END,
       'Выдуманная аннотация.', 1, 1, '2026-12-21 12:00+00', 'fake-model',
       decode('3c00', 'hex')
  FROM yt_raw_subtitles ORDER BY video_id LIMIT 20
"""

# What the revision builds: the indexes, by name, and the function.
BUILT = (
    "SELECT indexname FROM pg_indexes WHERE indexname LIKE '%\\_words'"
    " UNION ALL SELECT proname FROM pg_proc WHERE proname = 'track_text'"
    " ORDER BY 1"
)
# A column of the summaries the bot's list has never named.
OUTSIDE = "input_tokens"


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    url = migrated_database("search_words", SEED, to=BEFORE)
    up = alembic(url, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    # The planner sees the sown rows, as it sees production's.
    asyncio.run(
        run_as(
            url,
            "ANALYZE tg_raw_messages, tg_post_embeddings,"
            " yt_raw_videos, yt_video_embeddings,"
            " yt_raw_subtitles, yt_subtitle_embeddings,"
            " yt_video_summaries",
        )
    )
    yield url


async def _built(url: URL) -> list[str]:
    """What the revision builds, by name."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return [
                str(name)
                for name in (await conn.execute(text(BUILT))).scalars()
            ]
    finally:
        await engine.dispose()


def _alembic(url: URL, *args: str) -> None:
    done = alembic(url, *args)
    assert done.returncode == 0, done.stdout + done.stderr


def _nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    """A plan and every plan under it."""
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


async def _plan(
    url: URL, probe: TextClause, params: dict[str, Any]
) -> dict[str, Any]:
    """The plan PostgreSQL ran for a probe, with sequential scans put off:
    the sown rows are few, and would otherwise be read whole."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            try:
                await conn.execute(text("SET LOCAL enable_seqscan = off"))
                raw = await conn.scalar(
                    text("EXPLAIN (ANALYZE, FORMAT JSON) " + str(probe)),
                    params,
                )
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()
    plans = json.loads(raw) if isinstance(raw, str) else raw
    assert isinstance(plans, list) and len(plans) == 1
    return plans[0]["Plan"]


def _params(kind: str) -> dict[str, Any]:
    params: dict[str, Any] = {
        "model_key": MODEL,
        "lexeme": WORD_OF[kind],
        "limit": 2,
    }
    if kind == "telegram":
        params["channels"] = [9100000000 + g for g in range(1, 21)]
    return params


@pytest.mark.parametrize("kind", sorted(_PROBES))
def test_each_probe_is_answered_from_its_index(
    migrated: URL, kind: str
) -> None:
    plan = asyncio.run(_plan(migrated, _PROBES[kind], _params(kind)))

    scans = [n for n in _nodes(plan) if n["Node Type"] == "Bitmap Index Scan"]
    assert [scan["Index Name"] for scan in scans] == [INDEX_OF[kind]]
    heaps = [n for n in _nodes(plan) if n["Node Type"] == "Bitmap Heap Scan"]
    assert len(heaps) == 1
    # Read page by page, none so lossily that a row had to be looked at
    # again — the index answered the probe by itself.
    assert heaps[0]["Exact Heap Blocks"] >= 1
    assert heaps[0]["Lossy Heap Blocks"] == 0
    assert heaps[0]["Rows Removed by Index Recheck"] == 0


async def _probed(session: AsyncSession) -> dict[str, list[Any]]:
    words = await held(
        session,
        list(WORD_OF.values()),
        channels=[9100000000 + g for g in range(1, 21)],
        posts=POSTS,
        model_key=MODEL,
    )
    return {"posts": sorted(words.posts), "videos": sorted(words.videos)}


def test_the_bot_runs_the_probes_under_its_grants(migrated: URL) -> None:
    found = asyncio.run(as_role(migrated, BOT, _probed))

    assert found == {
        "posts": [(CHANNEL, 999)],
        "videos": [VIDEO],
    }


def test_the_bot_reads_a_summarys_two_texts_and_nothing_more(
    migrated: URL,
) -> None:
    asyncio.run(
        run_as(
            migrated, "SELECT text, text_ru FROM yt_video_summaries", role=BOT
        )
    )
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(
                migrated, f"SELECT {OUTSIDE} FROM yt_video_summaries", role=BOT
            )
        )


def test_the_models_declare_the_indexes_as_the_revision_makes_them(
    migrated: URL,
) -> None:
    _alembic(migrated, "upgrade", "head")
    try:
        checked = alembic(migrated, "check")
        assert checked.returncode == 0, checked.stdout + checked.stderr
        assert "No new upgrade operations detected." in checked.stdout
    finally:
        _alembic(migrated, "downgrade", REVISION)


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    made = sorted([*INDEX_OF.values(), "track_text"])
    assert asyncio.run(_built(migrated)) == made

    _alembic(migrated, "downgrade", BEFORE)
    assert asyncio.run(_built(migrated)) == []
    # Nothing the bot held was taken with them: the two texts were granted
    # by earlier revisions, for an alert's quote and for the radar's.
    asyncio.run(
        run_as(
            migrated, "SELECT text, text_ru FROM yt_video_summaries", role=BOT
        )
    )

    _alembic(migrated, "upgrade", REVISION)
    assert asyncio.run(_built(migrated)) == made
    assert asyncio.run(as_role(migrated, BOT, _probed)) == {
        "posts": [(CHANNEL, 999)],
        "videos": [VIDEO],
    }
