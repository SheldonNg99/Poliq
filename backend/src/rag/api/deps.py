"""Shared FastAPI dependencies."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from rag.core.config import settings
from rag.core.security import decode_access_token
from rag.db import get_session
from rag.models import User

CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Not authenticated",
    headers={"WWW-Authenticate": "Cookie"},
)


async def get_current_user(
    session: Annotated[AsyncSession, Depends(get_session)],
    access_token: Annotated[str | None, Cookie(alias=settings.auth_cookie_name)] = None,
) -> User:
    """Resolve the signed-in user from the HttpOnly access-token cookie.

    The token only carries identity; every authorization decision reads the
    fresh row so that deactivating a user or deleting them takes effect
    immediately instead of waiting for the token to expire.
    """
    if not access_token:
        raise CREDENTIALS_ERROR

    payload = decode_access_token(access_token)
    if payload is None:
        raise CREDENTIALS_ERROR

    try:
        user_id = UUID(str(payload["sub"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise CREDENTIALS_ERROR from exc

    # Eager-load the organization: touching user.organization later would
    # otherwise trigger a lazy load, which cannot await under asyncpg.
    result = await session.execute(
        select(User).where(User.id == user_id).options(joinedload(User.organization))
    )
    user = result.unique().scalar_one_or_none()
    if user is None or not user.is_active:
        raise CREDENTIALS_ERROR
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
DbSession = Annotated[AsyncSession, Depends(get_session)]


async def require_admin(user: CurrentUser) -> User:
    """Reject any signed-in user without the `admin` role.

    Reuses the existing `role` column and its CHECK constraint; there is no
    separate permission table. Authorization is always *within the user's own
    organization* — this gates a capability, not a tenant.
    """
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required",
        )
    return user


AdminUser = Annotated[User, Depends(require_admin)]
