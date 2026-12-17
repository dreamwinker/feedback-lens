"""One immutable source scope per review. Published IDs double as label versions."""
import sqlalchemy as sa
from alembic import op

revision = "4b05a3cd4e01"
down_revision = "d00dcae71aee"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "topic_analyses",
        sa.Column("id", sa.String(40), primary_key=True),
        sa.Column("snapshot_id", sa.Integer, sa.ForeignKey("snapshots.id"), nullable=False),
        sa.Column("scope", sa.JSON, nullable=False),
        sa.Column("source_label", sa.String(40), nullable=False),
        sa.Column("method", sa.String(20), nullable=False),
        sa.Column("created_utc", sa.DateTime, nullable=False),
        sa.Column("proposal", sa.JSON, nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decision", sa.JSON),
        sa.CheckConstraint("status IN ('pending','published','rejected')"),
    )


def downgrade():
    op.drop_table("topic_analyses")
