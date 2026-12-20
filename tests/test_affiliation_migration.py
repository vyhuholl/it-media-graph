"""The revision that made one family of both platforms' pairs, on a database the migrations built.

Brought to the revision before it and sown with a family of each
platform's own, it is what a deploy runs once. Read back is what the
upgrade does to the two views every reader of a family has — their rows
stay where no pair crosses the platforms, and join where one does — what
its downgrade leaves, the two views as it found them, and that a channel
created under the discovery value it adds is a record like any other. A
database of the module's own: the suite's shared schema comes from
`create_all`, and nothing in it may alter a schema.

Ids are small and patterned: no real channel has them.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass

import pytest
from conftest import alembic, run_as, scalar_at
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from ytfakes import channel_id

from itgraph.db.models import YtChannel, YtDiscoverySource
from itgraph.db.yt_channels import create_channels

BEFORE = "e33ea1b208af"

# Telegram 1 to 5 and YouTube 1 to 5. Each platform holds one family of
# its own — Telegram 4 with 5, YouTube 4 with 5 — and three channels that
# no pair of their own platform reaches.
HUB, LEFT, RIGHT = 2000000001, 2000000002, 2000000003
ALONE, MATE = 2000000004, 2000000005
YOUTUBE_HUB, LEFT_THERE, RIGHT_THERE, SOLO, PARTNER = (
    channel_id(number) for number in (1, 2, 3, 4, 5)
)
PLATFORM_VIEWS = ("tg_channel_families", "yt_channel_families")

SEED = f"""
INSERT INTO tg_channels (tg_id, username, title, status, discovered_via,
                         resolved_at)
VALUES ({HUB}, 'fake_hub', 'Fake Hub', 'seed', 'manual', now()),
       ({LEFT}, 'fake_left', 'Fake Left', 'candidate', 'forward', now()),
       ({RIGHT}, 'fake_right', 'Fake Right', 'candidate', 'forward', now()),
       ({ALONE}, 'fake_alone', 'Fake Alone', 'candidate', 'forward', now()),
       ({MATE}, 'fake_mate', 'Fake Mate', 'candidate', 'forward', now());
INSERT INTO tg_affiliation_candidates (channel_a, channel_b, score, decision,
                                       decided_at)
VALUES ({ALONE}, {MATE}, 0.5, 'confirmed', now());
INSERT INTO yt_channels (channel_id, status, kind, lang, discovered_via)
VALUES ('{YOUTUBE_HUB}', 'seed', 'personal', 'en', 'manual'),
       ('{LEFT_THERE}', 'candidate', NULL, NULL, 'manual'),
       ('{RIGHT_THERE}', 'candidate', NULL, NULL, 'manual'),
       ('{SOLO}', 'candidate', NULL, NULL, 'manual'),
       ('{PARTNER}', 'candidate', NULL, NULL, 'manual');
INSERT INTO yt_affiliation_candidates (channel_a, channel_b, score, decision,
                                       decided_at)
VALUES ('{SOLO}', '{PARTNER}', 0.5, 'confirmed', now())
"""

# The pairs across the platforms, once the revision's table is there: the
# hub on Telegram with two channels of YouTube that no YouTube pair joins,
# and the hub on YouTube with two of Telegram that no Telegram pair joins.
CROSS = f"""
INSERT INTO affiliation_candidates (tg_channel_id, yt_channel_id, score,
                                    decision, decided_at)
VALUES ({HUB}, '{LEFT_THERE}', 0.9, 'confirmed', now()),
       ({HUB}, '{RIGHT_THERE}', 0.9, 'confirmed', now()),
       ({LEFT}, '{YOUTUBE_HUB}', 0.8, 'confirmed', now()),
       ({RIGHT}, '{YOUTUBE_HUB}', 0.8, 'confirmed', now())
"""


# The two views as the revisions before this one left them: what a
# rollback has to give back.
@dataclass(frozen=True, slots=True)
class First:
    definitions: dict[str, object]
    rows: dict[str, object]


def _families(url: URL, view: str) -> object:
    """Each channel the view holds, with its family's key, in one line."""
    return asyncio.run(
        scalar_at(
            url,
            "SELECT coalesce(string_agg(channel_id::text || ' > '"
            " || family_key::text, ', ' ORDER BY channel_id::text), '')"
            f" FROM {view}",
        )
    )


def _definition(url: URL, view: str) -> object:
    return asyncio.run(
        scalar_at(url, f"SELECT pg_get_viewdef('{view}', true)")
    )


