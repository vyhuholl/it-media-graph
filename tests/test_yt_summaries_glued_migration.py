"""The revision that parts the answers stored in two languages, on a
database the migrations built.

A database of the test's own, brought to the revision before it and sown
by the test with summaries as the pass stored them from 2026-12-20, when
it parted an answer at its divider lines alone: an English summary with
its Russian under it in one text, beside summaries that are not that. What
the revision parts is read by the embedding job's own selection — on the
schema the job runs on, one revision on, where the selection has every
column it reads — and the copy of the pass's rule it freezes is held to
that rule shape by shape. The revision is what a deploy runs, once: what
the mended pass stores after it is not a later deploy's to touch.
"""

import asyncio
import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import alembic, as_role, run_as, scalar_at
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from ytfakes import channel_id, video_id

from itgraph.db.embed import due_summaries
from itgraph.embed.model import MODEL_KEY
from itgraph.yt import summaries

BEFORE = "e1bd3912ba37"
REVISION = "0ef99ba7f0a4"
# The revision after: its column, the vector of the Russian text beside a
# summary, is one the job's selection reads. The selection is asked there
# and no further, so that what a later revision does is not this test's.
SELECTION_AT = "27b5e07ca47b"
READER = "itgraph_reader"
MIGRATION = (
    Path(__file__).parent.parent
    / "src/itgraph/db/migrations/versions"
    / "0ef99ba7f0a4_part_the_answers_stored_in_two_languages.py"
)

# Written for the tests: small and patterned ids, and texts no model wrote.
CHANNEL = channel_id(1)
ENGLISH = "The video explores artificial intelligence."
RUSSIAN = "Видео исследует искусственный интеллект."
GLUED = f"{ENGLISH}\n\n{RUSSIAN}"
NAMED = "An invented summary about Яндекс.\n\nMore of it."
ALONE = "An invented summary."
FROM_A_RUSSIAN_TRACK = "Выдуманная аннотация.\n\nЕщё одно предложение."

# One row, one shape: what the pass stored, as (video, text, the text
# beside it, the track's language).
SOWN = (
    (1, GLUED, None, "en"),
    (2, ENGLISH, RUSSIAN, "en"),
    (3, NAMED, None, "en"),
    (4, ALONE, None, "en"),
    (5, FROM_A_RUSSIAN_TRACK, None, "ru"),
)

# What the revision leaves: the parted row with no vector, and every other
# as it was, with its vector.
PARTED = {
    **{
        video_id(number): (body, beside, True)
        for number, body, beside, _ in SOWN
    },
    video_id(1): (ENGLISH, RUSSIAN, False),
}

# The shapes an answer with no divider comes in — the frozen copy of the
# rule is held to the pass's on each.
SHAPES = [
    GLUED,
    f"An invented summary.\n\nMore of it.\n\n{RUSSIAN}",
    f"English.\n\nMixed with Продукт names\n\n{RUSSIAN}",
    NAMED,
    ALONE,
    FROM_A_RUSSIAN_TRACK,
    f"English.\n\n{RUSSIAN}\n\nЕщё абзац.",
    "English.\n  \n  Russian текст.\n",
    "English.\n\n\nРусский текст.\n",
    f"{RUSSIAN}\n\n{ENGLISH}",
]


