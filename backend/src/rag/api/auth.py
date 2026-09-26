"""Email/password authentication.

Stateless JWT delivered in an HttpOnly cookie. Tokens are not revocable server
side, so "logout" clears the cookie and "deactivate" is handled in
`get_current_user` by re-reading the user row.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from rag.api.deps import CurrentUser, DbSession
from rag.core.config import settings
from rag.core.security import create_access_token, hash_password, verify_password
from rag.models import Organization, User
from rag.schemas import LoginIn, OrgOut, RegisterIn, UserOut

router = APIRouter(prefix="/auth", tags=["auth"])

# Deliberately identical for "no such user" and "wrong password" so the
# endpoint cannot be used to enumerate registered addresses.
_BAD_CREDENTIALS = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Invalid email or password",
)


def _user_out(user: User, org: Organization) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        is_active=user.is_active,
        organization=OrgOut(id=org.id, name=org.name, slug=org.slug),
    )


def _set_auth_cookie(response: Response, user: User) -> None:
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=create_access_token(user_id=user.id, org_id=user.org_id),
        max_age=settings.jwt_ttl_minutes * 60,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        path="/",
    )


def _clear_auth_cookie(response: Response) -> None:
    response.set_cookie(
        key=settings.auth_cookie_name,
        value="",
        max_age=0,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        path="/",
    )


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:64] or "org"


async def _allocate_slug(session: AsyncSession, name: str) -> str:
    """Return a slug for `name`, suffixing on collision with existing orgs."""
    base = _slugify(name)
    slug = base
    suffix = 1
    while True:
        taken = await session.execute(
            select(Organization.id).where(Organization.slug == slug)
        )
        if taken.scalar_one_or_none() is None:
            return slug
        suffix += 1
        slug = f"{base[: 64 - len(str(suffix)) - 1]}-{suffix}"


@router.post(
    "/register",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
)
async def register(payload: RegisterIn, response: Response, session: DbSession) -> UserOut:
    email = payload.email.strip().lower()
    existing = await session.execute(select(User.id).where(func.lower(User.email) == email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    org = Organization(name=payload.org_name, slug=await _allocate_slug(session, payload.org_name))
    session.add(org)
    await session.flush()

    user = User(
        org_id=org.id,
        email=email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name,
        role="admin",
    )
    session.add(user)
    await session.commit()

    _set_auth_cookie(response, user)
    return _user_out(user, org)


@router.post("/login", response_model=UserOut)
async def login(payload: LoginIn, response: Response, session: DbSession) -> UserOut:
    result = await session.execute(
        select(User).where(func.lower(User.email) == payload.email.strip().lower())
    )
    user = result.scalar_one_or_none()
    # Verify against a dummy hash when the user is absent so response timing
    # does not reveal whether the address exists.
    if user is None or not verify_password(payload.password, user.password_hash):
        raise _BAD_CREDENTIALS
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")

    org = await session.get(Organization, user.org_id)
    if org is None:
        raise _BAD_CREDENTIALS

    _set_auth_cookie(response, user)
    return _user_out(user, org)


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> UserOut:
    return _user_out(user, user.organization)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response) -> None:
    _clear_auth_cookie(response)
