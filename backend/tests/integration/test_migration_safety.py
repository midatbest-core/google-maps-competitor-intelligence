"""Upgrading and going back on a database that already holds data in every table."""
import asyncio
import os
import subprocess
import sys
from datetime import datetime, timezone

import psycopg
import pytest
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

from .conftest import BACKEND, _local_url

BEFORE_PR_1 = "f5a6b7c8d9e0"
ROLLBACK = BACKEND.parent / "docs" / "rollback.sql"


@pytest.fixture
def database():
    """An empty database of its own, next to the one the other tests use."""
    url = sa.make_url(_local_url("TEST_DATABASE_URL"))
    name = f"{url.database}_migrations"
    admin = psycopg.connect(url.set(drivername="postgresql").render_as_string(False), autocommit=True)
    admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    admin.execute(f'CREATE DATABASE "{name}"')
    engine = sa.create_engine(url.set(database=name), poolclass=sa.NullPool)
    yield engine
    admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    admin.close()


def alembic(engine, *args, wait=True):
    process = subprocess.Popen(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, env={**os.environ, "DATABASE_URL": engine.url.render_as_string(False), "PYTHONPATH": str(BACKEND)},
    )
    if not wait:
        return process
    output = process.communicate(timeout=120)[0]
    assert process.returncode == 0, output


def example(column, i):
    kind = column.type
    key = next(iter(column.foreign_keys), None)
    if key is not None:
        if key.column.table is column.table:
            return None
        return i + 1 if isinstance(kind, sa.Integer) else f"{key.column.table.name}-{i}"
    if isinstance(kind, sa.Boolean):
        return False
    if isinstance(kind, sa.Integer):
        return i + 1
    if column.primary_key:
        return f"{column.table.name}-{i}"
    if isinstance(kind, (sa.Float, sa.Numeric)):
        return 1.5
    if isinstance(kind, sa.DateTime):
        return datetime(2026, 11, 1 + i, tzinfo=timezone.utc)
    if isinstance(kind, sa.JSON):
        return {}
    if isinstance(kind, Vector):
        return [0.1] * kind.dim
    return f"{column.name[:6]}{i}"


def fill(engine):
    tables = sa.MetaData()
    tables.reflect(engine)
    with engine.begin() as db:
        for table in tables.sorted_tables:
            if table.name != "alembic_version":
                db.execute(table.insert(), [{c.name: example(c, i) for c in table.columns} for i in range(3)])


def content(engine, columns=None):
    """Every value in the given columns, or in all columns there are."""
    look = sa.inspect(engine)
    columns = columns or {
        t: sorted(c["name"] for c in look.get_columns(t)) for t in look.get_table_names() if t != "alembic_version"
    }
    with engine.connect() as db:
        rows = {
            table: sorted(map(repr, db.execute(sa.text(
                f'SELECT {", ".join(f"{chr(34)}{n}{chr(34)}::text" for n in names)} FROM "{table}"'
            ))))
            for table, names in columns.items()
        }
    return columns, rows


def add_private_post(engine):
    with engine.begin() as db:
        db.execute(sa.text(
            "INSERT INTO posts (id, business_id, workspace_id, fingerprint, text_content, scraped_date, created_at, updated_at) "
            "VALUES ('by-hand', 'business_profiles-0', 'workspaces-0', 'manual:x', 'Private', now(), now(), now())"
        ))


@pytest.fixture
def filled(database):
    alembic(database, "upgrade", BEFORE_PR_1)
    fill(database)
    return database


def test_upgrade_and_downgrade_keep_the_existing_data(filled):
    columns, rows = content(filled)
    assert len(columns) > 15 and all(rows.values())

    alembic(filled, "upgrade", "head")
    assert content(filled, columns)[1] == rows
    alembic(filled, "downgrade", BEFORE_PR_1)
    assert content(filled) == (columns, rows)
    alembic(filled, "upgrade", "head")
    assert content(filled, columns)[1] == rows


def test_rollback_script_hides_private_posts_and_can_be_undone(filled):
    columns, rows = content(filled)
    alembic(filled, "upgrade", "head")
    add_private_post(filled)

    with psycopg.connect(filled.url.set(drivername="postgresql").render_as_string(False), autocommit=True) as db:
        db.execute(ROLLBACK.read_text(encoding="utf-8"))
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (BEFORE_PR_1,)
        assert content(filled, columns)[1] == rows

        alembic(filled, "upgrade", "head")
        db.execute("INSERT INTO posts SELECT * FROM posts_added_by_hand; DROP TABLE posts_added_by_hand;")
        assert db.execute("SELECT text_content FROM posts WHERE workspace_id IS NOT NULL").fetchall() == [("Private",)]


def test_two_services_may_migrate_at_the_same_time(filled):
    both = [alembic(filled, "upgrade", "head", wait=False) for _ in range(2)]
    outputs = [p.communicate(timeout=120)[0] for p in both]
    assert [p.returncode for p in both] == [0, 0], outputs


@pytest.mark.asyncio
async def test_worker_waits_until_the_database_is_migrated(filled, monkeypatch):
    import app.core.database
    from app.workers.main import wait_for_migrations

    monkeypatch.setattr(app.core.database, "engine", filled)
    with pytest.raises(RuntimeError, match="not migrated"):
        await wait_for_migrations(timeout=0)

    waiting = asyncio.create_task(wait_for_migrations(timeout=60, pause=0.1))
    await asyncio.sleep(0.5)
    assert not waiting.done()
    await asyncio.to_thread(alembic, filled, "upgrade", "head")
    await asyncio.wait_for(waiting, 10)

    with filled.begin() as db:  # a newer version was here and this one was deployed again
        db.execute(sa.text("UPDATE alembic_version SET version_num = 'from_the_future'"))
    await wait_for_migrations(timeout=0)
