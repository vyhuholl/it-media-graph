"""The revision behind `bot_search_trials` and the bot's search grants,
on a database the migrations built.

Under `itgraph_bot`: the functions of `db.bot_trials` succeed, `used`
and the three moments are updatable while `account` is not,
`has_column_privilege` holds for every column the ranker, `lines()`, and
`yt_radar.video_vectors` name, and the ranker itself runs as
`itgraph_bot` — so a grant left out fails by its statement.
"""

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, datetime

import pytest
from conftest import alembic, as_role, run_as, scalar_at
from embedfakes import FakeEmbeddingModel, vector
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from itgraph.config import settings
from itgraph.db.bot_trials import (
    mark_requested,
    remaining,
    spend,
    was_requested,
)
from itgraph.db.yt_radar import video_vectors
from itgraph.embed.model import MODEL_KEY
from itgraph.embed.rank import EVERY, ONE, _lists, _Phrasing
from itgraph.embed.search import Lang, _decode

BOT = "itgraph_bot"
READER = "itgraph_reader"
BEFORE = "31947c9a5de9"
AT = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
ACCOUNT = "test-role-account-1"
VIDEO = "fakeRoleV01"
YT_CHANNEL = "UCfakeRole00000000000001"

VEC_HEX = "\\x" + vector(1.0).hex()

SEED = f"""
INSERT INTO tg_channels (tg_id, username, title, status, kind, lang, discovered_via)
VALUES (101, 'fake_role_tg', 'Role TG', 'seed', 'personal', 'ru', 'manual');
INSERT INTO tg_raw_messages (channel_id, msg_id, payload)
VALUES (101, 1, '{{"id": 1, "message": "A synthetic post long enough to rank", "date": "2026-12-20T12:00:00+00:00"}}');
INSERT INTO tg_post_embeddings (channel_id, msg_id, model_key, vec)
VALUES (101, 1, '{MODEL_KEY}', '{VEC_HEX}');
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('{YT_CHANNEL}', 'seed', 'personal', 'en', 'manual');
INSERT INTO yt_raw_channels (channel_id, payload, fetched_at)
VALUES ('{YT_CHANNEL}', '{{"snippet": {{"title": "Role YT"}}}}', '2026-12-20 12:00+00');
INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{VIDEO}',
        '{{"snippet": {{"channelId": "{YT_CHANNEL}", "title": "Role Video", "publishedAt": "2026-12-20T12:00:00Z"}}}}',
        '2026-12-20 12:00+00', '2026-12-20 12:00+00', 'first');
INSERT INTO yt_video_embeddings (video_id, model_key, content_hash, vec)
VALUES ('{VIDEO}', '{MODEL_KEY}', repeat('a', 64), '{VEC_HEX}');
INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
VALUES ('{VIDEO}', 'en', 'en', 'asr',
        '[{{"start": 60000, "duration": 1000, "text": "an invented subtitle line"}}]',
        '2026-12-20 12:00+00');
INSERT INTO yt_subtitle_embeddings (video_id, lang, track_read_at, model_key)
VALUES ('{VIDEO}', 'en', '2026-12-20 12:00+00', '{MODEL_KEY}');
INSERT INTO yt_subtitle_chunk_embeddings (video_id, chunk_no, first_line, last_line, vec)
VALUES ('{VIDEO}', 1, 0, 0, '{VEC_HEX}');
INSERT INTO yt_video_summaries (video_id, lang, track_read_at, summarizer_key,
                                text, text_ru, input_tokens, output_tokens,
                                summarized_at, model_key, vec, vec_ru)
VALUES ('{VIDEO}', 'en', '2026-12-20 12:00+00', '{settings.youtube_summaries_model}',
        'An invented summary.', 'Выдуманная сводка.', 1, 1,
        '2026-12-20 12:00+00', '{MODEL_KEY}', '{VEC_HEX}', '{VEC_HEX}');
"""

# Every table and column the ranker, `lines()`, and `yt_radar.video_vectors`
# name, asserted with `has_column_privilege`.
REQUIRED_SELECTS: dict[str, tuple[str, ...]] = {
    "tg_post_embeddings": ("channel_id", "msg_id", "model_key", "vec"),
    "yt_video_embeddings": ("video_id", "model_key", "vec"),
    "yt_subtitle_chunk_embeddings": (
        "video_id",
        "chunk_no",
        "first_line",
        "last_line",
        "vec",
    ),
    "yt_subtitle_embeddings": ("video_id", "lang", "model_key"),
    "yt_raw_subtitles": ("video_id", "lang", "lines", "fetched_at"),
    "yt_video_summaries": (
        "video_id",
        "lang",
        "track_read_at",
        "summarizer_key",
        "model_key",
        "vec",
        "vec_ru",
    ),
    "tg_channels": ("tg_id", "username", "title", "status", "kind", "lang"),
    "tg_raw_messages": ("channel_id", "msg_id", "payload"),
    "yt_raw_videos": ("video_id", "payload"),
    "yt_channels": ("channel_id", "lang"),
    "yt_raw_channels": ("channel_id", "payload"),
}


