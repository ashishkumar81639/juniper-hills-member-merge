"""Recompute every golden record of one tenant, e.g. after a rule change.

    python -m app.rebuild --tenant juniper-hills

A separate process on purpose: this is minutes of computing at full size, which inside the
API would freeze every other request.
"""

import argparse
import asyncio

from sqlalchemy import select

from app.config import get_settings
from app.db import get_engine, lock_tenant, new_session
from app.ingest.golden import rebuild_people
from app.logging import configure_logging, log
from app.models import SourceVersion

CHUNK = 200


async def rebuild_tenant(tenant_id: str) -> int:
    async with new_session() as session:
        keys = list(
            await session.scalars(
                select(SourceVersion.record_key)
                .where(SourceVersion.tenant_id == tenant_id)
                .distinct()
                .order_by(SourceVersion.record_key)
            )
        )
    for start in range(0, len(keys), CHUNK):
        async with new_session() as session:  # short transactions, so ingest isn't blocked
            await lock_tenant(session, tenant_id)
            await rebuild_people(session, tenant_id, set(keys[start : start + CHUNK]))
            await session.commit()
    return len(keys)


async def main(tenant_id: str) -> None:
    configure_logging(get_settings().log_level)
    log.info("rebuild_done", extra={"tenant_id": tenant_id, "seen": await rebuild_tenant(tenant_id)})
    await get_engine().dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant", required=True)
    asyncio.run(main(parser.parse_args().tenant))
