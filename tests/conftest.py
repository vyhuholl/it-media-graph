"""Shared fixtures.

No network: Telethon is mocked. Postgres is real, but always a throwaway
database whose name ends in ``_test``.
"""

import asyncio
import json
import os
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from dotenv import load_dotenv

# itgraph.config validates on import, so the environment has to be complete
# before anything from the package is imported. Values already present
# (a developer's shell) win — these are only fallbacks.
#
# `.env` is read first, and it has to be: the fallback below is the
# compose file's *default* password, which is what a laptop running
# `docker compose up` with no `.env` gets. A deployed host has a real
# password, and a fallback set before pydantic-settings reads the file
# takes priority over the file — so on that host every test failed to
# connect while the working database sat there answering. Nothing here
# weakens `test_database_url`: whatever URL arrives, the suffix rail
# still redirects it at the `_test` sibling.
load_dotenv(Path(__file__).parent.parent / ".env", override=False)

os.environ.setdefault("TELEGRAM_API_ID", "0")
os.environ.setdefault("TELEGRAM_API_HASH", "test-api-hash")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+asyncpg://itgraph:itgraph@localhost:5433/itgraph",
)

from sqlalchemy import text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from tgfakes import FakeTelegramClient
from ytfakes import FakeYouTube, no_sleep

from itgraph.config import settings

# Imported for its side effect: it attaches the view DDL to
# `Base.metadata`, so `create_all` below builds it the way a migration
# would. Without this the test schema is missing `tg_channel_families` and
# every family query fails on a database that looks otherwise complete.
from itgraph.db import session as db_session
from itgraph.db import tg_session_lease as session_lease_module
from itgraph.db import views as _views  # noqa: F401
from itgraph.db.models import Base, YtCommand
from itgraph.db.session import Database
from itgraph.yt import client as yt_client
from itgraph.yt.client import youtube

MAINTENANCE_DATABASE = "postgres"
FIXTURES = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).parent.parent

# Held around every Alembic run a test makes on a database of its own. The
# revisions create roles and set their options, and a role is the
# cluster's: two workers creating one at the same moment collide inside
# its `IF NOT EXISTS`, and two setting its options fail with "tuple
# concurrently updated". Any number: it only has to be the same for every
# worker.
MIGRATION_LOCK = 720_306_941


