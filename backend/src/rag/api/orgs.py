"""Organization membership: invite a teammate, accept an invite, list members.

This is the minimum surface that makes `one org -> multiple users` reachable. The
existing `/auth/register` path is untouched: it still self-provisions a new org and
now also writes the matching `org_members` row, so a user created either way has a
membership and the two entry points stay interchangeable.

Invite tokens are bearer credentials. Only their SHA-256 digest is stored, they are
single-use, and they expire. Email delivery is deliberately not built: the create
endpoint returns the raw token so the flow can be exercised end to end.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select

from rag.api.auth import set_auth_cookie
from rag.api.deps import (
    ActiveOrgDep,
    CurrentUser,
    DbSession,
    require_org_admin,
    require_org_member,
)
from rag.core.config import settings
from rag.core.logging import get_logger
from rag.core.security import (
    generate_invite_token,
    hash_invite_token,
    hash_password,
    verify_password,
)
from rag.models import Invitation, Organization, OrgMember, User
from rag.retrieval.scope import ADMIN_ROLE, MEMBER_ROLE
from rag.schemas import (
    AcceptInviteIn,
    AcceptInviteOut,
    ActiveOrgOut,
    InviteCreate,
    InviteOut,
    MemberOut,
    OrgOut,
    UserOut,
)

router = APIRouter(tags=["orgs"])
log = get_logger(__name__)
# Long enough to be usable across a workday, short enough that an unclaimed link
# sitting in a mailbox or a chat log is not a standing credential.
INVITE_TTL = timedelta(days=7)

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


def _bad_invite() -> HTTPException:
    """One error for every reason a token cannot be used.

    Wrong, expired and already-accepted tokens are indistinguishable on purpose: a
    caller probing tokens learns nothing about which addresses were invited.
    """
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This invitation is not valid",
    )


@router.get("/orgs/{org_id}/members", response_model=list[MemberOut])
async def list_members(
    org_id: UUID,
    user: CurrentUser,
    session: DbSession,
) -> list[MemberOut]:
    """List the organization's members. Any member may read this."""
    await require_org_member(org_id, user, session)

    rows = (
        (
            await session.execute(
                select(OrgMember, User)
                .join(User, User.id == OrgMember.user_id)
                .where(OrgMember.org_id == org_id)
                .order_by(OrgMember.created_at)
            )
        )
        .unique()
        .all()
    )
    return [
        MemberOut(
            user_id=member.user_id,
            email=member_user.email,
            full_name=member_user.full_name,
            role=member.role,
            created_at=member.created_at,
        )
        for member, member_user in rows
    ]


@router.post(
    "/orgs/{org_id}/invites",
    response_model=InviteOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_invite(
    org_id: UUID,
    payload: InviteCreate,
    user: CurrentUser,
    session: DbSession,
) -> InviteOut:
    """Invite an address to join the organization. Admin only.

    The raw token is in the response because there is no mailer yet. It is never
    recoverable afterwards: only the digest is persisted.
    """
    await require_org_admin(org_id, user, session)

    if payload.role not in (ADMIN_ROLE, MEMBER_ROLE):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="role must be 'admin' or 'member'",
        )
    email = payload.email.strip().lower()

    # Refuse to mint a link that could only ever re-add an existing member, so the
    # duplicate surfaces to the person who can act on it rather than to the invitee.
    already_member = await session.execute(
        select(OrgMember.id)
        .join(User, User.id == OrgMember.user_id)
        .where(OrgMember.org_id == org_id, func.lower(User.email) == email)
    )
    if already_member.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That address is already a member of this organization",
        )

    token = generate_invite_token()
    invite = Invitation(
        org_id=org_id,
        invited_by=user.id,
        invited_email=email,
        token_hash=hash_invite_token(token),
        role=payload.role,
        expires_at=datetime.now(UTC) + INVITE_TTL,
    )
    session.add(invite)
    await session.commit()
    await session.refresh(invite)

    log.info(
        "invite_created",
        org_id=str(org_id),
        invited_by=str(user.id),
        invited_email=email,
        role=payload.role,
    )
    return InviteOut(
        id=invite.id,
        org_id=invite.org_id,
        invited_email=invite.invited_email,
        role=invite.role,
        expires_at=invite.expires_at,
        accepted_at=invite.accepted_at,
        created_at=invite.created_at,
        token=token,
    )


