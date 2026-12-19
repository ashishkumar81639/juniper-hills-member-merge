from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import current_tenant
from app.db import get_session
from app.errors import ApiError
from app.ingest.pipeline import ExportPage
from app.ingest.runs import push_page
from app.models import IngestPage, IngestRun

router = APIRouter(prefix="/v1/ingest", tags=["ingest"])


@router.post("/pages")
async def ingest_page(
    page: ExportPage, tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
):
    """Push one vendor page exactly as exported. Safe to repeat, in any order."""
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


@router.get("/runs/{run_id}")
async def get_run(
    run_id: UUID, tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
):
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
    return {
        "run_id": run.run_id,
        "mode": run.mode,
        "status": run.status,
        "snapshot_date": run.snapshot_date,
        "pages_expected": run.pages_expected,
        "pages_stored": pages,
        "records_with_id": records,
        "records_quarantined": quarantined,
        "problems": run.problems,
        "error_code": run.error_code,
        "started_at": run.started_at,
        "finished_at": run.finished_at,
    }
