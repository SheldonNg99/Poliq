from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from rag import __version__
from rag.api import auth as auth_routes
from rag.api import chat as chat_routes
from rag.api import eval_routes, health
from rag.api import inquiries as inquiry_routes
from rag.api import orgs as org_routes
from rag.api import papers as paper_routes
from rag.api import search as search_routes
from rag.core.config import settings
from rag.core.logging import configure_logging, get_logger

log = get_logger(__name__)


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    log.info("startup", version=__version__, model=settings.anthropic_model)
    yield
    log.info("shutdown")


app = FastAPI(
    title="Production RAG",
    version=__version__,
    description=(
        "Hybrid retrieval (BM25 + pgvector) with reciprocal rank fusion, "
        "cross-encoder reranking, citation-grounded generation, and an eval harness."
    ),
    lifespan=lifespan,
    openapi_tags=[
        {"name": "health", "description": "Liveness and readiness"},
        {"name": "auth", "description": "Email/password registration and sessions"},
        {"name": "orgs", "description": "Organization membership and invitations"},
        {"name": "search", "description": "Hybrid retrieval"},
        {"name": "chat", "description": "Streaming citation-grounded chat"},
        {"name": "inquiries", "description": "Persistent inquiry history, org-scoped"},
        {"name": "eval", "description": "Evaluation runs and metrics"},
    ],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_context(request: Request, call_next):  # type: ignore[no-untyped-def]
    request_id = request.headers.get("x-request-id", str(uuid.uuid4()))
    start = time.perf_counter()
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        request_id=request_id,
        path=request.url.path,
        method=request.method,
    )
    try:
        response = await call_next(request)
    except Exception as exc:
        log.exception("unhandled", error=str(exc))
        return JSONResponse(
            status_code=500,
            content={"detail": "internal server error", "request_id": request_id},
        )
    elapsed_ms = (time.perf_counter() - start) * 1000
    response.headers["x-request-id"] = request_id
    response.headers["x-response-time-ms"] = f"{elapsed_ms:.1f}"
    log.info("request", status=response.status_code, elapsed_ms=round(elapsed_ms, 1))
    return response


app.include_router(health.router)
app.include_router(auth_routes.router)
# Retrieval and generation require a signed-in user; health stays open. The
# search/chat handlers declare `CurrentUser` themselves because they need the
# resolved user's org_id and role, not just an authentication check. /eval
# resolves an `AdminUser` per handler.
app.include_router(search_routes.router)
app.include_router(chat_routes.router)
# The document library. `/papers` GET resolves `CurrentUser` (org-scoped read);
# upload and delete resolve `AdminUser` per handler.
app.include_router(paper_routes.router)
app.include_router(org_routes.router)
# Inquiry history. Read-only, and scoped to the caller's active organization
# rather than to them personally: the whole org shares one history.
app.include_router(inquiry_routes.router)
app.include_router(eval_routes.router)
