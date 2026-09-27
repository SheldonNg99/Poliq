"""Recording a finished `/chat` exchange as an `inquiries` row.

Separate from `api/chat.py` because persistence needs its own database session.
The write happens after the stream has finished, and it must not be able to fail a
chat the caller has already received, so it opens a short-lived session and
swallows database errors.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel

from rag.core.logging import get_logger
from rag.db import SessionLocal
from rag.generation.answer import AnswerResult
from rag.models import Inquiry
from rag.schemas import ChunkOut, CitationOut, GroundingScore

log = get_logger(__name__)

_M = TypeVar("_M", bound=BaseModel)

# Cap on what a stored failure may say.
_MAX_ERROR_CHARS = 500

# A stored error is readable by every member of the organization, and provider SDK
# exceptions do sometimes quote the request that produced them -- a misconfigured
# base URL, a header echoed into a message. Truncation alone is not enough for
# that, so the shapes credentials actually take are removed before the text is
# stored. Redaction is deliberately generous rather than clever: a false positive
# costs a word of diagnostic text, a false negative leaks a key.
_REDACTIONS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Vendor-prefixed keys, e.g. `sk-ant-api03-...`.
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}"), "[redacted]"),
    # `Authorization: Bearer <token>`, and bare JWTs.
    (re.compile(r"\bBearer\s+[A-Za-z0-9._-]{8,}", re.IGNORECASE), "Bearer [redacted]"),
    (re.compile(r"\beyJ[A-Za-z0-9._-]{10,}"), "[redacted]"),
    # A credential named in a config, query string or log line.
    (
        re.compile(
            r"(?i)\b(api[-_]?key|secret|password|passwd|token|authorization)"
            r"\s*[:=]\s*[\"']?([^\s\"',&;)]+)"
        ),
        r"\1=[redacted]",
    ),
    # `scheme://user:password@host`.
    (re.compile(r"\b([a-z][a-z0-9+.-]*://[^\s:/@]+):([^\s@/]+)@"), r"\1:[redacted]@"),
)


def _redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def _dump(rows: Sequence[Any]) -> str:
    return json.dumps([r.model_dump(mode="json") for r in rows])


def sanitize_error(exc: BaseException) -> str:
    """Render an exception as a short, safe string for the history record.

    Only the type and message are used. The full traceback, and anything the
    provider SDK attached to the exception (request bodies, headers), stay out:
    this string is served to every member of the organization. Anything in the
    message that looks like a credential is redacted first, because an SDK error
    is not a place to assume only harmless text.
    """
    message = _redact(str(exc).strip())
    detail = f"{exc.__class__.__name__}: {message}" if message else exc.__class__.__name__
    if len(detail) > _MAX_ERROR_CHARS:
        detail = detail[:_MAX_ERROR_CHARS] + "…"
    return detail


async def record_inquiry(
    *,
    org_id: UUID,
    user_id: UUID,
    query: str,
    top_k: int,
    chunks: list[ChunkOut],
    result: AnswerResult,
    model: str | None,
    latency_ms: float,
    error: str | None = None,
) -> UUID | None:
    """Write one inquiry row. Never raises; returns the new id, or None on failure.

    A history write must not be able to fail a chat the caller has already
    received, so every database error is swallowed and logged. `error=None`
    means the exchange completed; anything else records a failure alongside
    whatever retrieval and partial-answer data was available.
    """
    failed = error is not None
    row = Inquiry(
        org_id=org_id,
        user_id=user_id,
        query=query,
        top_k=top_k,
        status="failed" if failed else "complete",
        # Sources are stored even for a failure: the retrieved chunks are what
        # makes a failed inquiry diagnosable rather than just a dead question.
        sources_json=_dump(chunks),
        citations_json=_dump(result.citations),
        grounding_json=_dump(result.grounding),
        answer=result.answer or None,
        model=model,
        latency_ms=round(latency_ms, 2),
        error=error,
        completed_at=datetime.now(UTC),
    )
    inquiry_id: UUID | None = None
    try:
        async with SessionLocal() as session:
            session.add(row)
            await session.commit()
            inquiry_id = row.id
    except Exception:
        log.exception("inquiry_write_failed", org_id=str(org_id), status=row.status)

    log.info(
        "inquiry_recorded",
        inquiry_id=str(inquiry_id),
        org_id=str(org_id),
        status=row.status,
        answer_len=len(result.answer),
        sources=len(chunks),
        citations=len(result.citations),
    )
    return inquiry_id


def _load(raw: str | None) -> list[Any]:
    """Decode a stored JSON payload, tolerating NULL and unreadable content.

    A payload that cannot be decoded degrades to an empty list rather than
    failing the request: a history row with a missing array is still a usable
    record of the question, and the endpoint is a read path that should not 500
    on one malformed row.
    """
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        log.warning("inquiry_payload_unreadable", chars=len(raw))
        return []
    return parsed if isinstance(parsed, list) else []


def load_sources(raw: str | None) -> list[ChunkOut]:
    return _validated(ChunkOut, raw)


def load_citations(raw: str | None) -> list[CitationOut]:
    return _validated(CitationOut, raw)


def load_grounding(raw: str | None) -> list[GroundingScore]:
    return _validated(GroundingScore, raw)


def _validated(model: type[_M], raw: str | None) -> list[_M]:
    out: list[_M] = []
    for item in _load(raw):
        try:
            out.append(model.model_validate(item))
        except ValueError:
            # One bad element must not cost the caller the rest of the array.
            continue
    return out


def count_grounded(raw: str | None) -> tuple[int, int]:
    """Return (grounded, total) for a stored grounding payload."""
    scores = load_grounding(raw)
    return sum(1 for s in scores if s.grounded), len(scores)
