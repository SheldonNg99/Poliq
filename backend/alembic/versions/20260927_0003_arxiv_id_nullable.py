"""relax papers.arxiv_id to nullable and drop its global unique constraint

Revision ID: 0003_arxiv_id_nullable
Revises: 0002_saas
Create Date: 2026-09-27 00:00:00

"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_arxiv_id_nullable"
down_revision: str | None = "0002_saas"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINT = "papers_arxiv_id_key"


def upgrade() -> None:
    # Customer uploads have no arXiv identifier, so the column must accept NULL
    # and must not require global uniqueness across tenants.
    op.alter_column(
        "papers",
        "arxiv_id",
        existing_type=sa.String(64),
        nullable=True,
    )
    op.drop_constraint(_CONSTRAINT, "papers", type_="unique")
    # ix_papers_arxiv_id is intentionally kept: it is a plain (non-unique) btree
    # index, enforces nothing, and still serves the arXiv dedup lookup in
    # ingestion/pipeline.py. Dropping the unique constraint removes its own
    # backing index, resolving the pre-existing duplicate-index redundancy.


def downgrade() -> None:
    # Reversible only while no row carries a NULL arxiv_id. Restoring NOT NULL
    # is impossible for NULL rows without inventing identifiers, so this raises
    # rather than silently mutating data.
    op.create_unique_constraint(_CONSTRAINT, "papers", ["arxiv_id"])
    op.alter_column(
        "papers",
        "arxiv_id",
        existing_type=sa.String(64),
        nullable=False,
    )
