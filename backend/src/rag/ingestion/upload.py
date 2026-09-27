"""Ingestion for user-uploaded PDFs.

Reuses the same chunker, embedder, and chunk schema as the arXiv seeder; the only
difference is where the text comes from and the fact that the caller is a user
rather than a CLI.

Processing is synchronous. A 25 MB PDF runs to a few thousand chunks, which means
the request holds a pooled DB session and an OpenAI connection for tens of seconds.
That is an accepted MVP limitation — moving to a worker means replacing
`ingest_upload` with a queue dispatch while this function's body stays valid.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from rag.core.config import settings
from rag.core.logging import get_logger
from rag.ingestion.chunking import chunk_text
from rag.ingestion.embed import embed_chunks
from rag.ingestion.pdf_text import PdfExtractionError, extract_pdf_text
from rag.models import Chunk, Paper

log = get_logger(__name__)


class UploadTooLargeError(ValueError):
    """The upload exceeded `upload_max_bytes`."""


class UnsupportedFileTypeError(ValueError):
    """The declared content type or filename extension is not accepted."""


class NoExtractableTextError(ValueError):
    """The PDF parsed, but produced too little text to index (usually a scan)."""


@dataclass(frozen=True)
class UploadResult:
    paper: Paper
    chunks_created: int


def _title_from_filename(filename: str) -> str:
    """Derive a human-readable title from the uploaded filename.

    PDFs carry a title in their metadata, but it is optional and frequently
    "Microsoft Word - untitled.docx.pdf", so the filename is the reliable source.
    """
    stem = Path(filename).stem.strip()
    # Underscores are common in exports ("quarterly_report_2024"); a space reads
    # better in the library UI than a raw snake_case slug.
    stem = stem.replace("_", " ").replace("-", " ").strip()
    stem = " ".join(stem.split())
    return stem or "Untitled document"


def validate_upload(filename: str, content_type: str | None, size: int) -> None:
    """Reject an upload before any bytes are stored or rows are written.

    Raises `UploadTooLargeError` or `UnsupportedFileTypeError`. This is a
    convenience gate, not a security boundary: the pypdf parse in
    `ingest_upload` is what actually proves the bytes are a PDF.
    """
    if size > settings.upload_max_bytes:
        raise UploadTooLargeError(f"file is {size} bytes, limit is {settings.upload_max_bytes} bytes")

    ext = Path(filename).suffix.lower()
    if ext not in settings.upload_extension_list:
        allowed = ", ".join(settings.upload_extension_list)
        raise UnsupportedFileTypeError(f"{ext or filename!r} is not accepted; allowed: {allowed}")

    declared = (content_type or "").split(";")[0].strip().lower()
    if declared and declared not in settings.upload_mime_type_list:
        allowed = ", ".join(settings.upload_mime_type_list)
        raise UnsupportedFileTypeError(f"{declared} is not accepted; allowed: {allowed}")


async def create_pending_paper(
    session: AsyncSession,
    *,
    org_id: UUID,
    uploaded_by: UUID,
    filename: str,
    mime_type: str | None,
    storage_key: str,
) -> Paper:
    """Insert the `pending` row that represents the upload.

    Committed immediately so the record (and its org) exists before the expensive
    work starts; the caller then drives the row to `ready` or `failed`.
    """
    paper = Paper(
        arxiv_id=None,
        title=_title_from_filename(filename),
        authors=None,
        abstract=None,
        primary_category=None,
        published_at=None,
        pdf_url=None,
        filename=filename,
        mime_type=mime_type,
        storage_key=storage_key,
        org_id=org_id,
        uploaded_by=uploaded_by,
        visibility="normal",
        status="pending",
    )
    session.add(paper)
    await session.commit()
    return paper


async def ingest_upload(
    session: AsyncSession,
    paper: Paper,
    data: bytes,
) -> UploadResult:
    """Extract, chunk, embed, and store chunks for an already-created paper.

    The bytes are expected to have been written to storage by the caller, before
    the row was created, so this function only ever reads from the request.

    Drives `paper.status` from `pending` through `processing` to `ready`/`failed`.
    The transitions are committed as they happen so an interrupted request leaves
    a truthful row behind rather than a stuck `pending` one.

    Raises `NoExtractableTextError` or `PdfExtractionError` after marking the paper
    `failed`; the caller translates that into a 4xx/5xx.
    """
    paper.status = "processing"
    await session.commit()

    try:
        text = await asyncio.to_thread(extract_pdf_text, data)
    except PdfExtractionError as exc:
        await _fail(session, paper, reason="pdf_unreadable", detail=str(exc))
        raise

    if len(text) < settings.upload_min_text_chars:
        await _fail(
            session,
            paper,
            reason="no_text_layer",
            detail=f"extracted {len(text)} chars, minimum is {settings.upload_min_text_chars}",
        )
        raise NoExtractableTextError("the PDF has no usable text layer (it looks like a scan); OCR is not supported")

    text_chunks = chunk_text(text)
    if not text_chunks:
        await _fail(session, paper, reason="no_chunks", detail="chunker produced no chunks")
        raise NoExtractableTextError("the PDF produced no indexable content")

    embeddings = await embed_chunks([c.content for c in text_chunks])

    for tc, vec in zip(text_chunks, embeddings, strict=True):
        session.add(
            Chunk(
                paper_id=paper.id,
                chunk_index=tc.index,
                content=tc.content,
                token_count=tc.token_count,
                section=tc.section,
                embedding=vec,
                # Must mirror papers.org_id: retrieval filters on it.
                org_id=paper.org_id,
            )
        )
    paper.status = "ready"
    await session.commit()

    log.info(
        "upload_ingested",
        paper_id=str(paper.id),
        org_id=str(paper.org_id),
        filename=paper.filename,
        chunks=len(text_chunks),
    )
    return UploadResult(paper=paper, chunks_created=len(text_chunks))


async def _fail(session: AsyncSession, paper: Paper, *, reason: str, detail: str) -> None:
    paper.status = "failed"
    await session.commit()
    log.warning(
        "upload_failed",
        paper_id=str(paper.id),
        org_id=str(paper.org_id),
        filename=paper.filename,
        reason=reason,
        detail=detail,
    )
