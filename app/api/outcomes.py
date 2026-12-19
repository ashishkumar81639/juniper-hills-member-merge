from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import OutcomeReport, OutcomeResult, errors
from app.api.views import audit, find_member
from app.auth import Caller, current_caller
from app.db import get_session, lock_tenant
from app.errors import ApiError
from app.ingest.golden import rebuild_people
from app.models import ContactOutcome, MemberLink

router = APIRouter(prefix="/v1", tags=["Worklist"])


@router.post(
    "/outcomes",
    summary="Report a call",
    status_code=201,
    response_model=OutcomeResult,
    responses={200: {"model": OutcomeResult, "description": "Already reported"}}
    | errors(e404="not_found", e409="outcome_id_reused"),
)
async def report_outcome(
    body: OutcomeReport,
    response: Response,
    caller: Caller = Depends(current_caller),
    session: AsyncSession = Depends(get_session),
):
    """Updates the member's last contact, and so their place on the worklist, if this call is newer
    than what the vendor sent. Never changes consent."""
    tenant_id = caller.tenant_id
    contacted_at = body.contacted_at.astimezone(UTC)
    if contacted_at > datetime.now(UTC) + timedelta(minutes=5):  # tolerate clock differences
        raise ApiError(422, "validation_failed", "contacted_at is in the future")
    await lock_tenant(session, tenant_id)
    member = await find_member(session, tenant_id, body.golden_id)
    caller.check_may_see(member)
    golden_id = member.golden_id
    records = set(
        await session.scalars(
            select(MemberLink.record_key).where(
                MemberLink.tenant_id == tenant_id, MemberLink.golden_id == golden_id
            )
        )
    )
    known = await session.get(ContactOutcome, (tenant_id, body.outcome_id))
    if known:
        same = (known.outcome, known.contacted_at) == (body.outcome, contacted_at)
        if not same or known.anchor_record not in records:
            raise ApiError(409, "outcome_id_reused", "This outcome_id belongs to a different report")
        response.status_code = 200
        return {"outcome_id": body.outcome_id, "golden_id": golden_id, "created": False}

    anchor = min(records)
    session.add(
        ContactOutcome(
            tenant_id=tenant_id,
            outcome_id=body.outcome_id,
            anchor_record=anchor,
            outcome=body.outcome,
            contacted_at=contacted_at,
        )
    )
    audit(session, tenant_id, "outcome_reported", [golden_id], by=caller.username)
    await session.flush()
    await rebuild_people(session, tenant_id, {anchor})
    await session.commit()
    return {"outcome_id": body.outcome_id, "golden_id": golden_id, "created": True}
