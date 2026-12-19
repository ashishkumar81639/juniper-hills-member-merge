"""Where humans decide, and undo, what the rules must not guess."""

from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import (
    ActionResult,
    Decision,
    MatchCorrection,
    QuarantineList,
    ReplayResult,
    ReviewList,
    errors,
)
from app.api.views import audit
from app.auth import current_tenant
from app.db import get_session, lock_tenant
from app.errors import ApiError
from app.ingest.golden import golden_id_for, rebuild_people
from app.ingest.pipeline import SOURCE, land_records
from app.models import MatchOverride, MemberLink, Quarantine, ReviewItem, SourceVersion, VersionOverride

router = APIRouter(prefix="/v1", tags=["Review"])

# --- Review items ---


@router.get("/review-items", summary="Questions waiting for a person", response_model=ReviewList)
async def list_review_items(
    status: Literal["open", "merged", "rejected", "accepted"] = "open",
    limit: int = Query(50, ge=1, le=200),
    cursor: UUID | None = None,
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """Pairs that look alike but not enough to merge, and IDs that seem to have changed person."""
    query = select(ReviewItem).where(ReviewItem.tenant_id == tenant_id, ReviewItem.status == status)
    if cursor:
        query = query.where(ReviewItem.id > cursor)
    rows = list(await session.scalars(query.order_by(ReviewItem.id).limit(limit + 1)))
    page = rows[:limit]
    items = []
    for item in page:
        a = await session.get(SourceVersion, (tenant_id, item.record_a, item.hash_a))
        b = await session.get(SourceVersion, (tenant_id, item.record_b, item.hash_b))
        items.append(
            {
                "id": item.id,
                "kind": item.kind,
                "status": item.status,
                "reasons": item.reasons,
                "a": {"record": item.record_a} | a.canonical,
                "b": {"record": item.record_b} | b.canonical,
            }
        )
    keys = {key for item in page for key in (item.record_a, item.record_b)}
    audit(session, tenant_id, "member_read", _opaque(tenant_id, keys), endpoint="review-items")
    await session.commit()
    return {"items": items, "next_cursor": page[-1].id if len(rows) > limit else None}


@router.post(
    "/review-items/{item_id}/decision",
    summary="Answer a review item",
    response_model=ActionResult,
    responses=errors(e404="not_found", e409="already_decided", e422="validation_failed or invalid_decision"),
)
async def decide(
    item_id: UUID,
    body: Decision,
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """The answer is remembered: later exports don't ask about the same pair again. Undo a match
    answer with /v1/overrides/match."""
    await lock_tenant(session, tenant_id)
    item = await session.scalar(
        select(ReviewItem).where(ReviewItem.tenant_id == tenant_id, ReviewItem.id == item_id)
    )
    if item is None:
        raise ApiError(404, "not_found", "Review item not found")
    if item.status != "open":
        raise ApiError(409, "already_decided", "This item was already decided")
    allowed = {"match": ("merge", "reject"), "identity_change": ("accept", "reject")}[item.kind]
    if body.decision not in allowed:
        raise ApiError(422, "invalid_decision", f"Allowed for {item.kind}: {' or '.join(allowed)}")

    item.status = {"merge": "merged", "reject": "rejected", "accept": "accepted"}[body.decision]
    item.decided_at = datetime.now(UTC)
    if item.kind == "match":
        choice = "force_merge" if body.decision == "merge" else "never_merge"
        await _set_override(session, tenant_id, item.record_a, item.record_b, choice)
    elif body.decision == "accept":
        session.add(VersionOverride(tenant_id=tenant_id, record_key=item.record_a, raw_hash=item.hash_b))
    return await _apply(session, tenant_id, {item.record_a, item.record_b}, f"review_{item.status}")


# --- Corrections without a review item, e.g. undoing an automatic merge ---


@router.post(
    "/overrides/match",
    summary="Undo a wrong merge, or force a missed one",
    response_model=ActionResult,
    responses=errors(e404="not_found"),
)
async def correct_match(
    body: MatchCorrection,
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """Always beats the matching rules. For the same two records, the latest call wins."""
    await lock_tenant(session, tenant_id)
    a, b = sorted(f"{SOURCE}:{i.strip()}" for i in body.source_record_ids)
    if a == b:
        raise ApiError(422, "validation_failed", "Two different records are needed")
    for key in (a, b):
        if await session.get(MemberLink, (tenant_id, key)) is None:
            raise ApiError(404, "not_found", "Source record not found")
    await _set_override(session, tenant_id, a, b, body.decision)
    return await _apply(session, tenant_id, {a, b}, body.decision)


async def _set_override(session: AsyncSession, tenant_id: str, a: str, b: str, decision: str) -> None:
    row = insert(MatchOverride).values(tenant_id=tenant_id, record_a=a, record_b=b, decision=decision)
    await session.execute(
        row.on_conflict_do_update(
            index_elements=["tenant_id", "record_a", "record_b"], set_={"decision": decision}
        )
    )


async def _apply(session: AsyncSession, tenant_id: str, records: set[str], action: str) -> dict:
    """Rebuild the people involved, record the action, commit."""
    audit(session, tenant_id, action, _opaque(tenant_id, records))
    await session.flush()
    await rebuild_people(session, tenant_id, records)
    links = [
        await session.get(MemberLink, (tenant_id, key), populate_existing=True) for key in sorted(records)
    ]
    golden_ids = sorted({link.golden_id for link in links if link})
    await session.commit()
    return {"action": action, "golden_ids": golden_ids}


def _opaque(tenant_id: str, records: set[str]) -> list[UUID]:
    """Audit rows name records by our own IDs, never by the vendor's."""
    return sorted(golden_id_for(tenant_id, key) for key in records)


# --- Dead letters ---


@router.get("/quarantine", summary="Records we could not trust", response_model=QuarantineList)
async def list_quarantine(
    status: Literal["open", "replayed", "dismissed"] = "open",
    limit: int = Query(50, ge=1, le=200),
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """Oldest first. While a record is open, its member (if known) is on hold and not called:
    the bad record might have said "revoked"."""
    rows = list(
        await session.scalars(
            select(Quarantine)
            .where(Quarantine.tenant_id == tenant_id, Quarantine.status == status)
            .order_by(Quarantine.created_at, Quarantine.id)
            .limit(limit)
        )
    )
    keys = {q.record_key for q in rows if q.record_key}
    audit(session, tenant_id, "member_read", _opaque(tenant_id, keys), endpoint="quarantine")
    await session.commit()
    same_name = ("id", "reason", "schema_version", "snapshot_date", "status")
    return {"items": [{name: getattr(q, name) for name in same_name} | {"record": q.raw} for q in rows]}


@router.post(
    "/quarantine/{quarantine_id}/dismiss",
    summary="Ignore a bad record and release the hold",
    response_model=ActionResult,
    responses=errors(e404="not_found", e409="already_decided"),
)
async def dismiss(
    quarantine_id: UUID,
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """Check the record for a withdrawn consent first."""
    await lock_tenant(session, tenant_id)
    row = await session.scalar(
        select(Quarantine).where(Quarantine.tenant_id == tenant_id, Quarantine.id == quarantine_id)
    )
    if row is None:
        raise ApiError(404, "not_found", "Quarantined record not found")
    if row.status != "open":
        raise ApiError(409, "already_decided", "This record was already handled")
    row.status = "dismissed"
    return await _apply(session, tenant_id, {row.record_key} - {None}, "quarantine_dismissed")


@router.post("/quarantine/replay", summary="Try bad records again", response_model=ReplayResult)
async def replay(tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)):
    """For after an adapter fix. Handles up to 500 open records per call, as if they had just
    arrived."""
    await lock_tenant(session, tenant_id)
    groups: dict[tuple, list] = {}
    for q in await session.scalars(
        select(Quarantine).where(Quarantine.tenant_id == tenant_id, Quarantine.status == "open").limit(500)
    ):
        groups.setdefault((q.schema_version, q.snapshot_date), []).append(q.raw)
    tried = accepted = 0
    for (schema_version, snapshot), raws in groups.items():
        landed = await land_records(session, tenant_id, schema_version, snapshot, raws)
        tried += landed.seen
        accepted += landed.seen - landed.quarantined
    await session.commit()
    return {"tried": tried, "accepted": accepted, "still_quarantined": tried - accepted}
