"""PDF text extraction.

Shared by the arXiv seeder and the document upload path. Pure `bytes -> str` with
no filesystem or network dependency, so an `UploadFile` read can feed it directly.

`extract_pdf_text` is CPU-bound and synchronous; callers must wrap it in
`asyncio.to_thread` so the event loop is not blocked.
"""

from __future__ import annotations

import io

from pypdf import PdfReader

from rag.core.logging import get_logger

log = get_logger(__name__)


class PdfExtractionError(RuntimeError):
    """The bytes are not a readable PDF (corrupt, encrypted, or not a PDF at all)."""


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Return the concatenated text layer of every page, joined by blank lines.

    Per-page failures are logged and skipped rather than aborting the document:
    a single unreadable page should not cost the user the other 40 pages. A failure
    to open the document at all does raise, because that means the upload is junk.
    """
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception as exc:  # pypdf raises a wide range of exception types here
        raise PdfExtractionError(f"not a readable PDF: {exc}") from exc

    parts: list[str] = []
    for page in reader.pages:
        try:
            parts.append(page.extract_text() or "")
        except Exception as exc:
            log.warning("pdf_page_extract_failed", error=str(exc))
    return "\n\n".join(p.strip() for p in parts if p.strip())
