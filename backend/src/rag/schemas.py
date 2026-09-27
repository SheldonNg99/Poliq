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


# Mirrors ck_inquiries_status. Plain `str` for the same reason as PaperStatus.
InquiryStatus = str


class InquiryUserOut(BaseModel):
    """The author of an inquiry, as shown beside it in the history list.

    All three fields are nullable because `inquiries.user_id` is ON DELETE SET
    NULL: an inquiry outlives the person who asked it, and the row must still
    render. `email` is included rather than joined lazily so the list endpoint
    stays a single query.
    """

    id: UUID | None = None
    email: str | None = None
    full_name: str | None = None


class _InquiryBase(BaseModel):
    """The fields shared by the list row and the detail view.

    Deliberately excludes `error`. A list row is a summary, and the failure reason
    is the one piece of text that can be long and is only wanted once someone has
    actually opened the entry; `InquiryDetailOut` adds it.
    """

    id: UUID
    query: str
    status: InquiryStatus
    top_k: int
    model: str | None
    latency_ms: float | None
    created_at: datetime
    completed_at: datetime | None
    user: InquiryUserOut
    source_count: int = 0
    citation_count: int = 0
    grounding_count: int = 0
    grounded_count: int = 0


class InquirySummaryOut(_InquiryBase):
    """One row in the history list: enough to render the entry, no payloads.

    `source_count`, `citation_count` and `grounded_count` are derived at read
    time from the stored JSON rather than kept in their own columns, so they
    cannot drift out of step with the arrays they summarize.
    """


class InquiryDetailOut(_InquiryBase):
    """A single inquiry with the full result restored from its stored JSON.

    The `*_json` columns are decoded into the same `ChunkOut`/`CitationOut`/
    `GroundingScore` shapes the live stream sends, so the history view renders
    through the same components as the chat view and there is only one
    definition of a source or a citation on the wire.
    """

    error: str | None
    answer: str | None
    sources: list[ChunkOut] = Field(default_factory=list)
    citations: list[CitationOut] = Field(default_factory=list)
    grounding: list[GroundingScore] = Field(default_factory=list)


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


class PaperPage(BaseModel):
    """One page of library documents plus the metadata a paginator needs.

    `total` is the count of every row the caller can see, not of the page, so the
    client can render page numbers without counting what it has already loaded.
    """

    items: list[PaperOut]
    total: int
    limit: int
    offset: int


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


# Mirrors ck_org_members_role / ck_invitations_role. Plain `str` rather than an
# enum, for the same reason as PaperStatus: a future value must not break reads.
MemberRole = str


class InviteCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: MemberRole = Field(default="member")


class InviteOut(BaseModel):
    """An invitation, plus the raw token.

    `token` is present only because email delivery is not built yet. Once a mailer
    sends the link this field must be dropped from the response and the token
    becomes permanently unrecoverable, since only its digest is stored.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    org_id: UUID
    invited_email: str
    role: MemberRole
    expires_at: datetime
    accepted_at: datetime | None
    created_at: datetime
    token: str


class AcceptInviteIn(BaseModel):
    """Credentials for claiming an invite.

    The invite token is the credential that proves the claim is allowed, so this
    endpoint takes a password rather than a session: it both creates the user (when
    the invited address has never registered) and authenticates the existing one.
    """

    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=200)


class AcceptInviteOut(BaseModel):
    user: UserOut
    organization: OrgOut
    role: MemberRole


class MemberOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID
    email: str
    full_name: str | None
    role: MemberRole
    created_at: datetime


class MemberPage(BaseModel):
    """One page of organization members plus the metadata a paginator needs.

    `total` is the count of every member of the organization, not of the page.
    """

    items: list[MemberOut]
    total: int
    limit: int
    offset: int


class ActiveOrgOut(BaseModel):
    """An organization the caller belongs to, as returned by `GET /orgs`.

    `is_active` is the caller's current selection, so a client can render the
    switcher without holding any server state of its own.
    """

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    role: MemberRole
    is_active: bool = False
