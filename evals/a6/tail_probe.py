"""业务代码固定后的措辞抽查。只测解析，不统计为实际请求或写入。"""

import hashlib
import json
import sys
from dataclasses import asdict
from pathlib import Path

from feedback_lens.agent import plan

rows = []
for prefix in ("展示", "拉取", "麻烦整理", ""):
    for obj in ("有广告的差评", "差评和热门反馈", "差评率和点赞数", "满分评价", "低分率"):
        try:
            item = asdict(plan.parse_request(prefix + obj))
        except plan.Clarify as exc:
            item = {"route": "clarify", "reason": str(exc)}
        if obj == "满分评价":
            assert item["route"] == "clarify" or item == {"route": "ratings", "stars": (5,)}
        elif obj == "低分率":
            assert item["route"] in ("clarify", "low")
        else:
            assert item["route"] == "clarify"
        rows.append({"prefix": prefix, "object": obj, **item})
with Path(sys.argv[1]).open("x", encoding="utf8") as out:
    json.dump(
        {
            "parser_sha256": hashlib.sha256(Path(plan.__file__).read_bytes()).hexdigest(),
            "rows": rows,
        },
        out,
        ensure_ascii=False,
        indent=1,
    )
