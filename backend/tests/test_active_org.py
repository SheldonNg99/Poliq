"""The active organization: which tenant the product actually acts in.

`org_members` made it possible for a user to belong to two organizations, but until
`get_active_org` existed nothing selected between them — `/papers`, `/search` and
`/chat` all read `users.org_id`, so a second membership was unreachable. These tests
pin the switch behaviour and, more importantly, that switching never widens access.

The invariant under test: retrieval is scoped to the *active* membership's org, never
to the home org as a fallback. A test that only checked "Beta documents appear after
switching" would still pass if Alpha documents leaked alongside them, so nearly all of
these assert absence explicitly.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rag.core.config import settings
from rag.core.security import create_access_token, hash_password
from rag.ingestion.arxiv_fetch import ArxivPaper
from rag.ingestion.pipeline import ingest_paper
from rag.models import Chunk, Organization, OrgMember, Paper, User
from rag.retrieval.hybrid import retrieve

DIM = settings.embedding_dim
TERM = "zebra"
PASSWORD = "password123"
# Both orgs use the same query term; only the org_id predicates separate them.
ALPHA = f"The {TERM} corpus measures retrieval quality across many benchmarks. " * 4
BETA = " ".join([TERM] * 15)

ANSWER = "Alpha documents mention the zebra corpus [1]."


@pytest.fixture(autouse=True)
def _no_external_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the suite hermetic: no OpenAI call, no cross-encoder, no Anthropic.

    The chat stream is stubbed rather than allowed to fail, so the SSE event
    sequence is complete and the assertions can be about tenant scoping alone.
    """

    async def fake_embed_query(_text: str) -> list[float]:
        return [1.0] + [0.0] * (DIM - 1)

    async def fake_embed_chunks(_texts: Sequence[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (DIM - 1) for _ in _texts]

    async def fake_rerank(_query: str, _candidates: list[tuple[str, str]]) -> None:
        return None

    async def fake_claude_stream(_system: str, _messages: list, **_kw: Any) -> AsyncIterator[str]:
        yield ANSWER

    async def fake_claude_message(_system: str, _messages: list, **_kw: Any) -> str:
        return ANSWER

    async def fake_score_grounding(*_a: Any, **_kw: Any) -> list[Any]:
        return []

    monkeypatch.setattr("rag.ingestion.pipeline.embed_chunks", fake_embed_chunks)
    monkeypatch.setattr("rag.retrieval.semantic.embed_query", fake_embed_query)
    monkeypatch.setattr("rag.retrieval.hybrid.rerank", fake_rerank)
    monkeypatch.setattr("rag.generation.answer.claude_stream", fake_claude_stream)
    monkeypatch.setattr("rag.generation.answer.claude_message", fake_claude_message)
    monkeypatch.setattr("rag.generation.answer.score_grounding", fake_score_grounding)


def _login(client: AsyncClient, user: User) -> None:
    client.cookies.clear()
    client.cookies.set(
        settings.auth_cookie_name,
        create_access_token(user_id=user.id, org_id=user.org_id),
    )


# --- fixtures ---------------------------------------------------------------


async def _org(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    name: str,
    email: str,
    role: str = "admin",
) -> tuple[User, Organization]:
    """An organization with one user, who is a member in that role."""
    async with session_factory() as session:
        org = Organization(name=name, slug=f"{name.lower()}-{uuid4().hex[:8]}")
        session.add(org)
        await session.flush()
        user = User(
            org_id=org.id,
            email=email,
            password_hash=hash_password(PASSWORD),
            role=role,
        )
        session.add(user)
        await session.flush()
        session.add(OrgMember(org_id=org.id, user_id=user.id, role=role))
        await session.commit()
        return user, org


async def _join(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    user: User,
    org: Organization,
    role: str = "member",
) -> None:
    """Add a second membership, which is what makes a second org reachable."""
    async with session_factory() as session:
        session.add(OrgMember(org_id=org.id, user_id=user.id, role=role))
        await session.commit()


async def _add_paper(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    org: Organization,
    arxiv_id: str,
    content: str,
    visibility: str = "normal",
) -> Paper:
    """Ingest one arXiv-style paper into `org` and return the stored row.

    The distinct content per org is deliberate: it makes the ts_rank cover-density
    difference in the tenant-isolation suite reproducible, and it means a chunk's
    `paper_title` is enough to tell the two orgs apart in an assertion.
    """
    source = ArxivPaper(
        arxiv_id=arxiv_id,
        title=f"Study {arxiv_id}",
        authors=["A. Author"],
        abstract="An abstract.",
        primary_category="cs.IR",
        published_at=datetime(2024, 5, 1, tzinfo=UTC),
        pdf_url=f"https://arxiv.org/pdf/{arxiv_id}",
        text=content,
    )
    async with session_factory() as session:
        created = await ingest_paper(session, source, org_id=org.id)
        assert created > 0, f"{arxiv_id} was skipped; it already exists in this org"
        paper = (
            await session.execute(
                select(Paper).where(
                    Paper.arxiv_id == arxiv_id, Paper.org_id == org.id
                )
            )
        ).scalar_one()
        paper.visibility = visibility
        await session.commit()
        return paper


async def _chunk_ids_of(
    session_factory: async_sessionmaker[AsyncSession], paper: Paper
) -> set[str]:
    async with session_factory() as session:
        return {
            str(c.id)
            for c in (
                await session.execute(
                    select(Chunk).where(Chunk.paper_id == paper.id)
                )
            )
            .scalars()
            .all()
        }


# --- request helpers --------------------------------------------------------


async def _switch(client: AsyncClient, org_id: UUID) -> Any:
    return await client.post(f"/orgs/{org_id}/switch")


async def _listed(client: AsyncClient) -> list[dict[str, Any]]:
    r = await client.get("/papers")
    assert r.status_code == 200, r.text
    return r.json()["items"]


async def _listed_ids(client: AsyncClient) -> set[str]:
    return {p["id"] for p in await _listed(client)}


async def _searched(client: AsyncClient) -> set[str]:
    r = await client.post("/search", json={"query": TERM, "top_k": 20})
    assert r.status_code == 200, r.text
    return {c["id"] for c in r.json()["chunks"]}


async def _chat_source_chunk_ids(client: AsyncClient) -> set[str]:
    """The chunk ids the `/chat` stream offered as `sources`.

    `sources` is emitted from the retrieval result before any generation, so this
    measures tenant scoping on its own and not the model's behaviour.
    """
    events = await _sse_events(client, {"query": TERM, "top_k": 20})
    sources = next(e for e in events if e["event"] == "sources")
    return {c["id"] for c in json.loads(sources["data"])["chunks"]}


async def _sse_events(
    client: AsyncClient, body: dict[str, Any]
) -> list[dict[str, str]]:
    """Parse a `/chat` SSE response into `[{event, data}, ...]`.

    sse_starlette writes `event: <name>` then `data: <json>` on consecutive lines,
    separated by a blank line, so pairs are read by remembering the last name.
    """
    events: list[dict[str, str]] = []
    name = ""
    async with client.stream("POST", "/chat", json=body) as response:
        assert response.status_code == 200, response.status_code
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                events.append(
                    {"event": name, "data": line.removeprefix("data:").strip()}
                )
    return events


# --- a user in two orgs reaches only the active one -------------------------


async def test_single_org_user_needs_no_switch(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Pre-existing sessions keep working with no switch call at all."""
    user, org = await _org(session_factory, name="Solo", email="solo@solo.test")
    paper = await _add_paper(
        session_factory, org=org, arxiv_id="2401.00001", content=ALPHA
    )
    _login(client, user)

    assert await _listed_ids(client) == {str(paper.id)}
    assert (await _switch(client, org.id)).status_code == 200


async def test_papers_list_uses_the_active_org(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A member of two orgs sees exactly one org's library, and it follows the switch."""
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_a = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00002", content=ALPHA
    )
    paper_b = await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00003", content=BETA
    )
    await _join(session_factory, user=user, org=org_b, role="admin")
    _login(client, user)

    assert await _listed_ids(client) == {str(paper_a.id)}

    assert (await _switch(client, org_b.id)).status_code == 200
    assert await _listed_ids(client) == {str(paper_b.id)}

    # And back again, so a switch is not one-way.
    assert (await _switch(client, org_a.id)).status_code == 200
    assert await _listed_ids(client) == {str(paper_a.id)}


