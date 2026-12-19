from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import ApiError

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz():
    """The process is alive. Doesn't touch the database, so a DB outage won't restart the app."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(session: AsyncSession = Depends(get_session)):
    """The service can do its job: the database answers."""
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        raise ApiError(503, "not_ready", "Database is not reachable") from exc
    return {"status": "ready"}
