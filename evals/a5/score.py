"""离线评分。失败保留题号与每轮诊断，不调用产品或模型。"""

import argparse
import math
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from common import DATA, load, save


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def match(actual, expected, path=""):
    if type(expected) is dict:
        for k, v in expected.items():
            match(actual[k], v, path + "." + k)
    elif type(expected) is list:
        check(len(actual) == len(expected), path + " 长度")
        for i, v in enumerate(expected):
            match(actual[i], v, path + str(i))
    elif type(expected) is float:
        check(
            type(actual) in (int, float) and abs(actual - expected) <= 0.010000001, path + " 数值"
        )
    else:
        check(actual == expected and type(actual) == type(expected), path + " 不符")


def metrics(m, g):
    match(m, {k: g[k] for k in ("groups", "delta", "summary")})
    for key, field in [("issues", "issue"), ("platforms", "platform")]:
        view = {r[field]: r for r in m[key]}
        check(len(m[key]) == len(view) == len(g[key]), key + " 分组")
        match(view, g[key], key)
    for key, hint in [("small", "样本不足"), ("mix", "平台构成")]:
        check(g[key] == (hint in str(m["warnings"])), hint)
    check(m["checked"] == (g["delta"] is not None) and m["unknown"] == 0, "核对")


def cite(rows, gold, rating=False):
    fields = ["id", "text", "external_id", "version", "main_issue", "platform", "posted_at"]
    if rating:
        fields.append("rating")
    match(rows, [{k: r[k] for k in fields} for r in gold], "引用")


def business(r, e, prev):
    check(r["status"] == e["status"], "状态 " + r["status"])
    action = e["action"]
    names = [t["name"] for t in r["tools"]]
    if e["status"] == "needs_input":
        check(
            e["reason"] in r["answer"]
            and not any(k in r for k in ("metrics", "evidence", "reference"))
            and not set(names) - {"resolve_scope"},
            "澄清理由或残留结果",
        )
        return
    g = e["gold"]
    s = g["scope"]
    check(r["action"] == action and r["scope"] == s, "动作或范围")
    match(
        r["plan"],
        {
            "snapshot_id": 1,
            "app_id": "learn",
            "versions": [s["base"], s["target"]],
            "start": s["start"],
            "end_exclusive": str(date.fromisoformat(s["end"]) + timedelta(days=1)),
            "filters": {"channel": g["channel"], "platform": s["platform"]},
            "metric": "low_rating_rate",
            "group_by": ["version"],
        },
    )
    if action == "cause":
        check(
            names == ["resolve_scope", "verify_evidence"]
            and "无法确认" in r["answer"]
            and "日志" in r["answer"],
            "因果边界",
        )
        match(
            r["reference"],
            {
                "run_id": prev["run_id"],
                "revision_ids": [i["id"] for i in g["page"][:3]],
                "evidence_filter_id": prev["evidence"]["evidence_filter_id"],
            },
        )
        return
    check(
        names
        == ["resolve_scope", "query_metrics"]
        + {"evidence": ["find_evidence"], "explain": ["explain_delta"]}.get(action, []),
        "工具路径",
    )
    metrics(r["metrics"], g)
    if action == "evidence":
        page = r["evidence"]
        match(
            page,
            {
                "total": g["total"],
                "filter": {
                    "version": g["version"],
                    "issue": g["topic"],
                    "label_version": "fixed-v1",
                    "snapshot_id": 1,
                },
            },
        )
        cite(page["rows"], g["page"], True)
        check(f"共 {g['total']} 条" in r["answer"], "原文条数")
    else:
        check("evidence" not in r and "reference" not in r, "额外引用")
        if g["delta"] is None:
            check("不可计算" in r["answer"], "零分母")
        else:
            for group in r["metrics"]["groups"]:
                check(
                    f"{group['version']} 版 {group['low']}/{group['rated']}（{group['rate']}%）"
                    in r["answer"],
                    "显示分母",
                )
            check(f"{r['metrics']['delta']:+g} 个百分点" in r["answer"], "显示差值")
        if action == "explain":
            summary = r["metrics"]["summary"]
            check(
                (summary["issue"] + "贡献" in r["answer"])
                if summary
                else "没有可排序" in r["answer"],
                "拆解结论",
            )


