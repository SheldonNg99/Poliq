from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Cookie, Depends
from sse_starlette.sse import EventSourceResponse

from rag.api.deps import get_active_org, get_current_user
from rag.core.config import settings
from rag.core.logging import get_logger
from rag.db import SessionLocal
from rag.generation.answer import AnswerResult, stream_answer
from rag.persistence import record_inquiry, sanitize_error
from rag.retrieval.hybrid import retrieve
from rag.schemas import ChatRequest, ChunkOut

router = APIRouter(prefix="/chat", tags=["chat"])
log = get_logger(__name__)

# Sent to the client instead of the exception's own text. The provider message is
# recorded in the inquiry row, where it is scoped to the caller's own org, but the
# stream is not a good place to surface a raw SDK error.
_PUBLIC_ERROR = "The answer could not be generated. Please try again."


@dataclass(frozen=True)
class ChatContext:
    """Everything the stream needs, resolved before the response starts."""

    org_id: UUID
    user_id: UUID
    query: str
    top_k: int
    chunks: list[ChunkOut]


async def resolve_chat_context(
    req: ChatRequest,
    access_token: Annotated[str | None, Cookie(alias=settings.auth_cookie_name)] = None,
    requested_org: Annotated[
        str | None, Cookie(alias=settings.active_org_cookie_name)
    ] = None,
) -> ChatContext:
    """Authenticate, scope, and retrieve, then let go of the database.

    Deliberately *not* a `yield` dependency. A dependency that yields keeps its
    session open until the response body has finished being sent, and this body is
    a model stream that can run for a minute -- which would pin a pooled
    connection for that whole minute on every concurrent chat. Resolving into
    plain values inside a single `async with` means the connection is returned to
    the pool before `EventSourceResponse` is even constructed, and nothing about
    the stream can depend on request-scoped database state.

    Authentication and active-org selection are delegated to the same functions
    every other route resolves through FastAPI, called directly, so the rules
    cannot drift: the cookie is still a hint checked against `org_members`, and a
    failure still raises the same 401/403.
    """
    async with SessionLocal() as session:
        user = await get_current_user(session, access_token)
        active = await get_active_org(user, session, requested_org)
        chunks = await retrieve(
            session,
            req.query,
            org_id=active.org_id,
            role=active.role,
            top_k=req.top_k,
        )
        # Read off the ORM objects while the session is still open. Nothing is
        # committed here, so the values are already loaded, but pulling plain
        # scalars out is what keeps the return value independent of the session's
        # lifetime.
        org_id = active.org_id
        user_id = user.id

    return ChatContext(
        org_id=org_id,
        user_id=user_id,
        query=req.query,
        top_k=req.top_k,
        chunks=chunks,
    )


@router.post("")
async def chat(
    ctx: Annotated[ChatContext, Depends(resolve_chat_context)],
) -> EventSourceResponse:
    """Stream a citation-grounded answer from chunks visible to the caller.

    Retrieval is scoped to the caller's active organization and active membership
    role, exactly as /search does, so a streamed answer can never cite another
    tenant's document. The active organization is resolved once per request and the
    same org_id is used for retrieval, for the `sources` event, for every chunk the
    generator goes on to cite, and for the inquiry row, so a mid-stream switch
    cannot mix tenants. The client cannot change the active organization during a
    stream in any case, since the session is cookie-bound.

    `resolve_chat_context` holds no session open once it returns, so nothing
    injected by the framework outlives the request. The history write at the end
    opens its own short session for the same reason.

    The exchange is recorded as an `inquiries` row once generation settles, so
    /history can show what was asked and what came back.

    Event contract, which the frontend relies on to tell success from failure:
    success is `sources` -> `token`* -> `citations` -> `grounding` -> `done`, and
    a failure is the same events up to the point of the error, then `error`, and
    never `done`. A stream that simply stops is therefore a failure, and the
    client must not treat it as a completed answer.

    Retrieval and authentication failures happen before any SSE byte is written, so
    they surface as an ordinary 4xx/5xx JSON response and are not recorded as
    inquiries: no answer was ever attempted.
    """
    start = time.perf_counter()
    org_id = ctx.org_id
    user_id = ctx.user_id
    query = ctx.query
    top_k = ctx.top_k
    chunks = ctx.chunks
    result = AnswerResult()

    async def event_stream() -> AsyncIterator[dict[str, str]]:
        yield {
            "event": "sources",
            "data": json.dumps({"chunks": [c.model_dump(mode="json") for c in chunks]}),
        }

        failure: str | None = None
        try:
            async for event in stream_answer(query, chunks, result):
                yield event
        except Exception as exc:
            # Headers are already committed, so this cannot become a 4xx/5xx. The
            # client is told over SSE and the failure is recorded, rather than the
            # stream just ending and being mistaken for a short answer.
            failure = sanitize_error(exc)
            log.warning("chat_generation_failed", error=failure, query_len=len(query))
            yield {
                "event": "error",
                "data": json.dumps({"message": _PUBLIC_ERROR, "detail": failure}),
            }

        inquiry_id = await record_inquiry(
            org_id=org_id,
            user_id=user_id,
            query=query,
            top_k=top_k,
            chunks=chunks,
            result=result,
            model=settings.anthropic_model,
            latency_ms=(time.perf_counter() - start) * 1000,
            error=failure,
        )

        # Only reached when generation finished; its absence is what marks the
        # stream as failed, so it must not be emitted after an `error`.
        if failure is None:
            yield {
                "event": "done",
                "data": json.dumps(
                    {
                        "latency_ms": round((time.perf_counter() - start) * 1000, 2),
                        # Null only if the history write itself failed, which never
                        # fails the stream.
                        "inquiry_id": str(inquiry_id) if inquiry_id else None,
                    }
                ),
            }

    return EventSourceResponse(event_stream())
