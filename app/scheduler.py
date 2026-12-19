"""The daily pull, inside the app, so it needs no scheduler from the hosting provider.

It asks the database "has today's pull happened?" instead of remembering, so a restart, a late start
or a second replica neither skips a day nor does one twice.
"""

import asyncio
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import or_, select

from app.config import get_settings
from app.db import new_session
from app.errors import ApiError
from app.ingest.pull import start_pull
from app.logging import log
from app.models import IngestRun

RETRY_AFTER = timedelta(minutes=15)


async def run_daily(at: time) -> None:
    while True:
        try:
            await start_due_pulls(at, datetime.now(UTC))
        except Exception as error:  # e.g. the database is briefly away: try again next minute
            log.error("schedule_failed", extra={"error_type": type(error).__name__})
        await asyncio.sleep(60)


async def start_due_pulls(at: time, now: datetime) -> list[str]:
    """Start today's pull for every tenant that has not had one. Returns those tenants."""
    due = datetime.combine(now.date(), at, UTC)
    if now < due:
        return []
    started = []
    for tenant_id in get_settings().vendor_sources:
        async with new_session() as session:
            handled = await session.scalar(
                select(IngestRun.run_id)
                .where(
                    IngestRun.tenant_id == tenant_id,
                    IngestRun.mode == "pull",
                    IngestRun.heartbeat_at >= due,
                    or_(
                        IngestRun.status.in_(["complete", "inconsistent"]),
                        IngestRun.heartbeat_at > now - RETRY_AFTER,  # running, or failed just now
                    ),
                )
                .limit(1)
            )
            if handled:
                continue
            try:
                run = await start_pull(session, tenant_id)
            except ApiError:  # another replica was faster
                continue
            log.info("scheduled_pull", extra={"tenant_id": tenant_id, "run_id": str(run.run_id)})
            started.append(tenant_id)
    return started
