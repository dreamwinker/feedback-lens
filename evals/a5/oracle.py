"""独立 CSV 答案生成。只适用单次导入、无修订冲突、按行分配 ID 的隔离库。"""

import re
from collections import Counter
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path

from common import DATA, read, rows, save

labels = {r["external_id"]: r["primary"] for r in rows(Path("data/fixtures/labels-v1.csv"))}


def records(name):
    raw = rows(DATA / (name + ".csv"))
    assert len({r["external_id"] for r in raw}) == len(raw)
    return [
        dict(
            r, id=i, rating=int(r["rating"] or 0), main_issue=labels.get(r["external_id"], "未分类")
        )
        for i, r in enumerate(raw, 1)
    ]


def scope_for(name, code):
    old = name in ("subset", "trial")
    day = date(2026, 11, 2) if old else date(2026, 6, 1)
    a, b = ("3.1", "3.2") if old else ("4.7", "4.8")
    if "r" in code:
        a, b = b, a
    return {
        "snapshot_id": 1,
        "base": a,
        "target": b,
        "platform": {"A": "Android", "I": "iOS", "-": ""}[code[2]],
        "start": str(day + timedelta(days=int(code[0]) - 1)),
        "end": str(day + timedelta(days=int(code[1]) - 1)),
    }


def pct(n, d):
    return Fraction(100 * n, d) if d else None


def diff(x):
    return None if None in x else x[1] - x[0]


def num(x):
    return None if x is None else float(x)


def oracle(name, s, version="", topic=""):
    visible = [
        r
        for r in records(name)
        if s["start"] <= r["posted_at"][:10] <= s["end"] and s["platform"] in ("", r["platform"])
    ]
    pair = [s["base"], s["target"]]
    groups = []
    counters = []
    rates = []
    for v in pair:
        batch = [r for r in visible if r["version"] == v]
        n = sum(bool(r["rating"]) for r in batch)
        counts = Counter(r["main_issue"] for r in batch if r["rating"] in (1, 2))
        counters.append(counts)
        rates.append(pct(counts.total(), n))
        groups.append(
            {
                "version": v,
                "rated": n,
                "low": counts.total(),
                "missing": len(batch) - n,
                "rate": num(rates[-1]),
            }
        )
    issues = {}
    changes = {}
    for t in sorted(set().union(*counters)):
        values = [c[t] for c in counters]
        shares = [pct(x, g["rated"]) for x, g in zip(values, groups, strict=True)]
        changes[t] = diff(shares)
        issues[t] = {"counts": values, "shares": list(map(num, shares)), "delta": num(changes[t])}
    delta = diff(rates)
    small = any(g["rated"] < 30 for g in groups)
    summary = None
    if not small and len(issues) > 1:
        first = max(changes, key=lambda t: abs(changes[t]))
        summary = {
            "issue": first,
            "change": float(changes[first]),
            "rest": float(delta - changes[first]),
        }
    platforms = {}
    for p in sorted({r["platform"] for r in visible}):
        values = [
            [
                r["rating"]
                for r in visible
                if r["platform"] == p and r["version"] == v and r["rating"]
            ]
            for v in pair
        ]
        platforms[p] = {
            "rated": list(map(len, values)),
            "rates": [num(pct(sum(k <= 2 for k in x), len(x))) for x in values],
        }
    mix = bool(
        delta
        and len(platforms) > 1
        and all(None not in x["rates"] and len(set(x["rates"])) == 1 for x in platforms.values())
    )
    quotes = [
        r
        for r in visible
        if r["rating"] in (1, 2)
        and version in ("", r["version"])
        and topic in ("", r["main_issue"])
    ]
    ranked = sorted(quotes, key=lambda r: (r["posted_at"], r["id"]), reverse=True)
    return {
        "scope": s,
        "channel": records(name)[0]["channel"],
        "groups": groups,
        "issues": issues,
        "summary": summary,
        "delta": num(delta),
        "small": small,
        "mix": mix,
        "platforms": platforms,
        "version": version,
        "topic": topic,
        "total": len(quotes),
        "page": ranked[:10],
    }


def build(line):
    key, name, family, body = line.split(" ", 3)
    x = {"id": key, "data": name, "turns": []}
    y = {"id": key, "family": family, "turns": []}
    if body.startswith("@"):
        scope = scope_for(name, "17-")
        x.update(op=body[1:], scope=scope)
        gold = oracle(name, scope, "3.2", "播放卡顿")
        matches = [
            r
            for r in records(name)
            if r["rating"] in (1, 2) and r["version"] == "3.2" and r["main_issue"] == "播放卡顿"
        ]

        def overlap(r):
            return sum(w in r["text"] for w in ["播放", "放卡", "卡顿"])

        gold["search"] = sorted(filter(overlap, matches), key=overlap, reverse=True)[:5]
        assert gold["search"]
        y.update(op=x["op"], gold=gold)
    else:
        for i, t in enumerate(body.split("|")):
            code, q = t.split(":", 1)
            s = scope_for(name, code)
            inp = {"question": q}
            if not i and "n" not in code and key != "B09":
                inp["confirmed"] = s
            x["turns"].append(inp)
            option = code[3:]
            platform = next(
                (
                    p
                    for pattern, p in [
                        ("安卓|Android", "Android"),
                        ("苹果|iOS", "iOS"),
                        ("全平台", "all"),
                    ]
                    if re.search(pattern, q)
                ),
                "keep",
            )
            if option.startswith("!"):
                reason = option[1:]
                intent = "clarify"
                if key in ("B04", "B05", "B06", "B07", "B09", "M04"):
                    intent = "compare"
                if key == "B10":
                    intent = "evidence"
                if key == "X10":
                    intent = "cause"
                y["turns"].append(
                    {
                        "status": "needs_input",
                        "reason": reason,
                        "action": intent,
                        "platform": None if key in ("B04", "B05", "B06") else platform,
                    }
                )
                continue
            action = "compare"
            version = topic = ""
            if "e" in option:
                action = "explain"
            if option.startswith(("v", "c")):
                action = "cause" if option[0] == "c" else "evidence"
                version, _, topic = option[1:].partition("/")
            gold = oracle(name, s, version, topic)
            y["turns"].append(
                {
                    "status": "insufficient_data" if gold["delta"] is None else "completed",
                    "action": action,
                    "platform": platform,
                    "gold": gold,
                }
            )
    return x, y


if __name__ == "__main__":
    seen = set()
    for split, n in [("dev", 20), ("test", 60)]:
        entries = [build(l) for l in read(DATA / (split + ".txt")) if l]
        assert len(entries) == n
        for x, y in entries:
            assert y["family"] not in seen
            seen.add(y["family"])
        save(DATA / (split + ".json"), [x for x, y in entries])
        save(DATA / (split + "-gold.json"), [y for x, y in entries])
