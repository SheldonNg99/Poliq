from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# Mirrors ck_papers_status in models.py. Kept as plain `str` aliases rather than
# enums so an unknown future status in the database does not break deserialization.
PaperStatus = str
PaperVisibility = str


class ChunkOut(BaseModel):
    id: UUID
    paper_id: UUID
    chunk_index: int
    content: str
    section: str | None = None
    # Nullable: an uploaded document has no arXiv identifier.
    arxiv_id: str | None
    paper_title: str
    bm25_score: float | None = None
    semantic_score: float | None = None
    rrf_score: float | None = None
    rerank_score: float | None = None
    final_rank: int


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


class SearchResponse(BaseModel):
    query: str
    chunks: list[ChunkOut]
    latency_ms: float


class ChatRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=20)


class CitationOut(BaseModel):
    marker: str
    chunk_id: UUID
    paper_id: UUID
    arxiv_id: str | None
    paper_title: str
    section: str | None = None
    content: str


class GroundingScore(BaseModel):
    marker: str
    entailment: float
    grounded: bool


class ChatFinalEvent(BaseModel):
    citations: list[CitationOut]
    grounding: list[GroundingScore]
    latency_ms: float


class HealthOut(BaseModel):
    status: str
    version: str


class ReadyOut(BaseModel):
    status: str
    db: bool
    embeddings: bool
    generation: bool


class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=200)
    org_name: str = Field(min_length=1, max_length=200)


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class OrgOut(BaseModel):
    id: UUID
    name: str
    slug: str


class UserOut(BaseModel):
    id: UUID
    email: str
    full_name: str | None
    role: str
    is_active: bool
    organization: OrgOut


class IngestStats(BaseModel):
    papers_ingested: int
    chunks_created: int
    duration_seconds: float


class PaperOut(BaseModel):
    """A document in the org's library.

    Covers both sources: `arxiv_id` and `pdf_url` are set for arXiv seeds and null
    for uploads, while `filename` and `storage_key` are the reverse.

    `from_attributes` lets the route validate an ORM `Paper` directly. `chunk_count`
    is filled in by the route from an aggregate count, since `Paper.chunks` is not
    eagerly loaded and lazy-loading in async SQLAlchemy raises.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    arxiv_id: str | None
    title: str
    authors: str | None
    abstract: str | None
    primary_category: str | None
    published_at: datetime | None
    pdf_url: str | None
    filename: str | None
    mime_type: str | None
    storage_key: str | None
    visibility: PaperVisibility
    status: PaperStatus
    uploaded_by: UUID | None
    org_id: UUID
    created_at: datetime
    chunk_count: int = 0


class EvalMetrics(BaseModel):
    n: int
    precision_at_5: float
    recall_at_5: float
    mrr: float
    faithfulness: float
    ragas_context_precision: float | None = None
    ragas_context_recall: float | None = None
    ragas_answer_relevancy: float | None = None
    ragas_faithfulness: float | None = None


class EvalRunOut(BaseModel):
    id: UUID
    git_sha: str | None
    metrics: EvalMetrics
    created_at: datetime