async def test_alpha_documents_are_never_listed_while_beta_is_active(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Absence asserted directly, not inferred from the happy path."""
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_a = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00004", content=ALPHA
    )
    paper_b = await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00005", content=BETA
    )
    await _join(session_factory, user=user, org=org_b)
    _login(client, user)

    while_alpha = await _listed_ids(client)
    await _switch(client, org_b.id)
    while_beta = await _listed_ids(client)

    assert while_alpha == {str(paper_a.id)}
    assert while_beta == {str(paper_b.id)}
    assert not (while_alpha & while_beta)
    assert str(paper_a.id) not in while_beta


# --- search and chat follow the switch -------------------------------------


async def test_search_uses_the_active_org(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_a = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00006", content=ALPHA
    )
    paper_b = await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00007", content=BETA
    )
    await _join(session_factory, user=user, org=org_b)
    _login(client, user)
    a_chunks = await _chunk_ids_of(session_factory, paper_a)
    b_chunks = await _chunk_ids_of(session_factory, paper_b)

    assert await _searched(client) == a_chunks
    await _switch(client, org_b.id)
    assert await _searched(client) == b_chunks


async def test_search_cannot_leak_across_orgs(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A member of both orgs still gets only the active org's chunks."""
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_a = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00008", content=ALPHA
    )
    paper_b = await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00009", content=BETA
    )
    await _join(session_factory, user=user, org=org_b)
    _login(client, user)
    a_chunks = await _chunk_ids_of(session_factory, paper_a)
    b_chunks = await _chunk_ids_of(session_factory, paper_b)

    await _switch(client, org_b.id)
    found = await _searched(client)

    assert found == b_chunks
    assert not (found & a_chunks)


