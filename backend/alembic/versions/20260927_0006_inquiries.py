"""add inquiries (persistent chat/inquiry history)

Revision ID: 0006_inquiries
Revises: 0005_org_members_invites
Create Date: 2026-09-27 00:00:00

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006_inquiries"
down_revision: str | None = "0005_org_members_invites"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "inquiries",
        sa.Column("id", sa.Uuid(), nullable=False),
        # NOT NULL, unlike eval_runs.org_id: a row with no tenant can never be
        # listed safely, and the nullable column there forced every read to
        # exclude NULL just to stay correct.
        sa.Column("org_id", sa.Uuid(), nullable=False),
        # SET NULL, not CASCADE: an org keeps its record of what was asked even
        # after the person who asked it no longer exists.
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("query", sa.Text(), nullable=False),
        sa.Column("top_k", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), server_default="complete", nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        # JSON in Text, matching eval_runs' config_json/metrics_json: this is a
        # per-request audit record that is read back whole and never joined.
        sa.Column("sources_json", sa.Text(), nullable=True),
        sa.Column("citations_json", sa.Text(), nullable=True),
        sa.Column("grounding_json", sa.Text(), nullable=True),
        sa.Column("model", sa.String(64), nullable=True),
        sa.Column("latency_ms", sa.Float(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('complete', 'failed')",
            name="ck_inquiries_status",
        ),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_inquiries_org_id", "inquiries", ["org_id"])
    op.create_index("ix_inquiries_user_id", "inquiries", ["user_id"])
    # Serves the only read this table has: newest-first, scoped to one org.
    op.create_index(
        "ix_inquiries_org_id_created_at",
        "inquiries",
        ["org_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_inquiries_org_id_created_at", table_name="inquiries")
    op.drop_index("ix_inquiries_user_id", table_name="inquiries")
    op.drop_index("ix_inquiries_org_id", table_name="inquiries")
    op.drop_table("inquiries")
