"""A full export read from the vendor's API, in the background, resumable after any failure."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db import lock_tenant, new_session
from app.errors import ApiError
from app.ingest.pipeline import SOURCE
from app.ingest.runs import drop_extra_pages, settle, store_page
from app.ingest.sources import HttpPageSource, SourceError, next_page_number
from app.logging import log
from app.models import IngestPage, IngestRun

STALE_AFTER = timedelta(minutes=5)  # no page for this long: the process must have died
RESUME_WITHIN = timedelta(hours=12)  # older than this: the export has changed, start again

_tasks: set[asyncio.Task] = set()  # asyncio forgets tasks nobody holds on to


async def start_pull(session: AsyncSession, tenant_id: str) -> IngestRun:
    if tenant_id not in get_settings().vendor_sources:
        raise ApiError(503, "source_not_configured", "No vendor API is configured for this tenant")
    await lock_tenant(session, tenant_id)
    now = datetime.now(UTC)
    run = await session.scalar(
        select(IngestRun)
        .where(IngestRun.tenant_id == tenant_id, IngestRun.mode == "pull")
        .order_by(IngestRun.started_at.desc())
        .limit(1)
    )
    if run and run.status == "running" and now - run.heartbeat_at < STALE_AFTER:
        raise ApiError(409, "run_in_progress", "A pull is already running")
    unfinished = run and run.status in ("running", "failed")
    if unfinished and now - run.started_at < RESUME_WITHIN:
        run.status, run.error_code, run.heartbeat_at = "running", None, now
    else:
        if unfinished:
            run.status = "failed"
            await session.flush()
        run = IngestRun(tenant_id=tenant_id, source_system=SOURCE, mode="pull", status="running")
        session.add(run)
    await session.commit()

    task = asyncio.create_task(run_pull(tenant_id, run.run_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return run


async def stop_pulls() -> None:
    """On shutdown: mark runs as interrupted, so the next start resumes them at once."""
    for task in list(_tasks):
        task.cancel()
    await asyncio.gather(*_tasks, return_exceptions=True)


async def run_pull(tenant_id: str, run_id: UUID) -> None:
    s = get_settings()
    vendor = s.vendor_sources[tenant_id]
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            source = HttpPageSource(
                client, vendor.base_url, vendor.token, s.rate_limit_rps, s.retry_base_seconds
            )
            await _read_export(source, tenant_id, run_id, start=await _first_missing_page(run_id))
            if await _finish(tenant_id, run_id, last_try=False):
                return
            # Something moved while we were reading. Records we know cost nothing to read again.
            await _read_export(source, tenant_id, run_id, start=1)
            await _finish(tenant_id, run_id, last_try=True)
    except SourceError as error:
        await _fail(tenant_id, run_id, error.code)
    except asyncio.CancelledError:
        await _fail(tenant_id, run_id, "interrupted")
    except Exception as error:
        await _fail(tenant_id, run_id, type(error).__name__)


async def _first_missing_page(run_id: UUID) -> int:
    async with new_session() as session:
        run = await session.get_one(IngestRun, run_id)
        stored = set(await session.scalars(select(IngestPage.page).where(IngestPage.run_id == run_id)))
    number = 1
    while number in stored and number < run.pages_expected:
        number += 1
    return number


async def _read_export(source: HttpPageSource, tenant_id: str, run_id: UUID, start: int) -> None:
    number: int | None = start
    while number:
        page = await source.fetch(number)
        following = next_page_number(page)
        async with new_session() as session:  # one transaction per page: a crash loses nothing
            await lock_tenant(session, tenant_id)
            run = await session.get_one(IngestRun, run_id)
            if not page.dated:  # every page of one pull must get the same date
                page.snapshot_date = run.started_at.astimezone(UTC).date()
            await store_page(session, run, page)
            await session.commit()
        number = following


async def _finish(tenant_id: str, run_id: UUID, last_try: bool) -> bool:
    async with new_session() as session:
        await lock_tenant(session, tenant_id)
        run = await session.get_one(IngestRun, run_id)
        await drop_extra_pages(session, run)
        await settle(session, run)
        done = last_try or run.status == "complete"
        if not done:
            run.status, run.finished_at = "running", None
        elif run.status == "running":  # pages are still missing, and nothing more will come
            run.status, run.finished_at = "inconsistent", datetime.now(UTC)
        await session.commit()
        extra = {"tenant_id": tenant_id, "run_id": str(run_id), "problems": run.problems}
        log.info("pull_finished" if done else "pull_reading_again", extra=extra)
        return done


async def _fail(tenant_id: str, run_id: UUID, code: str) -> None:
    log.error("pull_failed", extra={"tenant_id": tenant_id, "run_id": str(run_id), "error_type": code})
    async with new_session() as session:
        run = await session.get_one(IngestRun, run_id)
        run.status, run.error_code = "failed", code
        await session.commit()
