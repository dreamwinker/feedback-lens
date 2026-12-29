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

search_results = Table(
    "search_results",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("snapshot_id", ForeignKey("snapshots.id"), nullable=False),
    Column("payload", JSON, nullable=False),
    Column("created_utc", DateTime, nullable=False),
)
report_tasks = Table(
    "report_tasks",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("snapshot_id", ForeignKey("snapshots.id"), nullable=False),
    Column("run_id", ForeignKey("runs.id")),
    Column("inputs", JSON, nullable=False),
    Column("status", String(16), nullable=False),
    Column("created_utc", DateTime, nullable=False),
    CheckConstraint("status IN ('queued','completed')"),
)
reports = Table(
    "reports",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("task_id", ForeignKey("report_tasks.id"), unique=True, nullable=False),
    Column("data", JSON, nullable=False),
    Column("markdown", Text, nullable=False),
)
report_evidence = Table(
    "report_evidence",
    metadata,
    Column("report_id", ForeignKey("reports.id"), primary_key=True),
    Column("position", Integer, primary_key=True),
    Column("search_id", ForeignKey("search_results.id"), nullable=False),
    Column("revision_id", ForeignKey("review_revisions.id"), nullable=False),
    Column("detail", JSON, nullable=False),
    UniqueConstraint("report_id", "search_id", "revision_id"),
)

drafts = Table(
    "drafts",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("report_id", ForeignKey("reports.id"), nullable=False),
    Column("issue", String(80), nullable=False),
    Column("content", JSON, nullable=False),
    Column("version", Integer, nullable=False),
    Column("status", String(16), nullable=False),
    Column("updated_utc", DateTime, nullable=False),
    CheckConstraint("version >= 1"),
    CheckConstraint("status IN ('pending','approved','rejected','linked')"),
)
tickets = Table(
    "tickets",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("draft_id", ForeignKey("drafts.id"), unique=True, nullable=False),
    Column("app", ForeignKey("apps.id"), nullable=False),
    Column("created_utc", DateTime, nullable=False),
)
decisions = Table(
    "draft_decisions",
    metadata,
    Column("operation_key", String(80), primary_key=True),
    Column("draft_id", ForeignKey("drafts.id"), unique=True, nullable=False),
    Column("summary", String(64), nullable=False),
    Column("decision", String(16), nullable=False),
    Column("ticket_id", ForeignKey("tickets.id")),
    Column("receipt", JSON, nullable=False),
    CheckConstraint(
        "(decision='rejected' AND ticket_id IS NULL) OR (decision IN ('approved','linked') AND ticket_id IS NOT NULL)"
    ),
)

# 仅异步任务有执行记录。旧 report_tasks 保留原有的报告生成标志。
jobs = Table(
    "report_jobs",
    metadata,
    Column("task_id", ForeignKey("report_tasks.id"), primary_key=True),
    Column("status", String(16), nullable=False),
    Column("token", String(32)),
    Column("lease_until", DateTime),
    Column("attempts", Integer, nullable=False),
    Column("updated_utc", DateTime, nullable=False),
    Column("error", Text),
    CheckConstraint("status IN ('queued','running','completed','failed','cancelled')"),
    CheckConstraint(
        "(status='running' AND token IS NOT NULL AND lease_until IS NOT NULL) OR (status!='running' AND token IS NULL AND lease_until IS NULL)"
    ),
)

# 批次的来源声明不会随着快照继承而改变。
origins = Table(
    "revision_sources",
    metadata,
    Column("batch_id", ForeignKey("import_batches.id"), primary_key=True),
    Column("manifest", JSON, nullable=False),
)
artifacts = Table(
    "analysis_records",
    metadata,
    Column("id", String(32), primary_key=True),
    Column("snapshot_id", ForeignKey("snapshots.id"), nullable=False),
    Column("kind", String(30), nullable=False),
    Column("created", DateTime, nullable=False),
    Column("body", JSON, nullable=False),
)
tasks = Table(
    "semantic_work",
    metadata,
    Column("run_id", ForeignKey("analysis_records.id"), primary_key=True),
    Column("revision_id", ForeignKey("review_revisions.id"), primary_key=True),
    Column("state", String(20), nullable=False),
    Column("token", String(32)),
    Column("until", DateTime),
    Column("attempt", Integer, nullable=False),
    Column("errors", JSON, nullable=False),
    Column("result", JSON),
)
actions = Table(
    "analysis_actions",
    metadata,
    Column("owner", ForeignKey("analysis_records.id"), primary_key=True),
    Column("seq", Integer, primary_key=True),
    Column("key", String(80), nullable=False),
    Column("body", JSON, nullable=False),
    Column("created", DateTime, nullable=False),
    UniqueConstraint("owner", "key"),
)

report_requests = Table(
    "report_requests",
    metadata,
    Column("operation_key", String(80), primary_key=True),
    Column("task_id", ForeignKey("report_tasks.id"), nullable=False, unique=True),
    Column("run_id", ForeignKey("runs.id"), nullable=False, unique=True),
    Column("session_id", ForeignKey("sessions.id"), nullable=False),
    Column("summary", String(64), nullable=False),
    Column("mode", String(8), nullable=False),
    Column("state", String(16), nullable=False),
    Column("error", Text),
    CheckConstraint("mode IN ('sync','async')"),
    CheckConstraint("state IN ('queued','failed','completed','cancelled')"),
)

ticket_targets = Table(
    "ticket_targets",
    metadata,
    Column("report_id", ForeignKey("reports.id"), primary_key=True),
    Column("topic_id", String(64), primary_key=True),
    Column("ticket_id", ForeignKey("tickets.id"), nullable=False),
)
