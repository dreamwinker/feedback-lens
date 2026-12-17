"""使用 SQLAlchemy Core。每个快照只属于一个应用和渠道。"""

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()
apps = Table("apps", metadata, Column("id", String(80), primary_key=True))
releases = Table(
    "releases",
    metadata,
    Column("app", ForeignKey("apps.id"), primary_key=True),
    Column("version", String(80), primary_key=True),
    Column("position", Integer, nullable=False),
    Column("published_at", DateTime),
)
batches = Table(
    "import_batches",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("app", ForeignKey("apps.id"), nullable=False),
    Column("channel", String(80), nullable=False),
    Column("digest", String(64), nullable=False),
    Column("created_utc", DateTime, nullable=False),
    UniqueConstraint("app", "channel", "digest"),
)
reviews = Table(
    "review_revisions",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("batch_id", ForeignKey("import_batches.id"), nullable=False),
    Column("external_id", String(120), nullable=False),
    Column("fingerprint", String(64), nullable=False),
    Column("version", String(80)),
    Column("posted_at", DateTime, nullable=False),
    Column("platform", String(80)),
    Column("rating", Integer),
    Column("language", String(80)),
    Column("text", Text, nullable=False),
    UniqueConstraint("batch_id", "external_id"),
    CheckConstraint("rating IS NULL OR rating BETWEEN 1 AND 5"),
)
snapshots = Table(
    "snapshots",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("batch_id", ForeignKey("import_batches.id"), nullable=False, unique=True),
    Column("label_version", String(40), nullable=False),
)
items = Table(
    "snapshot_items",
    metadata,
    Column("snapshot_id", ForeignKey("snapshots.id"), primary_key=True),
    Column("external_id", String(120), primary_key=True),
    Column("revision_id", ForeignKey("review_revisions.id"), nullable=False),
    UniqueConstraint("snapshot_id", "revision_id"),
)
assignments = Table(
    "assignments",
    metadata,
    Column("revision_id", ForeignKey("review_revisions.id"), primary_key=True),
    Column("label_version", String(40), primary_key=True),
    Column("main_issue", String(80), nullable=False),
    Column("tags", Text, nullable=False),
)
Index("ix_scope", batches.c.app, batches.c.channel, batches.c.id)

sessions = Table(
    "sessions",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("last_run_id", String(32)),
    Column("plan", JSON),
)
runs = Table(
    "runs",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("session_id", ForeignKey("sessions.id"), nullable=False, index=True),
    Column("parent_id", String(32)),
    Column("created_utc", DateTime, nullable=False),
    Column("status", String(24), nullable=False),
    Column("question", Text, nullable=False),
    Column("result", JSON),
)
tool_calls = Table(
    "tool_calls",
    metadata,
    Column("run_id", ForeignKey("runs.id"), primary_key=True),
    Column("step", Integer, primary_key=True),
    Column("name", String(40), nullable=False),
    Column("elapsed_ms", Integer, nullable=False),
    Column("summary", JSON, nullable=False),
)

analyses = Table(
    "topic_analyses",
    metadata,
    Column("id", String(40), primary_key=True),
    Column("snapshot_id", ForeignKey("snapshots.id"), nullable=False),
    Column("scope", JSON, nullable=False),
    Column("source_label", String(40), nullable=False),
    Column("method", String(20), nullable=False),
    Column("created_utc", DateTime, nullable=False),
    Column("proposal", JSON, nullable=False),
    Column("status", String(16), nullable=False),
    Column("decision", JSON),
    CheckConstraint("status IN ('pending','published','rejected')"),
)
