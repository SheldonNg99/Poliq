"""Local-filesystem object storage for uploaded documents.

MVP scope: one Docker volume mounted at `settings.upload_storage_root`. The
interface is deliberately narrow (`save`/`delete`/`path_for`) so swapping in S3
later is a drop-in replacement rather than a rewrite of the upload route.

Keys are `"<org_id>/<uuid4><ext>"`. Every key is re-validated on read so a
malicious or corrupted key can never escape the storage root.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from uuid import UUID, uuid4


class StorageError(RuntimeError):
    """The requested key is malformed or resolves outside the storage root."""


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    @property
    def root(self) -> Path:
        return self._root

    def build_key(self, org_id: UUID, filename: str) -> str:
        """Mint a collision-free key that preserves the original extension."""
        suffix = Path(filename).suffix.lower()[:16]
        return f"{org_id}/{uuid4().hex}{suffix}"

    def path_for(self, key: str) -> Path:
        """Resolve a key to an absolute path, refusing anything outside the root."""
        candidate = PurePosixPath(key)
        if candidate.is_absolute() or ".." in candidate.parts or not candidate.parts:
            raise StorageError(f"invalid storage key: {key!r}")

        resolved = (self._root / candidate).resolve()
        if not resolved.is_relative_to(self._root):
            raise StorageError(f"storage key escapes root: {key!r}")
        return resolved

    def save(self, key: str, data: bytes) -> str:
        """Write `data` to `key`, creating parent directories. Returns the key."""
        path = self.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive create: a uuid4 collision is impossible in practice, and
        # failing loudly beats silently clobbering a tenant's existing document.
        with path.open("xb") as fh:
            fh.write(data)
        return key

    def delete(self, key: str) -> bool:
        """Remove the object if present. Returns True when a file was removed.

        Missing files are not an error: the database row is the source of truth
        and may already be gone.
        """
        path = self.path_for(key)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        return True
