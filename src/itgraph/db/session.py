"""Database access. Engines and sessions are built here, nowhere else."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from itgraph.config import settings
from itgraph.db.payload import dump

__all__ = ["Database"]


class Database:
    """Owns one engine and its session factory.

    The caller (a CLI command, a worker, a test fixture) creates one and
    disposes it when done — there is no module-level engine to leak
    connections across event loops.

    The engine writes every JSON value through ``dump``: a payload with a
    NUL character in it would fail as a whole on its way to PostgreSQL.
    """

    def __init__(
        self,
        url: str | None = None,
        *,
        echo: bool = False,
        statement_timeout_ms: int | None = None,
    ) -> None:
        connect_args = (
            {
                "server_settings": {
                    "statement_timeout": str(statement_timeout_ms)
                }
            }
            if statement_timeout_ms is not None
            else {}
        )
        self._engine: AsyncEngine = create_async_engine(
            url or str(settings.database_url),
            echo=echo,
            json_serializer=dump,
            connect_args=connect_args,
        )
        self._session_factory = async_sessionmaker(
            self._engine, expire_on_commit=False
        )

    @property
    def engine(self) -> AsyncEngine:
        return self._engine

    @asynccontextmanager
    async def session(self) -> AsyncIterator[AsyncSession]:
        """Commit on success. An exception leaves the session to close,
        and closing rolls back whatever is pending."""
        async with self._session_factory() as session:
            yield session
            await session.commit()

    async def dispose(self) -> None:
        await self._engine.dispose()