@pytest.fixture(scope="module")
def migrated(migrated_database: Callable[..., URL]) -> Iterator[URL]:
    yield migrated_database("bot_trials_role", SEED)


def test_bot_trials_functions_succeed_under_bot_role(migrated: URL) -> None:
    async def exercise(
        session: AsyncSession,
    ) -> tuple[int, int | None, int, bool, bool]:
        before = await remaining(session, ACCOUNT, limit=10)
        spent = await spend(session, ACCOUNT, limit=10, at=AT)
        after = await remaining(session, ACCOUNT, limit=10)
        first = await mark_requested(session, ACCOUNT, at=AT)
        second = await mark_requested(session, ACCOUNT, at=AT)
        assert await was_requested(session, ACCOUNT)
        return before, spent, after, first, second

    assert asyncio.run(as_role(migrated, BOT, exercise)) == (
        10,
        1,
        9,
        True,
        False,
    )


def test_account_cannot_be_updated_by_bot_role(migrated: URL) -> None:
    asyncio.run(
        run_as(
            migrated,
            "INSERT INTO bot_search_trials (account, used) VALUES ('test-upd-1', 0); "
            "UPDATE bot_search_trials SET used = 1, first_used_at = now(), "
            "last_used_at = now(), access_requested_at = now() "
            "WHERE account = 'test-upd-1'",
            role=BOT,
        )
    )
    with pytest.raises(DBAPIError, match="permission denied"):
        asyncio.run(
            run_as(
                migrated,
                "UPDATE bot_search_trials SET account = 'test-upd-2'",
                role=BOT,
            )
        )


def test_bot_holds_select_on_every_search_column(migrated: URL) -> None:
    async def check(session: AsyncSession) -> list[str]:
        from sqlalchemy import text

        missing: list[str] = []
        for table, columns in REQUIRED_SELECTS.items():
            for column in columns:
                allowed = await session.scalar(
                    text(
                        "SELECT has_column_privilege(:role, :table, :col, 'SELECT')"
                    ),
                    {"role": BOT, "table": table, "col": column},
                )
                if not allowed:
                    missing.append(f"{table}.{column}")
        return missing

    assert asyncio.run(as_role(migrated, BOT, check)) == []


def test_ranker_and_video_vectors_run_as_bot_role(migrated: URL) -> None:
    query = _decode(FakeEmbeddingModel(query=vector(1.0)).embed_query("q"))

    async def run(session: AsyncSession) -> tuple[int, int, bool, bool, int]:
        phrased = (_Phrasing(query),)
        lists = await _lists(
            session,
            phrased,
            keys=EVERY,
            top=5,
            model_key=MODEL_KEY,
            block=2,
            now=AT,
            without=None,
        )
        similar = await _lists(
            session,
            phrased,
            keys=ONE,
            top=5,
            model_key=MODEL_KEY,
            block=2,
            now=AT,
            without=VIDEO,
        )
        # The two languages' lanes, each by its phrasing and by its
        # phrasing's words, read no table the one phrasing does not.
        translated = await _lists(
            session,
            (
                _Phrasing(query, Lang.RU, ("заметк",)),
                _Phrasing(query, Lang.EN, ("role",)),
            ),
            keys=EVERY,
            top=5,
            model_key=MODEL_KEY,
            block=2,
            now=AT,
            without=None,
        )
        vectors = await video_vectors(
            session, video_ids=[VIDEO], model_key=MODEL_KEY
        )
        found = vectors[VIDEO]
        return (
            len(lists.posts[ONE[0]]),
            len(lists.videos[ONE[0]]),
            len(similar.videos[ONE[0]]) == 0,
            found.title is not None and found.summary is not None,
            len(translated.videos[EVERY[0]]),
        )

    assert asyncio.run(as_role(migrated, BOT, run)) == (1, 1, True, True, 1)


def test_reader_selects_bot_search_trials(migrated: URL) -> None:
    asyncio.run(
        run_as(migrated, "SELECT * FROM bot_search_trials", role=READER)
    )


def test_revision_goes_down_and_up_again(migrated: URL) -> None:
    def table_count() -> object:
        return asyncio.run(
            scalar_at(
                migrated,
                "SELECT count(*) FROM information_schema.tables "
                "WHERE table_name = 'bot_search_trials'",
            )
        )

    assert table_count() == 1
    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    assert table_count() == 0

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    assert table_count() == 1
    assert (
        asyncio.run(
            as_role(migrated, BOT, lambda s: remaining(s, ACCOUNT, limit=10))
        )
        == 10
    )
