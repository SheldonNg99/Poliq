"""Organization membership: the invite flow and the tenant boundary it depends on.

The point of `org_members` is that a second person can reach the first person's
documents. The tests below cover that path end to end and, just as importantly,
that it does not become a way to reach *another* organization's.

Only the critical cases are here. Notably absent: anything about email delivery,
role editing, or removing members.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rag.core.config import settings
from rag.core.security import (
    create_access_token,
    generate_invite_token,
    hash_invite_token,
    hash_password,
)
from rag.models import EvalRun, Invitation, Organization, OrgMember, User
from rag.retrieval.scope import ADMIN_ROLE, MEMBER_ROLE

PASSWORD = "password123"
METRICS = {
    "n": 3,
    "precision_at_5": 0.5,
    "recall_at_5": 0.4,
    "mrr": 0.3,
    "faithfulness": 1.0,
}


# --- helpers ----------------------------------------------------------------


async def _make_user(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    email: str = "admin@corp.test",
    role: str = ADMIN_ROLE,
    org_name: str = "Corp",
    with_membership: bool = True,
) -> tuple[User, Organization]:
    """Create an organization and its first user.

    `with_membership=False` produces the pre-0005 shape, where the only record of
    the tenancy was `users.org_id`. Used by the backfill test.
    """
    async with session_factory() as session:
        org = Organization(name=org_name, slug=f"{org_name.lower()}-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        user = User(
            org_id=org.id,
            email=email,
            password_hash=hash_password(PASSWORD),
            full_name=None,
            role=role,
        )
        session.add(user)
        await session.flush()
        if with_membership:
            session.add(OrgMember(org_id=org.id, user_id=user.id, role=role))
        await session.commit()
        return user, org


def _login(client: AsyncClient, user: User) -> None:
    client.cookies.clear()
    client.cookies.set(
        settings.auth_cookie_name,
        create_access_token(user_id=user.id, org_id=user.org_id),
    )


async def _memberships(
    session_factory: async_sessionmaker[AsyncSession],
    org_id: UUID,
) -> list[OrgMember]:
    async with session_factory() as session:
        return list(
            (
                await session.execute(select(OrgMember).where(OrgMember.org_id == org_id))
            )
            .scalars()
            .all()
        )


async def _invite(
    client: AsyncClient,
    org_id: UUID,
    *,
    email: str = "teammate@corp.test",
    role: str = MEMBER_ROLE,
) -> dict[str, Any]:
    r = await client.post(f"/orgs/{org_id}/invites", json={"email": email, "role": role})
    assert r.status_code == 201, r.text
    return r.json()


def _load_migration() -> Any:
    """Import the 0005 revision by path; alembic/versions is not a package."""
    path = (
        Path(__file__).resolve().parents[1]
        / "alembic"
        / "versions"
        / "20260927_0005_org_members_invites.py"
    )
    spec = importlib.util.spec_from_file_location("migration_0005", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- backfill ---------------------------------------------------------------


async def test_backfill_creates_membership_for_every_existing_user(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A pre-0005 user, who has only `users.org_id`, gains a membership.

    Without this the migration would strand every existing user outside the org
    they can already reach, and `require_org_admin` would deny them.
    """
    admin, org = await _make_user(
        session_factory, email="boss@legacy.test", role=ADMIN_ROLE, with_membership=False
    )
    _, _ = await _make_user(
        session_factory,
        email="staff@legacy.test",
        role=MEMBER_ROLE,
        org_name="Legacy2",
        with_membership=False,
    )
    assert await _memberships(session_factory, org.id) == []

    async with session_factory() as session:
        await session.execute(text(_load_migration().BACKFILL_ORG_MEMBERS_SQL))
        await session.commit()

    rows = await _memberships(session_factory, org.id)
    assert [r.user_id for r in rows] == [admin.id]
    assert rows[0].role == ADMIN_ROLE


