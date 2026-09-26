"""add organizations, users, and tenant columns to papers/chunks

Revision ID: 0002_saas
Revises: 0001_initial
Create Date: 2026-09-27 00:00:00

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_saas"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("slug", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("email", sa.String(320), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=True),
        sa.Column("role", sa.String(16), nullable=False, server_default="member"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('admin', 'member')", name="ck_users_role"),
    )
    op.create_index("ix_users_org_id", "users", ["org_id"])

    # papers: additive only. org_id/uploaded_by stay nullable so pre-existing
    # arXiv rows survive; a later migration can backfill and tighten to NOT NULL.
    op.add_column(
        "papers",
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.add_column(
        "papers",
        sa.Column(
            "uploaded_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.add_column("papers", sa.Column("filename", sa.Text(), nullable=True))
    op.add_column("papers", sa.Column("mime_type", sa.String(255), nullable=True))
    op.add_column("papers", sa.Column("storage_key", sa.Text(), nullable=True))
    op.add_column(
        "papers",
        sa.Column("visibility", sa.String(16), nullable=False, server_default="normal"),
    )
    op.add_column(
        "papers",
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
    )
    op.create_check_constraint(
        "ck_papers_visibility",
        "papers",
        "visibility IN ('normal', 'sensitive')",
    )
    op.create_check_constraint(
        "ck_papers_status",
        "papers",
        "status IN ('pending', 'processing', 'ready', 'failed')",
    )
    op.create_index("ix_papers_org_id", "papers", ["org_id"])

    # chunks: composite index also serves org_id-only lookups (leading column).
    op.add_column(
        "chunks",
        sa.Column(
            "org_id",
            sa.Uuid(),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_chunks_org_id_paper_id", "chunks", ["org_id", "paper_id"])


def downgrade() -> None:
    op.drop_index("ix_chunks_org_id_paper_id", table_name="chunks")
    op.drop_column("chunks", "org_id")

    op.drop_index("ix_papers_org_id", table_name="papers")
    op.drop_constraint("ck_papers_status", "papers", type_="check")
    op.drop_constraint("ck_papers_visibility", "papers", type_="check")
    op.drop_column("papers", "status")
    op.drop_column("papers", "visibility")
    op.drop_column("papers", "storage_key")
    op.drop_column("papers", "mime_type")
    op.drop_column("papers", "filename")
    op.drop_column("papers", "uploaded_by")
    op.drop_column("papers", "org_id")

    op.drop_index("ix_users_org_id", table_name="users")
    op.drop_table("users")

    op.drop_table("organizations")
