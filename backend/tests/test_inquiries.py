"""Persistent inquiry history: what `/chat` records, and what `/inquiries` exposes.

The two halves are deliberately tested against each other rather than separately.
A row written by the stream and a row read back by the endpoint are only useful if
they agree, and the failure this guards against is specific: history used to not
exist at all, so nothing pinned what a chat was supposed to leave behind.

The invariants:

* a completed chat is recorded with its answer, sources, citations and grounding;
* a chat that fails generation is recorded as `failed` with the reason, and the
  stream says so -- `error` and no `done`, because the absence of `done` is the
  client's only signal that a stream was cut short;
* an inquiry is readable by any member of the org that asked it, and by nobody else;
* deleting the user leaves the org's record intact, with the author shown as gone.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rag.core.config import settings
from rag.core.security import create_access_token, hash_password
from rag.ingestion.arxiv_fetch import ArxivPaper
from rag.ingestion.pipeline import ingest_paper
from rag.models import Chunk, Inquiry, Organization, OrgMember, Paper, User
from rag.persistence import sanitize_error

DIM = settings.embedding_dim
TERM = "zebra"
PASSWORD = "password123"
ALPHA = f"The {TERM} corpus measures retrieval quality across many benchmarks. " * 4
# The chunker strips chunk text, so this is what actually comes back out of
# retrieval and therefore what a stored source must be compared against.
ALPHA_STORED = ALPHA.strip()

# Markers are `[S<n>]`, per `citations._MARKER_RE`; `[1]` would resolve to nothing.
ANSWER = "The corpus is evaluated on retrieval quality [S1]."
CITED_MARKER = "S1"


@pytest.fixture(autouse=True)
def _no_external_services(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the suite hermetic: no OpenAI call, no cross-encoder, no Anthropic."""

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
        from rag.schemas import GroundingScore

        return [GroundingScore(marker=CITED_MARKER, entailment=0.9, grounded=True)]

    monkeypatch.setattr("rag.ingestion.pipeline.embed_chunks", fake_embed_chunks)
    monkeypatch.setattr("rag.retrieval.semantic.embed_query", fake_embed_query)
    monkeypatch.setattr("rag.retrieval.hybrid.rerank", fake_rerank)
    monkeypatch.setattr("rag.generation.answer.claude_stream", fake_claude_stream)
    monkeypatch.setattr("rag.generation.answer.claude_message", fake_claude_message)
    monkeypatch.setattr("rag.generation.answer.score_grounding", fake_score_grounding)


# --- helpers -----------------------------------------------------------------


class _Tracked:
    """A session that reports itself live for exactly as long as it is open."""

    def __init__(self, inner: AsyncSession, live: set[_Tracked]) -> None:
        self._inner = inner
        self._live = live
        self._live.add(self)

    async def __aenter__(self) -> AsyncSession:
        return await self._inner.__aenter__()

    async def __aexit__(self, *exc: object) -> object:
        self._live.discard(self)
        return await self._inner.__aexit__(*exc)

    async def force_close(self) -> None:
        """Close a session the code under test forgot to close.

        Without this a regression leaks a real connection, and the suite then
        hangs in engine teardown rather than reporting the assertion.
        """
        self._live.discard(self)
        await self._inner.close()

    def __getattr__(self, name: str) -> object:
        return getattr(self._inner, name)


def _login(client: AsyncClient, user: User, org: Organization | None = None) -> None:
    client.cookies.clear()
    client.cookies.set(
        settings.auth_cookie_name,
        create_access_token(user_id=user.id, org_id=user.org_id),
    )
    if org is not None:
        client.cookies.set(settings.active_org_cookie_name, str(org.id))


async def _org(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    name: str,
    email: str,
    role: str = "admin",
) -> tuple[User, Organization]:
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


async def _add_paper(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    org: Organization,
    arxiv_id: str,
    content: str,
) -> Paper:
    """Ingest one arXiv-style paper into `org` and return the stored row."""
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
                select(Paper).where(Paper.arxiv_id == arxiv_id, Paper.org_id == org.id)
            )
        ).scalar_one()
        await session.commit()
        return paper


