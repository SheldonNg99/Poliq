"""relax the arXiv-only papers columns to nullable for customer uploads

Revision ID: 0004_upload_papers_nullable
Revises: 0003_arxiv_id_nullable
Create Date: 2026-09-27 00:00:00

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_upload_papers_nullable"
down_revision: str | None = "0003_arxiv_id_nullable"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (column, existing type) for every field an uploaded document cannot supply.
# papers.arxiv_id is not listed: 0003_arxiv_id_nullable already relaxed it.
_NULLABLE_COLUMNS: tuple[tuple[str, sa.types.TypeEngine], ...] = (
    ("authors", sa.Text()),
    ("abstract", sa.Text()),
    ("primary_category", sa.String(32)),
    ("published_at", sa.DateTime(timezone=True)),
    ("pdf_url", sa.Text()),
)


def upgrade() -> None:
    # A customer upload has no arXiv metadata, so these columns must accept NULL.
    # papers.title stays NOT NULL: an upload derives its title from the filename.
    for name, col_type in _NULLABLE_COLUMNS:
        op.alter_column("papers", name, existing_type=col_type, nullable=True)


def downgrade() -> None:
    # Backfilling is not attempted. Restoring NOT NULL fails loudly on any upload
    # row, which is the correct outcome -- silently synthesizing arXiv metadata for
    # a customer document would be worse than refusing the downgrade. Delete
    # uploaded documents first if this must be applied to a populated database.
    for name, col_type in _NULLABLE_COLUMNS:
        op.alter_column("papers", name, existing_type=col_type, nullable=False)
