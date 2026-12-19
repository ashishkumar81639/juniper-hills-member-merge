"""Create tables and tenants at startup. Production would use Alembic migrations."""

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from app.config import get_settings
from app.db import get_engine
from app.models import Base, Tenant


async def prepare_database() -> None:
    async with get_engine().begin() as conn:
        # Two replicas starting together must not both create tables.
        await conn.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('schema', 0))"))
        await conn.run_sync(Base.metadata.create_all)
        for tenant_id, key_hash in get_settings().bootstrap_tenants.items():
            row = insert(Tenant).values(tenant_id=tenant_id, api_key_hash=key_hash.lower())
            await conn.execute(
                row.on_conflict_do_update(
                    index_elements=["tenant_id"], set_={"api_key_hash": key_hash.lower()}
                )
            )
