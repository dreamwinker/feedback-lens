"""文本预测进程只读取正文和查询。另一个进程进行答案对照。"""

import argparse
import random
from pathlib import Path

from a3_data import examples, key, read_tsv
from a3_predict import predict
from a3_score import classification, clustering, retrieval
from common import DATA, load, read, save

from feedback_lens.topics.discovery import cluster


def prepare():
    docs = []
    labels = {}
    relevant = {}
    old = {key(t) for split in ["train", "dev"] for t, _, _ in examples(split)}
    old.update(key(r["text"]) for r in read_tsv("test.tsv"))
    old.update(key(t) for t in read(Path("data/a3/demo.txt")))
    for line in read(DATA / "themes.txt"):
        if not line:
            continue
        label, q, *texts = line.split("|")
        assert len(texts) == 5 and q not in relevant
        relevant[q] = []
        for t in texts:
            i = key(t)[:16]
            assert key(t) not in old and i not in labels
            docs.append({"id": i, "text": t})
            labels[i] = label
            relevant[q].append(i)
    assert len(docs) == 100 and len(relevant) == 20
    random.Random(523).shuffle(docs)
    save(DATA / "texts.json", docs)
    save(DATA / "queries.json", list(relevant))
    save(DATA / "labels.json", labels)
    save(DATA / "relevant.json", relevant)


def run(out):
    docs = load(DATA / "texts.json")
    pred = predict(docs, load(DATA / "queries.json"), True)
    for mode in ["tfidf", "vector"]:
        pred["clustering"]["all-" + mode] = {
            "ids": [r["id"] for r in docs],
            **cluster([r["text"] for r in docs], mode),
        }
    save(out / "predictions.json", pred)


def score(out, folder):
    labels = load(folder / "labels.json")
    relevant = {q: set(ids) for q, ids in load(folder / "relevant.json").items()}
    docs = {r["id"]: r["text"] for r in load(DATA / "texts.json")}
    pred = load(out / "predictions.json")
    if set(labels) != set(docs) or not all(ids and ids <= docs.keys() for ids in relevant.values()):
        raise ValueError("答案范围")
    result = {
        "classes": {m: classification(labels, v) for m, v in pred["classification"].items()},
        "clusters": {m: clustering(labels, v) for m, v in pred["clustering"].items()},
        "search": {m: retrieval(relevant, v) for m, v in pred["search"].items()},
    }
    result["support"] = [
        {
            "query": q,
            "claim": "至少有评论反映" + q,
            "text": docs[r["id"]],
            "in_group": r["id"] in relevant[q],
            "id": r["id"],
        }
        for q, hits in pred["search"]["hybrid"].items()
        for r in hits[:1]
    ]
    save(out / ("themes.json" if folder == DATA else "human.json"), result)
    for section in ["classes", "clusters", "search"]:
        for m, v in result[section].items():
            print(m, v.get("macro_f1", v.get("pairs", v.get("recall_at_5"))))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("stage", choices=["prepare", "predict", "score"])
    p.add_argument("out", type=Path)
    p.add_argument("--labels", type=Path, default=DATA)
    a = p.parse_args()
    if a.stage == "prepare":
        prepare()
    elif a.stage == "predict":
        run(a.out)
    else:
        score(a.out, a.labels)
