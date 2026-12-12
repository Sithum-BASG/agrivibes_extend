"""The long-term store that holds farmer facts: Postgres when DATABASE_URL is set, in memory otherwise."""

import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from urllib.parse import urlsplit

import psycopg
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.store.postgres.aio import AsyncPostgresStore
from psycopg_pool import PoolTimeout

logger = logging.getLogger(__name__)

# How long the startup check may wait for Postgres before giving up.
CONNECT_TIMEOUT_S = 5


@asynccontextmanager
async def open_store(database_url: str) -> AsyncIterator[BaseStore]:
    """Opens the store for the lifetime of the app and closes it afterwards.

    Args:
        database_url: A Postgres URL such as `postgresql://user:password@host:5432/db`.
            Empty means no database: facts are kept in process memory.

    Yields:
        The store, with its tables created on first use.

    Raises:
        RuntimeError: Postgres could not be reached. The message names the host, never the password.
    """
    if not database_url:
        logger.warning("DATABASE_URL is not set: facts are in memory and will not survive a restart")
        yield InMemoryStore()
        return

    async with AsyncExitStack() as stack:
        try:
            # Fail fast with a clear message, rather than waiting for the pool to time out in the background.
            probe = await psycopg.AsyncConnection.connect(database_url, connect_timeout=CONNECT_TIMEOUT_S)
            await probe.close()
            store = await stack.enter_async_context(
                AsyncPostgresStore.from_conn_string(database_url, pool_config={"min_size": 1, "max_size": 5})
            )
            await store.setup()
        except (psycopg.Error, PoolTimeout):
            # `from None`: psycopg's own message can repeat parts of the URL.
            raise RuntimeError(
                f"Could not reach Postgres at {_host(database_url)}. Start it with: docker compose up -d postgres"
            ) from None
        yield store


def _host(database_url: str) -> str:
    """The host part of the URL, for error messages that must not leak the password."""
    try:
        return urlsplit(database_url).hostname or "an unknown host"
    except ValueError:
        return "an unknown host"
