from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    anthropic_api_key: str = Field(default="")
    openai_api_key: str = Field(default="")
    anthropic_model: str = Field(default="claude-sonnet-4-6")
    openai_embedding_model: str = Field(default="text-embedding-3-small")
    embedding_dim: int = Field(default=1536)

    reranker_model: str = Field(default="cross-encoder/ms-marco-MiniLM-L-6-v2")

    database_url: str = Field(default="postgresql+asyncpg://rag:rag@postgres:5432/rag")

    # Binding to all interfaces is required: the app runs in a container and
    # docker-compose publishes the port from the container network namespace.
    # 127.0.0.1 here would make the API unreachable from outside the container.
    api_host: str = Field(default="0.0.0.0")  # noqa: S104
    api_port: int = Field(default=8000)
    log_level: str = Field(default="INFO")
    cors_origins: str = Field(default="http://localhost:3000")

    # Auth. The secret must be overridden in any real deployment; the default
    # exists so local development and the test suite work without extra setup.
    # At least 32 bytes, the minimum HS256 requires (RFC 7518 section 3.2).
    jwt_secret: str = Field(default="dev-insecure-secret-change-me-now")
    jwt_algorithm: str = Field(default="HS256")
    jwt_ttl_minutes: int = Field(default=1440)
    auth_cookie_name: str = Field(default="access_token")
    # Which organization the session is currently acting in. Holds a UUID and is
    # only ever a *hint*: it is re-validated against org_members on every request,
    # so a forged or stale value cannot grant access to anything.
    active_org_cookie_name: str = Field(default="active_org")
    # Set to true once served over HTTPS so the cookie is not sent in the clear.
    auth_cookie_secure: bool = Field(default=False)
    # "lax" keeps the cookie off cross-site requests, which is what same-site
    # deployments want. A frontend on a different registrable domain from the API
    # (e.g. *.vercel.app talking to *.onrender.com) needs "none" instead, because
    # Lax cookies are never attached to a cross-site fetch. Browsers reject
    # SameSite=None unless Secure is also set, so "none" requires
    # auth_cookie_secure=True to be paired with it; the validator below refuses
    # the combination that silently degrades to a cookie the browser drops.
    auth_cookie_samesite: Literal["lax", "strict", "none"] = Field(default="lax")

    # Rate limiting for public auth endpoints (IP-based, in-memory).
    rate_limit_register_per_hour: int = Field(default=5)
    rate_limit_login_per_10min: int = Field(default=10)

    chunk_size_tokens: int = Field(default=512)
    chunk_overlap_tokens: int = Field(default=64)
    retrieve_top_k_bm25: int = Field(default=20)
    retrieve_top_k_semantic: int = Field(default=20)
    rrf_k: int = Field(default=60)
    rerank_top_k: int = Field(default=5)

    arxiv_query: str = Field(default="cat:cs.AI OR cat:cs.CL OR cat:cs.LG")
    arxiv_max_papers: int = Field(default=100)

    # Uploads. Local-disk storage only for the MVP; the key layout is
    # "<org_id>/<uuid><ext>" so a tenant's files are trivially separable.
    upload_max_bytes: int = Field(default=25 * 1024 * 1024)
    upload_storage_root: Path = Field(default=Path("/data/uploads"))
    # application/octet-stream is allowed because non-browser clients (curl, SDKs)
    # frequently omit or generalize the part's content type for a PDF. It is not a
    # weakening of the check: the extension is also enforced, and the pypdf parse
    # in `ingest_upload` is what actually proves the bytes are a PDF.
    upload_allowed_mime_types: str = Field(default="application/pdf,application/octet-stream")
    upload_allowed_extensions: str = Field(default=".pdf")
    # A PDF that yields less text than this is almost certainly a scan with no
    # text layer, which we cannot read without OCR.
    upload_min_text_chars: int = Field(default=200)

    @field_validator("cors_origins")
    @classmethod
    def _split_origins(cls, v: str) -> str:
        return v

    @field_validator("auth_cookie_samesite", mode="before")
    @classmethod
    def _check_samesite(cls, v: str) -> str:
        # Runs before the Literal check so that a hand-edited env var with stray
        # whitespace or the wrong case is normalized rather than rejected. An
        # unrecognised value would otherwise reach Response.set_cookie and then
        # the browser, which treats a cookie with no recognised SameSite as
        # though the attribute were absent; failing here keeps that a config error.
        normalized = v.strip().lower()
        if normalized not in {"lax", "strict", "none"}:
            raise ValueError(
                f"auth_cookie_samesite must be one of lax, strict, none (got {v!r})"
            )
        return normalized

    @model_validator(mode="after")
    def _samesite_none_requires_secure(self) -> Settings:
        # The browser rejects SameSite=None without Secure, so shipping the pair
        # separately would produce a session cookie that is silently never sent
        # again -- the exact failure this setting exists to prevent. Fail at
        # startup, where it is visible, rather than in a login that appears to
        # succeed and then forgets the session.
        if self.auth_cookie_samesite == "none" and not self.auth_cookie_secure:
            raise ValueError(
                "auth_cookie_samesite=none requires auth_cookie_secure=true; "
                "browsers reject a SameSite=None cookie that is not also Secure"
            )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def upload_mime_type_list(self) -> list[str]:
        return [m.strip().lower() for m in self.upload_allowed_mime_types.split(",") if m.strip()]

    @property
    def upload_extension_list(self) -> list[str]:
        return [e.strip().lower() for e in self.upload_allowed_extensions.split(",") if e.strip()]


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
