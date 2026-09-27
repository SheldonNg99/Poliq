from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException

from rag.api.deps import CurrentUser, DbSession
from rag.retrieval.hybrid import retrieve
from rag.schemas import SearchRequest, SearchResponse

router = APIRouter(prefix="/search", tags=["search"])


@router.post("", response_model=SearchResponse)
async def search(
    req: SearchRequest,
    user: CurrentUser,
    session: DbSession,
) -> SearchResponse:
    """Retrieve chunks visible to the caller, scoped to their organization.

    Authentication and tenant scoping come from the resolved `user`: members see
    `normal` papers, admins also see `sensitive`, and neither sees another org.
    """
    start = time.perf_counter()
    try:
        chunks = await retrieve(
            session,
            req.query,
            org_id=user.org_id,
            role=user.role,
            top_k=req.top_k,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    elapsed = (time.perf_counter() - start) * 1000
    return SearchResponse(query=req.query, chunks=chunks, latency_ms=round(elapsed, 2))
