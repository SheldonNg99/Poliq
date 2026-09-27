from __future__ import annotations

import json
from uuid import UUID

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from rag.api.deps import AdminUser, DbSession
from rag.models import EvalRun, OrgMember
from rag.retrieval.scope import ADMIN_ROLE
from rag.schemas import EvalMetrics, EvalRunOut

router = APIRouter(prefix="/eval", tags=["eval"])

_NO_RUNS = HTTPException(status_code=404, detail="no eval runs recorded")


async def _admin_org_ids(user_id: UUID, session: DbSession) -> list[UUID]:
    """Return the organizations whose eval runs `user_id` is entitled to read.

    Scoping to the caller's *admin memberships* rather than to a single org keeps
    the route correct for someone who administers more than one organization, while
    never widening it to an org they do not belong to.

    `require_admin` is deliberately not sufficient on its own: it checks
    `users.role`, which records the role in the user's *home* org, so every admin
    of every org passes it. Reading eval_runs without this filter let an admin of
    one tenant read another tenant's benchmark results.
    """
    return list(
        (
            await session.execute(
                select(OrgMember.org_id).where(
                    OrgMember.user_id == user_id,
                    OrgMember.role == ADMIN_ROLE,
                )
            )
        )
        .scalars()
        .all()
    )


def _to_out(run: EvalRun) -> EvalRunOut:
    return EvalRunOut(
        id=run.id,
        git_sha=run.git_sha,
        metrics=EvalMetrics.model_validate(json.loads(run.metrics_json)),
        created_at=run.created_at,
    )


@router.get("/runs", response_model=list[EvalRunOut])
async def list_runs(
    user: AdminUser,
    session: DbSession,
    limit: int = 20,
) -> list[EvalRunOut]:
    org_ids = await _admin_org_ids(user.id, session)
    if not org_ids:
        return []
    # `org_id.in_` also excludes the NULL left by runs recorded before 0005, so a
    # legacy row becomes invisible rather than visible to every admin.
    stmt = (
        select(EvalRun)
        .where(EvalRun.org_id.in_(org_ids))
        .order_by(EvalRun.created_at.desc())
        .limit(limit)
    )
    return [_to_out(run) for run in (await session.execute(stmt)).scalars().all()]


@router.get("/runs/latest", response_model=EvalRunOut)
async def latest_run(
    user: AdminUser,
    session: DbSession,
) -> EvalRunOut:
    org_ids = await _admin_org_ids(user.id, session)
    if not org_ids:
        raise _NO_RUNS
    stmt = (
        select(EvalRun)
        .where(EvalRun.org_id.in_(org_ids))
        .order_by(EvalRun.created_at.desc())
        .limit(1)
    )
    run = (await session.execute(stmt)).scalars().first()
    if run is None:
        raise _NO_RUNS
    return _to_out(run)
