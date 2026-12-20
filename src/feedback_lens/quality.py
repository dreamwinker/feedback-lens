"""先在原快照检测，再投影到用户条件。候选组保留原始分母。"""

import math
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from fractions import Fraction
from statistics import median

from fastapi.encoders import jsonable_encoder

from .analytics.ratings import AnalysisScope, base, read
from .ingest.parse import digest
from .records import choices, history, load, store
from .topics.lexical import cosine

HOUR = timedelta(hours=1)


def norm(text):
    return re.sub(r"[\s，,。！？!?.]+", "", unicodedata.normalize("NFKC", text).lower())


def vectors(texts):
    grams = {
        t: Counter(t[i : i + n] for n in [2, 3, 4] for i in range(len(t) - n + 1))
        for t in set(texts)
    }
    df = Counter(x for g in grams.values() for x in g)
    for t, g in grams.items():
        weights = {
            x: (1 + math.log(v)) * (1 + math.log((1 + len(grams)) / (1 + df[x])))
            for x, v in g.items()
        }
        length = math.sqrt(sum(x * x for x in weights.values()))
        yield t, {x: v / length for x, v in weights.items()}


def detect(rows):
    buckets = defaultdict(list)
    for r in rows:
        buckets[r["version"], r["platform"]].append(r)
    groups = []
    for (version, platform), bucket in buckets.items():
        groups.extend(detect_bucket(bucket, version, platform))
    return groups


def detect_bucket(bucket, version, platform):
    groups = []
    docs = {r["id"]: norm(r["text"]) for r in bucket}
    vec = dict(vectors(docs.values()))
    sources = [r["manifest"] or {} for r in bucket]
    complete = all(m.get("complete") for m in sources)

    def covered(end):
        return complete and any(
            datetime.fromisoformat(m["start"]) <= end - HOUR
            and end < datetime.fromisoformat(m["end"])
            for m in sources
        )

    def window(end):
        return [r for r in bucket if end - HOUR < r["posted_at"] <= end]

    seen = set()

    def emit(part, rep, similarity, end, vol, hist, full):
        ids = sorted(r["id"] for r in part)
        key = (tuple(ids), full)
        if key in seen:
            return
        seen.add(key)
        stars = Counter(r["rating"] for r in part if r["rating"])
        n = sum(stars.values())
        extreme = max(stars[1], stars[5])
        strong = len(rep) >= 6 and not re.fullmatch(
            r"(系统)?(登录)?(报错|错误码?|提示)[a-z0-9]+", rep
        )
        skew = extreme / n >= 0.8 if n >= 5 else None
        surge = vol >= 3 * median(hist) if hist and median(hist) > 0 else None
        signals = []
        if not full:
            signals.append("时间精度或连续覆盖不足，仅同文提示")
        if not strong:
            signals.append("通用短句或统一报错")
        if surge is None:
            signals.append("四周历史不足或基线为零")
        if skew is None:
            signals.append("有评分不足五条")
        if len({r["text"] for r in part}) > 1:
            signals.append("存在不同表述，检查设备和复现步骤")
        groups.append(
            {
                "members": ids,
                "version": version,
                "platform": platform,
                "representative": rep,
                "minimum": round(similarity, 4),
                "end": end,
                "volume": vol,
                "history": hist,
                "stars": dict(stars),
                "extreme": extreme,
                "rated": n,
                "T": strong and full,
                "S": skew,
                "B": surge,
                "suspect": bool(full and strong and (skew or surge)),
                "notes": signals,
                "alternative": "请核对正常故障、统一报错或活动集中反馈",
            }
        )

    for end in sorted({r["posted_at"] for r in bucket}) if complete else []:
        if not covered(end):
            continue
        win = window(end)
        if len(win) < 5:
            continue
        prior = [end - timedelta(weeks=i) for i in range(1, 5)]
        hist = [len(window(t)) for t in prior] if all(covered(t) for t in prior) else []
        left = win
        while len(left) >= 5:

            def peers(t, left=left):
                scores = [
                    (r, 1.0 if docs[r["id"]] == t else cosine(vec[t], vec[docs[r["id"]]]))
                    for r in left
                ]
                return [(r, v) for r, v in scores if v >= 0.85]

            candidates = {t: peers(t) for t in sorted({docs[r["id"]] for r in left})}
            rep = min(
                candidates,
                key=lambda t: (-len(candidates[t]), -sum(v for _, v in candidates[t]), t),
            )
            hits = candidates[rep]
            if len(hits) < 5:
                break
            part = [r for r, _ in hits]
            emit(part, rep, min(v for _, v in hits), end, len(win), hist, True)
            left = [r for r in left if r not in part]
    by_text = defaultdict(list)
    for r in bucket:
        by_text[docs[r["id"]]].append(r)
    for text, part in by_text.items():
        if len(part) >= 5 and (not complete or any(not covered(r["posted_at"]) for r in part)):
            emit(part, text, 1, None, None, [], False)
    # 完整窗口决定暂排资格；前缀仅作为反证，不重复计入。
    kept = []
    for group in groups:

        def nested(a, b):
            return a["end"] and b["end"] and set(a["members"]) < set(b["members"])

        if any(nested(group, other) for other in groups):
            continue
        earlier = [
            {k: g[k] for k in ("end", "extreme", "rated", "suspect")}
            for g in groups
            if nested(g, group)
        ]
        if earlier:
            group["earlier_windows"] = earlier
        kept.append(group)
    return kept


