from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import PageResult, Run, errors
from app.auth import current_tenant
from app.db import get_session
from app.errors import ApiError
from app.ingest.pipeline import ExportPage
from app.ingest.runs import push_page
from app.models import IngestPage, IngestRun

router = APIRouter(prefix="/v1/ingest", tags=["Ingest"])


@router.post(
    "/pages",
    summary="Push one export page",
    response_model=PageResult,
    responses=errors(e413="payload_too_large"),
)
async def ingest_page(
    page: ExportPage, tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
):
    """Send a vendor page exactly as exported. Repeating a page, or sending pages in any order,
    gives the same result. A bad record is quarantined; the rest of its page is still used."""
    run, landed = await push_page(session, tenant_id, page)
    return {
        "run_id": run.run_id,
        "run_status": run.status,
        "page": page.page,
        "records": {
            "seen": landed.seen,
            "new": landed.new,
            "unchanged": landed.unchanged,
            "quarantined": landed.quarantined,
        },
    }


@router.get(
    "/runs/{run_id}",
    summary="Progress of one export",
    response_model=Run,
    responses=errors(e404="not_found"),
)
async def get_run(
    run_id: UUID, tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
):
    """How much of the export arrived, and whether it stayed consistent."""
    run = await session.scalar(
        select(IngestRun).where(IngestRun.tenant_id == tenant_id, IngestRun.run_id == run_id)
    )
    if run is None:
        raise ApiError(404, "not_found", "Run not found")
    return await run_view(session, run)


async def run_view(session: AsyncSession, run: IngestRun) -> dict:
    pages, records, quarantined = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(func.cardinality(IngestPage.record_keys)), 0),
                func.coalesce(func.sum(IngestPage.quarantined), 0),
            ).where(IngestPage.run_id == run.run_id)
        )
    ).one()
    stored = {"pages_stored": pages, "records_with_id": records, "records_quarantined": quarantined}
    return {name: getattr(run, name) for name in Run.model_fields if name not in stored} | stored
