"""开放措辞压力样本，不用于选择规则。只评是否命中预期主题及意图。"""

import hashlib
import json
import sys
from pathlib import Path

from feedback_lens.language import decision, rules


def main(out):
    src = Path(__file__).with_suffix(".tsv")
    out.mkdir()
    (out / "plan.json").write_text(
        json.dumps(
            {
                "sha": hashlib.sha256(src.read_bytes()).hexdigest(),
                "metric": "same topic and intent, no auto publication",
            }
        )
    )
    rows = []
    for line in src.read_text().splitlines():
        topic, intent, text = line.split("\t")
        doc = rules(text)
        hit = (
            any(o["topic"] == topic and o["intent"] == intent for o in doc["opinions"])
            if intent == "不确定"
            else bool(decision(doc, topic, intent))
        )
        rows.append({"topic": topic, "intent": intent, "text": text, "hit": hit, "doc": doc})
    (out / "predictions.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
    for k in sorted({r["intent"] for r in rows}):
        group = [r["hit"] for r in rows if r["intent"] == k]
        print(k, sum(group), len(group))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
