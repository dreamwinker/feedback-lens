from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, func, select

from feedback_lens.ingest.parse import digest
from feedback_lens.storage.schema import assignments, items, origins, reviews

from .compare import catalog, label_for


class AnalysisScope(BaseModel):
    model_config = ConfigDict(extra="forbid")
    snapshot_id: int = Field(gt=0)
    mode: Literal["all", "single", "pair"] = "all"
    versions: list[str] = []
    start: date | None = None
    end: date | None = None
    platform: str = ""
    label_version: str | None = None
    stars: list[int] = []  # 0 只表示 NULL
    release: str | None = None
    view: Literal["prediction", "human", "merged"] = "merged"
    topic: str = ""
    intent: str = ""
    flag: str = ""

    @model_validator(mode="after")
    def valid(self):
        if self.end == date.max or (self.start and self.end and self.start > self.end):
            raise ValueError("无效日期")
        if len(self.versions) != {"all": 0, "single": 1, "pair": 2}[self.mode] or len(
            set(self.versions)
        ) != len(self.versions):
            raise ValueError("请检查版本数与顺序")
        if not set(self.stars) <= set(range(6)):
            raise ValueError("无效星级")
        implied = {"高星投诉": "投诉", "低星表扬": "表扬", "无星投诉": "投诉"}.get(self.flag)
        if implied and self.intent and implied != self.intent:
            raise ValueError("特殊评论与所选意图冲突")
        self.stars = sorted(set(self.stars))
        return self


def base(c, s, excluded=()):
    snap = next((r for r in catalog(c) if r["id"] == s.snapshot_id), None)
    if (
        not snap
        or not set(s.versions) <= set(snap["versions"])
        or s.platform
        and s.platform not in snap["platforms"]
    ):
        raise ValueError("范围不属于当前快照")
    label = label_for(c, s)
    r = reviews.c
    qry = (
        select(reviews, assignments.c.main_issue, origins.c.manifest)
        .join_from(reviews, items, items.c.revision_id == r.id)
        .outerjoin(origins, origins.c.batch_id == r.batch_id)
        .outerjoin(
            assignments,
            and_(assignments.c.revision_id == r.id, assignments.c.label_version == label),
        )
        .where(items.c.snapshot_id == s.snapshot_id)
    )
    if s.start:
        qry = qry.where(r.posted_at >= s.start)
    if s.end:
        qry = qry.where(r.posted_at < s.end + timedelta(days=1))
    if s.platform:
        qry = qry.where(r.platform == s.platform)
    if excluded:
        qry = qry.where(r.id.not_in(sorted(set(excluded))))
    return qry, snap, label


def pct(n, d):
    return round(100 * n / d, 2) if d else None


def read(c, s, page=1, excluded=(), size=20, *, legacy=False):
    qry, snap, label = base(c, s, excluded)
    source = qry.subquery()
    unknown = c.scalar(select(func.count()).select_from(source).where(source.c.version.is_(None)))
    if s.versions:
        qry = qry.where(reviews.c.version.in_(s.versions))
    a = qry.subquery().c
    counts = list(
        c.execute(select(a.version, a.rating, func.count()).group_by(a.version, a.rating))
    )
    groups = []
    for v in s.versions or [None]:
        bins = [
            sum(n for version, star, n in counts if (not v or v == version) and (star or 0) == i)
            for i in range(6)
        ]
        rated = sum(bins[1:])
        low = sum(bins[1:3])
        total = sum(bins)
        score = sum(i * n for i, n in enumerate(bins))
        hit = sum(bins[i] for i in (s.stars or range(1, 6)))
        groups.append(
            {
                "version": v or "全部",
                "bins": bins,
                "total": total,
                "rated": rated,
                "missing": bins[0],
                "low": low,
                "high": sum(bins[4:]),
                "score": score,
                "mean": round(score / rated, 2) if rated else None,
                "low_rate": pct(low, rated),
                "shares": [pct(n, rated if i else total) for i, n in enumerate(bins)],
                "hit": hit,
                "share": pct(hit, total if 0 in s.stars else rated),
            }
        )

    def change(key, den):
        if len(groups) == 2 and all(x[den] for x in groups):
            from fractions import Fraction

            a, b = groups
            return round(float(100 * (Fraction(b[key], b[den]) - Fraction(a[key], a[den]))), 2)

    info = {
        "kind": "ratings.v1",
        "scope": s.model_dump(mode="json"),
        "app": snap["app"],
        "channel": snap["channel"],
        "label": label,
        "excluded": sorted(set(excluded)),
    }
    result = dict(
        **info,
        hash=digest(info),
        unknown=unknown,
        groups=groups,
        delta=change("low", "rated"),
        share_delta=change("hit", "total" if 0 in s.stars else "rated"),
    )
    issues = {}
    for version, issue, n in c.execute(
        select(a.version, a.main_issue, func.count())
        .where(a.rating.in_([1, 2]))
        .group_by(a.version, a.main_issue)
    ):
        issues.setdefault(issue or "未分类", [0] * len(groups))[
            s.versions.index(version) if s.versions else 0
        ] += n
    result["issues"] = issues
    if s.stars:
        qry = qry.where(func.coalesce(reviews.c.rating, 0).in_(s.stars))
    if s.release:
        from feedback_lens.semantics import project

        summary, details, ids = project(c, s, qry, legacy=legacy)
        result["semantic"] = summary
        qry = qry.where(reviews.c.id.in_(ids))
    elif s.topic or s.intent or s.flag:
        raise ValueError("请先选择语义版本")
    result["count"] = c.scalar(select(func.count()).select_from(qry.subquery()))
    rows = []
    for row in c.execute(
        qry.order_by(reviews.c.posted_at.desc(), reviews.c.id).limit(size).offset((page - 1) * size)
    ).mappings():
        row = dict(row)
        row.pop("fingerprint")
        if s.release:
            row["analysis"] = details[row["id"]]
        rows.append(row)
    return dict(**result, page=page, rows=rows)