async def test_chat_cannot_retrieve_chunks_from_another_org(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_a = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00010", content=ALPHA
    )
    await _add_paper(session_factory, org=org_b, arxiv_id="2401.00011", content=BETA)
    await _join(session_factory, user=user, org=org_b)
    _login(client, user)
    a_chunks = await _chunk_ids_of(session_factory, paper_a)
    assert a_chunks, "Alpha must have chunks for this test to be meaningful"

    await _switch(client, org_b.id)
    cited = await _chat_source_chunk_ids(client)

    assert cited, "Beta should have produced sources"
    assert not (cited & a_chunks)


async def test_chat_sources_follow_the_switch_in_both_directions(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The active org is fixed for the whole request, in either direction."""
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_a = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00012", content=ALPHA
    )
    paper_b = await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00013", content=BETA
    )
    await _join(session_factory, user=user, org=org_b)
    _login(client, user)
    a_chunks = await _chunk_ids_of(session_factory, paper_a)
    b_chunks = await _chunk_ids_of(session_factory, paper_b)

    assert await _chat_source_chunk_ids(client) == a_chunks
    await _switch(client, org_b.id)
    assert await _chat_source_chunk_ids(client) == b_chunks
    await _switch(client, org_a.id)
    assert await _chat_source_chunk_ids(client) == a_chunks


# --- switching is membership-gated -----------------------------------------


async def test_non_member_cannot_switch_to_another_org(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    outsider, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_b = await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00014", content=BETA
    )
    _, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _login(client, outsider)

    r = await _switch(client, org_a.id)

    assert r.status_code == 404
    assert r.json()["detail"] == "Organization not found"
    # The attempt set no cookie, so the caller stayed where they were.
    assert client.cookies.get(settings.active_org_cookie_name) is None
    assert await _listed_ids(client) == {str(paper_b.id)}


async def test_switch_to_unknown_org_is_a_404(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user, _ = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _login(client, user)
    assert (await _switch(client, uuid4())).status_code == 404


async def test_forged_active_org_cookie_cannot_reach_another_org(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The cookie is a hint, not an authorization.

    A member of Alpha who hand-edits the cookie to a real Beta id must not obtain
    Beta's documents, which is only guaranteed because the value is re-checked
    against `org_members` on every request.
    """
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    paper_a = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00015", content=ALPHA
    )
    paper_b = await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00016", content=BETA
    )
    await _add_paper(session_factory, org=org_b, arxiv_id="2401.00017", content=BETA)
    _login(client, user)

    client.cookies.set(settings.active_org_cookie_name, str(org_b.id))

    # No membership, so the hint is discarded and the home org stands.
    assert await _listed_ids(client) == {str(paper_a.id)}
    found = await _searched(client)
    assert found == await _chunk_ids_of(session_factory, paper_a)
    assert not (found & await _chunk_ids_of(session_factory, paper_b))


async def test_garbage_active_org_cookie_falls_back(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """A corrupt cookie must not 500 the product."""
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    paper = await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00018", content=ALPHA
    )
    _login(client, user)
    client.cookies.set(settings.active_org_cookie_name, "not-a-uuid")

    assert await _listed_ids(client) == {str(paper.id)}