def _revision() -> Any:
    """The revision file itself, for the statements it freezes."""
    spec = importlib.util.spec_from_file_location("part_the_glued", MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _video(number: int, lang: str) -> str:
    return f"""
INSERT INTO yt_raw_videos (video_id, payload, fetched_at, discovered_at, discovered_via)
VALUES ('{video_id(number)}',
        '{{"snippet": {{"title": "An invented title", "channelId": "{CHANNEL}",
                      "publishedAt": "2026-12-20T12:00:00Z"}},
          "contentDetails": {{"duration": "PT10M0S"}}}}',
        '2026-12-20 12:00+00', '2026-12-20 12:00+00', 'count');
INSERT INTO yt_raw_subtitles (video_id, lang, language, kind, lines, fetched_at)
VALUES ('{video_id(number)}', '{lang}', '{lang}', 'asr',
        '[{{"start": 0, "duration": 1500, "text": "An invented line."}}]',
        '2026-12-20 13:00+00');
"""


def _summary(number: int, body: str, beside: str | None, lang: str) -> str:
    """A video's summary as the pass writes one, with the vector the
    embedding job made of it."""
    russian = "NULL" if beside is None else f"$q${beside}$q$"
    return f"""
INSERT INTO yt_video_summaries
    (video_id, lang, track_read_at, summarizer_key, text, text_ru,
     input_tokens, output_tokens, summarized_at, vec, model_key, embedded_at)
VALUES ('{video_id(number)}', '{lang}', '2026-12-20 13:00+00',
        'fake-summarizer', $q${body}$q$, {russian}, 400, 60,
        '2026-12-20 22:50+00', decode('00', 'hex'), '{MODEL_KEY}',
        '2026-12-21 04:00+00');
"""


def _sown() -> str:
    return "".join(
        _video(number, lang) + _summary(number, body, beside, lang)
        for number, body, beside, lang in SOWN
    )


def _russian_vectors() -> str:
    """The vector of the text beside a summary, wherever a row has that
    text — the same byte the sowing gives the English one — so that no row
    is due for a Russian vector alone: what the revision cleared, and that
    alone, is left to make the parted row due."""
    return """
UPDATE yt_video_summaries
   SET vec_ru = decode('00', 'hex') WHERE text_ru IS NOT NULL;
"""


def _summaries(url: URL) -> dict[str, tuple[str, str | None, bool]]:
    """Every summary by its video: its text, the text beside it, and
    whether a vector is stored."""

    async def rows(
        session: AsyncSession,
    ) -> dict[str, tuple[str, str | None, bool]]:
        found = await session.execute(
            text("SELECT video_id, text, text_ru, vec FROM yt_video_summaries")
        )
        return {
            row.video_id: (row.text, row.text_ru, row.vec is not None)
            for row in found
        }

    return asyncio.run(as_role(url, READER, rows))


def _due(url: URL) -> list[str]:
    """What the embedding job finds due: its own selection."""

    async def due(session: AsyncSession) -> list[str]:
        return [
            row.video_id for row in await due_summaries(session, MODEL_KEY, 64)
        ]

    return asyncio.run(as_role(url, READER, due))


def _parted(url: URL, answer: str) -> tuple[str, str] | None:
    """What the revision's frozen copy makes of an answer: the function
    created as the revision creates it, and asked in the same session."""

    async def asked() -> tuple[str, str] | None:
        engine = create_async_engine(url)
        try:
            async with (
                engine.connect() as connection,
                AsyncSession(connection) as session,
            ):
                await session.execute(text(_revision().PART_TWO_LANGUAGES))
                found = await session.execute(
                    text("SELECT pg_temp.part_two_languages(:answer)"),
                    {"answer": answer},
                )
                parts = found.scalar()
                return None if parts is None else (parts[0], parts[1])
        finally:
            await engine.dispose()

    return asyncio.run(asked())


@pytest.fixture
def migrated(migrated_database: Callable[..., URL]) -> URL:
    """A database of the test's own, at the revision before the one under
    test, so that this one is what the upgrade runs."""
    return migrated_database("yt_summaries_glued", to=BEFORE, own=True)


def test_the_summary_stored_in_two_languages_is_parted_and_due_again(
    migrated: URL,
) -> None:
    asyncio.run(run_as(migrated, _sown()))

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr

    # The two texts in their columns and no vector; a summary that names a
    # thing in Cyrillic, one in English alone and one from a Russian track
    # are not that, and keep their vectors.
    assert _summaries(migrated) == PARTED

    # What the embedding job finds due, by its own selection: the parted
    # row alone, by what the revision cleared — its vector and the
    # model's name — every other row having its vectors, of both its
    # texts where two are stored, and the model's name.
    up = alembic(migrated, "upgrade", SELECTION_AT)
    assert up.returncode == 0, up.stdout + up.stderr
    asyncio.run(run_as(migrated, _russian_vectors()))
    assert _due(migrated) == [video_id(1)]

    # What the unmended pass stored is not a later deploy's to touch: the
    # revision has run.
    asyncio.run(
        run_as(migrated, _video(6, "en") + _summary(6, GLUED, None, "en"))
    )
    later = alembic(migrated, "upgrade", SELECTION_AT)
    assert later.returncode == 0, later.stdout + later.stderr
    assert "Running upgrade" not in later.stdout + later.stderr
    assert _summaries(migrated)[video_id(6)] == (GLUED, None, True)
    assert _due(migrated) == [video_id(1)]


def test_the_revision_goes_down_and_up_again(migrated: URL) -> None:
    asyncio.run(run_as(migrated, _sown()))

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr
    # The downgrade does nothing: the texts are where the pass puts them.
    assert _summaries(migrated) == PARTED

    up = alembic(migrated, "upgrade", REVISION)
    assert up.returncode == 0, up.stdout + up.stderr
    assert (
        asyncio.run(
            scalar_at(migrated, "SELECT version_num FROM alembic_version")
        )
        == REVISION
    )
    assert _summaries(migrated) == PARTED


@pytest.mark.parametrize("shape", SHAPES)
def test_the_frozen_copy_parts_an_answer_as_the_pass_does(
    migrated: URL, shape: str
) -> None:
    expected = summaries._in_two(shape)

    assert _parted(migrated, shape) == (
        expected if expected[1] is not None else None
    )
