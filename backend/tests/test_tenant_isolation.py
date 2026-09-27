"""Tenant isolation: retrieval must never cross an organization boundary.

Two guarantees are covered here:

1. Organization scoping. Both retrievers constrain org_id *inside* the SQL, ahead
   of ORDER BY/LIMIT. The `..._before_limit` tests are the load-bearing ones: if
   scoping were applied in Python after the fact, the foreign rows would consume
   the LIMIT slots and the caller would get a short or empty result set.
2. Role-based visibility. Members see `normal` papers; admins also see `sensitive`.
   Scoping is always within the caller's own organization, never across it.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import NamedTuple
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rag.core.config import settings
from rag.core.security import create_access_token, hash_password
from rag.ingestion.arxiv_fetch import ArxivPaper
from rag.ingestion.pipeline import ingest_paper
from rag.models import Chunk, EvalRun, Organization, OrgMember, Paper, User
from rag.retrieval.bm25 import bm25_search
from rag.retrieval.hybrid import retrieve
from rag.retrieval.scope import (
    ALL_VISIBILITIES,
    MEMBER_VISIBILITIES,
    visible_to,
)
from rag.retrieval.semantic import semantic_search

DIM = settings.embedding_dim
TERM = "zebra"

# Same query term in every chunk, but org B's docs are dense repetitions of it
# while org A's are long paragraphs. ts_rank_cd is cover-density based, so B
# reliably outranks A on the same lexeme.
A_CONTENT = f"The {TERM} corpus measures retrieval quality across many benchmarks. " * 4
B_CONTENT = " ".join([TERM] * 15)


@pytest.fixture(autouse=True)
def _no_external_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the suite hermetic: no OpenAI call, no cross-encoder download."""

    async def fake_embed_query(_text: str) -> list[float]:
        return _vector(1.0)

    async def fake_rerank(_query: str, _candidates: list[tuple[str, str]]) -> None:
        return None

    monkeypatch.setattr("rag.retrieval.semantic.embed_query", fake_embed_query)
    monkeypatch.setattr("rag.retrieval.hybrid.rerank", fake_rerank)


def _vector(head: float) -> list[float]:
    """A DIM-dim vector whose direction is fully determined by `head`.

    Never all-zero, so pgvector's cosine operator is always well defined. With
    the query pinned to head=1.0, larger `head` means closer.
    """
    return [head] + [0.0] * (DIM - 1)


async def _make_paper(
    session: AsyncSession,
    *,
    org_id: UUID,
    arxiv_id: str,
    visibility: str = "normal",
) -> Paper:
    paper = Paper(
        arxiv_id=arxiv_id,
        title=f"paper {arxiv_id}",
        authors="A. Author",
        abstract="An abstract.",
        primary_category="cs.CL",
        published_at=datetime(2024, 1, 1, tzinfo=UTC),
        pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
        org_id=org_id,
        visibility=visibility,
        status="ready",
    )
    session.add(paper)
    await session.flush()
    return paper


