import csv
from datetime import UTC, datetime
from functools import lru_cache

from sqlalchemy import insert, select, text

from feedback_lens.storage.db import DATA
from feedback_lens.storage.schema import (
    apps,
    assignments,
    batches,
    items,
    origins,
    releases,
    reviews,
    snapshots,
)

from .parse import digest, parse
from .source import Source

LABEL_VERSION = "fixed-v1"


@lru_cache(maxsize=1)
def fixed_labels():
    # 只有整条内容与样本一致才能使用预置标签。改文案后不能沿用旧答案。
    source = parse((DATA / "reviews.csv").read_bytes())
    with (DATA / "labels-v1.csv").open(encoding="utf-8") as f:
        return {
            source.rows[r["external_id"]][1]["fingerprint"]: (r["primary"], r["tags"])
            for r in csv.DictReader(f)
        }


def prepare(conn, content, mapping=None, source=None):
    p = parse(content, mapping)
    scope = (
        select(snapshots.c.id)
        .join(batches)
        .where(batches.c.app == p.app, batches.c.channel == p.channel)
    )
    p.head = conn.scalar(scope.order_by(snapshots.c.id.desc()).limit(1))
    p.replay = conn.scalar(scope.where(batches.c.digest == p.batch_hash))
    p.token = digest([p.head, p.batch_hash, digest(content.hex()), mapping])
    if source:
        manifest = Source.model_validate(source)
        if manifest.zone == "UTC" and p.non_utc:
            raise ValueError("UTC 来源须明确写出 Z 或 +00:00，不接受无偏移时刻")
        if p.imprecise and manifest.precision == "minute":
            raise ValueError("日期不能当作精确时刻，请按精度分批")
        p.token = digest([p.token, manifest.model_dump(mode="json")])
    existing = dict(
        conn.execute(
            select(items.c.external_id, reviews.c.fingerprint)
            .join(reviews)
            .where(items.c.snapshot_id == p.head)
        ).all()
    )
    for key, (line, row) in list(p.rows.items()):
        if p.replay or existing.get(key) == row["fingerprint"]:
            p.note(line, "重复", "已导入批次" if p.replay else "当前快照已有相同内容")
            del p.rows[key]
        elif key in existing:
            p.note(line, "修订", "同 ID 内容变化，保留旧修订")
        else:
            p.counts["新增"] += 1
    return p


class StalePreview(ValueError):
    pass


def confirm(engine, content, mapping=None, token=None, *, source=None):
    with engine.begin() as conn:
        # 在重新检查预览前串行化短写入，避免两个确认各自覆盖最新快照。
        if conn.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        else:
            conn.execute(text("SELECT pg_advisory_xact_lock(4311093)"))
        p = prepare(conn, content, mapping, source)
        if token is not None and token != p.token:
            raise StalePreview("文件、映射或快照有变化，请重新预览")
        manifest = Source.model_validate(source or {}).model_dump(mode="json")
        from sqlalchemy import inspect

        schema = conn.get_execution_options().get("schema_translate_map", {}).get(None)
        supported = inspect(conn).has_table(origins.name, schema=schema)
        if not supported and source:
            raise ValueError("请先迁移来源表")
        if p.head and supported:
            last = conn.scalar(
                select(origins.c.manifest)
                .join(snapshots, origins.c.batch_id == snapshots.c.batch_id)
                .where(snapshots.c.id == p.head)
            ) or Source().model_dump(mode="json")
            if any(last[k] != manifest[k] for k in ["name", "file_key"]):
                raise ValueError("来源或文件内键不同，请另建渠道")
        if manifest["complete"] and any(
            not manifest["start"] <= r["posted_at"].isoformat() < manifest["end"]
            for _, r in p.rows.values()
        ):
            raise ValueError("修订不在声明覆盖区间")
        if p.status == "empty":
            raise ValueError("无有效行，请修正文件后重新预览")
        if supported and p.status in ("replay", "unchanged"):
            prior = conn.scalar(
                select(origins.c.manifest)
                .join(snapshots, origins.c.batch_id == snapshots.c.batch_id)
                .where(snapshots.c.id == (p.replay or p.head))
            ) or Source().model_dump(mode="json")
            if manifest != prior:
                raise ValueError("同内容来源声明冲突，不能改写原批次，请另建渠道。")
        if p.status == "replay":
            return p.replay
        if p.status == "unchanged":
            return p.head
        sid = save(conn, p)
        if not supported:
            return sid
        batch = conn.scalar(select(snapshots.c.batch_id).where(snapshots.c.id == sid))
        conn.execute(insert(origins).values(batch_id=batch, manifest=manifest))
        return sid


def save(conn, p):
    if not conn.scalar(select(apps.c.id).where(apps.c.id == p.app)):
        conn.execute(insert(apps).values(id=p.app))
        if p.app == "learn":
            conn.execute(
                insert(releases),
                [{"app": p.app, "version": v, "position": i} for i, v in enumerate(["3.1", "3.2"])],
            )
    batch = conn.scalar(
        insert(batches)
        .values(
            app=p.app,
            channel=p.channel,
            digest=p.batch_hash,
            created_utc=datetime.now(UTC).replace(tzinfo=None),
        )
        .returning(batches.c.id)
    )
    snapshot = conn.scalar(
        insert(snapshots)
        .values(batch_id=batch, label_version=LABEL_VERSION)
        .returning(snapshots.c.id)
    )
    visible = dict(
        conn.execute(
            select(items.c.external_id, items.c.revision_id).where(items.c.snapshot_id == p.head)
        ).all()
    )
    new_rows = [dict(batch_id=batch, **row) for _, row in p.rows.values()]
    conn.execute(insert(reviews), new_rows)
    labels = []
    for rev in conn.execute(select(reviews).where(reviews.c.batch_id == batch)):
        visible[rev.external_id] = rev.id
        if rev.rating in (1, 2):
            issue, tags = fixed_labels().get(rev.fingerprint, ("未分类", ""))
            labels.append(
                {
                    "revision_id": rev.id,
                    "label_version": LABEL_VERSION,
                    "main_issue": issue,
                    "tags": tags,
                }
            )
    if labels:
        conn.execute(insert(assignments), labels)
    conn.execute(
        insert(items),
        [{"snapshot_id": snapshot, "external_id": k, "revision_id": v} for k, v in visible.items()],
    )
    return snapshot
