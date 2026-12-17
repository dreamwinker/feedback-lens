"""仅根据文本生成建议。聚类下标相对传入的列表，无标签表或快照访问。"""

from typing import Literal

from .lexical import UNKNOWN, cosine, keyword, nearest, training
from .vectors import vector

Method = Literal["tfidf", "vector"]
CUT = {"tfidf": 0.15, "vector": 0.90}
LINK = {"tfidf": 0.14, "vector": 0.88}


def classify(texts, method):
    if method == "keyword":
        return [keyword(t) for t in texts]
    train, labels, encoder = training()
    if method == "tfidf":
        refs = [encoder.encode(t) for t in train]

        def scores(text):
            q = encoder.encode(text)
            return [cosine(q, v) for v in refs]
    else:
        refs = [vector(t) for t in train]

        def scores(text):
            q = vector(text)
            return [float(v @ q) for v in refs]

    return [nearest(scores(t), labels, CUT[method]) for t in texts]


def cluster(texts, method: Method, threshold=None):
    """按正文排序，加入与所有成员相似度均达标的最相近组，单例保留为噪声。"""
    threshold = LINK[method] if threshold is None else threshold
    encode = training()[2].encode if method == "tfidf" else vector
    features = [encode(t) for t in texts]

    def sim(i, j):
        a, b = features[i], features[j]
        return cosine(a, b) if method == "tfidf" else float(a @ b)

    groups = []
    for i in sorted(range(len(texts)), key=texts.__getitem__):
        scores = [min(sim(i, j) for j in group) for group in groups]
        if scores and max(scores) >= threshold:
            groups[scores.index(max(scores))].append(i)
        else:
            groups.append([i])
    clusters = []
    noise = []
    for group in groups:
        if len(group) == 1:
            noise.extend(group)
            continue
        representative = max(group, key=lambda i: sum(sim(i, j) for j in group))
        outsiders = set(range(len(texts))) - set(group)
        near = max(sorted(outsiders), key=lambda j: sim(representative, j), default=None)
        clusters.append(
            {
                "members": group,
                "representative": representative,
                "nearest_other": near,
                "similarity": round(sim(representative, near), 5) if near is not None else None,
            }
        )
    return {"groups": clusters, "noise": noise, "threshold": threshold}


def discover(texts, method: Method):
    if len(texts) > 500:
        raise ValueError("一次最多分析 500 条未分类低分，请缩小范围。")
    predictions = classify(texts, method)
    pool = [i for i, label in enumerate(predictions) if label == UNKNOWN]
    grouped = cluster([texts[i] for i in pool], method)
    return {"predictions": predictions, "pool": pool, "clusters": grouped, "cutoff": CUT[method]}
