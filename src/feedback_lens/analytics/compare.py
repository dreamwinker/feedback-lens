from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta
from fractions import Fraction

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, case, func, or_, select

from feedback_lens.ingest.parse import SHANGHAI, digest, require_no_contact
from feedback_lens.storage.schema import (
    analyses,
    assignments,
    batches,
    items,
    releases,
    reviews,
    snapshots,
)


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    snapshot_id: int = Field(gt=0)
    base: str = Field(min_length=1, max_length=80)
    target: str = Field(min_length=1, max_length=80)
    start: date
    end: date
    platform: str = Field(default="", max_length=80)
    label_version: str | None = Field(
        default=None, min_length=1, max_length=40, exclude_if=lambda v: v is None
    )

    @model_validator(mode="after")
    def validate_pair(self):
        if self.base == self.target:
            raise ValueError("请选择两个不同版本")
        if self.end < self.start or self.end == date.max:
            raise ValueError("日期范围无效")
        return self

    @property
    def versions(self):
        return self.base, self.target


def catalog(conn):
    # 应用和渠道由快照唯一确定。未知发布时间时只能手动选择对比顺序。
    result = []
    query = (
        select(snapshots.c.id, snapshots.c.label_version, batches)
        .join(batches)
        .order_by(snapshots.c.id.desc())
    )
    for snap in conn.execute(query):
        rows = conn.execute(
            select(
                reviews.c.version,
                reviews.c.platform,
                func.min(reviews.c.posted_at),
                func.max(reviews.c.posted_at),
            )
            .join(items)
            .where(items.c.snapshot_id == snap[0])
            .group_by(reviews.c.version, reviews.c.platform)
        ).all()
        order = list(
            conn.scalars(
                select(releases.c.version)
                .where(releases.c.app == snap.app)
                .order_by(releases.c.position)
            )
        )
        versions = {r.version for r in rows if r.version}
        platforms = sorted({r.platform for r in rows if r.platform})
        result.append(
            {
                "id": snap[0],
                "app": snap.app,
                "channel": snap.channel,
                "label": snap.label_version,
                "versions": [v for v in order if v in versions] + sorted(versions - set(order)),
                "platforms": platforms,
                "ordered": versions.issubset(order),
                "start": min(r[2] for r in rows).date(),
                "end": max(r[3] for r in rows).date(),
                "cutoff": snap.created_utc.replace(tzinfo=UTC)
                .astimezone(SHANGHAI)
                .strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return result


def label_for(conn, scope):
    label = conn.scalar(
        select(snapshots.c.label_version).where(snapshots.c.id == scope.snapshot_id)
    )
    if not label:
        raise ValueError("找不到此快照")
    if scope.label_version is None or scope.label_version == label:
        return label
    published = conn.scalar(
        select(analyses.c.id).where(
            analyses.c.snapshot_id == scope.snapshot_id,
            analyses.c.status == "published",
            analyses.c.id == scope.label_version,
        )
    )
    if not published:
        raise ValueError("标签版本未发布或不属于当前快照")
    return published


def selected(conn, scope):
    """统计、原文和发现共用同一组过滤条件和标签版本。"""
    label = label_for(conn, scope)
    r = reviews.c
    available = set(
        conn.scalars(
            select(r.version)
            .join(items)
            .where(items.c.snapshot_id == scope.snapshot_id, r.version.is_not(None))
            .distinct()
        )
    )
    if not available.issuperset(scope.versions):
        choices = "、".join(sorted(available)) or "暂无已知版本"
        raise ValueError(f"版本不在当前快照中，可选版本为 {choices}")
    conditions = [
        items.c.snapshot_id == scope.snapshot_id,
        r.posted_at >= datetime.combine(scope.start, time.min),
        r.posted_at < datetime.combine(scope.end + timedelta(days=1), time.min),
        or_(r.version.in_(scope.versions), r.version.is_(None)),
    ]
    if scope.platform:
        found = conn.scalar(
            select(r.id)
            .join(items)
            .where(items.c.snapshot_id == scope.snapshot_id, r.platform == scope.platform)
            .limit(1)
        )
        if found is None:
            raise ValueError("该快照无此平台，无法筛选")
        conditions.append(r.platform == scope.platform)
    return (
        select(reviews, assignments.c.main_issue, assignments.c.tags)
        .join(items, items.c.revision_id == r.id)
        .outerjoin(
            assignments,
            and_(assignments.c.revision_id == r.id, assignments.c.label_version == label),
        )
        .where(*conditions)
        .subquery()
    )


def rate(n, d):
    return Fraction(100 * n, d) if d else None


def points(value):
    return None if value is None else round(float(value), 2)


def compare(conn, scope):
    s = selected(conn, scope).c
    groups = select(
        s.version,
        s.platform,
        s.main_issue,
        func.count().label("total"),
        func.count(s.rating).label("rated"),
        func.sum(case((s.rating.in_([1, 2]), 1), else_=0)).label("low"),
    ).group_by(s.version, s.platform, s.main_issue)
    totals = {v: Counter() for v in scope.versions}
    issues = {v: Counter() for v in scope.versions}
    platforms = defaultdict(lambda: defaultdict(Counter))
    unknown = 0
    for row in conn.execute(groups):
        if row.version is None:
            unknown += row.total
            continue
        total = totals[row.version]
        total.update(rated=row.rated, low=row.low, missing=row.total - row.rated)
        platforms[row.platform][row.version].update(rated=row.rated, low=row.low)
        if row.low:
            if not row.main_issue:
                raise ValueError("主问题标签缺失，停止展示统计")
            issues[row.version][row.main_issue] += row.low

    warnings = []
    results = []
    rates = []
    for v, t in totals.items():
        if sum(issues[v].values()) != t["low"]:
            raise ValueError("低分主问题数不一致")
        if t["rated"] < 30:
            reason = ""
            if not t["rated"]:
                reason = "全部缺评分，" if t["missing"] else "当前范围没有记录，请调整时间或平台，"
            warnings.append(f"{v} {reason}样本不足 30 条，不自动排序优先级")
        value = rate(t["low"], t["rated"])
        rates.append(value)
        results.append(
            {
                "version": v,
                "rated": t["rated"],
                "low": t["low"],
                "missing": t["missing"],
                "rate": points(value),
            }
        )
    delta = None if None in rates else rates[1] - rates[0]
    breakdown = []
    # 先累计未舍入的贡献。最后才转换成用于展示的小数。
    check = Fraction()
    changes = {}
    a, b = scope.versions
    for issue in sorted(issues[a].keys() | issues[b].keys()):
        counts = [issues[v][issue] for v in scope.versions]
        shares = [rate(issues[v][issue], totals[v]["rated"]) for v in scope.versions]
        change = None if delta is None else shares[1] - shares[0]
        if change is not None:
            changes[issue] = change
            check += change
        breakdown.append(
            {
                "issue": issue,
                "counts": counts,
                "shares": list(map(points, shares)),
                "delta": points(change),
            }
        )
    if delta is not None and check != delta:
        raise ValueError("贡献未闭合，停止展示统计")
    summary = None
    if all(t["rated"] >= 30 for t in totals.values()):
        breakdown.sort(key=lambda row: -abs(changes[row["issue"]]))
        if len(breakdown) > 1:
            first = breakdown[0]["issue"]
            summary = {
                "issue": first,
                "change": points(changes[first]),
                "rest": points(delta - changes[first]),
            }
    strata = []
    stable = len(platforms) > 1
    for platform, by_version in platforms.items():
        pair = [by_version[v] for v in scope.versions]
        values = [rate(t["low"], t["rated"]) for t in pair]
        stable = stable and None not in values and values[0] == values[1]
        strata.append(
            {
                "platform": platform or "平台缺失",
                "rates": list(map(points, values)),
                "rated": [t["rated"] for t in pair],
            }
        )
    if stable and delta:
        warnings.append("各平台低分率持平，整体变化来自平台构成差异，请核对样本权重")
    return {
        "query_id": digest(scope.model_dump())[:12],
        "groups": results,
        "delta": points(delta),
        "issues": breakdown,
        "summary": summary,
        "unknown": unknown,
        "warnings": warnings,
        "platforms": strata,
        "complete_week": scope.start.weekday() == 0 and (scope.end - scope.start).days == 6,
        "checked": delta is not None,
    }


def evidence(conn, scope, version="", issue="", page=1):
    require_no_contact(issue)
    version = version.strip()
    if version and version not in scope.versions:
        raise ValueError("版本超出对比范围")
    s = selected(conn, scope).c
    query = select(
        s.id,
        s.external_id,
        s.version,
        s.platform,
        s.rating,
        s.posted_at,
        s.text,
        s.main_issue,
        s.tags,
    ).where(s.version.in_(scope.versions), s.rating.in_([1, 2]))
    if version:
        query = query.where(s.version == version)
    if issue:
        query = query.where(s.main_issue == issue)
    total = conn.scalar(select(func.count()).select_from(query.subquery()))
    label_version = label_for(conn, scope)
    rows = conn.execute(
        query.order_by(s.posted_at.desc(), s.id.desc()).offset((page - 1) * 10).limit(10)
    )
    return {
        "total": total,
        "page": page,
        "evidence_filter_id": digest([scope.model_dump(), label_version, version, issue])[:20],
        "filter": {
            "snapshot_id": scope.snapshot_id,
            "label_version": label_version,
            "version": version,
            "issue": issue,
        },
        "rows": [dict(row) for row in rows.mappings()],
        "query_id": digest(scope.model_dump())[:12],
    }
