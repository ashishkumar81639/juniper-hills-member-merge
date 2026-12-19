from typing import Any

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.validate import record_id
from app.ingest.pipeline import SOURCE, content_hash, storable
from app.models import Claim


async def store_claims(session: AsyncSession, tenant_id: str, claims: list[Any]) -> dict:
    rows = {}
    for raw in map(storable, claims):
        if mbr_id := record_id(raw):
            raw_hash = content_hash(raw)
            key = f"{SOURCE}:{mbr_id}"
            rows[raw_hash] = {"tenant_id": tenant_id, "raw_hash": raw_hash, "record_key": key, "raw": raw}
    new = 0
    if rows:
        stmt = insert(Claim).values(list(rows.values())).on_conflict_do_nothing().returning(Claim.raw_hash)
        new = len((await session.scalars(stmt)).all())
        await session.commit()
    rejected = sum(record_id(c) is None for c in claims)
    return {"seen": len(claims), "new": new, "rejected": rejected}
