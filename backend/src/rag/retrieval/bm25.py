from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Text, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True)
class BM25Hit:
    chunk_id: UUID
    paper_id: UUID
    arxiv_id: str | None
    paper_title: str
    section: str | None
    content: str
    score: float
    rank: int


# plainto_tsquery handles arbitrary user input safely (no parse errors on punctuation).
# ts_rank_cd uses cover density so multi-word matches outscore single-word matches.
#
# Tenant scoping (`c.org_id`, `p.org_id`), visibility (`p.visibility`), and
# readiness (`p.status`) are WHERE predicates, not Python-side filters, so a
# document the caller may not read -- or one still mid-ingest -- is never ranked
# and can never consume one of the LIMIT slots. Both org columns are asserted:
# `chunks.org_id` is a denormalized copy of `papers.org_id`, so requiring them to
# agree fails closed if the copy ever drifts.
_BM25_SQL = text(
    """
    SELECT
        c.id AS chunk_id,
        c.paper_id AS paper_id,
        p.arxiv_id AS arxiv_id,
        p.title AS paper_title,
        c.section AS section,
        c.content AS content,
        ts_rank_cd(c.content_tsv, q) AS score
    FROM chunks c
    JOIN papers p ON p.id = c.paper_id
    CROSS JOIN plainto_tsquery('english', :query) AS q
    WHERE c.content_tsv @@ q
      AND c.org_id = CAST(:org_id AS uuid)
      AND p.org_id = CAST(:org_id AS uuid)
      AND p.visibility = ANY(:visibilities)
      AND p.status = 'ready'
    ORDER BY score DESC
    LIMIT :limit
    """
).bindparams(bindparam("visibilities", type_=ARRAY(Text)))


async def bm25_search(
    session: AsyncSession,
    query: str,
    limit: int,
    *,
    org_id: UUID,
    visibilities: Sequence[str],
) -> list[BM25Hit]:
    """Rank chunks of one organization by ts_rank_cd.

    `org_id` and `visibilities` are required: there is no unscoped call path.
    """
    rows = (
        (
            await session.execute(
                _BM25_SQL,
                {
                    "query": query,
                    "limit": limit,
                    "org_id": org_id,
                    "visibilities": list(visibilities),
                },
            )
        )
        .mappings()
        .all()
    )
    return [
        BM25Hit(
            chunk_id=r["chunk_id"],
            paper_id=r["paper_id"],
            arxiv_id=r["arxiv_id"],
            paper_title=r["paper_title"],
            section=r["section"],
            content=r["content"],
            score=float(r["score"]),
            rank=i + 1,
        )
        for i, r in enumerate(rows)
    ]