def run(c, sid):
    from sqlalchemy import select

    from .storage.schema import artifacts, snapshots

    # 快照不可变。SQLite 写接口已 BEGIN IMMEDIATE，Postgres 锁住同一快照。
    if not c.scalar(select(snapshots.c.id).where(snapshots.c.id == sid).with_for_update()):
        raise ValueError("找不到快照")
    qry, _, _ = base(c, AnalysisScope(snapshot_id=sid))
    allowed = ["id", "text", "rating", "posted_at", "manifest", "version", "platform"]
    rows = [
        {k: r[k] for k in allowed}
        for r in c.execute(qry.order_by(qry.selected_columns.id)).mappings()
    ]
    version = "window.v1"
    signature = digest([sid, version, rows])
    # 兼容同一规则下旧批次。若旧实现曾生成多个，优先保留最近审核的那一份。
    previous = c.execute(
        select(artifacts)
        .where(artifacts.c.snapshot_id == sid, artifacts.c.kind == "quality")
        .order_by(artifacts.c.created.desc())
    ).all()
    matching = [
        r
        for r in previous
        if r.body.get("version") == version and r.body.get("signature", signature) == signature
    ]
    if matching:
        from datetime import datetime

        return max(
            matching,
            key=lambda r: max((h["created"] for h in history(c, r.id)), default=datetime.min),
        ).id
    return store(
        c, sid, "quality", {"version": version, "signature": signature, "groups": detect(rows)}
    )


def raw_compare(c, s, key, page=1, cutoff=None):
    record = load(c, key, "quality", s.snapshot_id)
    log = history(c, key)[:cutoff]
    latest = choices(log)
    sets = {
        "original": [],
        "scenario": sorted(
            {i for g in record.body["groups"] if g["suspect"] for i in g["members"]}
        ),
        "human": sorted(int(k) for k, v in latest.items() if v == "排除"),
    }
    return calculate(c, s, key, page, len(log), sets)


def visible_members(c, s, *, legacy=False):
    qry, _, _ = base(c, s)
    from .storage.schema import reviews

    if s.versions:
        qry = qry.where(reviews.c.version.in_(s.versions))
    if s.stars:
        from sqlalchemy import func

        qry = qry.where(func.coalesce(reviews.c.rating, 0).in_(s.stars))
    if s.release:
        from .semantics import project

        return set(project(c, s, qry, legacy=legacy)[2])
    return set(c.scalars(qry.with_only_columns(reviews.c.id)))


def project_result(c, s, result, *, legacy=False):
    matches = visible_members(c, s, legacy=legacy)
    for name, col in result["columns"].items():
        scoped = sorted(matches.intersection(result["sets"][name]))
        result["sets"][name] = col["excluded"] = scoped
        col["matched_removed"] = len(scoped)
    return result


def compare(c, s, key, page=1):
    return project_result(c, s, raw_compare(c, s, key, page))


def calculate(c, s, key, page, cutoff, sets, *, legacy=False):
    columns = {}
    for name, ids in sets.items():
        data = read(c, s, page, ids, legacy=legacy)
        groups = data["groups"]
        changes = []
        for issue, nums in data["issues"].items():
            shares = [
                Fraction(100 * n, g["rated"]) if g["rated"] else None
                for n, g in zip(nums, groups, strict=True)
            ]
            diff = (
                round(float(shares[1] - shares[0]), 2)
                if len(shares) == 2 and None not in shares
                else None
            )
            changes.append([issue, nums, diff])
        data["ranking"] = sorted(changes, key=lambda r: (-abs(r[2] or 0), -sum(r[1]), r[0]))
        data["removed"] = sum(g["total"] for g in columns.get("original", data)["groups"]) - sum(
            g["total"] for g in groups
        )
        columns[name] = data
    return {
        "owner": key,
        "cutoff": cutoff,
        "columns": columns,
        "sets": sets,
        "checksum": digest(jsonable_encoder(columns)),
    }


def freeze(c, s, key):
    result = compare(c, s, key)
    result["projection_version"] = 2
    result["scope"] = s.model_dump(mode="json")
    return store(c, s.snapshot_id, "comparison", result)
