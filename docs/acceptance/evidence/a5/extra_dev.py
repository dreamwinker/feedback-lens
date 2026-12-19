"""补充两条开发问句，单独计数，不进入保留集。"""

import sys
from difflib import SequenceMatcher
from pathlib import Path
from tempfile import TemporaryDirectory

from common import DATA, load, save
from oracle import build
from run import evaluate
from score import grade
from verify import normalize

questions = [
    "D21 pilot 票数核算 14-:财务周会需要两列数，分别是有效评分总数和低分票数",
    "D22 pilot 目标比较 36-:两版差评率各是多少，我想对照内部目标",
]
if __name__ == "__main__":
    dest = Path(sys.argv[1])
    for line in questions:
        x, y = build(line)
        q = x["turns"][0]["question"]
        assert (
            max(
                SequenceMatcher(None, normalize(q), normalize(t["question"])).ratio()
                for case in load(DATA / "test.json")
                for t in case["turns"]
            )
            < 0.75
        )
        save(dest / (x["id"] + "-input.json"), x)
        save(dest / (x["id"] + "-gold.json"), y)
        for mode in ("rules", "qwen"):
            with TemporaryDirectory(dir="work") as d:
                result = evaluate(x, mode == "qwen", Path(d).resolve().as_posix())
                path = dest / (x["id"] + "-" + mode + ".json")
                save(path, result)
                print(x["id"], mode, grade(load(path), y)["passed"])
