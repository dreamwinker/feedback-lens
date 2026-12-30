"""Execute the actual read-only research API on a disposable copy of the bundled fixture."""

import json
import os
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, database
from feedback_lens.storage.schema import metadata

QUESTIONS = (
    "新版视频播放时老是转圈，用户怎么描述，有相反体验吗？",
    "对比新旧两个版本，这个问题之前也有吗？",
    "根据刚才的分析拟一份工单草稿",
)


def demo(engine, mode, questions, output):
    metadata.create_all(engine)
    sid = confirm(engine, (DATA / "reviews.csv").read_bytes())
    scope = {
        "snapshot_id": sid,
        "base": "3.1",
        "target": "3.2",
        "start": "2026-11-02",
        "end": "2026-11-08",
    }
    if mode in {"full", "lexical-model"}:
        os.environ["LENS_MODEL"] = "qwen4b"
    if output:
        output.mkdir(parents=True, exist_ok=False)
    with TestClient(create_app(engine), headers={"X-Lens-Confirm": "1"}) as client:
        cursor = ""
        for n, q in enumerate(questions, 1):
            print(f"\n{n}. {q}", flush=True)
            response = client.post(
                "/analysis/research",
                json={"scope": scope, "question": q, "cursor": cursor, "mode": mode},
            )
            if response.status_code != 200:
                raise RuntimeError(response.json()["detail"])
            data = response.json()
            cursor = data.pop("cursor")
            print(data["answer"])
            print("模型耗时（秒）", data["model_seconds"])
            original = {row["index"]: row for row in data["evidence"]}
            for claim in data["claims"]:
                for i in claim["indices"]:
                    row = original[i]
                    revision = client.get(f"/analysis/revision/{sid}/{row['id']}")
                    revision.raise_for_status()
                    matches = [r for r in revision.json() if r["id"] == row["id"]]
                    if (
                        len(matches) != 1
                        or row["text"] != matches[0]["text"]
                        or row["rating"] != matches[0]["rating"]
                        or claim["text"] != row["text"]
                    ):
                        raise ValueError("原文或引用不一致")
            if output:
                (output / f"{n}.json").write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8"
                )
                if "draft" in data:
                    (output / f"{n}.md").write_text(data["draft"], encoding="utf8")
            if not data["claims"]:
                print("本轮没有可引用的证据。")
            if questions == QUESTIONS:
                if not data["claims"] or (n == 1 and (data["total"], data["mean"]) != (300, 3.52)):
                    raise RuntimeError("请检查演示语料、模型和证据。")
                if (
                    n == 1
                    and mode == "full"
                    and {c["role"] for c in data["claims"]} != {"正面", "负面"}
                ):
                    raise RuntimeError("演示未返回同一体验的正反证据")
                if n > 1 and {r["version"] for r in original.values()} != {"3.1", "3.2"}:
                    raise RuntimeError("对照缺少一侧证据")
                if n == 3 and "draft" not in data:
                    raise RuntimeError("未生成草稿")


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument(
        "--mode", choices=["full", "lexical-model", "rules", "vectors"], default="full"
    )
    parser.add_argument("--out", type=Path)
    parser.add_argument("--question", action="append", help="Repeat for follow-ups")
    args = parser.parse_args()
    with TemporaryDirectory() as tmp:
        db = database("sqlite:///" + (Path(tmp) / "demo.sqlite").as_posix())
        try:
            demo(db, args.mode, args.question or QUESTIONS, args.out)
        finally:
            db.dispose()
