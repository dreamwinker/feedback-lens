"""local_reviews

Revision ID: e5b079d0d334
Revises: 25672bbf24ce
Create Date: 2026-12-18 17:39:14.923408

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e5b079d0d334"
down_revision: str | Sequence[str] | None = "25672bbf24ce"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "report_jobs",
        sa.Column("task_id", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("token", sa.String(length=32), nullable=True),
        sa.Column("lease_until", sa.DateTime(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("updated_utc", sa.DateTime(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(status='running' AND token IS NOT NULL AND lease_until IS NOT NULL) OR (status!='running' AND token IS NULL AND lease_until IS NULL)"
        ),
        sa.CheckConstraint("status IN ('queued','running','completed','failed','cancelled')"),
        sa.ForeignKeyConstraint(
            ["task_id"],
            ["report_tasks.id"],
        ),
        sa.PrimaryKeyConstraint("task_id"),
    )
    op.create_table(
        "drafts",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("report_id", sa.String(length=32), nullable=False),
        sa.Column("issue", sa.String(length=80), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("updated_utc", sa.DateTime(), nullable=False),
        sa.CheckConstraint("status IN ('pending','approved','rejected','linked')"),
        sa.CheckConstraint("version >= 1"),
        sa.ForeignKeyConstraint(
            ["report_id"],
            ["reports.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "tickets",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("draft_id", sa.String(length=32), nullable=False),
        sa.Column("app", sa.String(length=80), nullable=False),
        sa.Column("created_utc", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["app"],
            ["apps.id"],
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"],
            ["drafts.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("draft_id"),
    )
    op.create_table(
        "draft_decisions",
        sa.Column("operation_key", sa.String(length=80), nullable=False),
        sa.Column("draft_id", sa.String(length=32), nullable=False),
        sa.Column("summary", sa.String(length=64), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("ticket_id", sa.String(length=32), nullable=True),
        sa.Column("receipt", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "(decision='rejected' AND ticket_id IS NULL) OR (decision IN ('approved','linked') AND ticket_id IS NOT NULL)"
        ),
        sa.ForeignKeyConstraint(
            ["draft_id"],
            ["drafts.id"],
        ),
        sa.ForeignKeyConstraint(
            ["ticket_id"],
            ["tickets.id"],
        ),
        sa.PrimaryKeyConstraint("operation_key"),
        sa.UniqueConstraint("draft_id"),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("draft_decisions")
    op.drop_table("tickets")
    op.drop_table("drafts")
    op.drop_table("report_jobs")