async def _create_under_affiliation(url: URL, channel: str) -> str:
    """The record `create_channels` makes under `affiliation`, and the
    source it reads back as through the model."""
    engine = create_async_engine(url)
    try:
        async with AsyncSession(engine) as session:
            created = await create_channels(
                session,
                [channel],
                discovered_via=YtDiscoverySource.AFFILIATION,
            )
            assert created == [channel]
            await session.commit()
            record = await session.get(YtChannel, channel)
            assert record is not None
            return record.discovered_via.value
    finally:
        await engine.dispose()


@pytest.fixture
def migrated(migrated_database: Callable[..., URL]) -> URL:
    """A database of the test's own, at the revision before the one under
    test — so that this one is what the upgrade runs — and sown with a
    family of each platform's own. Each test upgrades it itself, and one
    adds a channel that stays: neither is anything for another to find."""
    return migrated_database("channel_families", SEED, to=BEFORE, own=True)


@pytest.fixture
def first(migrated: URL) -> First:
    """The two views as the revision before this one left them, read
    before the test upgrades."""
    return First(
        definitions={
            view: _definition(migrated, view) for view in PLATFORM_VIEWS
        },
        rows={view: _families(migrated, view) for view in PLATFORM_VIEWS},
    )


def test_a_family_of_one_platform_keeps_its_keys_and_one_across_joins(
    migrated: URL, first: First
) -> None:
    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    # No pair crosses the platforms yet: every key is where it was.
    assert {view: _families(migrated, view) for view in PLATFORM_VIEWS} == (
        first.rows
    )

    asyncio.run(run_as(migrated, CROSS))

    # One family over both, keyed by its least key — a Telegram channel's
    # wherever the family has one.
    assert _families(migrated, "channel_families") == (
        f"{HUB} > tg:{HUB}, {LEFT} > tg:{LEFT}, {RIGHT} > tg:{LEFT},"
        f" {ALONE} > tg:{ALONE}, {MATE} > tg:{ALONE},"
        f" {YOUTUBE_HUB} > tg:{LEFT}, {LEFT_THERE} > tg:{HUB},"
        f" {RIGHT_THERE} > tg:{HUB}, {SOLO} > yt:{SOLO},"
        f" {PARTNER} > yt:{SOLO}"
    )
    # Two channels of Telegram that no Telegram pair joins are one family
    # there, through a channel of YouTube — and the same on YouTube
    # through a channel of Telegram. A family that crosses nothing keeps
    # its keys; a channel alone on its platform in its family is its own
    # key there.
    assert _families(migrated, "tg_channel_families") == (
        f"{HUB} > {HUB}, {LEFT} > {LEFT}, {RIGHT} > {LEFT},"
        f" {ALONE} > {ALONE}, {MATE} > {ALONE}"
    )
    assert _families(migrated, "yt_channel_families") == (
        f"{YOUTUBE_HUB} > {YOUTUBE_HUB}, {LEFT_THERE} > {LEFT_THERE},"
        f" {RIGHT_THERE} > {LEFT_THERE}, {SOLO} > {SOLO},"
        f" {PARTNER} > {SOLO}"
    )


def test_the_downgrade_gives_the_two_views_their_first_definitions_back(
    migrated: URL, first: First
) -> None:
    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr
    # A channel a confirmation created, under the value the revision adds.
    created = channel_id(6)
    assert asyncio.run(_create_under_affiliation(migrated, created)) == (
        YtDiscoverySource.AFFILIATION.value
    )

    down = alembic(migrated, "downgrade", BEFORE)
    assert down.returncode == 0, down.stdout + down.stderr

    # Each platform's own pairs alone again: the definitions and the keys
    # are as they were, and the view over both is gone with its table.
    assert {view: _definition(migrated, view) for view in PLATFORM_VIEWS} == (
        first.definitions
    )
    assert {view: _families(migrated, view) for view in PLATFORM_VIEWS} == (
        first.rows
    )
    assert (
        asyncio.run(
            scalar_at(migrated, "SELECT to_regclass('channel_families')")
        )
        is None
    )
    # The record stays, under a value the release before the revision
    # holds: it could not read the row otherwise.
    assert (
        asyncio.run(
            scalar_at(
                migrated,
                f"SELECT discovered_via::text FROM yt_channels WHERE channel_id = '{created}'",
            )
        )
        == YtDiscoverySource.MANUAL.value
    )

    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr


def test_a_record_is_created_under_affiliation_and_the_models_drift_not(
    migrated: URL,
) -> None:
    up = alembic(migrated, "upgrade", "head")
    assert up.returncode == 0, up.stdout + up.stderr

    assert asyncio.run(_create_under_affiliation(migrated, channel_id(7))) == (
        YtDiscoverySource.AFFILIATION.value
    )

    check = alembic(migrated, "check")
    assert check.returncode == 0, check.stdout + check.stderr
    assert "No new upgrade operations detected" in check.stdout + check.stderr
