"""API key -> tenant. This is the only place a tenant is ever chosen."""

import base64
import binascii
import hashlib

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import ApiError
from app.models import Tenant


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


def _credentials(request: Request, scheme: str) -> str | None:
    given, _, value = request.headers.get("authorization", "").partition(" ")
    return value.strip() if given.lower() == scheme else None


async def current_tenant(request: Request, session: AsyncSession = Depends(get_session)) -> str:
    return await _tenant_for_key(request, session, _credentials(request, "bearer"), "Bearer")


async def admin_tenant(request: Request, session: AsyncSession = Depends(get_session)) -> str:
    """Browser login prompt for /admin: the password is the API key, the username is ignored."""
    key = None
    try:
        decoded = base64.b64decode(_credentials(request, "basic") or "", validate=True).decode()
        key = decoded.partition(":")[2]
    except (binascii.Error, UnicodeDecodeError):
        pass
    return await _tenant_for_key(request, session, key, 'Basic realm="admin"')
