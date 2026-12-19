from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import History, LookupRequest, MemberDetail, MemberList, Worklist, errors
from app.api.views import audit, find_member, member_view, newest_export, worklist_view
from app.auth import current_tenant
from app.db import get_session
from app.errors import ApiError
from app.ingest.pipeline import SOURCE
from app.models import AuditEvent, GoldenMember, MemberLink

router = APIRouter(prefix="/v1", tags=["Members"])
not_found = errors(e404="not_found")

PageSize = Query(50, ge=1, le=200)
# The cursor is the last golden_id of the previous page: opaque, so safe in a URL.
Cursor = Query(None, description="next_cursor from the previous page.")


@router.post(
    "/members/lookup",
    summary="Find a member by the vendor's ID",
    response_model=MemberDetail,
    responses=not_found,
)
async def lookup(
    body: LookupRequest,
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """A POST, so that the member's ID stays out of URLs. Any source record of a merged person
    finds the same member."""
    link = await session.get(MemberLink, (tenant_id, f"{SOURCE}:{body.source_record_id.strip()}"))
    if link is None:
        raise ApiError(404, "not_found", "Member not found")
    return await _detail(session, tenant_id, link.golden_id, "lookup")


@router.get(
    "/members/{golden_id}", summary="Get one member", response_model=MemberDetail, responses=not_found
)
async def get_member(
    golden_id: UUID, tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
):
    """An ID from before a merge still works and returns the merged member."""
    return await _detail(session, tenant_id, golden_id, "member")


async def _detail(session: AsyncSession, tenant_id: str, golden_id: UUID, endpoint: str) -> dict:
    member = await find_member(session, tenant_id, golden_id)
    records = await session.scalars(
        select(MemberLink.record_key)
        .where(MemberLink.tenant_id == tenant_id, MemberLink.golden_id == member.golden_id)
        .order_by(MemberLink.record_key)
    )
    view = member_view(member, await newest_export(session, tenant_id)) | {
        "source_records": list(records),
        "lineage": member.lineage,
    }
    audit(session, tenant_id, "member_read", [member.golden_id], endpoint=endpoint)
    await session.commit()
    return view


@router.get(
    "/members/{golden_id}/history",
    summary="Merges, splits and human decisions",
    response_model=History,
    responses=not_found,
)
async def get_history(
    golden_id: UUID, tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
):
    """Newest first, at most 100 events."""
    member = await find_member(session, tenant_id, golden_id)
    events = await session.scalars(
        select(AuditEvent)
        .where(
            AuditEvent.tenant_id == tenant_id,
            AuditEvent.golden_ids.contains([str(member.golden_id)]),
            AuditEvent.kind != "member_read",
        )
        .order_by(AuditEvent.id.desc())
        .limit(100)
    )
    return {
        "golden_id": member.golden_id,
        "events": [{"kind": e.kind, "at": e.created_at, "details": e.details} for e in events],
    }


@router.get("/members", summary="List members", response_model=MemberList)
async def list_members(
    care_manager: str | None = Query(None, description="Exact name.", examples=["Tester A."]),
    limit: int = PageSize,
    cursor: UUID | None = Cursor,
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """Includes people who must not be called: check contactable and exclusion_reasons."""
    query = select(GoldenMember).where(GoldenMember.tenant_id == tenant_id)
    if care_manager is not None:
        query = query.where(GoldenMember.care_manager == care_manager)
    if cursor:
        query = query.where(GoldenMember.golden_id > cursor)
    query = query.order_by(GoldenMember.golden_id)
    return await _page(session, tenant_id, query, limit, member_view, "list")


@router.get(
    "/care-managers/{care_manager}/worklist",
    tags=["Worklist"],
    summary="Who to call next",
    response_model=Worklist,
    responses=errors(e400="invalid_cursor"),
)
async def worklist(
    care_manager: str,
    limit: int = PageSize,
    cursor: UUID | None = Cursor,
    tenant_id: str = Depends(current_tenant),
    session: AsyncSession = Depends(get_session),
):
    """Only people who may be called, in this order: wrong numbers last, then higher risk, more
    open gaps, longest time since contact (never contacted first)."""
    order = (
        GoldenMember.prio_tier,
        GoldenMember.prio_risk,
        GoldenMember.prio_gaps,
        GoldenMember.prio_contact,
        GoldenMember.golden_id,
    )
    query = select(GoldenMember).where(
        GoldenMember.tenant_id == tenant_id,
        GoldenMember.care_manager == care_manager,
        GoldenMember.contactable,
    )
    if cursor:
        last = await session.get(GoldenMember, (tenant_id, cursor))
        if last is None:
            raise ApiError(400, "invalid_cursor", "Start again without a cursor")
        position = (last.prio_tier, last.prio_risk, last.prio_gaps, last.prio_contact, last.golden_id)
        query = query.where(tuple_(*order) > tuple_(*position))
    return await _page(session, tenant_id, query.order_by(*order), limit, worklist_view, "worklist")


async def _page(session: AsyncSession, tenant_id: str, query, limit: int, view, endpoint: str) -> dict:
    rows = list(await session.scalars(query.limit(limit + 1)))  # one extra: is there a next page?
    members = rows[:limit]
    newest = await newest_export(session, tenant_id)
    body = {
        "items": [view(m, newest) for m in members],
        "next_cursor": members[-1].golden_id if len(rows) > limit else None,
    }
    audit(session, tenant_id, "member_read", [m.golden_id for m in members], endpoint=endpoint)
    await session.commit()
    return body
