"""从原始 CSV 独立重建 54 个对照，检测器只看到白名单字段。"""

import csv
import hashlib
import io
import json
import random
import sys
from pathlib import Path

from special import BASE, SOURCE

from feedback_lens.ingest.parse import parse
from feedback_lens.ingest.service import fixed_labels
from feedback_lens.quality import detect


def test_case(kind, n, seed, normal):
    rng = random.Random(seed)
    lines = list(csv.DictReader(io.StringIO(BASE.decode())))
    control = parse(BASE)
    gold = set()
    for i in range(n):
        if normal:
            a = rng.choice(
                ["上课", "午休", "切换账号", "今天", "回家路上", "地铁上", "重新安装后", "昨晚复习"]
            )
            b = rng.choice(["手机", "平板", "电脑", "家里的设备", "旧手机", "新机器", "学习机"])
            c = rng.choice(["听力", "口语", "单词", "阅读", "试卷", "录播", "课件"])
            text = (
                a
                + "用"
                + b
                + "打开"
                + c
                + rng.choice(
                    ["很流畅", "感觉真不错", "很实用", "终于能听了"]
                    if kind == 1
                    else ["播放失败 E42", "总是报 E42", "弹窗错误码 E42", "加载不了 E42"]
                )
            )
        else:
            text = [
                "无法打开课堂请立即修复问题",
                "非常喜欢这款软件强烈推荐给朋友",
                "课程更新后播放总是卡顿完全没法继续学习"
                + rng.choice(["了", "啊", "呀", "啦", "呢"]),
            ][kind]
        uid = hashlib.sha256(f"{seed}/{i}".encode()).hexdigest()[:20]
        gold.add(uid)
        lines.append(
            dict(
                lines[0],
                external_id=uid,
                text=text,
                rating=5 if kind == 1 else 1,
                posted_at=f"2026-11-05T15:{i:02}:00",
            )
        )
    rng.shuffle(lines)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=lines[0].keys())
    writer.writeheader()
    writer.writerows(lines)
    data = parse(buf.getvalue().encode()).rows
    assert len(data) == 500 + n
    labels = fixed_labels()
    rows = []
    lookup = {}
    for idx, (uid, (_, r)) in enumerate(data.items()):
        if uid not in gold:
            assert control.rows[uid][1]["fingerprint"] == r["fingerprint"]
        else:
            assert r["fingerprint"] not in labels
        lookup[idx] = uid
        rows.append(
            dict(
                id=idx,
                manifest=SOURCE,
                **{k: r[k] for k in ("text", "posted_at", "rating", "platform", "version")},
            )
        )
    groups = detect(rows)
    flagged = {lookup[i] for g in groups if g["suspect"] for i in g["members"]}

    def metrics(excluded):
        from collections import Counter

        active = [
            r
            for k, (_, r) in data.items()
            if k not in excluded and r["version"] == "3.2" and r["rating"]
        ]
        low = [r for r in active if r["rating"] <= 2]
        counts = Counter(labels.get(r["fingerprint"], ("未分类",))[0] for r in low)
        return [
            len(low),
            len(active),
            round(100 * len(low) / len(active) - 10, 4),
            counts.most_common(3),
        ]

    original = metrics(gold)
    assert original[:3] == [54, 300, 8.0]
    return {
        "kind": kind,
        "n": n,
        "seed": seed,
        "normal": normal,
        "hits": len(flagged & gold),
        "flagged": len(flagged),
        "groups": len(groups),
        "whole": gold <= flagged,
        "all": metrics(set()),
        "scenario": metrics(flagged),
        "oracle": original,
        "ids": sorted(gold),
    }


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir()
    base = parse(BASE).rows
    baseline = detect([dict(r, id=i, manifest=SOURCE) for i, (_, r) in enumerate(base.values())])
    (out / "baseline.json").write_text(json.dumps(baseline, ensure_ascii=False, default=str))
    results = []
    for kind in range(3):
        for n in [15, 30, 60]:
            for seed in [43, 64, 157]:
                for normal in [False, True]:
                    results.append(test_case(kind, n, seed, normal))
        for normal in [False, True]:
            print(
                kind,
                normal,
                sum(r["hits"] for r in results if r["kind"] == kind and r["normal"] == normal),
                flush=True,
            )
        (out / "cases.json").write_text(json.dumps(results, ensure_ascii=False, indent=1))
