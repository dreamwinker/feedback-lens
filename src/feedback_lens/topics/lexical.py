"""文本是唯一输入。仅使用训练分区拟合 IDF，推理时允许未登录词。"""

import csv
import math
import re
from collections import Counter
from functools import lru_cache

from feedback_lens.storage.db import ROOT

UNKNOWN = "未分类"
KEYWORDS = {
    "登录": ("登录", "密码", "验证码", "账户", "账号"),
    "播放卡顿": ("卡顿", "缓冲", "卡住", "转圈", "卡死", "定格"),
    "离线下载": ("下载", "离线", "缓存", "断网"),
    "课程退款": ("退款", "退课", "退钱", "退费", "退还"),
    "通知": ("通知", "推送", "提醒", "消息"),
}


def keyword(text):
    hits = [name for name, words in KEYWORDS.items() if any(w in text for w in words)]
    return hits[0] if len(hits) == 1 else UNKNOWN


def grams(text):
    text = re.sub(r"[\W_]+", "", text.casefold())
    return Counter(text[i : i + n] for n in (1, 2, 3) for i in range(len(text) - n + 1))


class Tfidf:
    def __init__(self, texts):
        self.df = Counter()
        self.n = len(texts)
        for text in texts:
            self.df.update(grams(text).keys())

    def encode(self, text):
        vector = {
            word: (1 + math.log(count)) * (1 + math.log((1 + self.n) / (1 + self.df[word])))
            for word, count in grams(text).items()
        }
        norm = math.sqrt(sum(w * w for w in vector.values()))
        return {k: v / norm for k, v in vector.items()}


def cosine(a, b):
    return sum(x * b.get(k, 0) for k, x in a.items())


@lru_cache(maxsize=1)
def training():
    with (ROOT / "data/a3/development.tsv").open(encoding="utf8") as f:
        rows = [
            (t, r["label"])
            for r in csv.DictReader(f, delimiter="\t")
            if r["split"] == "train"
            for t in r["texts"].split("|")
        ]
    texts, labels = zip(*rows, strict=True)
    return texts, labels, Tfidf(texts)


def nearest(scores, labels, threshold):
    best = max(range(len(scores)), key=scores.__getitem__)
    return labels[best] if scores[best] >= threshold else UNKNOWN


def lexical_scores(text):
    texts, _labels, encoder = training()
    q = encoder.encode(text)
    return [cosine(q, encoder.encode(t)) for t in texts]


def word_match(query, text):
    """查询中连续两个字的覆盖率，单字查询退回字面匹配。"""
    terms = {word for word in grams(query) if len(word) == 2}
    if not terms:
        return float(bool(query.strip()) and query.strip() in text)
    return sum(term in text for term in terms) / len(terms)
