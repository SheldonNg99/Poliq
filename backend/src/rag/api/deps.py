"""Shared FastAPI dependencies."""
from __future__ import annotations

from contextlib import suppress
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from rag.core.config import settings
from rag.core.security import decode_access_token
from rag.db import get_session
from rag.models import OrgMember, User
from rag.retrieval.scope import ADMIN_ROLE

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
    """Reject any signed-in user without the `admin` role on their home org.

    Reuses the existing `role` column and its CHECK constraint. Authorization is
    always *within the user's own organization* — this gates a capability, not a
    tenant. Endpoints that take an `org_id` from the path must use
    `require_org_admin` instead, since this one never consults the membership.
    """
    if user.role != ADMIN_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required",
        )
    return user


AdminUser = Annotated[User, Depends(require_admin)]


async def require_org_member(
    org_id: UUID,
    user: User,
    session: DbSession,
) -> OrgMember:
    """Return `user`'s membership of `org_id`, or reject the request.

    `org_id` comes from the path, not from the token, so this is the check that
    makes a path parameter safe to act on. Being outside the org answers 404 rather
    than 403, matching `api/papers.py`: a non-member should not be able to tell an
    organization it has no access to apart from one that does not exist.
    """
    membership = (
        await session.execute(
            select(OrgMember).where(OrgMember.org_id == org_id, OrgMember.user_id == user.id)
        )
    ).scalar_one_or_none()
    if membership is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Organization not found")
    return membership


async def require_org_admin(
    org_id: UUID,
    user: User,
    session: DbSession,
) -> OrgMember:
    """Return `user`'s membership of `org_id` only if they administer it.

    Reads the role from `org_members`, not from `users.role`, so someone who is an
    admin of one organization cannot act as an admin of every organization they
    happen to belong to.
    """
    membership = await require_org_member(org_id, user, session)
    if membership.role != ADMIN_ROLE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin role required",
        )
    return membership


@dataclass(frozen=True)
class ActiveOrg:
    """The organization a request is acting in, and the caller's role in it.

    `role` is deliberately the *membership* role, not `user.role`. `users.role`
    records the caller's standing in their home organization, so reading it here
    would let someone who administers Alpha see Beta's `sensitive` documents after
    switching to Beta, where they are only a member.
    """

    org_id: UUID
    role: str
    membership: OrgMember


async def get_active_org(
    user: CurrentUser,
    session: DbSession,
    requested_org: Annotated[
        str | None, Cookie(alias=settings.active_org_cookie_name)
    ] = None,
) -> ActiveOrg:
    """Resolve the organization this request acts in.

    The cookie is a hint, never an authorization. It is looked up in `org_members`
    against the *authenticated* user, so editing it can at worst select a different
    organization the caller already belongs to; it cannot reach one they do not. An
    unparseable, unknown, or no-longer-member value falls back to the caller's home
    organization, which keeps every pre-existing single-organization session working
    without a switch call and turns a revoked membership into a denial rather than a
    crash.

    Downstream code must use `org_id` from here and must not fall back to
    `user.org_id`; that column is a home label, not a tenant decision.
    """
    candidates: list[UUID] = []
    if requested_org:
        with suppress(ValueError):
            candidates.append(UUID(requested_org))
    # The home org is always a legitimate fallback, and is the only candidate when
    # the user has never switched.
    candidates.append(user.org_id)

    memberships = (
        (
            await session.execute(
                select(OrgMember).where(
                    OrgMember.user_id == user.id,
                    OrgMember.org_id.in_(candidates),
                )
            )
        )
        .scalars()
        .all()
    )
    by_org = {m.org_id: m for m in memberships}

    for org_id in candidates:
        membership = by_org.get(org_id)
        if membership is not None:
            return ActiveOrg(
                org_id=org_id, role=membership.role, membership=membership
            )

    # No membership anywhere. Registration, the 0005 backfill and invite acceptance
    # all write one, so this is an inconsistent row rather than a normal state.
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="No organization membership",
    )


ActiveOrgDep = Annotated[ActiveOrg, Depends(get_active_org)]