async def _make_chunk(
    session: AsyncSession,
    *,
    paper: Paper,
    content: str,
    head: float,
) -> Chunk:
    chunk = Chunk(
        paper_id=paper.id,
        chunk_index=0,
        content=content,
        token_count=max(len(content) // 4, 1),
        section=None,
        embedding=_vector(head),
        org_id=paper.org_id,
    )
    session.add(chunk)
    await session.flush()
    return chunk


class _Corpus(NamedTuple):
    org_a: UUID
    org_b: UUID
    a_chunks: set[UUID]
    b_chunks: set[UUID]
    a_paper: UUID
    b_paper: UUID


async def _seed_two_orgs(session: AsyncSession) -> _Corpus:
    """Org A: 3 normal chunks. Org B: 3 chunks that outrank and out-vector all of A."""
    org_a = Organization(name="Acme", slug="acme")
    org_b = Organization(name="Globex", slug="globex")
    session.add_all([org_a, org_b])
    await session.flush()

    paper_a = await _make_paper(session, org_id=org_a.id, arxiv_id="2401.00001")
    a_chunks = {
        (await _make_chunk(session, paper=paper_a, content=A_CONTENT, head=0.10 + i / 100)).id for i in range(3)
    }

    paper_b = await _make_paper(session, org_id=org_b.id, arxiv_id="2401.00002")
    b_chunks = {
        # Closer in vector space than anything in org A.
        (await _make_chunk(session, paper=paper_b, content=B_CONTENT, head=0.90 + i / 100)).id
        for i in range(3)
    }

    return _Corpus(org_a.id, org_b.id, a_chunks, b_chunks, paper_a.id, paper_b.id)


# --- role -> visibility matrix ---------------------------------------------


def test_members_see_normal_only() -> None:
    assert visible_to("member") == MEMBER_VISIBILITIES
    assert MEMBER_VISIBILITIES == ("normal",)


def test_admins_see_both_levels() -> None:
    assert visible_to("admin") == ALL_VISIBILITIES
    assert ALL_VISIBILITIES == ("normal", "sensitive")


def test_unknown_role_is_treated_as_the_least_privileged() -> None:
    assert visible_to("superuser") == MEMBER_VISIBILITIES


# --- BM25: organization scoping -------------------------------------------


async def test_bm25_returns_only_the_callers_org(db_session: AsyncSession) -> None:
    corpus = await _seed_two_orgs(db_session)
    await db_session.commit()

    hits = await bm25_search(db_session, TERM, 50, org_id=corpus.org_a, visibilities=ALL_VISIBILITIES)

    assert {h.chunk_id for h in hits} == corpus.a_chunks


async def test_bm25_scopes_before_limit(db_session: AsyncSession) -> None:
    """Org B holds the three best matches, so a post-LIMIT filter would empty this."""
    corpus = await _seed_two_orgs(db_session)
    await db_session.commit()

    hits = await bm25_search(db_session, TERM, 3, org_id=corpus.org_a, visibilities=ALL_VISIBILITIES)

    assert {h.chunk_id for h in hits} == corpus.a_chunks, "org A must still fill all 3 LIMIT slots with its own chunks"


async def test_bm25_rejects_org_less_rows(db_session: AsyncSession) -> None:
    """A chunk with a NULL org_id belongs to nobody and is invisible to everyone."""
    corpus = await _seed_two_orgs(db_session)
    orphan = Paper(
        arxiv_id="2401.00003",
        title="orphaned",
        authors="A. Author",
        abstract="An abstract.",
        primary_category="cs.CL",
        published_at=datetime(2024, 1, 1, tzinfo=UTC),
        pdf_url="https://arxiv.org/pdf/2401.00003",
        org_id=None,
        status="ready",
    )
    db_session.add(orphan)
    await db_session.flush()
    await _make_chunk(db_session, paper=orphan, content=B_CONTENT, head=0.99)
    await db_session.commit()

    hits = await bm25_search(db_session, TERM, 50, org_id=corpus.org_a, visibilities=ALL_VISIBILITIES)

    assert orphan.id not in {h.paper_id for h in hits}
    assert {h.chunk_id for h in hits} == corpus.a_chunks


# --- BM25: role-based visibility ------------------------------------------


async def test_member_cannot_see_a_sensitive_paper(db_session: AsyncSession) -> None:
    org = Organization(name="Acme", slug="acme")
    db_session.add(org)
    await db_session.flush()

    normal = await _make_paper(db_session, org_id=org.id, arxiv_id="2401.00001")
    sensitive = await _make_paper(db_session, org_id=org.id, arxiv_id="2401.00002", visibility="sensitive")
    await _make_chunk(db_session, paper=normal, content=A_CONTENT, head=0.5)
    await _make_chunk(db_session, paper=sensitive, content=B_CONTENT, head=0.99)
    await db_session.commit()

    member_hits = await bm25_search(db_session, TERM, 50, org_id=org.id, visibilities=visible_to("member"))
    admin_hits = await bm25_search(db_session, TERM, 50, org_id=org.id, visibilities=visible_to("admin"))

    assert sensitive.id not in {h.paper_id for h in member_hits}
    assert {h.paper_id for h in member_hits} == {normal.id}
    assert {h.paper_id for h in admin_hits} == {normal.id, sensitive.id}


async def test_visibility_scopes_before_limit(db_session: AsyncSession) -> None:
    """The sensitive doc outranks the normal one; a member must still get a full page."""
    org = Organization(name="Acme", slug="acme")
    db_session.add(org)
    await db_session.flush()

    normal = await _make_paper(db_session, org_id=org.id, arxiv_id="2401.00001")
    sensitive = await _make_paper(db_session, org_id=org.id, arxiv_id="2401.00002", visibility="sensitive")
    await _make_chunk(db_session, paper=normal, content=A_CONTENT, head=0.5)
    await _make_chunk(db_session, paper=sensitive, content=B_CONTENT, head=0.99)
    await db_session.commit()

    hits = await bm25_search(db_session, TERM, 1, org_id=org.id, visibilities=visible_to("member"))

    assert len(hits) == 1
    assert hits[0].paper_id == normal.id


# --- semantic search: organization scoping ---------------------------------


async def test_semantic_returns_only_the_callers_org(db_session: AsyncSession) -> None:
    corpus = await _seed_two_orgs(db_session)
    await db_session.commit()

    hits = await semantic_search(db_session, TERM, 50, org_id=corpus.org_a, visibilities=ALL_VISIBILITIES)

    assert {h.chunk_id for h in hits} == corpus.a_chunks


async def test_semantic_scopes_before_limit(db_session: AsyncSession) -> None:
    """Org B's chunks are the three nearest vectors, so they own every top slot."""
    corpus = await _seed_two_orgs(db_session)
    await db_session.commit()

    hits = await semantic_search(db_session, TERM, 3, org_id=corpus.org_a, visibilities=ALL_VISIBILITIES)

    assert {h.chunk_id for h in hits} == corpus.a_chunks, "org A must still fill all 3 LIMIT slots with its own chunks"


async def test_semantic_member_cannot_see_a_sensitive_paper(db_session: AsyncSession) -> None:
    org = Organization(name="Acme", slug="acme")
    db_session.add(org)
    await db_session.flush()

    normal = await _make_paper(db_session, org_id=org.id, arxiv_id="2401.00001")
    sensitive = await _make_paper(db_session, org_id=org.id, arxiv_id="2401.00002", visibility="sensitive")
    await _make_chunk(db_session, paper=normal, content=A_CONTENT, head=0.5)
    await _make_chunk(db_session, paper=sensitive, content=B_CONTENT, head=0.99)
    await db_session.commit()

    member_hits = await semantic_search(db_session, TERM, 50, org_id=org.id, visibilities=visible_to("member"))
    admin_hits = await semantic_search(db_session, TERM, 50, org_id=org.id, visibilities=visible_to("admin"))

    assert {h.arxiv_id for h in member_hits} == {"2401.00001"}
    assert {h.arxiv_id for h in admin_hits} == {"2401.00001", "2401.00002"}


# --- retrieve() requires a scope ------------------------------------------


async def test_retrieve_refuses_to_run_unscoped(db_session: AsyncSession) -> None:
    with pytest.raises(TypeError):
        await retrieve(db_session, TERM, top_k=1)  # type: ignore[call-arg]


async def test_retrieve_scopes_to_org_and_role(db_session: AsyncSession) -> None:
    corpus = await _seed_two_orgs(db_session)
    sensitive = await _make_paper(db_session, org_id=corpus.org_a, arxiv_id="2401.00003", visibility="sensitive")
    await _make_chunk(db_session, paper=sensitive, content=B_CONTENT, head=0.99)
    await db_session.commit()

    admin_hits = await retrieve(db_session, TERM, org_id=corpus.org_a, role="admin", top_k=20)
    member_hits = await retrieve(db_session, TERM, org_id=corpus.org_a, role="member", top_k=20)
    other_hits = await retrieve(db_session, TERM, org_id=corpus.org_b, role="admin", top_k=20)

    assert {c.paper_id for c in admin_hits} == {corpus.a_paper, sensitive.id}
    assert {c.paper_id for c in member_hits} == {corpus.a_paper}
    assert {c.paper_id for c in other_hits} == {corpus.b_paper}


# --- HTTP surface ----------------------------------------------------------


async def _register(client: AsyncClient, *, email: str, org_name: str) -> dict:
    r = await client.post(
        "/auth/register",
        json={"email": email, "password": "hunter2hunter2", "org_name": org_name},
    )
    assert r.status_code == 201, r.text
    return r.json()


async def _add_member(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    org_id: UUID,
    email: str,
) -> User:
    async with session_factory() as session:
        user = User(
            org_id=org_id,
            email=email,
            password_hash=hash_password("hunter2hunter2"),
            role="member",
        )
        session.add(user)
        await session.flush()
        # /search, /chat and /papers resolve the acting org from org_members, so a
        # directly-inserted user is unusable without one.
        session.add(OrgMember(org_id=org_id, user_id=user.id, role="member"))
        await session.commit()
    return user


def _login_as(client: AsyncClient, user: User) -> None:
    _login_as_ids(client, user_id=user.id, org_id=user.org_id)


def _login_as_ids(client: AsyncClient, *, user_id: UUID, org_id: UUID) -> None:
    client.cookies.clear()
    client.cookies.set(
        settings.auth_cookie_name,
        create_access_token(user_id=user_id, org_id=org_id),
    )


async def _chunk_ids(response: dict) -> set[UUID]:
    return {UUID(c["id"]) for c in response["chunks"]}


async def test_search_endpoint_never_returns_another_org(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    alice = await _register(client, email="alice@acme.test", org_name="Acme")
    bob = await _register(client, email="bob@globex.test", org_name="Globex")
    org_a, org_b = UUID(alice["organization"]["id"]), UUID(bob["organization"]["id"])

    async with session_factory() as session:
        paper_a = await _make_paper(session, org_id=org_a, arxiv_id="2401.00001")
        chunk_a = await _make_chunk(session, paper=paper_a, content=A_CONTENT, head=0.5)
        paper_b = await _make_paper(session, org_id=org_b, arxiv_id="2401.00002")
        chunk_b = await _make_chunk(session, paper=paper_b, content=B_CONTENT, head=0.99)
        await session.commit()
        chunk_a_id, chunk_b_id = chunk_a.id, chunk_b.id

    # Registering Bob replaced the session cookie, so act as Alice explicitly.
    _login_as_ids(client, user_id=UUID(alice["id"]), org_id=org_a)
    r = await client.post("/search", json={"query": TERM, "top_k": 20})
    assert r.status_code == 200, r.text
    ids = await _chunk_ids(r.json())

    assert ids == {chunk_a_id}

    _login_as_ids(client, user_id=UUID(bob["id"]), org_id=org_b)
    r_b = await client.post("/search", json={"query": TERM, "top_k": 20})
    assert await _chunk_ids(r_b.json()) == {chunk_b_id}

    _login_as(client, await _add_member(session_factory, org_id=org_b, email="g@globex.test"))
    r_m = await client.post("/search", json={"query": TERM, "top_k": 20})
    assert await _chunk_ids(r_m.json()) == {chunk_b_id}


async def test_search_endpoint_member_cannot_see_sensitive(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner = await _register(client, email="owner@acme.test", org_name="Acme")
    org_a = UUID(owner["organization"]["id"])

    async with session_factory() as session:
        sensitive = await _make_paper(session, org_id=org_a, arxiv_id="2401.00001", visibility="sensitive")
        chunk = await _make_chunk(session, paper=sensitive, content=B_CONTENT, head=0.99)
        await session.commit()
        chunk_id = chunk.id

    admin_sees = await client.post("/search", json={"query": TERM, "top_k": 20})
    assert await _chunk_ids(admin_sees.json()) == {chunk_id}

    _login_as(client, await _add_member(session_factory, org_id=org_a, email="m@acme.test"))
    member_sees = await client.post("/search", json={"query": TERM, "top_k": 20})
    assert member_sees.status_code == 200
    assert await _chunk_ids(member_sees.json()) == set()


async def test_search_endpoint_401s_without_a_session(
    client: AsyncClient,
) -> None:
    client.cookies.clear()
    r = await client.post("/search", json={"query": TERM})
    assert r.status_code == 401


# --- /eval is admin-only ---------------------------------------------------


def _metrics_json() -> str:
    return json.dumps(
        {
            "n": 1,
            "precision_at_5": 1.0,
            "recall_at_5": 1.0,
            "mrr": 1.0,
            "faithfulness": 1.0,
            "ragas_context_precision": None,
            "ragas_context_recall": None,
            "ragas_answer_relevancy": None,
            "ragas_faithfulness": None,
        }
    )


async def test_eval_runs_rejects_non_admin_members(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    owner = await _register(client, email="owner@acme.test", org_name="Acme")
    org_a = UUID(owner["organization"]["id"])
    async with session_factory() as session:
        session.add(
            EvalRun(
                org_id=org_a,
                git_sha="abc1234",
                config_json="{}",
                metrics_json=_metrics_json(),
            )
        )
        await session.commit()

    admin_runs = await client.get("/eval/runs")
    assert admin_runs.status_code == 200
    assert len(admin_runs.json()) == 1

    _login_as(client, await _add_member(session_factory, org_id=org_a, email="m@acme.test"))
    assert (await client.get("/eval/runs")).status_code == 403
    assert (await client.get("/eval/runs/latest")).status_code == 403


async def test_eval_runs_rejects_anonymous_callers(
    client: AsyncClient,
) -> None:
    client.cookies.clear()
    assert (await client.get("/eval/runs")).status_code == 401
    assert (await client.get("/eval/runs/latest")).status_code == 401


# --- ingestion scoping -----------------------------------------------------


def _arxiv_paper(arxiv_id: str = "2401.55555") -> ArxivPaper:
    return ArxivPaper(
        arxiv_id=arxiv_id,
        title="Reciprocal rank fusion explained",
        authors=["A. Author", "B. Author"],
        abstract="An abstract.",
        primary_category="cs.IR",
        published_at=datetime(2024, 5, 1, tzinfo=UTC),
        pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
        text=(
            "Reciprocal rank fusion combines ranked lists from heterogeneous "
            "retrievers without score normalization. Given a document d and a set "
            "of rankers R, the fused score is the sum of one over k plus the rank "
            "of d under each ranker, where k is a small constant. "
        )
        * 4,
    )


@pytest.fixture
def fake_embeddings(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_embed_chunks(_texts: Sequence[str]) -> list[list[float]]:
        return [_vector(0.5) for _ in _texts]

    monkeypatch.setattr("rag.ingestion.pipeline.embed_chunks", fake_embed_chunks)


async def test_ingest_paper_stamps_org_id_on_paper_and_chunks(db_session: AsyncSession, fake_embeddings: None) -> None:
    org = Organization(name="Acme", slug="acme")
    db_session.add(org)
    await db_session.flush()

    created = await ingest_paper(db_session, _arxiv_paper(), org_id=org.id)
    await db_session.commit()

    assert created > 0
    paper = (await db_session.execute(select(Paper).where(Paper.arxiv_id == "2401.55555"))).scalar_one()
    assert paper.org_id == org.id
    assert paper.status == "ready"

    chunks = (await db_session.execute(select(Chunk).where(Chunk.paper_id == paper.id))).scalars().all()
    assert chunks
    assert {c.org_id for c in chunks} == {org.id}


async def test_ingest_dedup_is_per_org(db_session: AsyncSession, fake_embeddings: None) -> None:
    org_a = Organization(name="Acme", slug="acme")
    org_b = Organization(name="Globex", slug="globex")
    db_session.add_all([org_a, org_b])
    await db_session.flush()

    assert await ingest_paper(db_session, _arxiv_paper(), org_id=org_a.id) > 0
    assert await ingest_paper(db_session, _arxiv_paper(), org_id=org_a.id) == 0
    # A second org must still be able to ingest the same arXiv id.
    assert await ingest_paper(db_session, _arxiv_paper(), org_id=org_b.id) > 0
    await db_session.commit()

    papers = (await db_session.execute(select(Paper).where(Paper.arxiv_id == "2401.55555"))).scalars().all()
    assert {p.org_id for p in papers} == {org_a.id, org_b.id}

    chunks = (await db_session.execute(select(Chunk).where(Chunk.org_id.in_([org_a.id, org_b.id])))).scalars().all()
    assert {c.org_id for c in chunks} == {org_a.id, org_b.id}
