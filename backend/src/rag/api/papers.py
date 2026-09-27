"""Authenticated document library: upload, list, delete.

Every query is scoped to the caller's `org_id`. Cross-organization IDs answer 404
rather than 403 so the API never confirms that another tenant's document exists.

`POST /papers` and `DELETE /papers/{id}` are admin-only; any signed-in user can
read the org's `normal`-visibility documents.

Every query is scoped to the caller's *active* organization, resolved by
`ActiveOrgDep` from `org_members`. `users.org_id` is not consulted: it is the home
organization label that pre-dates multi-organization membership, and using it here
would silently ignore a switch. The role driving visibility is likewise the active
membership's role, so a Beta member is not an admin because they run Alpha.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy import func, or_, select

from rag.api.deps import (
    ActiveOrgDep,
    CurrentUser,
    DbSession,
    require_org_admin,
)
from rag.core.config import settings
from rag.core.logging import get_logger
from rag.core.storage import LocalStorage, StorageError
from rag.ingestion.pdf_text import PdfExtractionError
from rag.ingestion.upload import (
    NoExtractableTextError,
    UnsupportedFileTypeError,
    UploadTooLargeError,
    create_pending_paper,
    ingest_upload,
    validate_upload,
)
from rag.models import Chunk, Paper
from rag.retrieval.scope import visible_to
from rag.schemas import PaperOut, PaperPage

router = APIRouter(prefix="/papers", tags=["papers"])
log = get_logger(__name__)

# 1 MiB reads: small enough that a 25 MB upload is not held as one 25 MB string,
# large enough that this is not syscall-bound.
_READ_SIZE = 1024 * 1024


def get_storage() -> LocalStorage:
    return LocalStorage(settings.upload_storage_root)


Storage = Annotated[LocalStorage, Depends(get_storage)]


async def _read_upload(file: UploadFile) -> bytes:
    """Read an upload into memory, aborting as soon as it exceeds the limit.

    Starlette buffers `UploadFile` to a spooled file on disk, so the size check has
    to happen while streaming rather than trusting a header. Bailing early means a
    client cannot make the server hold an unbounded request body.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        block = await file.read(_READ_SIZE)
        if not block:
            break
        total += len(block)
        if total > settings.upload_max_bytes:
            raise UploadTooLargeError(f"file exceeds the {settings.upload_max_bytes} byte limit")
        chunks.append(block)
    return b"".join(chunks)


@router.post("", response_model=PaperOut, status_code=status.HTTP_201_CREATED)
async def upload_paper(
    user: CurrentUser,
    active: ActiveOrgDep,
    session: DbSession,
    storage: Storage,
    file: Annotated[UploadFile, File(description="A PDF document")],
) -> PaperOut:
    """Ingest an uploaded PDF into the caller's org and index it for retrieval.

    Runs synchronously: the response is the finished document (`ready`) or an error.
    A document that cannot be parsed is still persisted as `failed`, so the failure
    is visible in the library instead of silently vanishing.
    """
    await require_org_admin(active.org_id, user, session)
    filename = file.filename or "upload.pdf"

    # Reject the wrong type before buffering anything, then let the streaming read
    # enforce the size ceiling.
    try:
        validate_upload(filename, file.content_type, 0)
        data = await _read_upload(file)
    except UploadTooLargeError as exc:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(exc)) from exc
    except UnsupportedFileTypeError as exc:
        raise HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=str(exc)) from exc

    key = storage.build_key(active.org_id, filename)
    # Write before creating the row: a storage failure (disk full, missing mount)
    # then surfaces as a 500 with no orphaned `pending` document in the library.
    try:
        storage.save(key, data)
    except (OSError, StorageError) as exc:
        log.exception("upload_storage_write_failed", key=key)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not store the uploaded file",
        ) from exc

    paper = await create_pending_paper(
        session,
        org_id=active.org_id,
        uploaded_by=user.id,
        filename=filename,
        mime_type=file.content_type,
        storage_key=key,
    )

    try:
        result = await ingest_upload(session, paper, data)
    except NoExtractableTextError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except PdfExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The file could not be read as a PDF",
        ) from exc
    except Exception as exc:
        # The paper is already marked `failed`; surface a generic message rather
        # than leaking a pypdf/OpenAI/database error string to the client.
        log.exception("upload_ingest_failed", paper_id=str(paper.id))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="The document was stored but could not be indexed",
        ) from exc

    # Return the chunk count the client needs for the library card; validating the
    # ORM row alone would silently report the schema default of 0.
    out = PaperOut.model_validate(result.paper)
    out.chunk_count = result.chunks_created
    return out


