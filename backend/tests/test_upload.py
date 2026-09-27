"""Document upload: the admin-only PDF ingestion vertical slice.

Covers the whole path -- bytes in, an org-scoped, searchable `ready` document out:

1. Authorization. Only an `admin` may upload or delete; any signed-in user may
   read the org's library. Cross-organization access is 404, never 403.
2. Input validation. Size, extension, and content type are checked before any
   bytes are stored, and a file that merely *claims* to be a PDF is rejected by
   the parser.
3. Lifecycle. The status ends at `ready`, and a document that cannot be parsed is
   persisted as `failed` rather than vanishing.
4. Searchability. An uploaded chunk is retrievable, and a non-`ready` paper is
   not -- the `p.status = 'ready'` predicate is what keeps half-ingested
   documents out of results.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from rag.core.config import settings
from rag.core.security import create_access_token, hash_password
from rag.models import Chunk, OrgMember, Paper, User

DIM = settings.embedding_dim
PASSWORD = "hunter2hunter2"

# A distinctive term that appears in the generated PDF and nowhere else, so a
# retrieval hit can only have come from the upload.
TERM = "quokka"

BODY = (
    f"The {TERM} is a small macropod native to Western Australia. "
    "Retrieval systems index it as a dense vector alongside sparse lexical terms. "
) * 6


# --- helpers ---------------------------------------------------------------


def make_pdf(text: str) -> bytes:
    """Build a minimal single-page PDF with a real, extractable text layer.

    Hand-rolled rather than pulled from a PDF library so the test has no new
    dependency; `test_upload_extracts_real_text` fails loudly if pypdf can no
    longer read this structure.
    """
    content = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += str(number).encode() + b" 0 obj\n" + body + b"\nendobj\n"

    start_xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    for offset in offsets:
        out += str(offset).zfill(10).encode() + b" 00000 n \n"
    out += (
        b"trailer\n<< /Size "
        + str(len(objects) + 1).encode()
        + b" /Root 1 0 R >>\nstartxref\n"
        + str(start_xref).encode()
        + b"\n%%EOF"
    )
    return bytes(out)


def make_pdf_bytes() -> bytes:
    return make_pdf(BODY)


def _listdir(root: Path) -> list[Path]:
    """Synchronous directory listing, so async tests stay free of blocking pathlib."""
    return list(root.iterdir())


@pytest.fixture(autouse=True)
def _isolated_upload_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Point storage at a temp dir and stub out the two external services.

    The upload path touches local disk and the OpenAI embeddings API; neither is
    available in tests, so both are redirected. A real storage root matters --
    the traversal guard in `LocalStorage` is only meaningful against a real path.
    """
    root = tmp_path / "uploads"
    root.mkdir()
    monkeypatch.setattr(settings, "upload_storage_root", root)

    async def fake_embed_chunks(texts: Sequence[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (DIM - 1) for _ in texts]

    async def fake_embed_query(_text: str) -> list[float]:
        return [1.0] + [0.0] * (DIM - 1)

    async def fake_rerank(_query: str, _candidates: list[tuple[str, str]]) -> None:
        return None

    monkeypatch.setattr("rag.ingestion.upload.embed_chunks", fake_embed_chunks)
    monkeypatch.setattr("rag.retrieval.semantic.embed_query", fake_embed_query)
    monkeypatch.setattr("rag.retrieval.hybrid.rerank", fake_rerank)
    return root


async def _org_admin(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    org_name: str,
    slug: str,
    role: str = "admin",
) -> User:
    """Create an org with a single user in the requested role."""
    from rag.models import Organization

    async with session_factory() as session:
        org = Organization(name=org_name, slug=slug)
        session.add(org)
        await session.flush()
        user = User(
            org_id=org.id,
            email=f"{slug}-{role}@example.com",
            password_hash=hash_password(PASSWORD),
            role=role,
        )
        session.add(user)
        await session.flush()
        # The API resolves the acting org from org_members, not users.org_id, so a
        # directly-inserted user needs the membership or it has no active org.
        session.add(OrgMember(org_id=org.id, user_id=user.id, role=role))
        await session.commit()
        return user


async def _add_user(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    org_id: UUID,
    email: str,
    role: str,
) -> User:
    """Add a second user to an existing org, so role and tenancy vary separately."""
    async with session_factory() as session:
        user = User(
            org_id=org_id,
            email=email,
            password_hash=hash_password(PASSWORD),
            role=role,
        )
        session.add(user)
        await session.flush()
        session.add(OrgMember(org_id=org_id, user_id=user.id, role=role))
        await session.commit()
        return user


def _login(client: AsyncClient, user: User) -> None:
    client.cookies.clear()
    client.cookies.set(
        settings.auth_cookie_name,
        create_access_token(user_id=user.id, org_id=user.org_id),
    )


async def _upload(
    client: AsyncClient,
    *,
    filename: str = "quokka_report.pdf",
    data: bytes | None = None,
    content_type: str = "application/pdf",
):
    return await client.post(
        "/papers",
        files={"file": (filename, data if data is not None else make_pdf_bytes(), content_type)},
    )


# --- the generated PDF is actually readable --------------------------------


def test_generated_pdf_has_a_text_layer() -> None:
    """Guards the fixture itself: if this breaks, every upload test is vacuous."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(make_pdf_bytes()))
    text = reader.pages[0].extract_text() or ""
    assert TERM in text
    assert len(text) > settings.upload_min_text_chars


# --- authorization ---------------------------------------------------------


async def test_admin_can_upload_a_pdf(client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)

    r = await _upload(client)

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["status"] == "ready"
    # arXiv-only metadata is null; the filename supplies the title instead.
    assert body["arxiv_id"] is None
    assert body["authors"] is None
    assert body["abstract"] is None
    assert body["title"] == "quokka report"
    assert body["filename"] == "quokka_report.pdf"
    assert body["org_id"] == str(user.org_id)
    assert body["visibility"] == "normal"
    assert body["chunk_count"] >= 1
    assert body["storage_key"].startswith(f"{user.org_id}/")
    assert body["storage_key"].endswith(".pdf")


async def test_upload_stamps_the_uploader_and_stores_chunks(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    _isolated_upload_env: Path,
) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)

    r = await _upload(client)
    assert r.status_code == 201, r.text
    paper_id = UUID(r.json()["id"])

    async with session_factory() as session:
        paper = await session.get(Paper, paper_id)
        assert paper is not None
        assert paper.uploaded_by == user.id
        # chunks.org_id is a denormalized copy of papers.org_id that retrieval
        # filters on directly, so it must be set or the chunks become invisible.
        chunks = (await session.execute(select(Chunk).where(Chunk.paper_id == paper_id))).scalars().all()
        assert chunks
        assert all(c.org_id == user.org_id for c in chunks)
        assert all(c.embedding is not None for c in chunks)

        # The bytes landed on disk at the advertised key.
        key = paper.storage_key
        assert key is not None
        assert (_isolated_upload_env / key).read_bytes() == make_pdf_bytes()


async def test_member_cannot_upload(client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme", role="member")
    _login(client, user)

    r = await _upload(client)

    assert r.status_code == 403
    assert r.json()["detail"] == "Admin role required"


async def test_anonymous_cannot_upload(client: AsyncClient) -> None:
    client.cookies.clear()

    assert (await _upload(client)).status_code == 401


# --- input validation ------------------------------------------------------


async def test_oversized_upload_is_rejected(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)
    monkeypatch.setattr(settings, "upload_max_bytes", 1024)

    r = await _upload(client, data=b"%PDF-1.4\n" + b"x" * 4096)

    assert r.status_code == 413
    assert "1024" in r.json()["detail"]


async def test_oversized_upload_writes_nothing(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    _isolated_upload_env: Path,
) -> None:
    """The size gate fires before storage, so a rejected upload leaves no trace."""
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)
    monkeypatch.setattr(settings, "upload_max_bytes", 512)

    assert (await _upload(client)).status_code == 413

    async with session_factory() as session:
        assert (await session.execute(select(Paper))).scalars().all() == []
    assert _listdir(_isolated_upload_env) == []


async def test_non_pdf_extension_is_rejected(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)

    r = await _upload(
        client,
        filename="payload.exe",
        data=b"MZ\x90\x00",
        content_type="application/octet-stream",
    )

    assert r.status_code == 415
    assert ".pdf" in r.json()["detail"]


async def test_disallowed_content_type_is_rejected(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)

    r = await _upload(client, filename="doc.pdf", content_type="text/html")

    assert r.status_code == 415
    assert "text/html" in r.json()["detail"]


async def test_pdf_extension_with_non_pdf_bytes_is_rejected(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    _isolated_upload_env: Path,
) -> None:
    """The extension is a convenience gate; the parser is the real one.

    A file named .pdf that is not a PDF must be refused, and the failed attempt
    must be visible as a `failed` row rather than silently dropped.
    """
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)

    r = await _upload(client, data=b"this is plain text, not a PDF at all" * 20)

    assert r.status_code == 422
    assert "PDF" in r.json()["detail"]

    async with session_factory() as session:
        papers = (await session.execute(select(Paper))).scalars().all()
    assert len(papers) == 1
    assert papers[0].status == "failed"
    assert papers[0].org_id == user.org_id


async def test_pdf_without_a_text_layer_is_rejected(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A blank PDF indexes nothing, so reject it instead of storing an empty doc."""
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)
    monkeypatch.setattr(settings, "upload_min_text_chars", 10_000)

    r = await _upload(client)

    assert r.status_code == 422
    assert "text layer" in r.json()["detail"]

    async with session_factory() as session:
        papers = (await session.execute(select(Paper))).scalars().all()
    assert [p.status for p in papers] == ["failed"]