async def test_backfill_is_idempotent(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Re-running the backfill must not duplicate rows (the migration's ON CONFLICT)."""
    user, org = await _make_user(session_factory, with_membership=False)
    sql = text(_load_migration().BACKFILL_ORG_MEMBERS_SQL)

    async with session_factory() as session:
        await session.execute(sql)
        await session.commit()
    async with session_factory() as session:
        await session.execute(sql)
        await session.commit()

    rows = await _memberships(session_factory, org.id)
    assert [r.user_id for r in rows] == [user.id]


async def test_register_creates_a_membership(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The existing self-provisioning signup must remain a valid way in."""
    r = await client.post(
        "/auth/register",
        json={"email": "new@corp.test", "password": PASSWORD, "org_name": "Fresh Co"},
    )
    assert r.status_code == 201, r.text
    org_id = UUID(r.json()["organization"]["id"])

    rows = await _memberships(session_factory, org_id)
    assert len(rows) == 1
    assert rows[0].role == ADMIN_ROLE
    assert rows[0].user_id == UUID(r.json()["id"])


# --- creating an invite -----------------------------------------------------


async def test_admin_can_invite(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    admin, org = await _make_user(session_factory)
    _login(client, admin)

    body = await _invite(client, org.id, email="newbie@corp.test", role=MEMBER_ROLE)

    assert body["org_id"] == str(org.id)
    assert body["invited_email"] == "newbie@corp.test"
    assert body["role"] == MEMBER_ROLE
    assert body["accepted_at"] is None
    # A token is returned exactly once, because only the digest is stored.
    assert len(body["token"]) >= 40


async def test_invite_stores_only_a_digest(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The raw token must not be recoverable from the database."""
    admin, org = await _make_user(session_factory)
    _login(client, admin)
    body = await _invite(client, org.id)

    async with session_factory() as session:
        stored = (
            (
                await session.execute(
                    select(Invitation.token_hash).where(
                        Invitation.token_hash == hash_invite_token(body["token"])
                    )
                )
            )
            .scalars()
            .first()
        )
        raw_found = (
            (
                await session.execute(
                    select(func.count())
                    .select_from(Invitation)
                    .where(Invitation.token_hash == body["token"])
                )
            )
            .scalar_one()
        )
    assert stored == hash_invite_token(body["token"])
    assert raw_found == 0


async def test_member_cannot_invite(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    member, org = await _make_user(
        session_factory, email="staff@corp.test", role=MEMBER_ROLE
    )
    _login(client, member)

    r = await client.post(f"/orgs/{org.id}/invites", json={"email": "x@corp.test"})

    assert r.status_code == 403
    assert r.json()["detail"] == "Admin role required"


async def test_duplicate_membership_rejected(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Inviting an existing member is refused up front, not at accept time."""
    admin, org = await _make_user(session_factory)
    _login(client, admin)

    r = await client.post(
        f"/orgs/{org.id}/invites", json={"email": "admin@corp.test", "role": MEMBER_ROLE}
    )

    assert r.status_code == 409
    assert "already a member" in r.json()["detail"]


async def test_duplicate_membership_row_violates_unique_constraint(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The database refuses a second (org_id, user_id) pair even if the API is bypassed."""
    user, org = await _make_user(session_factory)

    async with session_factory() as session:
        session.add(OrgMember(org_id=org.id, user_id=user.id, role=MEMBER_ROLE))
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


# --- accepting an invite ----------------------------------------------------


async def test_accept_invite_creates_user_and_membership(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The end-to-end goal: an admin invites, a stranger joins, and can read the org."""
    admin, org = await _make_user(session_factory)
    _login(client, admin)
    token = (await _invite(client, org.id, email="teammate@corp.test"))["token"]

    r = await client.post(f"/invites/{token}/accept", json={"password": PASSWORD})

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["email"] == "teammate@corp.test"
    assert body["organization"]["id"] == str(org.id)
    assert body["role"] == MEMBER_ROLE

    rows = await _memberships(session_factory, org.id)
    assert {m.user_id for m in rows} == {admin.id, UUID(body["user"]["id"])}

    # Accepting leaves the invitee signed in, so the next request needs no
    # follow-up login. Checked on the response, not the jar: the client is still
    # carrying the admin's cookie from creating the invite, and two cookies share
    # a name. This is the access the whole feature exists to grant.
    assert settings.auth_cookie_name in r.headers.get("set-cookie", "")
    listed = await client.get(f"/orgs/{org.id}/members")
    assert listed.status_code == 200
    assert {m["email"] for m in listed.json()["items"]} == {"admin@corp.test", "teammate@corp.test"}


async def test_accept_invite_links_an_existing_user(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A registered user who signed up with their own org joins another one."""
    admin, org = await _make_user(session_factory)
    existing, other_org = await _make_user(
        session_factory, email="teammate@corp.test", org_name="Theirs"
    )
    _login(client, admin)
    token = (await _invite(client, org.id, email="teammate@corp.test"))["token"]

    r = await client.post(f"/invites/{token}/accept", json={"password": PASSWORD})

    assert r.status_code == 200, r.text
    assert r.json()["user"]["id"] == str(existing.id)
    # Their home org is untouched: membership is a separate fact from tenancy.
    assert await _memberships(session_factory, other_org.id) != []
    rows = await _memberships(session_factory, org.id)
    assert [m.user_id for m in rows if m.user_id == existing.id] != []


async def test_accept_invite_wrong_password_is_rejected(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A token must not let anyone take over an already-registered address."""
    admin, org = await _make_user(session_factory)
    await _make_user(session_factory, email="teammate@corp.test", org_name="Theirs")
    _login(client, admin)
    token = (await _invite(client, org.id, email="teammate@corp.test"))["token"]

    r = await client.post(f"/invites/{token}/accept", json={"password": "not-the-password"})

    assert r.status_code == 401
    # Still just the admin: a failed claim must leave no trace.
    assert len(await _memberships(session_factory, org.id)) == 1


async def test_expired_invite_rejected(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    admin, org = await _make_user(session_factory)
    _login(client, admin)
    token = await _expire_the_invite(client, session_factory, org.id)

    r = await client.post(f"/invites/{token}/accept", json={"password": PASSWORD})

    assert r.status_code == 400
    assert r.json()["detail"] == "This invitation is not valid"
    assert len(await _memberships(session_factory, org.id)) == 1


async def test_used_invite_rejected(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """An invite is single-use: a second claim with the same token fails."""
    admin, org = await _make_user(session_factory)
    _login(client, admin)
    token = (await _invite(client, org.id))["token"]

    first = await client.post(f"/invites/{token}/accept", json={"password": PASSWORD})
    assert first.status_code == 200, first.text

    second = await client.post(f"/invites/{token}/accept", json={"password": PASSWORD})

    assert second.status_code == 400
    assert len(await _memberships(session_factory, org.id)) == 2


async def test_unknown_invite_token_rejected(client: AsyncClient) -> None:
    r = await client.post(
        f"/invites/{generate_invite_token()}/accept", json={"password": PASSWORD}
    )
    assert r.status_code == 400


async def _expire_the_invite(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    org_id: UUID,
) -> str:
    """Mint an invite through the API, then backdate its expiry."""
    token = (await _invite(client, org_id, email="late@corp.test"))["token"]
    async with session_factory() as session:
        invite = (
            (
                await session.execute(
                    select(Invitation).where(
                        Invitation.token_hash == hash_invite_token(token)
                    )
                )
            )
            .scalars()
            .one()
        )
        invite.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
    return token


# --- tenant boundary --------------------------------------------------------


async def test_org_a_member_cannot_reach_org_b(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """An admin of one organization must not see or invite into another."""
    admin_a, _ = await _make_user(session_factory, email="a@corp.test", org_name="Alpha")
    _, org_b = await _make_user(
        session_factory, email="b@corp.test", role=ADMIN_ROLE, org_name="Beta"
    )
    _login(client, admin_a)

    members = await client.get(f"/orgs/{org_b.id}/members")
    invite = await client.post(f"/orgs/{org_b.id}/invites", json={"email": "x@beta.test"})

    # 404 rather than 403, so the response does not confirm that Beta exists.
    assert members.status_code == 404
    assert invite.status_code == 404
    assert members.json()["detail"] == invite.json()["detail"] == "Organization not found"


async def test_joined_member_of_org_a_cannot_reach_org_b(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The invited user is a member of A only; B stays out of reach."""
    admin_a, org_a = await _make_user(session_factory, org_name="Alpha")
    _, org_b = await _make_user(
        session_factory, email="b@corp.test", org_name="Beta"
    )
    _login(client, admin_a)
    token = (await _invite(client, org_a.id, email="teammate@corp.test"))["token"]
    joined = await client.post(f"/invites/{token}/accept", json={"password": PASSWORD})
    assert joined.status_code == 200, joined.text

    assert (await client.get(f"/orgs/{org_a.id}/members")).status_code == 200
    r = await client.get(f"/orgs/{org_b.id}/members")

    assert r.status_code == 404
    assert (await client.get(f"/orgs/{org_a.id}/members")).status_code == 200


async def test_anonymous_cannot_read_members(client: AsyncClient) -> None:
    client.cookies.clear()
    assert (await client.get(f"/orgs/{uuid4()}/members")).status_code == 401


# --- eval runs are tenant scoped -------------------------------------------


async def _add_eval_run(
    session_factory: async_sessionmaker[AsyncSession],
    org_id: UUID | None,
) -> UUID:
    async with session_factory() as session:
        run = EvalRun(
            org_id=org_id,
            git_sha=None,
            config_json=json.dumps({"top_k": 5}),
            metrics_json=json.dumps(METRICS),
        )
        session.add(run)
        await session.commit()
        return run.id


async def test_eval_runs_are_org_scoped(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """An admin of A must see A's runs and never B's.

    This was a live cross-tenant read: the routes filtered on nothing and relied on
    `require_admin`, which only proves the caller administers *their own* org.
    """
    admin_a, org_a = await _make_user(session_factory, org_name="Alpha")
    _, org_b = await _make_user(
        session_factory, email="b@corp.test", role=ADMIN_ROLE, org_name="Beta"
    )
    run_a = await _add_eval_run(session_factory, org_a.id)
    run_b = await _add_eval_run(session_factory, org_b.id)
    _login(client, admin_a)

    listed = await client.get("/eval/runs")

    assert listed.status_code == 200
    assert [r["id"] for r in listed.json()] == [str(run_a)]
    assert str(run_b) not in {r["id"] for r in listed.json()}


async def test_admin_sees_runs_from_every_org_they_admin(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Membership-scoped means "the orgs you administer", not "your home org."""
    admin_a, org_a = await _make_user(session_factory, org_name="Alpha")
    _, org_b = await _make_user(
        session_factory, email="b@corp.test", role=ADMIN_ROLE, org_name="Beta"
    )
    run_a = await _add_eval_run(session_factory, org_a.id)
    run_b = await _add_eval_run(session_factory, org_b.id)
    _login(client, admin_a)

    async with session_factory() as session:
        session.add(OrgMember(org_id=org_b.id, user_id=admin_a.id, role=ADMIN_ROLE))
        await session.commit()

    listed = await client.get("/eval/runs")

    assert listed.status_code == 200
    assert {r["id"] for r in listed.json()} == {str(run_a), str(run_b)}


async def test_legacy_eval_run_without_org_is_not_exposed(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A pre-0005 run has no tenant; it must be invisible, not everyone's."""
    admin, _ = await _make_user(session_factory)
    await _add_eval_run(session_factory, None)
    _login(client, admin)

    assert (await client.get("/eval/runs")).json() == []
    assert (await client.get("/eval/runs/latest")).status_code == 404


async def test_eval_latest_is_org_scoped(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """`latest` must not fall back to another org's most recent run."""
    admin_a, org_a = await _make_user(session_factory, org_name="Alpha")
    _, org_b = await _make_user(
        session_factory, email="b@corp.test", role=ADMIN_ROLE, org_name="Beta"
    )
    await _add_eval_run(session_factory, org_b.id)
    _login(client, admin_a)

    assert (await client.get("/eval/runs/latest")).status_code == 404

    run_a = await _add_eval_run(session_factory, org_a.id)
    latest = await client.get("/eval/runs/latest")
    assert latest.status_code == 200
    assert latest.json()["id"] == str(run_a)


async def test_member_cannot_read_eval_runs(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    member, _ = await _make_user(
        session_factory, email="staff@corp.test", role=MEMBER_ROLE
    )
    _login(client, member)
    assert (await client.get("/eval/runs")).status_code == 403


async def _member_emails(
    session_factory: async_sessionmaker[AsyncSession],
    org_id: UUID,
) -> set[str]:
    """The emails currently holding a membership of `org_id`."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(User.email)
                .join(OrgMember, OrgMember.user_id == User.id)
                .where(OrgMember.org_id == org_id)
            )
        ).scalars()
        return set(rows.all())


async def _add_member(
    session_factory: async_sessionmaker[AsyncSession],
    org: Organization,
    *,
    email: str,
    role: str = MEMBER_ROLE,
) -> User:
    """Add a second person to `org` directly, bypassing the invitation flow."""
    async with session_factory() as session:
        user = User(
            org_id=org.id,
            email=email,
            password_hash=hash_password(PASSWORD),
            full_name=None,
            role=MEMBER_ROLE,
        )
        session.add(user)
        await session.flush()
        session.add(OrgMember(org_id=org.id, user_id=user.id, role=role))
        await session.commit()
        return user


async def test_members_paginate_with_total(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """`total` describes the whole roster, not the page, so a paginator can work."""
    admin, org = await _make_user(session_factory)
    for i in range(4):
        await _add_member(session_factory, org, email=f"m{i}@corp.test")
    _login(client, admin)

    r = await client.get(f"/orgs/{org.id}/members?limit=2&offset=0")
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["items"]) == 2
    assert body["total"] == 5
    assert body["limit"] == 2 and body["offset"] == 0

    # Pages must not overlap: the id tiebreaker makes the order total.
    second = (await client.get(f"/orgs/{org.id}/members?limit=2&offset=2")).json()
    assert second["offset"] == 2
    first_ids = {m["user_id"] for m in body["items"]}
    assert first_ids.isdisjoint({m["user_id"] for m in second["items"]})

    last = (await client.get(f"/orgs/{org.id}/members?limit=2&offset=4")).json()
    assert len(last["items"]) == 1

    # Past the end is an empty page, not an error.
    beyond = (await client.get(f"/orgs/{org.id}/members?offset=99")).json()
    assert beyond["items"] == [] and beyond["total"] == 5


async def test_members_search_filters_and_resets_total(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    admin, org = await _make_user(session_factory)
    await _add_member(session_factory, org, email="ada@corp.test")
    await _add_member(session_factory, org, email="grace@corp.test")
    _login(client, admin)

    r = await client.get(f"/orgs/{org.id}/members?q=ada")
    assert r.status_code == 200, r.text
    body = r.json()
    assert [m["email"] for m in body["items"]] == ["ada@corp.test"]
    assert body["total"] == 1

    # `total` must reflect the filter, otherwise the pager counts hidden rows.
    assert (await client.get(f"/orgs/{org.id}/members?q=corp")).json()["total"] == 3
    assert (await client.get(f"/orgs/{org.id}/members?q=nobody")).json()["items"] == []


async def test_admin_can_remove_member(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    admin, org = await _make_user(session_factory)
    teammate = await _add_member(session_factory, org, email="teammate@corp.test")
    _login(client, admin)

    r = await client.delete(f"/orgs/{org.id}/members/{teammate.id}")
    assert r.status_code == 204, r.text

    assert await _member_emails(session_factory, org.id) == {admin.email}
    listed = (await client.get(f"/orgs/{org.id}/members")).json()
    assert listed["total"] == 1
    assert [m["email"] for m in listed["items"]] == [admin.email]


async def test_member_cannot_remove_anyone(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    admin, org = await _make_user(session_factory)
    other = await _add_member(session_factory, org, email="peer@corp.test")
    _login(client, other)

    # A plain member cannot remove the admin, nor a peer.
    assert (await client.delete(f"/orgs/{org.id}/members/{admin.id}")).status_code == 403
    assert (await client.delete(f"/orgs/{org.id}/members/{other.id}")).status_code == 403
    assert len(await _memberships(session_factory, org.id)) == 2


async def test_admin_cannot_remove_self(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The caller is necessarily an admin, so letting them leave could strip the
    organization of its last admin and leave nobody able to invite anyone back."""
    admin, org = await _make_user(session_factory)
    _login(client, admin)

    r = await client.delete(f"/orgs/{org.id}/members/{admin.id}")
    assert r.status_code == 409
    assert r.json()["detail"] == "You cannot remove your own access"
    assert await _member_emails(session_factory, org.id) == {admin.email}


async def test_admin_can_remove_another_admin(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Only self-removal is refused: the caller stays behind as the remaining admin."""
    admin, org = await _make_user(session_factory)
    second = await _add_member(session_factory, org, email="co@corp.test", role=ADMIN_ROLE)
    _login(client, admin)

    assert (await client.delete(f"/orgs/{org.id}/members/{second.id}")).status_code == 204
    assert await _member_emails(session_factory, org.id) == {admin.email}


async def test_remove_member_does_not_cross_tenants(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """404, not 403: the API must not confirm that the person exists in Beta."""
    admin_a, org_a = await _make_user(session_factory, org_name="Alpha")
    admin_b, org_b = await _make_user(session_factory, email="admin@beta.test", org_name="Beta")
    _login(client, admin_a)

    r = await client.delete(f"/orgs/{org_a.id}/members/{admin_b.id}")
    assert r.status_code == 404
    assert r.json()["detail"] == "Member not found"
    # Beta's roster is untouched.
    assert len(await _memberships(session_factory, org_b.id)) == 1

    # A user who is not a member of the org at all cannot remove anyone either.
    outsider, _ = await _make_user(session_factory, email="out@corp.test", org_name="Gamma")
    # A non-member is stopped by the membership check itself, which answers 404 so
    # the response does not confirm that Alpha exists.
    _login(client, outsider)
    assert (await client.delete(f"/orgs/{org_a.id}/members/{admin_a.id}")).status_code == 404
