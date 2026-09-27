from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from rag.api.deps import ActiveOrgDep, DbSession
from rag.retrieval.hybrid import retrieve
from rag.schemas import SearchRequest, SearchResponse

router = APIRouter(prefix="/search", tags=["search"])


@router.post("", response_model=SearchResponse)
async def search(
    req: SearchRequest,
    active: ActiveOrgDep,
    session: DbSession,
) -> SearchResponse:
    """Retrieve chunks visible to the caller, scoped to their active organization.

    Tenant scoping and visibility come from `active`, the caller's resolved active
    membership: members see `normal` papers, admins also see `sensitive`, and no
    caller sees an organization they are not a member of. `users.org_id` is never
    consulted here.
    """
    start = time.perf_counter()
    try:
        chunks = await retrieve(
            session,
            req.query,
            org_id=active.org_id,
            role=active.role,
            top_k=req.top_k,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    elapsed = (time.perf_counter() - start) * 1000
    return SearchResponse(query=req.query, chunks=chunks, latency_ms=round(elapsed, 2))
