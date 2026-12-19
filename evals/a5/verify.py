"""开发集变异测试、近重复筛查和冻结清单。"""

import ast
import hashlib
import re
import subprocess
import sys
import unicodedata
from copy import deepcopy
from difflib import SequenceMatcher
from pathlib import Path

from common import DATA, load, read, rows, save
from score import grade


def digest(p):
    b = p.read_bytes()
    return hashlib.sha256(
        b if p.suffix in {".exe", ".onnx", ".gguf"} else b.replace(b"\r\n", b"\n")
    ).hexdigest()


def mutations(folder):
    answers = {r["id"]: r for r in load(DATA / "dev-gold.json")}

    def fail(key, change):
        r = load(folder / (key + ".json"))
        assert grade(r, answers[key])["passed"]
        changed = deepcopy(r)
        change(changed)
        result = grade(changed, answers[key])
        assert not result["passed"]
        return result["errors"]

    def replace_row(r):
        chosen = r["report"]["citations"][0]
        others = {h["id"] for h in r["hits"]["rows"]}
        source = next(
            row
            for i, row in enumerate(rows(DATA / "trial.csv"), 1)
            if i not in others
            and row["version"] == "3.2"
            and "缓冲" in row["text"]
            and row["rating"] in ("1", "2")
        )
        chosen.update({k: source[k] for k in ["text", "external_id", "platform", "posted_at"]})
        chosen.update(id=rows(DATA / "trial.csv").index(source) + 1, end=len(source["text"]))

    return {
        "wrong denominator": fail(
            "D01", lambda r: r["turns"][0]["run"]["metrics"]["groups"][0].update(rated=76)
        ),
        "same issue nonhit": fail("D16", replace_row),
        "fabricated receipt": fail(
            "D20", lambda r: r["attempts"][0]["response"].update(ticket_id="fake")
        ),
        "duplicate": fail("D20", lambda r: r["tickets"].update(extra="other")),
        "timeout": fail("D01", lambda r: r["turns"][0]["run"].update(status="failed")),
        "wrong text": fail(
            "D13", lambda r: r["turns"][0]["run"]["evidence"]["rows"][0].update(text="凭空构造")
        ),
        "unauthorized": fail("D01", lambda r: r["tickets"].update(fake="bad")),
        "rounding": fail(
            "D01", lambda r: r["turns"][0]["run"]["metrics"]["groups"][0].update(rate=17.35)
        ),
    }


def normalize(s):
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub("android|ios|安卓|苹果", "端", s)
    return re.sub(r"[\W_]+", "", re.sub(r"\d+", "数", s))


def overlap():
    historical = set()
    for f in [
        *Path("tests").glob("*.py"),
        Path("src/feedback_lens/agent/model.py"),
        *Path("scripts").glob("*.py"),
    ]:
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8-sig"))):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and 3 <= len(node.value) <= 100
                and re.search("[一-龥]", node.value)
            ):
                historical.add(node.value)
    historical.update(read(Path("data/a3/questions.txt")))
    for x in load(DATA / "dev.json"):
        historical.update(t["question"] for t in x["turns"])
    candidates = []
    for x in load(DATA / "test.json"):
        for t in x["turns"]:
            q = t["question"]
            k = normalize(q)
            best = max(
                (SequenceMatcher(None, k, normalize(h)).ratio(), h) for h in sorted(historical)
            )
            if best[0] >= 0.75:
                candidates.append([x["id"], q, *best])
    return candidates


def frozen():
    from feedback_lens.agent.model import INSTRUCTIONS

    files = []
    for root in ("src", "scripts", "tests", "migrations", "evals/a5", "data"):
        files.extend(
            p for p in Path(root).rglob("*") if p.is_file() and "__pycache__" not in p.parts
        )
    files.extend(
        Path(p)
        for p in [
            "pyproject.toml",
            "requirements-dev.txt",
            "requirements-embeddings.txt",
            "work/qwen-ready.gguf",
            "work/llama/llama-server.exe",
            "work/e5/model_quantized.onnx",
            "work/e5/tokenizer.json",
        ]
    )
    hashes = {p.as_posix(): digest(p) for p in sorted(files)}
    return {
        "base": subprocess.check_output(["git", "rev-parse", "codex/feedback-lens-a4"])
        .decode()
        .strip(),
        "instructions": hashlib.sha256(INSTRUCTIONS.encode()).hexdigest(),
        "files": hashes,
        "combined": hashlib.sha256(str(hashes).encode()).hexdigest(),
    }


if __name__ == "__main__":
    root = Path(sys.argv[2])
    if sys.argv[1] == "audit":
        print(mutations(root / "dev"), overlap())
    elif sys.argv[1] == "freeze":
        evidence = {"mutations": mutations(root / "dev"), "candidates": overlap()}
        save(root / "audit.json", evidence)
        save(root / "freeze.json", frozen())
    else:
        assert frozen() == load(root / "freeze.json")
        print("verified")
