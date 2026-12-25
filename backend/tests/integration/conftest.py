"""Tests against a real PostgreSQL and a real Redis-protocol server.

Set TEST_DATABASE_URL and TEST_REDIS_URL to disposable local servers. Every table
is emptied between tests, so anything that is not on this machine is refused.
"""
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import pytest_asyncio
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

LOCAL = {"localhost", "127.0.0.1", "::1"}
BACKEND = Path(__file__).resolve().parents[2]


def _local_url(name):
    url = os.environ.get(name)
    if not url:
        pytest.skip(f"{name} is not set")
    if urlsplit(url).hostname not in LOCAL:
        pytest.exit(f"{name} must point at this machine, because these tests delete all data", 2)
    return url


@pytest.fixture(scope="session")
def pg_engine():
    url = _local_url("TEST_DATABASE_URL")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND, check=True, capture_output=True,
        env={**os.environ, "DATABASE_URL": url, "PYTHONPATH": str(BACKEND)},
    )
    engine = create_engine(url, pool_size=10)
    yield engine
    engine.dispose()


@pytest.fixture
def sessions(pg_engine, monkeypatch):
    """Session factory on PostgreSQL, also used by the app and the worker."""
    from app.models.base import Base

    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with pg_engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} CASCADE"))
    factory = sessionmaker(bind=pg_engine, autoflush=False)
    import app.core.database
    import app.workers.main

    monkeypatch.setattr(app.core.database, "SessionLocal", factory)
    monkeypatch.setattr(app.workers.main, "SessionLocal", factory)
    return factory


@pytest.fixture
def pg(sessions):
    with sessions() as session:
        yield session


@pytest_asyncio.fixture
async def redis(monkeypatch):
    from arq import create_pool

    from app.core.arq import redis_settings_from_url
    from app.core.config import settings

    url = _local_url("TEST_REDIS_URL")
    monkeypatch.setattr(settings, "REDIS_URL", url)
    pool = await create_pool(redis_settings_from_url(url))
    await pool.flushdb()
    yield pool
    await pool.flushdb()
    await pool.aclose()


@pytest_asyncio.fixture
async def api(sessions, redis):
    """HTTP client for the real app, signed in through the real auth endpoints."""
    import httpx

    from app.core.database import get_db
    from app.main import app

    def session():
        with sessions() as db:
            yield db

    saved = dict(app.dependency_overrides)
    app.dependency_overrides.clear()
    app.dependency_overrides[get_db] = session
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        await sign_in(client, "owner@example.com")
        yield client
    app.dependency_overrides.clear()
    app.dependency_overrides.update(saved)


async def sign_in(client, email):
    password = "local-Test-pass-1"
    await client.post("/auth/register", json={"email": email, "password": password, "full_name": "T"})
    response = await client.post("/auth/login", json={"email": email, "password": password})
    response.raise_for_status()
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
