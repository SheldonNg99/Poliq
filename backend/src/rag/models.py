from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column, relationship

from rag.core.config import settings
from rag.db import Base


class Organization(Base):
    __tablename__ = "organizations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    users: Mapped[list[User]] = relationship(
        "User",
        back_populates="organization",
        cascade="all, delete-orphan",
    )
    papers: Mapped[list[Paper]] = relationship(
        "Paper",
        back_populates="organization",
        cascade="all, delete-orphan",
    )
    members: Mapped[list[OrgMember]] = relationship(
        "OrgMember",
        back_populates="organization",
        cascade="all, delete-orphan",
    )


class User(Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        index=True,
    )
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    full_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    role: Mapped[str] = mapped_column(String(16), server_default="member")
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    organization: Mapped[Organization] = relationship(
        "Organization",
        back_populates="users",
    )
    memberships: Mapped[list[OrgMember]] = relationship(
        "OrgMember",
        back_populates="user",
        cascade="all, delete-orphan",
    )
    uploaded_papers: Mapped[list[Paper]] = relationship(
        "Paper",
        back_populates="uploader",
    )

    __table_args__ = (CheckConstraint("role IN ('admin', 'member')", name="ck_users_role"),)


class OrgMember(Base):
    """A user's membership of an organization, and their role inside it.

    `users.org_id` remains the user's single *home* organization and is still what
    the JWT carries; this table is the authoritative answer to "may this user act
    in org X". Keeping the two separate is what lets a user belong to several
    organizations without a schema change, and lets a per-org role differ from the
    home-org role on `users.role`.
    """

    __tablename__ = "org_members"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        index=True,
    )
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), server_default="member")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    organization: Mapped[Organization] = relationship(
        "Organization",
        back_populates="members",
    )
    user: Mapped[User] = relationship("User", back_populates="memberships")

    __table_args__ = (
        CheckConstraint("role IN ('admin', 'member')", name="ck_org_members_role"),
        UniqueConstraint("org_id", "user_id", name="uq_org_members_org_user"),
    )


class Invitation(Base):
    """A single-use invitation to join an organization.

    Only the SHA-256 digest of the token is stored, so a database leak does not
    yield usable invite links. The raw token is returned exactly once, by the
    create endpoint, and is unrecoverable afterwards.
    """

    __tablename__ = "invitations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    org_id: Mapped[UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        index=True,
    )
    invited_by: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    invited_email: Mapped[str] = mapped_column(String(320))
    token_hash: Mapped[str] = mapped_column(Text, unique=True)
    role: Mapped[str] = mapped_column(String(16), server_default="member")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    accepted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    organization: Mapped[Organization] = relationship("Organization")
    inviter: Mapped[User] = relationship("User")

    __table_args__ = (CheckConstraint("role IN ('admin', 'member')", name="ck_invitations_role"),)


class Paper(Base):
    __tablename__ = "papers"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # A document comes from one of two places: an arXiv seed (arxiv_id, authors,
    # abstract, category, published_at and pdf_url all populated) or a customer
    # upload (all of those null, with filename/storage_key populated instead).
    # Every arXiv-only column is therefore nullable; `title` is not, because an
    # upload derives a title from its filename.
    arxiv_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    title: Mapped[str] = mapped_column(Text)
    authors: Mapped[str | None] = mapped_column(Text, nullable=True)
    abstract: Mapped[str | None] = mapped_column(Text, nullable=True)
    primary_category: Mapped[str | None] = mapped_column(String(32), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pdf_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    org_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    uploaded_by: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    filename: Mapped[str | None] = mapped_column(Text, nullable=True)
    mime_type: Mapped[str | None] = mapped_column(String(255), nullable=True)
    storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    visibility: Mapped[str] = mapped_column(String(16), server_default="normal")
    status: Mapped[str] = mapped_column(String(16), server_default="pending")

    organization: Mapped[Organization | None] = relationship(
        "Organization",
        back_populates="papers",
    )
    uploader: Mapped[User | None] = relationship("User", back_populates="uploaded_papers")
    chunks: Mapped[list[Chunk]] = relationship(
        "Chunk",
        back_populates="paper",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        CheckConstraint("visibility IN ('normal', 'sensitive')", name="ck_papers_visibility"),
        CheckConstraint(
            "status IN ('pending', 'processing', 'ready', 'failed')",
            name="ck_papers_status",
        ),
    )


class Chunk(Base):
    __tablename__ = "chunks"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    paper_id: Mapped[UUID] = mapped_column(
        ForeignKey("papers.id", ondelete="CASCADE"),
        index=True,
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    token_count: Mapped[int] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Denormalized from papers.org_id so tenant filtering does not require a
    # second join on the retrieval hot path.
    org_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
    )

    embedding: Mapped[list[float]] = mapped_column(Vector(settings.embedding_dim))

    # Generated column kept in sync by Postgres so we never write stale tsvectors.
    content_tsv: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', content)", persisted=True),
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )

    paper: Mapped[Paper] = relationship("Paper", back_populates="chunks")

    __table_args__ = (
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index(
            "ix_chunks_content_tsv",
            "content_tsv",
            postgresql_using="gin",
        ),
        # Leading column is org_id, so this also serves org-only lookups.
        Index("ix_chunks_org_id_paper_id", "org_id", "paper_id"),
    )


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # Nullable only for runs recorded before 0005, which predate tenant scoping.
    # The read routes exclude NULL rather than surfacing a run to every admin.
    org_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        index=True,
        nullable=True,
    )
    git_sha: Mapped[str | None] = mapped_column(String(40), nullable=True)
    config_json: Mapped[str] = mapped_column(Text)
    metrics_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
