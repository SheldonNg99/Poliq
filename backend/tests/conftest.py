from __future__ import annotations

import os
from collections.abc import AsyncIterator
from unittest import mock

import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

os.environ.setdefault("ANTHROPIC_API_KEY", "test")
os.environ.setdefault("OPENAI_API_KEY", "test")
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://rag:rag@localhost:5432/rag_test")
# Set high rate limits for tests so most tests don't hit them, except the specific rate limit tests
os.environ.setdefault("RATE_LIMIT_REGISTER_PER_HOUR", "1000")
os.environ.setdefault("RATE_LIMIT_LOGIN_PER_10MIN", "1000")


def _test_db_url() -> str:
    """A disposable database on the same server as the app.

    Deliberately never reuses DATABASE_URL: the fixture truncates tables between
    tests, so pointing it at the application database would destroy real rows.
    Set TEST_DATABASE_URL to override the derived name.
    """
    explicit = os.environ.get("TEST_DATABASE_URL")
    if explicit:
        return explicit
    app_url = os.environ.get(
        "DATABASE_URL", "postgresql+asyncpg://rag:rag@localhost:5432/rag"
    )
    base, _, _name = app_url.rpartition("/")
    return f"{base}/rag_test"


@pytest_asyncio.fixture
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A session factory bound to the disposable test database.

    Schema is created from the ORM metadata rather than by running Alembic,
    which the migration-parity test already proves is equivalent. Tables are
    truncated on teardown, so each test starts empty.
    """
    import rag.models  # noqa: F401  (registers the tables on Base.metadata)
    from rag.db import Base

    test_engine = create_async_engine(_test_db_url())
    factory = async_sessionmaker(test_engine, expire_on_commit=False)

    async with test_engine.begin() as conn:
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.run_sync(Base.metadata.create_all)

    try:
        yield factory
    finally:
        async with test_engine.begin() as conn:
            await conn.execute(
                text(
                    "TRUNCATE papers, chunks, inquiries, org_members, invitations, "
                    "users, organizations, eval_runs RESTART IDENTITY CASCADE"
                )
            )
        await test_engine.dispose()


@pytest_asyncio.fixture
async def db_session(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncSession]:
    """A session against the disposable test database, for direct model/SQL tests."""
    async with session_factory() as session:
        yield session


@pytest_asyncio.fixture
async def client(session_factory: async_sessionmaker[AsyncSession]) -> AsyncIterator[AsyncClient]:
    """An HTTP client bound to the real app with a disposable database.

    Tests that never touch the database use the plain `client` from httpx; this
    fixture exists for the endpoint tests that need Organization/User rows.

    Two session factories are redirected alongside `get_session`.
    `rag.api.chat.SessionLocal` backs `resolve_chat_context`, which authenticates
    and retrieves itself rather than using an injected session, and
    `rag.persistence.SessionLocal` writes the inquiry row once the stream ends.
    Overriding `get_session` alone would leave /chat reading and writing against
    the real application database while every other route used the test one, so
    all three are pointed at `session_factory` -- that is what keeps a test run
    from writing into real data.
    """
    from rag.db import engine, get_session
    from rag.main import app

    async def override_get_session() -> AsyncIterator[AsyncSession]:
        async with session_factory() as session:
            try:
                yield session
            except Exception:
                await session.rollback()
                raise

    app.dependency_overrides[get_session] = override_get_session
    with (
        mock.patch("rag.api.chat.SessionLocal", session_factory),
        mock.patch("rag.persistence.SessionLocal", session_factory),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as http_client:
            yield http_client
    app.dependency_overrides.clear()
    await engine.dispose()
