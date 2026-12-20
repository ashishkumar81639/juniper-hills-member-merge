"""Which export did we read, did all of it arrive, and did it hold still while we read it?"""

from collections import Counter
from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import lock_tenant
from app.ingest.pipeline import SOURCE, ExportPage, Landed, land_records
from app.logging import log
from app.models import IngestPage, IngestRun

# Not a problem, but worth knowing: the vendor gave no export date, so we can't assume the export is a
# full snapshot, and nobody is flagged as absent because of it.
UNDATED = "undated_export"


async def push_page(session: AsyncSession, tenant_id: str, page: ExportPage) -> tuple[IngestRun, Landed]:
    """Pushed pages of one export date share one run, so sending a page again changes nothing."""
    await lock_tenant(session, tenant_id)
    run = await session.scalar(
        select(IngestRun).where(
            IngestRun.tenant_id == tenant_id,
            IngestRun.source_system == SOURCE,
            IngestRun.mode == "push",
            IngestRun.snapshot_date == page.snapshot_date,
        )
    )
    if run is None:
        run = IngestRun(
            tenant_id=tenant_id,
            source_system=SOURCE,
            mode="push",
            status="running",
            snapshot_date=page.snapshot_date,
        )
        session.add(run)
        await session.flush()
    landed = await store_page(session, run, page)
    await settle(session, run)
    await session.commit()
    return run, landed


async def store_page(session: AsyncSession, run: IngestRun, page: ExportPage) -> Landed:
    """Caller holds the tenant lock and commits: records and bookkeeping succeed together."""
    landed = await land_records(session, run.tenant_id, page.schema_version, page.snapshot_date, page.data)
    row = await session.get(IngestPage, (run.run_id, page.page))
    if row is None:
        row = IngestPage(run_id=run.run_id, page=page.page, tenant_id=run.tenant_id, times_read=0)
        session.add(row)
    row.snapshot_date, row.total_pages = page.snapshot_date, page.total_pages
    row.record_keys, row.quarantined = landed.record_keys, landed.quarantined
    row.times_read += 1
    row.read_at = run.heartbeat_at = datetime.now(UTC)
    run.snapshot_date, run.pages_expected = page.snapshot_date, page.total_pages
    if not page.dated and UNDATED not in run.problems:
        run.problems = [*run.problems, UNDATED]
    await session.flush()
    log.info(
        "page_stored",
        extra={
            "tenant_id": run.tenant_id,
            "run_id": str(run.run_id),
            "page": page.page,
            "seen": landed.seen,
            "new": landed.new,
            "unchanged": landed.unchanged,
            "quarantined": landed.quarantined,
        },
    )
    return landed


async def settle(session: AsyncSession, run: IngestRun) -> None:
    """Set the run's status from the pages we hold."""
    problems = await find_problems(session, run)
    run.problems = problems + [UNDATED] * (UNDATED in run.problems)
    if "missing_pages" in problems:
        run.status = "running"
    else:
        run.status = "inconsistent" if problems else "complete"
        run.finished_at = run.finished_at or datetime.now(UTC)


async def find_problems(session: AsyncSession, run: IngestRun) -> list[str]:
    pages = list(await session.scalars(select(IngestPage).where(IngestPage.run_id == run.run_id)))
    expected = max((p.total_pages for p in pages), default=1)
    problems = []
    if {p.page for p in pages} < set(range(1, expected + 1)):
        problems.append("missing_pages")
    if len({(p.snapshot_date, p.total_pages) for p in pages}) > 1:
        problems.append("mixed_export")
    # A record on two pages means records moved between pages while we were reading, so
    # another one may have been skipped.
    on_pages = Counter(key for p in pages for key in set(p.record_keys))
    if any(count > 1 for count in on_pages.values()):
        problems.append("records_moved_between_pages")
    return problems


async def drop_extra_pages(session: AsyncSession, run: IngestRun) -> None:
    """The export got shorter between two reads."""
    await session.execute(
        delete(IngestPage).where(IngestPage.run_id == run.run_id, IngestPage.page > run.pages_expected)
    )
