"""只给已经过滤的文本排序，返回原集合中的下标。"""

from typing import Literal

from .lexical import cosine, training, word_match
from .vectors import vector

Mode = Literal["keyword", "tfidf", "vector", "hybrid"]
MODES = ("keyword", "tfidf", "vector", "hybrid")
FLOORS = {"keyword": 0.14, "tfidf": 0.12, "vector": 0.87, "hybrid": 0.32}


def rank(query, texts, mode: Mode, limit=5, *, independent_vector=False):
    if not query.strip() or not texts:
        return []
    encoder = training()[2]
    lexical = encoder.encode(query)
    if not lexical and not (independent_vector and mode in ("vector", "hybrid")):
        return []
    semantic = vector(query) if mode in ("vector", "hybrid") else None
    matches = []
    for i, text in enumerate(texts):
        if mode == "keyword":
            score = word_match(query, text)
        elif mode == "tfidf":
            score = cosine(lexical, encoder.encode(text))
        else:
            similarity = float(semantic @ vector(text, "passage"))
            # 将 E5 的高背景相似度映射到 0–1，再与词法信号融合。
            score = (
                similarity
                if mode == "vector"
                else (
                    0.65 * max(0, (similarity - 0.75) / 0.25)
                    + 0.35 * cosine(lexical, encoder.encode(text))
                )
            )
        if score >= FLOORS[mode]:
            matches.append((i, round(score, 6)))
    return sorted(matches, key=lambda pair: -pair[1])[:limit]
