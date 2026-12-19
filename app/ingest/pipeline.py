"""One page of records -> database, in one transaction. Push, pull and replay all end here."""

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.matching import block_keys
from app.domain.validate import Rejected, record_id
from app.ingest.adapters import adapt
from app.ingest.golden import is_any, member_to_json, rebuild_people
from app.models import Quarantine, SourceVersion

SOURCE = "corvana"


class ExportPage(BaseModel):
    """The vendor's page envelope. Records stay untyped here: one bad record must not
    reject the other 49."""

    snapshot_date: date = Field(description="Export date. Not in the future.", examples=["2026-03-01"])
    page: int = Field(ge=1)
    total_pages: int = Field(ge=1, le=1_000_000)
    next_page: str | None = None
    schema_version: str = Field("v1", description="An unknown version is quarantined, not guessed.")
    data: list[Any] = Field(
        description="Vendor records, unchanged.",
        examples=[
            [
                {
                    "mbr_id": "T-1",
                    "first_name": "Robert",
                    "last_name": "Quillfeather",
                    "birth_year": 1950,
                    "sex": "M",
                    "phone": "555-010-2000",
                    "preferred_language": "en",
                    "care_manager": "Tester A.",
                    "risk_level": "High",
                    "open_gaps": ["CBP"],
                    "last_contact_at": "2026-02-10T10:00:00Z",
                    "last_contact_outcome": "no_answer",
                    "outreach_consent": "granted",
                    "enrollment_status": "active",
                }
            ]
        ],
    )

    @field_validator("snapshot_date")
    @classmethod
    def not_in_the_future(cls, value: date) -> date:
        # The newest export decides gaps, so a mistyped year would win for years.
        if value > datetime.now(UTC).date() + timedelta(days=1):
            raise ValueError("snapshot_date is in the future")
        return value


@dataclass
class Landed:
    seen: int = 0
    new: int = 0
    unchanged: int = 0
    quarantined: int = 0
    record_keys: list[str] = field(default_factory=list)


def content_hash(value: Any) -> str:
    """Same content -> same hash, whatever the key order."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def storable(value: Any) -> Any:
    """Postgres JSON can't hold NUL characters, broken Unicode or NaN. Without this, one such
    value would fail its whole page."""
    if isinstance(value, str):
        return value.replace("\x00", "?").encode("utf-8", "replace").decode()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, list):
        return [storable(v) for v in value]
    if isinstance(value, dict):
        return {storable(k): storable(v) for k, v in value.items()}
    return value


async def land_records(
    session: AsyncSession, tenant_id: str, schema_version: str, snapshot: date, raw_records: list[Any]
) -> Landed:
    """Store each distinct record content once, then recompute the people it touches.
    Caller holds the tenant lock and commits."""
    result = Landed(seen=len(raw_records))
    good: dict[tuple[str, str], dict] = {}
    bad: dict[str, dict] = {}
    for raw in map(storable, raw_records):
        raw_hash = content_hash(raw)
        mbr_id = record_id(raw)
        key = f"{SOURCE}:{mbr_id}" if mbr_id else None
        if key:
            result.record_keys.append(key)
        common = {
            "tenant_id": tenant_id,
            "record_key": key,
            "raw_hash": raw_hash,
            "schema_version": schema_version,
            "raw": raw,
        }
        try:
            member, flags = adapt(SOURCE, schema_version, raw)
        except Rejected as rejected:
            result.quarantined += 1
            bad[raw_hash] = common | {"snapshot_date": snapshot, "reason": rejected.reason}
            continue
        name_block, phone_block = block_keys(member)
        good[key, raw_hash] = common | {
            "canonical": member_to_json(member),
            "flags": list(flags),
            "first_seen_snapshot": snapshot,
            "last_seen_snapshot": snapshot,
            "name_block": name_block,
            "phone_block": phone_block,
        }

    if good:
        result.new = await _store_versions(session, tenant_id, good)
    if bad:
        stmt = insert(Quarantine).values(list(bad.values()))
        latest = func.greatest(Quarantine.snapshot_date, stmt.excluded.snapshot_date)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["tenant_id", "raw_hash"], set_={"snapshot_date": latest}
            )
        )
    result.unchanged = result.seen - result.quarantined - result.new

    touched = {key for key, _ in good} | {row["record_key"] for row in bad.values() if row["record_key"]}
    await rebuild_people(session, tenant_id, touched)
    return result


async def _store_versions(session: AsyncSession, tenant_id: str, rows: dict[tuple[str, str], dict]) -> int:
    """Returns how many contents we had never seen."""
    known = await session.execute(
        select(SourceVersion.record_key, SourceVersion.raw_hash).where(
            SourceVersion.tenant_id == tenant_id, is_any(SourceVersion.record_key, {key for key, _ in rows})
        )
    )
    new = rows.keys() - {(key, raw_hash) for key, raw_hash in known}
    stmt = insert(SourceVersion).values(list(rows.values()))
    first, last = SourceVersion.first_seen_snapshot, SourceVersion.last_seen_snapshot
    await session.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "record_key", "raw_hash"],
            # LEAST/GREATEST: replaying an old export can't move a date the wrong way.
            set_={
                "first_seen_snapshot": func.least(first, stmt.excluded.first_seen_snapshot),
                "last_seen_snapshot": func.greatest(last, stmt.excluded.last_seen_snapshot),
            },
        )
    )
    # Content we once rejected but now understand no longer needs a hold.
    await session.execute(
        update(Quarantine)
        .where(
            Quarantine.tenant_id == tenant_id,
            Quarantine.status == "open",
            is_any(Quarantine.raw_hash, {raw_hash for _, raw_hash in rows}),
        )
        .values(status="replayed")
    )
    return len(new)
