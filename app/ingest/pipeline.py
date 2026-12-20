"""One page of records -> database, in one transaction. Push, pull and replay all end here."""

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.domain.eligibility import must_never_be_called
from app.domain.matching import block_keys
from app.domain.validate import Rejected
from app.ingest.adapters import adapt, find_record_id, source_time, version_name, version_of
from app.ingest.golden import RETIRED, RETIRED_OPT_OUT, is_any, member_to_json, rebuild_people
from app.models import Quarantine, SourceVersion

SOURCE = "corvana"


class ExportPage(BaseModel):
    """The vendor's page envelope. Records stay untyped here: one bad record must not
    reject the other 49."""

    snapshot_date: date = Field(description="Export date. Not in the future.", examples=["2026-03-01"])
    page: int = Field(ge=1)
    total_pages: int = Field(ge=1, le=1_000_000)
    next_page: str | None = None
    schema_version: str = Field("v1", description="For records that don't state their own version.")
    dated: bool = Field(True, description="Set by us: did the vendor send a snapshot_date?")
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

    @model_validator(mode="before")
    @classmethod
    def read_either_envelope(cls, raw: Any) -> Any:
        """The overlap export has records/total, and neither an export date nor a next page."""
        if not isinstance(raw, dict):
            return raw
        page = raw | {"dated": raw.get("snapshot_date") is not None}
        if page.get("schema_version") is not None:
            page["schema_version"] = version_name(page["schema_version"])
        else:
            page.pop("schema_version", None)
        if "data" in page or not isinstance(page.get("records"), list):
            return page
        page["data"] = page["records"]
        total, size, number = page.get("total"), page.get("page_size"), page.get("page")
        if "total_pages" not in page and type(total) is int and type(size) is int and size > 0:
            page["total_pages"] = max(1, math.ceil(total / size))
        if "next_page" not in page and type(number) is int and number < page.get("total_pages", 0):
            page["next_page"] = f"?page={number + 1}"
        if not page["dated"]:
            page["snapshot_date"] = newest_source_date(page["data"])
        return page

    @field_validator("snapshot_date")
    @classmethod
    def not_in_the_future(cls, value: date) -> date:
        # The newest export decides gaps, so a mistyped year would win for years.
        if value > datetime.now(UTC).date() + timedelta(days=1):
            raise ValueError("snapshot_date is in the future")
        return value


def newest_source_date(records: list[Any]) -> date:
    """The export date of a page that doesn't state one. A far-future typo is ignored."""
    now = datetime.now(UTC)
    times = [source_time(version_of(raw, "v1"), raw) for raw in records]
    return max((t for t in times if t and t <= now + timedelta(days=1)), default=now).date()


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
    session: AsyncSession, tenant_id: str, page_version: str, snapshot: date, raw_records: list[Any]
) -> Landed:
    """Store each distinct record content once, then recompute the people it touches.
    Caller holds the tenant lock and commits."""
    accepted = get_settings().accepted_schema_versions
    result = Landed(seen=len(raw_records))
    good: dict[tuple[str, str], dict] = {}
    bad: dict[str, dict] = {}
    for raw in map(storable, raw_records):
        raw_hash = content_hash(raw)
        schema_version = version_of(raw, page_version)
        mbr_id = find_record_id(raw)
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
            member, flags = adapt(schema_version, raw)
            if schema_version not in accepted:
                raise Rejected(RETIRED_OPT_OUT if must_never_be_called(member) else RETIRED)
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
