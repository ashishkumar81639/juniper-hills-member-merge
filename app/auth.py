"""API key -> tenant. This is the only place a tenant is ever chosen."""

import hashlib

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBasic, HTTPBasicCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import ApiError
from app.models import Tenant

bearer = HTTPBearer(auto_error=False, description="Your tenant's API key. The key decides the tenant.")
basic = HTTPBasic(auto_error=False, description="Any username; the password is the API key.")


def hash_key(key: str) -> str:
    # Keys are long random strings, so a fast hash is enough (unlike passwords).
    return hashlib.sha256(key.encode()).hexdigest()


async def _tenant_for_key(request: Request, session: AsyncSession, key: str | None, scheme: str) -> str:
    tenant_id = None
    if key:
        tenant_id = await session.scalar(select(Tenant.tenant_id).where(Tenant.api_key_hash == hash_key(key)))
    if tenant_id is None:
        raise ApiError(401, "unauthorized", "Missing or unknown API key", {"WWW-Authenticate": scheme})
    request.state.tenant_id = tenant_id  # for the request log
    return tenant_id


async def current_tenant(
    request: Request,
    given: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_session),
) -> str:
    return await _tenant_for_key(request, session, given and given.credentials, "Bearer")


async def admin_tenant(
    request: Request,
    given: HTTPBasicCredentials | None = Depends(basic),
    session: AsyncSession = Depends(get_session),
) -> str:
    """For /admin, so that a browser can show its own login prompt."""
    return await _tenant_for_key(request, session, given and given.password, 'Basic realm="admin"')
