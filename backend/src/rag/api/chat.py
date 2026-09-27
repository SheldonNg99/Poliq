from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator

from fastapi import APIRouter
from sse_starlette.sse import EventSourceResponse

from rag.api.deps import ActiveOrgDep, DbSession
from rag.core.logging import get_logger
from rag.generation.answer import stream_answer
from rag.retrieval.hybrid import retrieve
from rag.schemas import ChatRequest

router = APIRouter(prefix="/chat", tags=["chat"])
log = get_logger(__name__)


@router.post("")
async def chat(
    req: ChatRequest,
    active: ActiveOrgDep,
    session: DbSession,
) -> EventSourceResponse:
    """Stream a citation-grounded answer from chunks visible to the caller.

    Retrieval is scoped to the caller's active organization and active membership
    role, exactly as /search does, so a streamed answer can never cite another
    tenant's document. `active` is resolved once per request and the same org_id is
    used for retrieval, for the `sources` event, and for every chunk the generator
    goes on to cite, so a mid-stream switch cannot mix tenants. The client cannot
    change the active organization during a stream in any case, since the session
    is cookie-bound.
    """
    start = time.perf_counter()
    chunks = await retrieve(
        session,
        req.query,
        org_id=active.org_id,
        role=active.role,
        top_k=req.top_k,
    )

    async def event_stream() -> AsyncIterator[dict[str, str]]:
        yield {
            "event": "sources",
            "data": json.dumps({"chunks": [c.model_dump(mode="json") for c in chunks]}),
        }

        async for event in stream_answer(req.query, chunks):
            yield event

        yield {
            "event": "done",
            "data": json.dumps({"latency_ms": round((time.perf_counter() - start) * 1000, 2)}),
        }

    return EventSourceResponse(event_stream())
