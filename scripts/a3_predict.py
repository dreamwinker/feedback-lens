"""先产出无答案的预测，再另行评分。只传正文给文本算法。"""

import argparse
import json
from pathlib import Path

from a3_data import DATA, key, read_tsv

from feedback_lens.topics.discovery import CUT, LINK, classify, cluster
from feedback_lens.topics.lexical import UNKNOWN
from feedback_lens.topics.search import FLOORS, MODES, rank


def predict(docs, queries, semantic):
    ids = [r["id"] for r in docs]
    texts = [r["text"] for r in docs]
    if len(set(ids)) != len(ids) or any(key(t)[:16] != i for t, i in zip(texts, ids, strict=True)):
        raise ValueError("保留集 ID 或文本已变")
    modes = MODES if semantic else MODES[:2]
    classifiers = {}
    for method in modes[:3]:
        classifiers[method] = dict(zip(ids, classify(texts, method), strict=True))

    # 共用 TF-IDF 拒识池比较表示，另测向量分类与向量聚类串联。
    clusters = {}
    for source, method in [("tfidf", "tfidf"), ("tfidf", "vector"), ("vector", "vector")]:
        if method not in modes:
            continue
        pool = [i for i, id_ in enumerate(ids) if classifiers[source][id_] == UNKNOWN]
        grouped = cluster([texts[i] for i in pool], method)
        clusters[source + "-" + method] = {"ids": [ids[i] for i in pool], **grouped}

    search = {}
    for mode in modes:
        search[mode] = {
            q: [{"id": ids[i], "score": s} for i, s in rank(q, texts, mode)] for q in queries
        }
    return {
        "model": "Xenova/multilingual-e5-small@761b726d-int8" if semantic else None,
        "thresholds": {"classify": CUT, "cluster": LINK, "rank": FLOORS},
        "classification": classifiers,
        "clustering": clusters,
        "search": search,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--e5", action="store_true")
    args = parser.parse_args()
    queries = (DATA / "questions.txt").read_text(encoding="utf8").splitlines()
    result = predict(read_tsv("test.tsv"), queries, args.e5)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print("Predictions saved", args.out)
