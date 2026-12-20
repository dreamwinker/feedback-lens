"""独立核对样本分区、规则复跑、证据及正常反例。"""

import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

from semantic_eval import corpus, score
from special import EXTRA, SOURCE

from feedback_lens import language
from feedback_lens.ingest.parse import digest
from feedback_lens.language import rules
from feedback_lens.quality import detect


def load(p):
    return json.loads(p.read_text())


def audit(root):
    f = root / "calibrated"
    config = load(f / "freeze.json")
    for key, file in [("code", "language.py.txt"), ("generator", "semantic_eval.py.txt")]:
        assert hashlib.sha256((f / file).read_bytes()).hexdigest() == config[key]
    sets = []
    texts = []
    metrics = {}
    for split in ["dev", "cal", "test"]:
        gold = load(f / split / "gold.json")
        assert gold == list(corpus(split))
        original = load(f / split / "pred.json")
        assert score(gold, original) == load(f / split / "scores.json")
        assert [r["out"] for r in original] == [rules(g["text"]) for g in gold]
        sets.append({g["family"] for g in gold})
        texts.extend(g["text"] for g in gold)
        metrics[split] = score(gold, original)["metrics"]
    assert len(set(texts)) == 3000 and sum(map(len, sets)) == len(set.union(*sets))
    groups = []
    # 连续候选间隔 10 分钟，每个 7 天片段独立计算，避免凭抽稀数据判断高峰。
    for offset in range(0, 3000, 500):
        rows = [
            {
                "id": i,
                "text": text,
                "version": "v",
                "platform": "iOS",
                "posted_at": datetime(2026, 11, 2, 1) + timedelta(minutes=i * 10),
                "manifest": SOURCE,
                "rating": 1,
            }
            for i, text in enumerate(texts[offset : offset + 500])
        ]
        groups += detect(rows)
    stresses = {}
    for name, txt in [
        ("故障同文", "付款后一直没有开通课程"),
        ("统一错误码", "登录报错 E42"),
        ("活动同文", "参加活动以后课程很好用"),
        ("同码不同表述", ""),
    ]:
        rows = [
            {
                "id": i,
                "text": txt or text,
                "version": "v",
                "platform": "iOS",
                "posted_at": datetime(2026, 11, 3, 1) + timedelta(minutes=i),
                "manifest": SOURCE,
                "rating": 5 if "活动" in name else 1,
            }
            for i, text in enumerate(
                [
                    "上课登录失败 E42",
                    "验证码没有收到 E42",
                    "账号被锁 E42",
                    "手机提示 E42 进不去",
                    "平板端登录页 E42",
                ]
            )
        ]
        stresses[name] = detect(rows)
    special = [
        {"star": n, "text": t, "prediction": rules(t) if t else "空文隔离"} for n, t in EXTRA
    ]
    result = {
        "unique": len(set(texts)),
        "families": [sorted(s) for s in sets],
        "metrics": metrics,
        "stress": stresses,
        "similar_groups": len(groups),
        "flagged": sum(g["suspect"] for g in groups),
        "special": special,
        "algorithm": digest(Path(language.__file__).read_text()),
    }
    return result


if __name__ == "__main__":
    root = Path(sys.argv[1])
    out = audit(root)
    (root / "audit.json").write_text(json.dumps(out, ensure_ascii=False, default=str, indent=1))
    print(out["unique"], out["flagged"], {k: len(v) for k, v in out["stress"].items()})