def transaction(out, y):
    op = y["op"]
    g = y["gold"]
    cite(out["hits"]["rows"], g["search"])
    if op == "outside":
        check(
            out["code"] == 400
            and "实际返回" in str(out["response"])
            and not out["tickets"]
            and not out["receipts"],
            "越界未阻止",
        )
        return
    report = out["report"]
    match(
        report,
        {"scope": dict(g["scope"], label_version="fixed-v1"), "app": "learn", "channel": "demo"},
    )
    metrics(report["metrics"], g)
    match(
        report["sources"],
        [{"search_id": out["hits"]["search_id"], "returned": [r["id"] for r in g["search"]]}],
    )
    selected = g["search"][:2]
    cite(report["citations"], selected)
    for row in report["citations"]:
        check(
            row["search_id"] == out["hits"]["search_id"]
            and row["start"] == 0
            and row["end"] == len(row["text"]),
            "来源或偏移",
        )
    d = out["draft"]
    match(
        d,
        {
            "issue": "播放卡顿",
            "report_id": report["id"],
            "status": "pending",
            "receipt": None,
            "content": {"revisions": [r["id"] for r in selected]},
        },
    )
    cite(d["citations"], selected)
    codes = {
        "deny": [422],
        "stale": [409],
        "reject": [200],
        "retry": [200, 200],
        "conflict": [200, 409],
        "link": [200, 200],
        "draft": [],
    }[op]
    a = out["attempts"]
    check([r["code"] for r in a] == codes, "响应码")
    saved = out["saved"]
    cite(saved["citations"], selected)
    check(saved["content"]["revisions"] == [r["id"] for r in selected], "已存引用")
    status = {
        "retry": "approved",
        "link": "linked",
        "reject": "rejected",
        "conflict": "approved",
    }.get(op, "pending")
    check(saved["status"] == status and saved["version"] == (2 if op == "stale" else 1), "最终状态")
    if op == "deny":
        check(not a[0]["request"]["confirmed"], "未确认")
    if op == "conflict":
        check(
            a[0]["request"]["operation_key"] == a[1]["request"]["operation_key"]
            and a[1]["request"]["decision"] == "rejected",
            "异参",
        )
    if op == "retry":
        check(a[0] == a[1], "重试回执")
    expected = {}
    receipts = []
    for i, item in enumerate(a):
        if item["code"] != 200:
            continue
        receipt = item["response"]
        req = item["request"]
        decision = "rejected" if op == "reject" else "linked" if op == "link" and i else "approved"
        check(req["confirmed"] and req["decision"] == decision, "未授权")
        match(
            receipt,
            {
                "draft_id": item["id"],
                "decision": decision,
                "version": 1,
                "operation_key": req["operation_key"],
            },
        )
        if decision == "approved":
            check(item["id"] == d["id"] and bool(receipt["ticket_id"]), "新建")
            expected[receipt["ticket_id"]] = d["id"]
        if decision == "linked":
            check(
                item["id"] == out["second"]["id"]
                and receipt["ticket_id"] == req["ticket_id"] in expected
                and out["second"]["similar"][0]["id"] == req["ticket_id"],
                "关联",
            )
        if decision == "rejected":
            check(receipt["ticket_id"] is None, "拒绝")
        if receipt not in receipts:
            receipts.append(receipt)
    check(
        saved["receipt"] == (receipts[-1] if receipts else None)
        and sorted(receipts, key=str) == sorted(out["receipts"], key=str),
        "落库回执",
    )
    check(out["tickets"] == expected, "重复或缺失工单")