async def test_revoked_membership_does_not_leak_the_selection(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Deleting the membership invalidates the selection rather than trusting it."""
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    await _add_paper(session_factory, org=org_a, arxiv_id="2401.00019", content=ALPHA)
    _login(client, user)
    await _switch(client, org_a.id)

    async with session_factory() as session:
        membership = (
            await session.execute(
                select(OrgMember).where(
                    OrgMember.org_id == org_a.id, OrgMember.user_id == user.id
                )
            )
        ).scalar_one()
        await session.delete(membership)
        await session.commit()

    r = await client.get("/papers")

    assert r.status_code == 403
    assert r.json()["detail"] == "No organization membership"


# --- the switcher listing --------------------------------------------------


async def test_list_orgs_returns_every_membership(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    await _join(session_factory, user=user, org=org_b, role="member")
    _login(client, user)

    by_id = {o["id"]: o for o in (await client.get("/orgs")).json()}

    assert set(by_id) == {str(org_a.id), str(org_b.id)}
    assert by_id[str(org_a.id)]["role"] == "admin"
    assert by_id[str(org_b.id)]["role"] == "member"


async def test_list_orgs_marks_the_active_org(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    await _join(session_factory, user=user, org=org_b)
    _login(client, user)

    before = {o["id"]: o for o in (await client.get("/orgs")).json()}
    assert before[str(org_a.id)]["is_active"] is True
    assert before[str(org_b.id)]["is_active"] is False

    await _switch(client, org_b.id)
    after = {o["id"]: o for o in (await client.get("/orgs")).json()}

    assert after[str(org_b.id)]["is_active"] is True
    assert after[str(org_a.id)]["is_active"] is False


async def test_list_orgs_excludes_orgs_the_caller_does_not_belong_to(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    _login(client, user)

    listed = {o["id"] for o in (await client.get("/orgs")).json()}

    assert listed == {str(org_a.id)}
    assert str(org_b.id) not in listed


async def test_anonymous_cannot_list_or_switch(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    _, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    client.cookies.clear()
    assert (await client.get("/orgs")).status_code == 401
    assert (await _switch(client, org_a.id)).status_code == 401


# --- role follows the active membership, not the home org ------------------


async def test_admin_of_alpha_is_only_a_member_in_beta(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Visibility is driven by the active membership's role.

    The caller administers Alpha but is only a member of Beta, so after switching
    they must not see Beta's `sensitive` documents. Reading `users.role` here would
    silently confer cross-org admin.
    """
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00020", content=ALPHA
    )
    secret = await _add_paper(
        session_factory,
        org=org_b,
        arxiv_id="2401.00021",
        content=BETA,
        visibility="sensitive",
    )
    await _join(session_factory, user=user, org=org_b, role="member")
    _login(client, user)

    # An Alpha admin, so an Alpha `sensitive` paper would be visible.
    await _add_paper(
        session_factory,
        org=org_a,
        arxiv_id="2401.00022",
        content=ALPHA,
        visibility="sensitive",
    )
    assert len(await _listed(client)) == 2

    await _switch(client, org_b.id)
    # In Beta they are a member, so the sensitive paper is out of reach.
    assert await _listed_ids(client) == set()

    # Promoting the Beta membership unlocks it, proving the role is the gate.
    async with session_factory() as session:
        membership = (
            await session.execute(
                select(OrgMember).where(
                    OrgMember.org_id == org_b.id, OrgMember.user_id == user.id
                )
            )
        ).scalar_one()
        membership.role = "admin"
        await session.commit()

    assert await _listed_ids(client) == {str(secret.id)}


# --- the retrieval layer itself -------------------------------------------


async def test_retrieve_called_with_the_active_org_isolates_orgs(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Guards the call the product makes: the active org, never the home one.

    This is the retrieval primitive behind both /search and /chat, so asserting on
    it directly documents the tenant argument the endpoints are expected to pass.
    """
    user, org_a = await _org(session_factory, name="Alpha", email="a@alpha.test")
    _, org_b = await _org(session_factory, name="Beta", email="b@beta.test")
    await _add_paper(
        session_factory, org=org_a, arxiv_id="2401.00023", content=ALPHA
    )
    await _add_paper(
        session_factory, org=org_b, arxiv_id="2401.00024", content=BETA
    )
    await _join(session_factory, user=user, org=org_b)

    async with session_factory() as session:
        home = await retrieve(session, TERM, org_id=org_a.id, role="admin", top_k=20)
        switched = await retrieve(session, TERM, org_id=org_b.id, role="member", top_k=20)

    assert {c.paper_title for c in home} == {"Study 2401.00023"}
    assert {c.paper_title for c in switched} == {"Study 2401.00024"}
