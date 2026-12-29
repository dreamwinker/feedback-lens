"""A7.4 request identity and per-report ticket targets."""

from alembic import op
from sqlalchemy import CheckConstraint, Column, ForeignKey, String, Text

revision = "a74000000001"
down_revision = "d20ea54a5ef7"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "report_requests",
        Column("operation_key", String(80), primary_key=True),
        Column("task_id", String(32), ForeignKey("report_tasks.id"), nullable=False, unique=True),
        Column("run_id", String(32), ForeignKey("runs.id"), nullable=False, unique=True),
        Column("session_id", String(32), ForeignKey("sessions.id"), nullable=False),
        Column("summary", String(64), nullable=False),
        Column("mode", String(8), nullable=False),
        Column("state", String(16), nullable=False),
        Column("error", Text),
        CheckConstraint("mode IN ('sync','async')"),
        CheckConstraint("state IN ('queued','failed','completed','cancelled')"),
    )

    op.create_table(
        "ticket_targets",
        Column("report_id", String(32), ForeignKey("reports.id"), primary_key=True),
        Column("topic_id", String(64), primary_key=True),
        Column("ticket_id", String(32), ForeignKey("tickets.id"), nullable=False),
    )


def downgrade():
    op.drop_table("ticket_targets")
    op.drop_table("report_requests")