async def _sse(client: AsyncClient, body: dict[str, Any]) -> list[dict[str, str]]:
    """POST /chat and collect the SSE stream as [{event, data}, ...]."""
    events: list[dict[str, str]] = []
    name = ""
    async with client.stream("POST", "/chat", json=body) as response:
        assert response.status_code == 200, response.status_code
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                events.append({"event": name, "data": line.removeprefix("data:").strip()})
    return events


def _names(events: list[dict[str, str]]) -> list[str]:
    return [e["event"] for e in events]


def _payload(events: list[dict[str, str]], name: str) -> Any:
    raw = next(e["data"] for e in events if e["event"] == name)
    return json.loads(raw)


async def _rows(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    org_id: UUID | None = None,
) -> list[Inquiry]:
    async with session_factory() as session:
        stmt = select(Inquiry).order_by(Inquiry.created_at.desc())
        if org_id is not None:
            stmt = stmt.where(Inquiry.org_id == org_id)
        return list((await session.execute(stmt)).scalars().all())


# --- a completed chat is recorded --------------------------------------------


async def test_completed_chat_is_persisted_with_its_full_result(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    await _add_paper(session_factory, org=org, arxiv_id="2401.00001", content=ALPHA)
    _login(client, user)

    events = await _sse(client, {"query": TERM, "top_k": 5})
    assert "done" in _names(events)

    rows = await _rows(session_factory, org_id=org.id)
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "complete"
    assert row.query == TERM
    assert row.top_k == 5
    assert row.user_id == user.id
    assert row.org_id == org.id
    assert row.answer == ANSWER
    assert row.error is None
    assert row.model == settings.anthropic_model
    assert row.latency_ms is not None and row.latency_ms >= 0
    assert row.created_at is not None
    assert row.completed_at is not None

    # The payload arrays round-trip, and the stored source is one the org owns.
    sources = json.loads(row.sources_json or "[]")
    assert len(sources) == 1
    assert sources[0]["content"] == ALPHA_STORED
    citations = json.loads(row.citations_json or "[]")
    assert [c["marker"] for c in citations] == [CITED_MARKER]
    grounding = json.loads(row.grounding_json or "[]")
    assert grounding[0]["grounded"] is True


async def test_successful_stream_emits_the_full_event_sequence(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    await _add_paper(session_factory, org=org, arxiv_id="2401.00002", content=ALPHA)
    _login(client, user)

    events = await _sse(client, {"query": TERM, "top_k": 5})
    names = _names(events)
    assert names[0] == "sources"
    assert names[-1] == "done"
    assert "token" in names
    assert "error" not in names
    # Ordering is what the client parses, so pin it rather than just membership.
    assert names.index("citations") < names.index("grounding") < names.index("done")
    done = _payload(events, "done")
    assert done["latency_ms"] >= 0
    # The client can deep-link the row it just created.
    assert done["inquiry_id"] == str((await _rows(session_factory, org_id=org.id))[0].id)


async def test_chat_with_no_sources_is_still_recorded(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """An empty corpus is a real answer, not a failure, and must still be kept."""
    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    _login(client, user)

    events = await _sse(client, {"query": TERM, "top_k": 5})
    assert "done" in _names(events)

    rows = await _rows(session_factory, org_id=org.id)
    assert len(rows) == 1
    assert rows[0].status == "complete"
    assert "no retrieved sources" in (rows[0].answer or "")
    assert json.loads(rows[0].sources_json or "[]") == []


# --- a failed chat is recorded, and says so ----------------------------------


async def test_failed_generation_is_persisted_and_streamed_as_an_error(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def exploding_stream(_s: str, _m: list, **_kw: Any) -> AsyncIterator[str]:
        yield "partial answer before the "
        raise RuntimeError("upstream model unavailable")

    monkeypatch.setattr("rag.generation.answer.claude_stream", exploding_stream)

    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    await _add_paper(session_factory, org=org, arxiv_id="2401.00003", content=ALPHA)
    _login(client, user)

    events = await _sse(client, {"query": TERM, "top_k": 5})
    names = _names(events)

    assert "error" in names
    assert "done" not in names
    assert names[-1] == "error"

    payload = _payload(events, "error")
    assert "could not be generated" in payload["message"]
    assert "upstream model unavailable" in payload["detail"]

    rows = await _rows(session_factory, org_id=org.id)
    assert len(rows) == 1
    row = rows[0]
    assert row.status == "failed"
    assert "upstream model unavailable" in (row.error or "")
    assert row.completed_at is not None
    # Whatever retrieval reached before the failure is kept: a failed inquiry with
    # no sources is not diagnosable.
    assert len(json.loads(row.sources_json or "[]")) == 1
    # And the partial answer is kept rather than thrown away with the stream.
    assert row.answer == "partial answer before the "


async def test_failed_chat_reaches_history_as_a_failed_inquiry(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def exploding_stream(_s: str, _m: list, **_kw: Any) -> AsyncIterator[str]:
        raise TimeoutError("upstream timed out")
        yield ""  # pragma: no cover - unreachable, makes this an async generator

    monkeypatch.setattr("rag.generation.answer.claude_stream", exploding_stream)

    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    # A corpus entry is required: with nothing to retrieve, `stream_answer` takes
    # its no-sources path and never reaches the model, so the stub would not fire.
    await _add_paper(session_factory, org=org, arxiv_id="2401.00007", content=ALPHA)
    _login(client, user)
    await _sse(client, {"query": TERM, "top_k": 5})

    listed = await client.get("/inquiries")
    assert listed.status_code == 200
    entry = listed.json()[0]
    assert entry["status"] == "failed"
    # A list row is a summary: the reason lives on the detail, not on all fifty.
    assert "error" not in entry
    assert "answer" not in entry
    assert "sources" not in entry

    detail = await client.get(f"/inquiries/{entry['id']}")
    assert detail.status_code == 200
    assert detail.json()["status"] == "failed"
    assert "upstream timed out" in detail.json()["error"]
    assert detail.json()["answer"] is None


async def test_error_text_is_truncated_and_carries_no_traceback() -> None:
    """The recorded reason is served org-wide, so it must stay short and plain."""
    exc = RuntimeError("x" * 5000)
    text = sanitize_error(exc)
    assert text.startswith("RuntimeError:")
    assert len(text) <= 510
    assert "Traceback" not in text
    # An exception with no message still records something meaningful.
    assert sanitize_error(ValueError()) == "ValueError"


@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-api03-AAAABBBBCCCCDDDDEEEEFFFF",
        "sk-proj-XyZ0123456789abcdefGHIJ",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.SflKxwRJSMeKKF2Q",
        "Bearer abcdef0123456789abcdef",
        "api_key=super-secret-value",
        "api_key: super-secret-value",
        'password="hunter2"',
        "postgresql://rag:hunter2@postgres:5432/rag",
    ],
)
def test_recorded_errors_do_not_carry_credentials(secret: str) -> None:
    """An SDK error is not a safe place to assume the text is harmless.

    These strings are readable by every member of the organization through
    /history, so a provider exception that happens to echo the credential it was
    built with must not be stored verbatim.
    """
    text = sanitize_error(RuntimeError(f"request failed: {secret}"))
    assert secret not in text, text
    assert "[redacted]" in text, text
    # Redaction must not swallow the surrounding diagnostic entirely.
    assert "request failed" in text, text


def test_ordinary_error_text_survives_redaction() -> None:
    """Redaction that eats real messages would make failed inquiries useless."""
    exc = RuntimeError("Error code: 401 - {'type': 'authentication_error'}")
    text = sanitize_error(exc)
    assert "401" in text
    assert "authentication_error" in text
    assert "[redacted]" not in text


async def test_a_failed_history_write_does_not_fail_the_stream(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Persistence is best-effort: a DB problem must not break an answer in flight.

    The fault is injected at the session factory rather than at `record_inquiry`
    itself, so this exercises the swallowing that production depends on instead of
    replacing the code under test.
    """

    def broken_factory() -> Any:
        raise RuntimeError("history database is unreachable")

    monkeypatch.setattr("rag.persistence.SessionLocal", broken_factory)

    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    _login(client, user)

    events = await _sse(client, {"query": TERM, "top_k": 5})
    # The answer still completed and still says so.
    assert "done" in _names(events)
    assert "error" not in _names(events)
    assert await _rows(session_factory, org_id=org.id) == []


async def test_no_database_session_is_held_open_while_the_llm_streams(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No pooled connection may be checked out for the duration of a model call.

    The failure this guards against is silent: an answer still streams correctly,
    it just does so while a connection is pinned. With `pool_size=10` and a
    concurrent handful of chats, that exhausts the pool and every other endpoint
    in the app starts timing out.

    Tracking wraps the session factory that `/chat` actually uses, so it measures
    the real lifetime rather than trusting the code's shape. A dependency that
    yields would show up here as a live session at the moment the first token is
    produced, which is exactly the bug this pins down.
    """
    live: set[_Tracked] = set()

    def tracking_factory() -> _Tracked:
        return _Tracked(session_factory(), live)

    held_during_stream: list[int] = []

    async def recording_claude_stream(*_a: Any, **_kw: Any) -> AsyncIterator[str]:
        # Checked at each point the model is working, i.e. mid-stream.
        for token in ANSWER.split(" "):
            held_during_stream.append(len(live))
            yield token + " "

    monkeypatch.setattr("rag.api.chat.SessionLocal", tracking_factory)
    monkeypatch.setattr("rag.generation.answer.claude_stream", recording_claude_stream)

    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    await _add_paper(session_factory, org=org, arxiv_id="2401.00001", content=ALPHA)
    _login(client, user)

    try:
        events = await _sse(client, {"query": TERM, "top_k": 5})
        assert "done" in _names(events)
        # Sanity: the instrumentation actually ran, so an empty list cannot pass.
        assert held_during_stream, "the stub model never streamed"
        assert max(held_during_stream) == 0, (
            "a database session was still open during generation: "
            f"{max(held_during_stream)} live"
        )
    finally:
        for leaked in list(live):
            await leaked.force_close()


# --- the history endpoints ---------------------------------------------------


async def test_inquiries_list_summaries_newest_first(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, _org_row = await _org(session_factory, name="alpha", email="a@x.io")
    _login(client, user)
    for q in ("first question", "second question", "third question"):
        await _sse(client, {"query": q, "top_k": 5})

    listed = await client.get("/inquiries")
    assert listed.status_code == 200
    body = listed.json()
    assert [e["query"] for e in body] == ["third question", "second question", "first question"]

    # A summary carries counts and the author, but not the payloads.
    newest = body[0]
    assert newest["user"]["email"] == "a@x.io"
    assert newest["source_count"] == 0
    assert newest["grounding_count"] == 0
    assert newest["grounded_count"] == 0
    assert newest["top_k"] == 5
    assert newest["created_at"] and newest["completed_at"]
    # Pinned as an exact field set: the list is what the page renders fifty of at
    # once, so a payload or an error blob leaking in here is a real regression.
    assert set(newest) == {
        "id",
        "query",
        "status",
        "top_k",
        "model",
        "latency_ms",
        "created_at",
        "completed_at",
        "user",
        "source_count",
        "citation_count",
        "grounding_count",
        "grounded_count",
    }


async def test_inquiries_list_honours_limit(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    await _add_paper(session_factory, org=org, arxiv_id="2401.00004", content=ALPHA)
    _login(client, user)
    for _ in range(3):
        await _sse(client, {"query": TERM, "top_k": 5})

    assert len((await client.get("/inquiries?limit=2")).json()) == 2
    # Out-of-range limits are rejected rather than silently clamped.
    assert (await client.get("/inquiries?limit=0")).status_code == 422
    assert (await client.get("/inquiries?limit=201")).status_code == 422


async def test_inquiry_detail_restores_the_full_result(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    await _add_paper(session_factory, org=org, arxiv_id="2401.00005", content=ALPHA)
    _login(client, user)
    await _sse(client, {"query": TERM, "top_k": 5})

    listed = (await client.get("/inquiries")).json()
    detail = await client.get(f"/inquiries/{listed[0]['id']}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["query"] == TERM
    assert body["answer"] == ANSWER
    assert body["status"] == "complete"
    assert [s["content"] for s in body["sources"]] == [ALPHA_STORED]
    assert [c["marker"] for c in body["citations"]] == [CITED_MARKER]
    assert body["grounding"][0]["entailment"] == 0.9
    assert body["grounded_count"] == 1
    assert body["model"] == settings.anthropic_model


async def test_unknown_inquiry_is_404(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, _ = await _org(session_factory, name="alpha", email="a@x.io")
    _login(client, user)
    assert (await client.get(f"/inquiries/{uuid4()}")).status_code == 404
    # A non-UUID path segment is a client error, not a 500.
    assert (await client.get("/inquiries/not-a-uuid")).status_code == 422


async def test_inquiries_require_authentication(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    client.cookies.clear()
    assert (await client.get("/inquiries")).status_code == 401
    assert (await client.get(f"/inquiries/{uuid4()}")).status_code == 401


# --- tenancy: org-wide within an org, sealed between orgs --------------------


async def test_a_member_can_read_an_inquiry_asked_by_a_colleague(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """History is org-wide by design, so authorship is not an access boundary."""
    admin, org = await _org(session_factory, name="alpha", email="admin@x.io")
    async with session_factory() as session:
        member = User(
            org_id=org.id,
            email="member@x.io",
            password_hash=hash_password(PASSWORD),
            role="member",
        )
        session.add(member)
        await session.flush()
        session.add(OrgMember(org_id=org.id, user_id=member.id, role="member"))
        await session.commit()
        member_id = member.id

    _login(client, admin, org)
    await _sse(client, {"query": "what did the admin ask?", "top_k": 5})
    inquiry_id = (await _rows(session_factory, org_id=org.id))[0].id

    # Same org, different person, plain `member` role: must still be readable.
    _login(client, User(id=member_id, org_id=org.id, email="member@x.io", password_hash=""))
    listed = await client.get("/inquiries")
    assert listed.status_code == 200
    body = listed.json()
    assert [e["id"] for e in body] == [str(inquiry_id)]
    assert body[0]["user"]["email"] == "admin@x.io"
    assert (await client.get(f"/inquiries/{inquiry_id}")).status_code == 200


async def test_another_org_cannot_read_the_inquiry(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    alpha_user, alpha = await _org(session_factory, name="alpha", email="a@x.io")
    beta_user, beta = await _org(session_factory, name="beta", email="b@x.io")

    _login(client, alpha_user, alpha)
    await _sse(client, {"query": "a secret alpha question", "top_k": 5})
    inquiry_id = (await _rows(session_factory, org_id=alpha.id))[0].id

    _login(client, beta_user, beta)
    # Absent from the list...
    assert (await client.get("/inquiries")).json() == []
    # ...and a direct fetch is indistinguishable from a nonexistent id, so a
    # caller cannot use the endpoint to confirm the inquiry exists.
    assert (await client.get(f"/inquiries/{inquiry_id}")).status_code == 404


async def test_inquiries_follow_the_active_org_switch(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The same history URL must follow the org the session is acting in."""
    user, alpha = await _org(session_factory, name="alpha", email="a@x.io")
    _beta_user, beta = await _org(session_factory, name="beta", email="b@x.io")
    async with session_factory() as session:
        session.add(OrgMember(org_id=beta.id, user_id=user.id, role="member"))
        await session.commit()

    _login(client, user, alpha)
    await _sse(client, {"query": "asked in alpha", "top_k": 5})
    _login(client, user, beta)
    await _sse(client, {"query": "asked in beta", "top_k": 5})

    _login(client, user, alpha)
    assert [e["query"] for e in (await client.get("/inquiries")).json()] == ["asked in alpha"]
    _login(client, user, beta)
    assert [e["query"] for e in (await client.get("/inquiries")).json()] == ["asked in beta"]


# --- the author may be deleted; the inquiry must not be ----------------------


async def test_deleting_the_user_keeps_the_inquiry(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user, org = await _org(session_factory, name="alpha", email="gone@x.io")
    _login(client, user)
    await _sse(client, {"query": "asked by someone who leaves", "top_k": 5})
    inquiry_id = (await _rows(session_factory, org_id=org.id))[0].id

    # ON DELETE SET NULL: removing the account must not remove the org's record.
    async with session_factory() as session:
        await session.execute(delete(User).where(User.id == user.id))
        await session.commit()

    # A colleague, still signed in, reads the org's history. They are created in a
    # separate org and then given a membership here, which is exactly the
    # multi-tenant case this exercises.
    colleague_user, _colleague_org = await _org(
        session_factory, name="colleague", email="colleague@x.io", role="member"
    )
    async with session_factory() as session:
        session.add(OrgMember(org_id=org.id, user_id=colleague_user.id, role="member"))
        await session.commit()

    # Sign the colleague in *acting in* the org that owns the inquiry, which is
    # what history is scoped to.
    _login(client, colleague_user, org)

    listed = (await client.get("/inquiries")).json()
    entry = next(e for e in listed if e["id"] == str(inquiry_id))
    assert entry["query"] == "asked by someone who leaves"
    # The author is reported as gone rather than as a dangling id.
    assert entry["user"] == {"id": None, "email": None, "full_name": None}

    detail = await client.get(f"/inquiries/{inquiry_id}")
    assert detail.status_code == 200
    assert detail.json()["user"] == {"id": None, "email": None, "full_name": None}


async def test_deleting_the_org_removes_its_inquiries(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The other half of the cascade: a tenant's rows go with the tenant."""
    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    _login(client, user)
    await _sse(client, {"query": "doomed", "top_k": 5})
    assert len(await _rows(session_factory, org_id=org.id)) == 1

    async with session_factory() as session:
        await session.execute(delete(Organization).where(Organization.id == org.id))
        await session.commit()
    assert await _rows(session_factory) == []


# --- schema guarantees -------------------------------------------------------


async def test_status_is_constrained(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from sqlalchemy.exc import IntegrityError

    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    async with session_factory() as session:
        session.add(
            Inquiry(org_id=org.id, user_id=user.id, query="q", top_k=5, status="bogus")
        )
        with pytest.raises(IntegrityError):
            await session.commit()
        await session.rollback()


async def test_a_chunk_fk_would_be_a_trap_and_is_absent() -> None:
    """Sources are stored as ids in JSON, not as foreign keys.

    `chunks` cascades from `papers`, so an FK would delete history along with the
    source document. This asserts the absence of that coupling directly, because
    adding such a column later would look harmless and silently destroy the audit
    trail.
    """
    fk_targets = {
        col.name: {e.target_fullname for e in col.foreign_keys}
        for col in Inquiry.__table__.columns
    }
    assert fk_targets["org_id"] == {"organizations.id"}
    assert fk_targets["user_id"] == {"users.id"}
    every_target = {t for targets in fk_targets.values() for t in targets}
    assert "chunks.id" not in every_target
    assert "papers.id" not in every_target


async def test_stored_payloads_survive_deletion_of_the_source_paper(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """The end-to-end consequence of the JSON payload: the record is self-contained."""
    user, org = await _org(session_factory, name="alpha", email="a@x.io")
    paper = await _add_paper(
        session_factory, org=org, arxiv_id="2401.00006", content=ALPHA
    )
    _login(client, user)
    await _sse(client, {"query": TERM, "top_k": 5})
    inquiry_id = (await _rows(session_factory, org_id=org.id))[0].id

    async with session_factory() as session:
        stored = (
            await session.execute(
                select(Chunk).where(Chunk.paper_id == paper.id)
            )
        ).scalars().all()
        assert stored, "expected the ingested paper to have chunks"
        await session.execute(delete(Paper).where(Paper.id == paper.id))
        await session.commit()

    detail = await client.get(f"/inquiries/{inquiry_id}")
    assert detail.status_code == 200
    body = detail.json()
    # The text and title are still readable with the source document gone.
    assert body["sources"][0]["content"] == ALPHA_STORED
    assert body["citations"][0]["content"] == ALPHA_STORED
    assert body["answer"] == ANSWER