@router.get("", response_model=PaperPage)
async def list_papers(
    active: ActiveOrgDep,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> PaperPage:
    """List the caller's org's documents, newest first, one page at a time.

    Applies the same visibility rule as retrieval: members see `normal` documents,
    admins also see `sensitive` ones. Newly uploaded documents are `normal`.

    `total` counts every row the caller can see under the same org and visibility
    filter, with the search term applied, so it describes the whole result set
    rather than the returned page.

    `q` is a single substring match over the fields the library filter already
    covered (title, authors, arXiv id, filename), done in the database because
    client-side filtering would only ever see the one page that was loaded.
    """
    visibility = Paper.visibility.in_(visible_to(active.role))
    filters = [Paper.org_id == active.org_id, visibility]

    term = (q or "").strip()
    if term:
        # A leading wildcard forces a sequential scan, but the table is one
        # organization's documents, not a public corpus, so the cap on `limit`
        # already keeps a single request cheap.
        pattern = f"%{term}%"
        filters.append(
            or_(
                Paper.title.ilike(pattern),
                Paper.authors.ilike(pattern),
                Paper.arxiv_id.ilike(pattern),
                Paper.filename.ilike(pattern),
                Paper.primary_category.ilike(pattern),
            )
        )

    total = (
        await session.execute(select(func.count(Paper.id)).where(*filters))
    ).scalar_one()

    chunk_counts = (
        select(Chunk.paper_id, func.count(Chunk.id).label("n"))
        .where(Chunk.org_id == active.org_id)
        .group_by(Chunk.paper_id)
        .subquery()
    )
    stmt = (
        select(Paper, func.coalesce(chunk_counts.c.n, 0))
        .outerjoin(chunk_counts, chunk_counts.c.paper_id == Paper.id)
        .where(*filters)
        # `id` breaks ties: without it two documents uploaded in the same
        # transaction can swap places between pages and a row can be shown twice
        # or skipped entirely.
        .order_by(Paper.created_at.desc(), Paper.id.desc())
        .limit(limit)
        .offset(offset)
    )

    items: list[PaperOut] = []
    for paper, n_chunks in (await session.execute(stmt)).all():
        dto = PaperOut.model_validate(paper)
        dto.chunk_count = n_chunks
        items.append(dto)
    return PaperPage(items=items, total=total, limit=limit, offset=offset)


@router.delete("/{paper_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_paper(
    paper_id: UUID,
    user: CurrentUser,
    active: ActiveOrgDep,
    session: DbSession,
    storage: Storage,
) -> None:
    """Delete a document, its chunks, and its stored file.

    The database row is authoritative: a missing file does not fail the delete. A
    file that cannot be removed is logged and the row is still deleted, since an
    orphaned blob is far less harmful than a document the user cannot get rid of.
    """
    await require_org_admin(active.org_id, user, session)
    stmt = select(Paper).where(Paper.id == paper_id, Paper.org_id == active.org_id)
    paper = (await session.execute(stmt)).scalar_one_or_none()
    if paper is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Paper not found")

    # Chunks go with it via ON DELETE CASCADE on chunks.paper_id.
    await session.delete(paper)
    await session.commit()

    if paper.storage_key:
        try:
            storage.delete(paper.storage_key)
        except (OSError, StorageError) as exc:
            log.warning(
                "stored_file_delete_failed",
                paper_id=str(paper.id),
                key=paper.storage_key,
                error=str(exc),
            )
