"""Persistent inquiry history: what this organization asked, and what came back.

Read-only. Rows are written by the `/chat` stream itself (see `rag.persistence`),
so there is no create, update or delete endpoint: an inquiry is a record of
something that already happened and is not editable after the fact.

History is org-wide by design. Every member of an organization can read every
inquiry asked in it, so both routes scope to the caller's *active* org rather than
filtering to their own `user_id`. That is a deliberate product decision, not an
oversight, and it is why both routes take `ActiveOrgDep` rather than `CurrentUser`.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from rag.api.deps import ActiveOrgDep, DbSession
from rag.models import Inquiry
from rag.persistence import (
    count_grounded,
    load_citations,
    load_grounding,
    load_sources,
)
from rag.schemas import InquiryDetailOut, InquirySummaryOut, InquiryUserOut

router = APIRouter(prefix="/inquiries", tags=["inquiries"])


def _user(inquiry: Inquiry) -> InquiryUserOut:
    """The author, or an all-null record when the user has been deleted.

    `user_id` is ON DELETE SET NULL so removing an account does not erase the
    organization's record of what was asked; the entry still has to render, which
    is what the all-null case is for.
    """
    if inquiry.user is None:
        return InquiryUserOut()
    return InquiryUserOut(
        id=inquiry.user.id,
        email=inquiry.user.email,
        full_name=inquiry.user.full_name,
    )


def _counts(inquiry: Inquiry) -> dict[str, int]:
    """Derived list-row counts, read from the stored JSON rather than duplicated.

    Kept out of their own columns so they cannot drift out of step with the arrays
    they summarize. Decoding the arrays is cheap here because the list route never
    selects the row's payload-heavy columns into a payload the caller receives; the
    JSON is parsed for counting only.
    """
    grounded, total = count_grounded(inquiry.grounding_json)
    return {
        "source_count": len(load_sources(inquiry.sources_json)),
        "citation_count": len(load_citations(inquiry.citations_json)),
        "grounding_count": total,
        "grounded_count": grounded,
    }


@router.get("", response_model=list[InquirySummaryOut])
async def list_inquiries(
    active: ActiveOrgDep,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[InquirySummaryOut]:
    """The organization's most recent inquiries, newest first.

    Scoped to `active.org_id` and nothing else, so a caller cannot reach another
    tenant's inquiries by any means. `joinedload` on the user keeps this one query
    rather than a second round trip per row; the author is a plain FK, so the
    eager load is what stops SQLAlchemy from trying to lazy-load it under asyncpg.
    """
    stmt = (
        select(Inquiry)
        .where(Inquiry.org_id == active.org_id)
        .options(joinedload(Inquiry.user))
        .order_by(Inquiry.created_at.desc(), Inquiry.id.desc())
        .limit(limit)
    )
    rows = (await session.execute(stmt)).scalars().all()
    return [
        InquirySummaryOut(
            id=i.id,
            query=i.query,
            status=i.status,
            top_k=i.top_k,
            model=i.model,
            latency_ms=i.latency_ms,
            created_at=i.created_at,
            completed_at=i.completed_at,
            user=_user(i),
            **_counts(i),
        )
        for i in rows
    ]


@router.get("/{inquiry_id}", response_model=InquiryDetailOut)
async def get_inquiry(
    inquiry_id: UUID,
    active: ActiveOrgDep,
    session: DbSession,
) -> InquiryDetailOut:
    """One inquiry with its full answer, sources, citations and grounding.

    The `org_id` predicate is the authorization. `inquiry_id` comes from the path,
    so a caller who is a member of some other organization could otherwise read
    any inquiry in the system by guessing a UUID; matching on both id and org makes
    a foreign id indistinguishable from one that does not exist, which is the same
    404 `/papers/{id}` returns rather than a 403 that confirms it is real.
    """
    stmt = (
        select(Inquiry)
        .where(Inquiry.id == inquiry_id, Inquiry.org_id == active.org_id)
        .options(joinedload(Inquiry.user))
    )
    inquiry = (await session.execute(stmt)).scalar_one_or_none()
    if inquiry is None:
        raise HTTPException(status_code=404, detail="Inquiry not found")

    return InquiryDetailOut(
        id=inquiry.id,
        query=inquiry.query,
        status=inquiry.status,
        top_k=inquiry.top_k,
        model=inquiry.model,
        latency_ms=inquiry.latency_ms,
        error=inquiry.error,
        created_at=inquiry.created_at,
        completed_at=inquiry.completed_at,
        user=_user(inquiry),
        answer=inquiry.answer,
        sources=load_sources(inquiry.sources_json),
        citations=load_citations(inquiry.citations_json),
        grounding=load_grounding(inquiry.grounding_json),
        **_counts(inquiry),
    )