async def test_octet_stream_content_type_is_accepted(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """curl and most HTTP SDKs do not set application/pdf on a file part."""
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)

    r = await _upload(client, content_type="application/octet-stream")

    assert r.status_code == 201, r.text


# --- listing ---------------------------------------------------------------


async def test_list_is_org_scoped(client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]) -> None:
    acme = await _org_admin(session_factory, org_name="Acme", slug="acme")
    globex = await _org_admin(session_factory, org_name="Globex", slug="globex")

    _login(client, acme)
    assert (await _upload(client, filename="acme_one.pdf")).status_code == 201

    _login(client, globex)
    assert (await _upload(client, filename="globex_one.pdf")).status_code == 201

    # Each org sees exactly its own document, never the other's.
    _login(client, acme)
    acme_rows = (await client.get("/papers")).json()["items"]
    assert [p["filename"] for p in acme_rows] == ["acme_one.pdf"]

    _login(client, globex)
    globex_rows = (await client.get("/papers")).json()["items"]
    assert [p["filename"] for p in globex_rows] == ["globex_one.pdf"]


async def test_member_can_list_but_not_see_sensitive_documents(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    """Visibility is orthogonal to tenancy: same org, different role."""
    admin = await _org_admin(session_factory, org_name="Acme", slug="acme")
    member = await _add_user(session_factory, org_id=admin.org_id, email="acme-member@example.com", role="member")
    assert member.org_id == admin.org_id

    db_session.add(
        Paper(
            arxiv_id=None,
            title="internal roadmap",
            org_id=admin.org_id,
            visibility="sensitive",
            status="ready",
        )
    )
    await db_session.commit()

    _login(client, member)
    assert (await client.get("/papers")).json()["items"] == []

    _login(client, admin)
    admin_rows = (await client.get("/papers")).json()["items"]
    assert [p["title"] for p in admin_rows] == ["internal roadmap"]


async def test_list_reports_chunk_counts(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)
    assert (await _upload(client)).status_code == 201

    rows = (await client.get("/papers")).json()["items"]

    assert len(rows) == 1
    assert rows[0]["chunk_count"] >= 1


async def test_list_requires_authentication(client: AsyncClient) -> None:
    client.cookies.clear()
    assert (await client.get("/papers")).status_code == 401


# --- deletion --------------------------------------------------------------


async def test_delete_removes_the_row_chunks_and_file(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    _isolated_upload_env: Path,
) -> None:
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)
    created = (await _upload(client)).json()
    paper_id = UUID(created["id"])

    stored = _isolated_upload_env / created["storage_key"]
    assert stored.exists()

    r = await client.delete(f"/papers/{paper_id}")

    assert r.status_code == 204
    assert not stored.exists()

    async with session_factory() as session:
        assert await session.get(Paper, paper_id) is None
        chunks = (await session.execute(select(Chunk).where(Chunk.paper_id == paper_id))).scalars()
        assert chunks.all() == []