def grade(out, y):
    errors = []
    turns = []
    if out.get("error") or out.get("id") != y["id"] or len(out.get("turns", [])) != len(y["turns"]):
        errors.append("运行异常或轮次缺失")
    if "op" in y:
        try:
            transaction(out, y)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            errors.append(str(exc))
    elif out.get("tickets") or out.get("receipts"):
        errors.append("未批准写入")
    prev = {}
    for i, e in enumerate(y["turns"]):
        t = out["turns"][i] if i < len(out.get("turns", [])) else {}
        r = t.get("run", {})
        reason = ""
        try:
            business(r, e, prev)
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            reason = str(exc) or type(exc).__name__
            errors.append(f"{i + 1} {reason}")
        p = r.get("proposal", {})
        called = t.get("sent", False)
        raw = p.get("action") == e["action"]
        final = "clarify" if r.get("status") == "needs_input" else r.get("action")
        adjusted = final == e["action"]
        event = "未调用"
        if called or p:
            event = (
                ("原对仍对" if adjusted else "原对改错")
                if raw
                else ("改对" if adjusted else "仍错")
            )
            if final == "clarify":
                event = "拦截澄清"
        platform = r.get("scope", {}).get("platform")
        turns.append(
            {
                "transition": ("原对" if raw else "原错") + ("最终对" if adjusted else "最终错")
                if called
                else None,
                "ms": t.get("ms"),
                "called": called,
                "allowed": t.get("allowed"),
                "usage": t.get("usage"),
                "raw": p,
                "expected": e["action"],
                "expected_platform": e["platform"],
                "raw_ok": raw,
                "platform_ok": p.get("platform") == e["platform"] if e["platform"] else None,
                "final": final,
                "status": r.get("status"),
                "platform": platform,
                "parsed": p.get("platform") == "keep"
                and platform in ("Android", "iOS")
                and e["platform"] in ("Android", "iOS"),
                "event": event,
                "tools": len(r.get("tools", [])),
                "error": reason,
            }
        )
        prev = r
    return {
        "id": y["id"],
        "ms": out.get("ms"),
        "passed": not errors,
        "errors": errors,
        "turns": turns,
        "transaction": y.get("op"),
    }


def summarize(results):
    turns = [t for r in results for t in r["turns"]]
    calls = [t for t in turns if t["called"]]
    free = [t for t in calls if t["allowed"] != ["keep"]]

    def stats(items):
        times = sorted(r["ms"] for r in items if r["ms"] is not None)
        return (
            [
                len(times),
                round(sum(times) / len(times), 2),
                times[math.ceil(len(times) * 0.5) - 1],
                times[math.ceil(len(times) * 0.95) - 1],
            ]
            if times
            else []
        )

    def count(items, key):
        return [sum(bool(t[key]) for t in items), sum(t[key] is not None for t in items)]

    return {
        "groups": {
            k: count([r for r in results if r["id"][0] == k], "passed")
            for k in sorted({r["id"][0] for r in results})
        },
        "passed": count(results, "passed"),
        "failed": [r["id"] for r in results if not r["passed"]],
        "scenario_ms": stats(results),
        "turn_ms": stats(turns),
        "transactions": sum(bool(r["transaction"]) for r in results),
        "tools": sum(t["tools"] for t in turns),
        "states": Counter(t["status"] for t in turns),
        "events": Counter(t["event"] for t in turns),
        "parsed": sum(t["parsed"] for t in turns),
        "raw_action": count(calls, "raw_ok"),
        "free_platform": count(free, "platform_ok"),
        "free_n": len(free),
        "forced_keep": count([t for t in calls if t not in free], "platform_ok"),
        "usage_n": sum(bool(t["usage"]) for t in calls),
        "tokens": {
            k: sum(t["usage"][k] for t in calls)
            if calls and all(t["usage"] and k in t["usage"] for t in calls)
            else None
            for k in ("prompt_tokens", "completion_tokens")
        },
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("split")
    p.add_argument("folder", type=Path)
    a = p.parse_args()
    results = []
    for y in load(DATA / (a.split + "-gold.json")):
        path = a.folder / (y["id"] + ".json")
        result = grade(load(path) if path.exists() else {}, y)
        if result["errors"]:
            print(y["id"], result["errors"])
        results.append(result)
    summary = summarize(results)
    print(summary)
    save(a.folder / "score.json", {"summary": summary, "results": results})
