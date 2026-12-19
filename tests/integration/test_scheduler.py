import asyncio
from datetime import UTC, datetime, time, timedelta

import respx
from sqlalchemy import text

from app.ingest import pull
from app.scheduler import start_due_pulls
from tests.factory import page, raw

URL = "https://corvana.test/v1/members"
AT = time(0, 0)  # already due, whatever the time is now


async def tick(now=None) -> list[str]:
    started = await start_due_pulls(AT, now or datetime.now(UTC))
    await asyncio.gather(*pull._tasks)
    return started


async def test_pulls_once_a_day_even_if_asked_again(clean):
    with respx.mock:
        respx.get(URL).respond(json=page(raw("A")))
        assert await tick() == ["tenant-a"]
        assert await tick() == []  # a restart, or a second replica
        assert await tick(datetime.now(UTC) + timedelta(days=1)) == ["tenant-a"]


async def test_waits_until_the_hour(clean):
    assert await start_due_pulls(time(10, 0), datetime(2026, 3, 2, 9, 59, tzinfo=UTC)) == []


async def test_failed_pull_is_tried_again_later(clean, session):
    with respx.mock:
        respx.get(URL).respond(401)
        assert await tick() == ["tenant-a"]
        assert await tick() == []  # not straight away
        later = datetime.now(UTC) + timedelta(minutes=16)
        if later.date() == datetime.now(UTC).date():
            assert await tick(later) == ["tenant-a"]
    assert await session.scalar(text("SELECT count(*) FROM ingest_runs")) == 1  # resumed, not duplicated
