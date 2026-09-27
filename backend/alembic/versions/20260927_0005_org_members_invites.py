"""add org_members, invitations, and org scoping for eval_runs

Revision ID: 0005_org_members_invites
Revises: 0004_upload_papers_nullable
Create Date: 2026-09-27 00:00:00

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_org_members_invites"
down_revision: str | None = "0004_upload_papers_nullable"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Exported so the backfill can be exercised directly by a test against a database
# seeded the way pre-0005 databases look. Kept as SQL rather than an inline string
# in upgrade() so there is exactly one copy of it.
BACKFILL_ORG_MEMBERS_SQL = """
INSERT INTO org_members (id, org_id, user_id, role, created_at)
SELECT gen_random_uuid(), u.org_id, u.id, u.role, u.created_at
FROM users AS u
WHERE u.org_id IS NOT NULL
ON CONFLICT (org_id, user_id) DO NOTHING
"""


def _create_org_members() -> None:
    op.create_table(
        "org_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(16), server_default="member", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('admin', 'member')", name="ck_org_members_role"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "user_id", name="uq_org_members_org_user"),
    )
    op.create_index("ix_org_members_org_id", "org_members", ["org_id"])
    op.create_index("ix_org_members_user_id", "org_members", ["user_id"])


def _create_invitations() -> None:
    op.create_table(
        "invitations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("org_id", sa.Uuid(), nullable=False),
        sa.Column("invited_by", sa.Uuid(), nullable=False),
        sa.Column("invited_email", sa.String(320), nullable=False),
        # Only the digest is stored; the raw token is returned once, at creation.
        sa.Column("token_hash", sa.Text(), nullable=False),
        sa.Column("role", sa.String(16), server_default="member", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('admin', 'member')", name="ck_invitations_role"),
        sa.ForeignKeyConstraint(["invited_by"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash", name="uq_invitations_token_hash"),
    )
    op.create_index("ix_invitations_org_id", "invitations", ["org_id"])


def upgrade() -> None:
    _create_org_members()
    # Every pre-0005 user belonged to exactly their users.org_id, so that column
    # is the authoritative record of the single membership that already exists.
    # Copying it preserves current authorization without a backout window.
    op.execute(BACKFILL_ORG_MEMBERS_SQL)
    _create_invitations()

    # Nullable: eval runs recorded before this revision have no org, and there is
    # no honest tenant to attribute them to. The routes exclude NULL orgs rather
    # than guessing, so legacy rows become invisible instead of leaking.
    op.add_column("eval_runs", sa.Column("org_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "eval_runs_org_id_fkey",
        "eval_runs",
        "organizations",
        ["org_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_eval_runs_org_id", "eval_runs", ["org_id"])


def downgrade() -> None:
    op.drop_index("ix_eval_runs_org_id", table_name="eval_runs")
    op.drop_constraint("eval_runs_org_id_fkey", "eval_runs", type_="foreignkey")
    op.drop_column("eval_runs", "org_id")
    op.drop_index("ix_invitations_org_id", table_name="invitations")
    op.drop_table("invitations")
    op.drop_index("ix_org_members_user_id", table_name="org_members")
    op.drop_index("ix_org_members_org_id", table_name="org_members")
    op.drop_table("org_members")
