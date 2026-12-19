"""Integration tests run against a real Postgres (docker compose up -d db)."""

import os

# Set before the app reads its settings.
TEST_DB = os.environ.get("TEST_DATABASE_URL", "postgresql://postgres:postgres@localhost:55432/members_test")
os.environ |= {
    "DATABASE_URL": TEST_DB,
    "GOLDEN_ID_NAMESPACE": "test-namespace",
    "MOCK_CORVANA": "0",
    "VENDOR_SOURCES": '{"tenant-a": {"base_url": "https://corvana.test/v1", "token": "test-token"}}',
    "RATE_LIMIT_RPS": "1000",
    "RETRY_BASE_SECONDS": "0",
}

import asyncpg  # noqa: E402
import httpx  # noqa: E402
import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.auth import hash_key  # noqa: E402
from app.db import get_engine, new_session  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base  # noqa: E402


@pytest.fixture(scope="session")
async def database():
    server, name = TEST_DB.rsplit("/", 1)
    assert name.endswith("_test"), "refusing to wipe a database that isn't a test database"
    conn = await asyncpg.connect(server + "/postgres")
    await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await conn.execute(f'CREATE DATABASE "{name}"')
    await conn.close()
    async with app.router.lifespan_context(app):
        yield


@pytest.fixture
async def clean(database):
    tables = ", ".join(Base.metadata.tables)
    async with get_engine().begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY"))
        for tenant in ("a", "b"):
            await conn.execute(
                text("INSERT INTO tenants (tenant_id, api_key_hash) VALUES (:t, :h)"),
                {"t": f"tenant-{tenant}", "h": hash_key(f"key-{tenant}")},
            )


def client_for(key: str | None) -> httpx.AsyncClient:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    return httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test", headers=headers)


@pytest.fixture
async def api(clean):
    async with client_for("key-a") as client:
        yield client


@pytest.fixture
async def other_tenant(clean):
    async with client_for("key-b") as client:
        yield client


@pytest.fixture
async def anonymous(clean):
    async with client_for(None) as client:
        yield client


@pytest.fixture
async def session(clean):
    async with new_session() as s:
        yield s


# Every column except generated IDs and clock times.
CONTENT = {
    "golden_members": "to_jsonb(t) - 'updated_at'",
    "member_links": "to_jsonb(t)",
    "review_items": "to_jsonb(t) - 'id' - 'created_at'",
    "source_versions": "to_jsonb(t) - 'created_at'",
    "quarantine": "to_jsonb(t) - 'id' - 'created_at'",
}


@pytest.fixture
def snapshot(clean):
    """Everything the service concluded, for comparing two ways of loading the same data."""

    async def take() -> dict[str, list[str]]:
        async with get_engine().connect() as conn:
            return {
                table: sorted((await conn.scalars(text(f"SELECT ({expr})::text FROM {table} t"))).all())
                for table, expr in CONTENT.items()
            }

    return take


@pytest.fixture
def wipe(clean):
    async def run():
        async with get_engine().begin() as conn:
            await conn.execute(text(f"TRUNCATE {', '.join(set(Base.metadata.tables) - {'tenants'})}"))

    return run
