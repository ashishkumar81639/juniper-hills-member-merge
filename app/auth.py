"""Who is calling? An API key means a trusted system; a login means one care manager.

This is the only place a tenant is ever chosen.
"""

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from fastapi import Depends, Request
from fastapi.security import (
    HTTPAuthorizationCredentials,
    HTTPBasic,
    HTTPBasicCredentials,
    HTTPBearer,
    OAuth2PasswordBearer,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import ApiError
from app.models import GoldenMember, LoginSession, Tenant, User

bearer = HTTPBearer(auto_error=False, description="For systems: your tenant's API key.")
login = OAuth2PasswordBearer("/v1/login", auto_error=False, description="For care managers.")
basic = HTTPBasic(auto_error=False, description="Any username; the password is the API key.")


@dataclass(frozen=True)
class Caller:
    tenant_id: str
    username: str | None = None  # None: a system with the tenant's API key
    care_manager: str | None = None

    def check_may_see(self, member: GoldenMember) -> None:
        """Someone else's member looks the same as one that doesn't exist."""
        if self.care_manager is not None and member.care_manager != self.care_manager:
            raise ApiError(404, "not_found", "Member not found")


def hash_key(key: str) -> str:
    # Keys and session tokens are long random strings, so a fast hash is enough.
    return hashlib.sha256(key.encode()).hexdigest()


def hash_password(password: str, salt: bytes | None = None) -> str:
    """People choose weak passwords, so this one is slow on purpose."""
    salt = salt or secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()}"


def password_matches(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split("$")[0])
    return hmac.compare_digest(hash_password(password, salt), stored)


async def _identify(request: Request, session: AsyncSession, token: str | None, scheme: str) -> Caller:
    caller = None
    if token:
        hashed = hash_key(token)
        tenant_id = await session.scalar(select(Tenant.tenant_id).where(Tenant.api_key_hash == hashed))
        if tenant_id:
            caller = Caller(tenant_id)
        else:
            user = await session.scalar(
                select(User)
                .join(LoginSession, LoginSession.username == User.username)
                .where(LoginSession.token_hash == hashed, LoginSession.expires_at > datetime.now(UTC))
            )
            if user:
                caller = Caller(user.tenant_id, user.username, user.care_manager)
    if caller is None:
        raise ApiError(
            401, "unauthorized", "Missing, unknown or expired credentials", {"WWW-Authenticate": scheme}
        )
    request.state.tenant_id = caller.tenant_id  # for the request log
    return caller


def _systems_only(caller: Caller) -> str:
    if caller.username is not None:
        raise ApiError(403, "api_key_required", "This action is for systems, not care managers")
    return caller.tenant_id


async def current_caller(
    request: Request,
    key: HTTPAuthorizationCredentials | None = Depends(bearer),
    token: str | None = Depends(login),
    session: AsyncSession = Depends(get_session),
) -> Caller:
    """A system or a care manager."""
    return await _identify(request, session, key.credentials if key else token, "Bearer")


async def current_tenant(
    request: Request,
    given: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_session),
) -> str:
    """Systems only."""
    return _systems_only(await _identify(request, session, given and given.credentials, "Bearer"))


async def admin_tenant(
    request: Request,
    given: HTTPBasicCredentials | None = Depends(basic),
    session: AsyncSession = Depends(get_session),
) -> str:
    """For /admin, so that a browser can show its own login prompt."""
    return _systems_only(await _identify(request, session, given and given.password, 'Basic realm="admin"'))