def alembic(
    url: URL, *args: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Alembic against ``url``, holding the migration lock while it runs."""

    def run() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=REPO_ROOT,
            env={
                **os.environ,
                **(env or {}),
                "DATABASE_URL": url.render_as_string(hide_password=False),
            },
            capture_output=True,
            text=True,
            timeout=180,
            check=False,
        )

    async def locked() -> subprocess.CompletedProcess[str]:
        admin = create_async_engine(
            url.set(database=MAINTENANCE_DATABASE),
            isolation_level="AUTOCOMMIT",
        )
        try:
            async with admin.connect() as conn:
                await conn.execute(
                    text(f"SELECT pg_advisory_lock({MIGRATION_LOCK})")
                )
                try:
                    return await asyncio.to_thread(run)
                finally:
                    await conn.execute(
                        text(f"SELECT pg_advisory_unlock({MIGRATION_LOCK})")
                    )
        finally:
            await admin.dispose()

    return asyncio.run(locked())


def quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


async def as_admin(url: URL, *statements: str) -> None:
    """Statements on the maintenance database, each its own transaction."""
    engine = create_async_engine(
        url.set(database=MAINTENANCE_DATABASE), isolation_level="AUTOCOMMIT"
    )
    try:
        async with engine.connect() as conn:
            for statement in statements:
                await conn.execute(text(statement))
    finally:
        await engine.dispose()


def drop_database(url: URL) -> None:
    name = url.database
    assert name is not None and name.endswith("_test")
    asyncio.run(
        as_admin(url, f"DROP DATABASE IF EXISTS {quoted(name)} WITH (FORCE)")
    )


# The databases this process ran the revisions on, by the revision each
# stops at: every database a module builds is a copy of one, so the
# revisions run once per process for each revision asked for and not once
# per module (in one run of the suite, 2026-12-20, 45 builds were made for
# six revisions, 13 after), and where a build is a second and more under
# the lock above, a copy is 70 ms. One per process, not one for the run: a
# worker's templates are named after its own databases, so a run started
# beside another, or a single file run beside the suite, touches none of
# another run's.
_TEMPLATES: dict[str, str] = {}
# The name the templates are under, once this process has asked for any.
_STEM: str | None = None


async def drop_templates(stem: str) -> None:
    """Every template under ``stem``'s name: this process's own, or the
    ones a run that was killed left behind."""
    pattern = stem.replace("_", r"\_") + r"\_tpl\_%\_test"
    url = test_database_url()
    engine = create_async_engine(
        url.set(database=MAINTENANCE_DATABASE), isolation_level="AUTOCOMMIT"
    )
    try:
        async with engine.connect() as conn:
            names = await conn.execute(
                text(
                    "SELECT datname FROM pg_database WHERE datname LIKE :pattern"
                ),
                {"pattern": pattern},
            )
            for (name,) in names:
                await conn.execute(
                    text(
                        f"DROP DATABASE IF EXISTS {quoted(name)} WITH (FORCE)"
                    )
                )
    finally:
        await engine.dispose()


async def copy(url: URL, template: str) -> None:
    """``url`` as a copy of ``template``, whatever was at ``url`` gone.

    A copy carries the tables, their grants and the revision table; what
    is granted on the database itself it does not, that being the
    cluster's one row for the database, so it is granted again, as the
    template has it.
    """
    name = url.database
    assert name is not None
    name = quoted(name)
    engine = create_async_engine(
        url.set(database=MAINTENANCE_DATABASE), isolation_level="AUTOCOMMIT"
    )
    try:
        async with engine.connect() as conn:
            await conn.execute(
                text(f"DROP DATABASE IF EXISTS {name} WITH (FORCE)")
            )
            await conn.execute(
                text(f"CREATE DATABASE {name} TEMPLATE {quoted(template)}")
            )
            granted = await conn.execute(
                text(
                    "SELECT r.rolname, a.privilege_type, a.is_grantable"
                    " FROM pg_database d, aclexplode(d.datacl) a"
                    " LEFT JOIN pg_roles r ON r.oid = a.grantee"
                    " WHERE d.datname = :template"
                ),
                {"template": template},
            )
            for role, privilege, grantable in granted:
                await conn.execute(
                    text(
                        f"GRANT {privilege} ON DATABASE {name} TO"
                        f" {quoted(role) if role is not None else 'PUBLIC'}"
                        + (" WITH GRANT OPTION" if grantable else "")
                    )
                )
    finally:
        await engine.dispose()


def from_template(url: URL, to: str = "head") -> None:
    """Make ``url`` a database the migrations built up to ``to``.

    A copy of the template for ``to``, which the first to ask for it in
    this process builds — the revisions run for real, on a database of
    their own — and a failed build leaves nothing for the next to copy.
    """
    database = url.database
    assert database is not None and database.endswith("_test")
    assert to.replace("_", "").isalnum(), to
    stem = test_database_url().database
    assert stem is not None
    stem = stem.removesuffix("_test")
    global _STEM
    if _STEM is None:
        try:
            asyncio.run(drop_templates(stem))
        except (OSError, SQLAlchemyError) as exc:
            pytest.skip(f"Postgres is not reachable: {exc}")
        _STEM = stem
    if to not in _TEMPLATES:
        template = f"{stem}_tpl_{to}_test"
        drop_database(url.set(database=template))
        asyncio.run(as_admin(url, f"CREATE DATABASE {quoted(template)}"))
        done = alembic(url.set(database=template), "upgrade", to)
        assert done.returncode == 0, done.stdout + done.stderr
        _TEMPLATES[to] = template
    asyncio.run(copy(url, _TEMPLATES[to]))


@pytest.fixture(scope="session", autouse=True)
def templates_dropped() -> Iterator[None]:
    """The templates a process built go with its session: by name, that the
    one a failed build left behind goes with them, though it was never
    kept in the count."""
    yield
    if _STEM is not None:
        asyncio.run(drop_templates(_STEM))


def test_database_url() -> URL:
    """The configured URL, redirected at the ``_test`` database.

    The suffix check is the safety rail that keeps a mistyped
    ``DATABASE_URL`` from dropping the real database. Never weaken it.

    Under xdist every worker gets a database of its own. Tests empty the
    tables between runs rather than dropping the database, and shared
    tables would mean one worker's cleanup wiping another worker's rows
    mid-test. The suffix is stripped and re-added rather than appended
    to, so a `DATABASE_URL` already pointing at a `_test` database yields
    `itgraph_gw0_test` and not `itgraph_test_gw0_test`.
    """
    url = make_url(str(settings.database_url))
    name = url.database or ""
    name = name.removesuffix("_test")
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    name = f"{name}_{worker}_test" if worker else f"{name}_test"
    if not name.endswith("_test"):  # pragma: no cover - defensive
        raise RuntimeError(f"refusing to use database {name!r} for tests")
    return url.set(database=name)


@pytest.fixture(scope="module")
def migrated_database() -> Iterator[Callable[..., URL]]:
    """A database the migrations built, of the module's own.

    What a role module puts under test is what the revisions grant, and
    the suite's shared schema comes from `create_all`, which grants
    nothing. Called as ``migrated_database("buttons")`` it names the
    database after the module, keeping the worker's own prefix and the
    `_test` ending; a second argument sows rows, as the owner, before the
    first test sees it. ``to`` names the revision to stop at, for a
    module that puts the one after it under test. One database per
    suffix, dropped when the module ends. Module-scoped, as the copies it
    replaces were.

    ``own=True`` gives the calling test a database of its own all the
    same, sown the same: for a test that starts from where the module
    starts, which the tests before it may have upgraded or written to.
    """

    built: dict[str, URL] = {}
    serial = count()

    async def sow(url: URL, script: str) -> None:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as conn:
                for statement in filter(
                    None, (s.strip() for s in script.split(";"))
                ):
                    await conn.execute(text(statement))
        finally:
            await engine.dispose()

    def build(
        suffix: str, seed: str = "", *, to: str = "head", own: bool = False
    ) -> URL:
        if own:
            suffix = f"{suffix}_{next(serial)}"
        if suffix not in built:
            base = test_database_url()
            assert base.database is not None
            url = base.set(
                database=f"{base.database.removesuffix('_test')}_{suffix}_test"
            )
            from_template(url, to)
            if seed:
                asyncio.run(sow(url, seed))
            built[suffix] = url
        return built[suffix]

    try:
        yield build
    finally:
        for url in built.values():
            drop_database(url)


async def run_as(url: URL, script: str, *, role: str | None = None) -> None:
    """Statements in one transaction, as ``role`` if given; rolled back
    when a role is given, so a test leaves the rows as they were."""
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            if role:
                await conn.execute(text(f"SET LOCAL ROLE {role}"))
            for statement in filter(
                None, (s.strip() for s in script.split(";"))
            ):
                await conn.execute(text(statement))
            if role:
                await transaction.rollback()
            else:
                await transaction.commit()
    finally:
        await engine.dispose()


async def as_role[T](
    url: URL, role: str, call: Callable[[AsyncSession], Awaitable[T]]
) -> T:
    """What ``call`` returns with a session under ``role`` — the code's
    own statements, where a statement written out by hand could name
    another column than the code does.

    One transaction, rolled back after: a test leaves the rows as they
    were.
    """
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            await connection.execute(text(f"SET LOCAL ROLE {role}"))
            try:
                async with AsyncSession(connection) as session:
                    return await call(session)
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


async def scalar_at(url: URL, query: str) -> object:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as conn:
            return await conn.scalar(text(query))
    finally:
        await engine.dispose()


def fake_api(monkeypatch: pytest.MonkeyPatch, fake: FakeYouTube) -> None:
    """`youtube()` over the fake API, whatever the command of a call is.

    For the tests that ride a key; without one, `youtube()` refuses
    before any client is built, and no fake is reached.
    """

    @asynccontextmanager
    async def api(database: Database, command: YtCommand, **_: object):
        async with youtube(
            database, command, transport=fake.transport(), sleep=no_sleep
        ) as client:
            yield client

    monkeypatch.setattr(yt_client, "youtube", api)


@pytest.fixture(autouse=True)
def no_session_lease(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stop any test from taking the real session lease.

    The lease is deliberately hard to bypass in production — every
    networked command goes through `connected`, which takes it — and that
    would otherwise make every CLI test open a connection to whatever
    `DATABASE_URL` points at, which is the *working* database, not the
    throwaway one. Neutralized here for the suite as a whole so no test
    has to remember.

    `SessionLease` itself is exercised directly in
    ``tests/test_tg_session_lease.py``, against the test database, and that
    module opts out of this fixture.
    """

    @asynccontextmanager
    async def nothing(command: str, **kwargs: Any) -> AsyncIterator[None]:
        yield

    monkeypatch.setattr(session_lease_module, "session_lease", nothing)


@pytest.fixture(scope="session")
def _test_schema() -> Iterator[URL]:
    """The throwaway database and its schema, built once for the run.

    Once, not per test: building it — its tables, their enums and the view —
    costs far more than emptying it for the next test does, and rebuilt for
    each of the ~340 tests that then touched Postgres (eighteen tables then),
    it was two thirds of the suite's wall clock.

    A run that is killed leaves its databases behind. That is why the
    drop below runs before the create as well as after: the next run
    reclaims what the last one could not.

    Setup runs its own ``asyncio.run`` rather than being an async
    fixture: a CLI test drives the app through ``asyncio.run`` too, and
    that cannot start while a fixture's loop is still running.
    """
    url = test_database_url()
    name = url.database
    assert name is not None and name.endswith("_test")
    admin_url = url.set(database=MAINTENANCE_DATABASE)
    # FORCE, because a CLI test may have left a connection behind.
    drop = text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')

    async def create() -> None:
        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with admin.connect() as conn:
                await conn.execute(drop)
                await conn.execute(text(f'CREATE DATABASE "{name}"'))
        finally:
            await admin.dispose()

        engine = create_async_engine(url)
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
        finally:
            await engine.dispose()

    async def teardown() -> None:
        admin = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
        try:
            async with admin.connect() as conn:
                await conn.execute(drop)
        finally:
            await admin.dispose()

    try:
        asyncio.run(create())
    except (OSError, SQLAlchemyError) as exc:
        pytest.skip(f"Postgres is not reachable: {exc}")

    try:
        yield url
    finally:
        asyncio.run(teardown())


async def empty(url: URL) -> None:
    """Take what the last test left in a ``*_test`` database: its rows, and the
    place its sequences were left at. Nothing else is touched.

    Only what is there: a table no test wrote to is left as it is. Truncating
    every table was the whole cost of the clean — 360 ms of each test's setup
    once the schema had eighty tables, where asking which of them holds a row,
    or has moved a sequence, is 30 (2026-12-20, one process).
    """
    names = [table.name for table in Base.metadata.sorted_tables]
    # A column a table, saying whether it holds a row; then the tables a moved
    # sequence belongs to, since one a test emptied keeps its next id where the
    # test left it, and the next test's first id must not depend on it.
    used = text(
        "SELECT "
        + ", ".join(f'EXISTS (SELECT 1 FROM "{name}")' for name in names)
        + ", (SELECT coalesce(array_agg(c.relname), '{}') FROM pg_class s"
        " JOIN pg_namespace n ON n.oid = s.relnamespace AND n.nspname = 'public'"
        " JOIN pg_depend d ON d.objid = s.oid AND d.deptype = 'a'"
        " AND d.classid = 'pg_class'::regclass"
        " JOIN pg_class c ON c.oid = d.refobjid"
        " WHERE s.relkind = 'S' AND EXISTS (SELECT 1 FROM pg_sequences q"
        " WHERE q.schemaname = n.nspname AND q.sequencename = s.relname"
        " AND q.last_value IS NOT NULL))"
    )
    # What DROP DATABASE ... WITH (FORCE) did implicitly, and had to: a CLI
    # test can leave a connection behind, and a transaction it left open holds
    # locks the waiting below would sit on until the suite gave up.
    evict = text(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid()"
    )
    # No writer is left by the time this answers, as truncating every table
    # once waited for them: one told to end may be committing, and what it
    # writes is what the look below has to see. A share stands against a
    # writer's lock, against nothing a test reads, and is gone with this
    # transaction. The timeout is for what does not end: said, not hung on.
    waited = text(
        f"LOCK TABLE {', '.join(f'"{name}"' for name in names)} IN SHARE MODE"
    )
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            await conn.execute(evict)
            await conn.execute(text("SET LOCAL lock_timeout = '30s'"))
            await conn.execute(waited)
            answer = (await conn.execute(used)).one()
            held = [
                name
                for name, has in zip(names, answer[: len(names)], strict=True)
                if has
            ]
            moved = [
                name
                for name in answer[-1]
                if name in names and name not in held
            ]
            if held or moved:
                tables = ", ".join(f'"{name}"' for name in held + moved)
                await conn.execute(
                    text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE")
                )
    finally:
        await engine.dispose()


@pytest.fixture
def database_url(_test_schema: URL) -> Iterator[str]:
    """An empty ``*_test`` database: the project's schema, no rows.

    The same thing a freshly created database gave every test before,
    including sequences back at their start — a test that asserts on a
    generated id must not depend on how many tests ran before it.

    Emptied on the way in rather than on the way out, so a failed test
    leaves its rows behind to be looked at.
    """
    url = _test_schema
    asyncio.run(empty(url))
    yield url.render_as_string(hide_password=False)


@pytest.fixture
async def database(database_url: str) -> AsyncIterator[Database]:
    """A ``Database`` on the throwaway test database."""
    db = Database(database_url)
    try:
        yield db
    finally:
        await db.dispose()


@pytest.fixture
def cli_database(monkeypatch: pytest.MonkeyPatch, database_url: str) -> str:
    """The throwaway database, for a command that builds its own.

    The command constructs ``Database`` inside its own event loop, so it
    cannot be handed one built elsewhere: asyncpg would be bound to the
    wrong loop. Instead the constructor is pointed at the throwaway
    database, whatever argument reaches it, and the URL is returned for
    the seeds, which build their own the same way.
    """
    original = db_session.Database
    monkeypatch.setattr(
        db_session, "Database", lambda *args: original(database_url)
    )
    return database_url


@pytest.fixture
def dialog_records() -> list[dict[str, Any]]:
    """Anonymized dialog list. No real channel appears here."""
    with (FIXTURES / "dialogs.json").open(encoding="utf-8") as handle:
        records: list[dict[str, Any]] = json.load(handle)
    return records


@pytest.fixture
def telegram(dialog_records: list[dict[str, Any]]) -> FakeTelegramClient:
    return FakeTelegramClient(dialog_records)


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record sleeps instead of taking them, on both paced paths.

    Both seams: pacing gaps come from ``tg.pacing``, FloodWait sleeps
    from ``waiting_out_floods`` in ``tg.backfill``. One list, because
    what most tests want to know is simply that a run never sleeps for
    real.
    """
    from itgraph.tg import backfill as backfill_module
    from itgraph.tg import pacing as pacing_module

    taken: list[float] = []

    async def sleep(seconds: float) -> None:
        taken.append(seconds)

    monkeypatch.setattr(pacing_module.asyncio, "sleep", sleep)
    monkeypatch.setattr(backfill_module.asyncio, "sleep", sleep)
    return taken


@pytest.fixture
def no_long_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    """Switch off the rare long pause, so a band assertion is decidable.

    Tests that care about the band want the band; the long pause has its
    own test.
    """
    from itgraph.config import settings

    monkeypatch.setattr(settings, "pacing_long_pause_chance", 0.0)
