import asyncio
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas import CreatedUser, NewUser, Token, errors
from app.auth import Caller, current_caller, current_tenant, hash_key, hash_password, password_matches
from app.config import get_settings
from app.db import get_session
from app.errors import ApiError
from app.models import GoldenMember, LoginSession, User

router = APIRouter(prefix="/v1", tags=["Login"])
NOBODY = hash_password(secrets.token_hex())  # so an unknown username takes as long as a wrong password


@router.post("/login", summary="Log in as a care manager", response_model=Token)
async def log_in(form: OAuth2PasswordRequestForm = Depends(), session: AsyncSession = Depends(get_session)):
    """Returns a token that works for a limited time and only for your own members. In /docs, use
    the Authorize button instead."""
    user = await session.get(User, form.username)
    stored = user.password_hash if user else NOBODY
    # In a thread: the slow hash must not block other requests.
    if not await asyncio.to_thread(password_matches, form.password, stored) or user is None:
        raise ApiError(401, "invalid_login", "Wrong username or password")
    now, lifetime = datetime.now(UTC), timedelta(hours=get_settings().session_hours)
    token = secrets.token_urlsafe(32)
    await session.execute(delete(LoginSession).where(LoginSession.expires_at <= now))
    session.add(LoginSession(token_hash=hash_key(token), username=user.username, expires_at=now + lifetime))
    await session.commit()
    return {"access_token": token, "expires_in": int(lifetime.total_seconds())}


@router.post("/logout", summary="End this login", status_code=204)
async def log_out(
    request: Request, caller: Caller = Depends(current_caller), session: AsyncSession = Depends(get_session)
):
    """The token stops working at once. An API key is not affected."""
    token = request.headers["Authorization"].split(" ", 1)[1].strip()
    await session.execute(delete(LoginSession).where(LoginSession.token_hash == hash_key(token)))
    await session.commit()


@router.post(
    "/users",
    summary="Create a login for a care manager",
    status_code=201,
    response_model=CreatedUser,
    responses=errors(e404="unknown_care_manager", e409="username_taken"),
)
async def create_user(
    body: NewUser, tenant_id: str = Depends(current_tenant), session: AsyncSession = Depends(get_session)
):
    """Needs the tenant's API key. The password is stored only as a slow, salted hash."""
    known = select(GoldenMember.golden_id).where(
        GoldenMember.tenant_id == tenant_id, GoldenMember.care_manager == body.care_manager
    )
    if await session.scalar(known.limit(1)) is None:
        raise ApiError(404, "unknown_care_manager", "No member has this care manager")
    row = insert(User).values(
        username=body.username,
        tenant_id=tenant_id,
        care_manager=body.care_manager,
        password_hash=await asyncio.to_thread(hash_password, body.password),
    )
    if await session.scalar(row.on_conflict_do_nothing().returning(User.username)) is None:
        raise ApiError(409, "username_taken", "Choose another username")
    await session.commit()
    return {"username": body.username, "care_manager": body.care_manager}
