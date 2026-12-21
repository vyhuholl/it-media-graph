"""The revision behind a Telegram channel's language, on a database the
migrations built.

`tg_channels` gained `lang`, and the revision that added it labelled
every channel from its stored texts: by the rule the radar had counted on
the fly — at least half of the texts that have text holding Cyrillic is
`ru`, fewer is `en`, and no text is none. The labels are read from the
rows after the upgrade, with one channel whose half is a half only over
the texts that have text. The reader and the bot select the column, by
the table's grant. And the revision goes down and up again, the column,
the type and every label with it.

Each test starts from a database of its own, at the revision before. Ids
are small and patterned: no real channel has them.
"""

import asyncio
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

BOT = "itgraph_bot"
READER = "itgraph_reader"
# The head before the column: one step down takes it.
BEFORE = "27b5e07ca47b"
REVISION = "31947c9a5de9"

HALF = 1000000001
TENTH = 1000000002
SILENT = 1000000003
WORDLESS = 1000000004
CYRILLIC = "привет"
LATIN = "hello"
NO_TEXT = ""

LABELLED = {HALF: "ru", TENTH: "en", SILENT: None, WORDLESS: None}


def _texts(channel: int, bodies: Sequence[str]) -> str:
    """One channel's stored posts, numbered from one."""
    return ",\n".join(
        f'({channel}, {number}, \'{{"message": "{body}"}}\')'
        for number, body in enumerate(bodies, start=1)
    )


SEED = f"""
INSERT INTO tg_channels (tg_id, username, status, discovered_via) VALUES
 ({HALF}, 'fake_half', 'seed', 'manual'),
 ({TENTH}, 'fake_tenth', 'seed', 'manual'),
 ({SILENT}, 'fake_silent', 'seed', 'manual'),
 ({WORDLESS}, 'fake_wordless', 'candidate', 'manual');
INSERT INTO tg_raw_messages (channel_id, msg_id, payload) VALUES
{_texts(HALF, [CYRILLIC] * 5 + [LATIN] * 5 + [NO_TEXT] * 5)},
{_texts(TENTH, [CYRILLIC] + [LATIN] * 9)},
{_texts(WORDLESS, [NO_TEXT] * 2)};
"""

COLUMN_NAMED = (
    "SELECT count(*) FROM information_schema.columns "
    "WHERE table_name = 'tg_channels' AND column_name = 'lang'"
)
TYPE_NAMED = "SELECT count(*) FROM pg_type WHERE typname = 'tg_channel_lang'"


def _at_before(migrated_database: Callable[..., URL]) -> URL:
    """A database of the test's own, sown, at the revision before."""
    return migrated_database("tg_channel_lang", SEED, to=BEFORE, own=True)


def _alembic(url: URL, *args: str) -> None:
    done = alembic(url, *args)
    assert done.returncode == 0, done.stdout + done.stderr


async def _labels(url: URL) -> dict[int, str | None]:
    """Each channel's language, as text; ``None`` where it has none."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT tg_id, lang::text FROM tg_channels ORDER BY tg_id"
                )
            )
            return {tg_id: lang for tg_id, lang in rows}
    finally:
        await engine.dispose()


def _select_the_column(url: URL, role: str) -> Any:
    return run_as(url, "SELECT tg_id, lang FROM tg_channels", role=role)


def test_the_upgrade_labels_every_channel_from_its_texts(
    migrated_database: Callable[..., URL],
) -> None:
    url = _at_before(migrated_database)

    _alembic(url, "upgrade", REVISION)

    # The first channel's half is a half over the ten texts that have
    # text, and a third over every stored text; the second's tenth is
    # under it. A channel with no text to judge by has no language.
    assert asyncio.run(_labels(url)) == LABELLED


def test_the_reader_and_the_bot_select_the_column(
    migrated_database: Callable[..., URL],
) -> None:
    url = _at_before(migrated_database)
    _alembic(url, "upgrade", REVISION)

    # Both select the table as a table, and the column comes with it.
    for role in (READER, BOT):
        asyncio.run(_select_the_column(url, role))


def test_the_revision_goes_down_and_up_again(
    migrated_database: Callable[..., URL],
) -> None:
    url = _at_before(migrated_database)
    _alembic(url, "upgrade", REVISION)
    assert asyncio.run(_labels(url)) == LABELLED

    _alembic(url, "downgrade", BEFORE)
    # The column is gone with the type, and the reader's select with them.
    assert asyncio.run(scalar_at(url, COLUMN_NAMED)) == 0
    assert asyncio.run(scalar_at(url, TYPE_NAMED)) == 0
    with pytest.raises(DBAPIError, match="does not exist"):
        asyncio.run(_select_the_column(url, READER))

    _alembic(url, "upgrade", REVISION)
    assert asyncio.run(scalar_at(url, COLUMN_NAMED)) == 1
    assert asyncio.run(scalar_at(url, TYPE_NAMED)) == 1
    # The downgrade took every label, and the upgrade makes them again
    # from the texts, which it left alone.
    assert asyncio.run(_labels(url)) == LABELLED
