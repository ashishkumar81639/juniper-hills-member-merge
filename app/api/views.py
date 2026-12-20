"""Read helpers shared by the endpoints."""

from datetime import date
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api import schemas
from app.domain.priority import priority_reasons
from app.errors import ApiError
from app.ingest.runs import UNDATED
from app.models import AuditEvent, GoldenMember, IngestRun, MemberLink


async def newest_export(session: AsyncSession, tenant_id: str) -> date | None:
    """Date of the newest full export that arrived completely."""
    return await session.scalar(
        select(func.max(IngestRun.snapshot_date)).where(
            IngestRun.tenant_id == tenant_id,
            IngestRun.status == "complete",
            ~IngestRun.problems.contains([UNDATED]),
        )
    )


def member_view(m: GoldenMember, newest: date | None) -> dict:
    same_name = schemas.Member.model_fields.keys() - {"as_of"}
    view = {name: getattr(m, name) for name in same_name} | {"as_of": m.last_seen_snapshot}
    if newest and m.last_seen_snapshot < newest:
        view["flags"] = [*m.flags, "absent_from_latest_export"]  # we flag, never delete
    return view


def worklist_view(m: GoldenMember, newest: date | None) -> dict:
    why = priority_reasons(m.risk_level, m.open_gaps, m.last_contact_at, m.flags)
    return member_view(m, newest) | {"priority_reasons": why}


async def find_member(session: AsyncSession, tenant_id: str, golden_id: UUID) -> GoldenMember:
    """Also finds a member by an ID it had before a merge."""
    current = (
        select(MemberLink.golden_id)
        .where(MemberLink.tenant_id == tenant_id, MemberLink.solo_id == golden_id)
        .scalar_subquery()
    )
    member = await session.scalar(
        select(GoldenMember).where(GoldenMember.tenant_id == tenant_id, GoldenMember.golden_id == current)
    )
    if member is None:
        raise ApiError(404, "not_found", "Member not found")
    return member


def audit(session: AsyncSession, tenant_id: str, kind: str, golden_ids: list, **details) -> None:
    """Opaque IDs and codes only."""
    ids = [str(golden_id) for golden_id in golden_ids]
    session.add(AuditEvent(tenant_id=tenant_id, kind=kind, golden_ids=ids, details=details))