async def test_delete_from_another_org_is_404(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    _isolated_upload_env: Path,
) -> None:
    acme = await _org_admin(session_factory, org_name="Acme", slug="acme")
    globex = await _org_admin(session_factory, org_name="Globex", slug="globex")

    _login(client, acme)
    created = (await _upload(client)).json()
    stored = _isolated_upload_env / created["storage_key"]

    _login(client, globex)
    r = await client.delete(f"/papers/{created['id']}")

    # 404, not 403: the API must not confirm that another org's document exists.
    assert r.status_code == 404
    assert stored.exists(), "the owning org's file must be untouched"
    assert (await client.get("/papers")).json()["items"] == []


async def test_member_cannot_delete(client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]) -> None:
    admin = await _org_admin(session_factory, org_name="Acme", slug="acme")
    member = await _add_user(session_factory, org_id=admin.org_id, email="acme-member@example.com", role="member")

    _login(client, admin)
    created = (await _upload(client)).json()

    _login(client, member)
    assert (await client.delete(f"/papers/{created['id']}")).status_code == 403


async def test_delete_requires_authentication(client: AsyncClient) -> None:
    client.cookies.clear()
    assert (await client.delete(f"/papers/{UUID(int=0)}")).status_code == 401


# --- searchability ---------------------------------------------------------