@router.post("/invites/{token}/accept", response_model=AcceptInviteOut)
async def accept_invite(
    token: str,
    payload: AcceptInviteIn,
    response: Response,
    session: DbSession,
) -> AcceptInviteOut:
    """Claim an invitation, creating the user if the address is new.

    Unauthenticated by design: the token is the credential authorizing the claim,
    and the invitee may have no account yet. The password in the body either
    creates the account or authenticates the existing one, so possession of a token
    alone never silently takes over an already-registered address.

    Issues a session cookie on success, so accepting is the last step of signup
    rather than a step the invitee has to follow up with a separate login.
    """
    invite = (
        await session.execute(
            select(Invitation).where(Invitation.token_hash == hash_invite_token(token))
        )
    ).scalar_one_or_none()
    now = datetime.now(UTC)
    if invite is None or invite.accepted_at is not None or invite.expires_at <= now:
        raise _bad_invite()

    org = await session.get(Organization, invite.org_id)
    if org is None:
        raise _bad_invite()

    user = (
        await session.execute(select(User).where(func.lower(User.email) == invite.invited_email))
    ).scalar_one_or_none()
    created_user = user is None
    if created_user:
        # First claim for this address. `users.org_id` is NOT NULL, so an invited
        # user has to land somewhere: the inviting org doubles as their home org.
        # That column is a home label, not a membership, so it stays independent of
        # the org_members rows added here.
        user = User(
            org_id=invite.org_id,
            email=invite.invited_email,
            password_hash=hash_password(payload.password),
            full_name=payload.full_name,
            role=invite.role,
        )
        session.add(user)
        await session.flush()
    else:
        assert user is not None  # narrowed by created_user
        if not verify_password(payload.password, user.password_hash):
            raise _BAD_CREDENTIALS
        if not user.is_active:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Account is disabled",
            )

    # The invite-creation duplicate check and this insert are not atomic, so a
    # concurrent accept of the same address can still arrive here. Reusing the
    # existing membership is the correct outcome rather than a 500.
    membership = (
        await session.execute(
            select(OrgMember).where(
                OrgMember.org_id == invite.org_id,
                OrgMember.user_id == user.id,
            )
        )
    ).scalar_one_or_none()
    if membership is None:
        session.add(OrgMember(org_id=invite.org_id, user_id=user.id, role=invite.role))
        membership = OrgMember(org_id=invite.org_id, user_id=user.id, role=invite.role)

    invite.accepted_at = now
    await session.commit()
    set_auth_cookie(response, user)

    log.info(
        "invite_accepted",
        org_id=str(invite.org_id),
        user_id=str(user.id),
        role=invite.role,
        created_user=created_user,
        new_membership=membership.created_at is None,
    )
    return AcceptInviteOut(
        user=_user_out(user, org),
        organization=OrgOut(id=org.id, name=org.name, slug=org.slug),
        role=invite.role,
    )


@router.get("/orgs", response_model=list[ActiveOrgOut])
async def list_my_orgs(
    user: CurrentUser,
    session: DbSession,
    active: ActiveOrgDep,
) -> list[ActiveOrgOut]:
    """Every organization the caller belongs to, with their role in each.

    This is the tenant switcher's data source: a user in several organizations gets
    one entry per membership, never their `users.org_id` home label on its own.
    """
    rows = (
        (
            await session.execute(
                select(OrgMember, Organization)
                .join(Organization, Organization.id == OrgMember.org_id)
                .where(OrgMember.user_id == user.id)
                .order_by(OrgMember.created_at)
            )
        )
        .unique()
        .all()
    )
    return [
        ActiveOrgOut(
            id=membership.org_id,
            name=org.name,
            slug=org.slug,
            role=membership.role,
            is_active=membership.org_id == active.org_id,
        )
        for membership, org in rows
    ]


@router.post("/orgs/{org_id}/switch", response_model=ActiveOrgOut)
async def switch_org(
    org_id: UUID,
    user: CurrentUser,
    session: DbSession,
    response: Response,
) -> ActiveOrgOut:
    """Make `org_id` the organization this session acts in.

    Membership is checked here *and* again on every subsequent request, so this
    endpoint is a convenience rather than the security boundary. The selection is
    stored in a cookie rather than in the JWT: switching then needs no token
    reissue, and the session keeps its original meaning (identity plus home org).

    Clearing the cookie instead reverts to the home organization, which is what
    `GET /orgs` reports as `is_active`.
    """
    membership = await require_org_member(org_id, user, session)
    org = await session.get(Organization, org_id)
    assert org is not None  # require_org_member already proved the row exists

    response.set_cookie(
        key=settings.active_org_cookie_name,
        value=str(org_id),
        max_age=settings.jwt_ttl_minutes * 60,
        httponly=True,
        samesite="lax",
        secure=settings.auth_cookie_secure,
        path="/",
    )
    log.info("org_switched", user_id=str(user.id), org_id=str(org_id))

    return ActiveOrgOut(
        id=org.id,
        name=org.name,
        slug=org.slug,
        role=membership.role,
        is_active=True,
    )