async def test_uploaded_document_is_searchable(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """The end of the vertical slice: an upload is retrievable by the org that made it."""
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)
    created = (await _upload(client)).json()

    r = await client.post("/search", json={"query": TERM, "top_k": 5})

    assert r.status_code == 200, r.text
    chunks = r.json()["chunks"]
    assert [c["paper_id"] for c in chunks] == [created["id"]]
    assert chunks[0]["paper_title"] == "quokka report"
    # Null arxiv_id must survive the round trip rather than 500 on the response model.
    assert chunks[0]["arxiv_id"] is None


async def test_uploaded_document_is_not_retrievable_from_another_org(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    acme = await _org_admin(session_factory, org_name="Acme", slug="acme")
    globex = await _org_admin(session_factory, org_name="Globex", slug="globex")

    _login(client, acme)
    assert (await _upload(client)).status_code == 201

    _login(client, globex)
    r = await client.post("/search", json={"query": TERM, "top_k": 5})

    assert r.status_code == 200
    assert r.json()["chunks"] == []


async def test_non_ready_paper_is_excluded_from_retrieval(
    client: AsyncClient,
    session_factory: async_sessionmaker[AsyncSession],
    db_session: AsyncSession,
) -> None:
    """A `pending`/`failed` document's chunks must not leak into search results."""
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")

    paper = Paper(
        arxiv_id=None,
        title="half ingested",
        org_id=user.org_id,
        visibility="normal",
        status="processing",
    )
    db_session.add(paper)
    await db_session.flush()
    db_session.add(
        Chunk(
            paper_id=paper.id,
            chunk_index=0,
            content=f"A {TERM} in an unfinished document that must not be retrievable.",
            token_count=12,
            embedding=[1.0] + [0.0] * (DIM - 1),
            org_id=user.org_id,
        )
    )
    await db_session.commit()
    paper_id = paper.id

    _login(client, user)
    r = await client.post("/search", json={"query": TERM, "top_k": 5})

    assert r.status_code == 200
    assert paper_id not in {UUID(c["paper_id"]) for c in r.json()["chunks"]}


# --- metadata round trip ---------------------------------------------------


async def test_uploaded_paper_serializes_all_nullable_fields(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    """Every arXiv-only column is null on an upload and must still validate."""
    user = await _org_admin(session_factory, org_name="Acme", slug="acme")
    _login(client, user)

    r = await _upload(client)

    assert r.status_code == 201, r.text
    body = r.json()
    for field in ("arxiv_id", "authors", "abstract", "primary_category", "published_at", "pdf_url"):
        assert body[field] is None, field
    assert body["uploaded_by"] == str(user.id)
    # created_at is serialized as an aware datetime, not a naive local time.
    created_at = datetime.fromisoformat(body["created_at"].replace("Z", "+00:00"))
    assert created_at.tzinfo is not None
    assert created_at <= datetime.now(UTC)
