"""Scoped review search. Top-k candidates are not assertions or population statistics."""

import math
import re
import unicodedata
from collections import Counter

from feedback_lens.topics.evidence import expression_key
from feedback_lens.topics.evidence_roles import polarity
from feedback_lens.topics.vectors import vector

_WORD = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")
_STOP = frozenset("的了是有在和吗啊呢我人就很也都还这到底么为把")
_EN_STOP = {
    "a",
    "an",
    "the",
    "is",
    "are",
    "to",
    "for",
    "of",
    "on",
    "in",
    "it",
    "i",
    "and",
    "with",
    "can",
    "my",
    "how",
    "what",
}
_NEGATION = re.compile(r"(?i)\b(?:no|not|never|cannot)\b|n['’]t\b")


def _terms(text):
    """Chinese unigrams and bigrams, Latin words and inflection-tolerant shingles."""
    for token in _WORD.findall(unicodedata.normalize("NFKC", text).casefold()):
        if token[0] >= "\u3400":
            yield from (c for c in token if c not in _STOP)
            yield from (token[i : i + 2] for i in range(len(token) - 1))
        elif token not in _EN_STOP:
            yield token
            if token.isalpha() and len(token) >= 4:
                yield from ("#" + token[i : i + 4] for i in range(len(token) - 3))


def _weight(term):
    if term.startswith("#") or (term[0] >= "\u3400" and len(term) == 1):
        return 0.18
    return 1.0


def _lexical(texts, query):
    # Fit document frequencies only to distinct expressions in the selected scope.
    terms = dict.fromkeys(_terms(query))
    matches = []
    lengths = []
    df = Counter()
    for text in texts:
        counts = Counter(_terms(text))
        lengths.append(counts.total())
        shared = {term: tf for term, tf in counts.items() if term in terms}
        matches.append(shared)
        df.update(shared.keys())
    n = len(texts)
    mean = max(1, sum(lengths) / n)
    weights = {
        word: _weight(word) * math.log1p((n - freq + 0.5) / (freq + 0.5))
        for word, freq in df.items()
    }
    # BM25, k1=1.2 and b=0.55. Soft saturation bounds its contribution in cosine units.
    scale = math.sqrt(max(1, sum(map(_weight, terms))))
    scores = []
    for length, shared in zip(lengths, matches, strict=True):
        norm = 1.2 * (0.45 + 0.55 * length / mean)
        bm25 = sum(weights[word] * tf * 2.2 / (tf + norm) for word, tf in shared.items())
        scores.append(0.08 * math.tanh(bm25 / (4 * scale)))
    return scores


def _semantic(texts, query):
    # Short user utterances may describe a topic or paraphrase the search question.
    # Share one query-prefixed embedding per review across those two comparisons.
    target = 0.6 * vector(query, "passage") + 0.4 * vector(query)
    similarities = [float(vector(text) @ target) for text in texts]
    # Monolingual pairs can have larger background cosine. Adjust part of the
    # script offset only when both groups have enough local reference points.
    han = [i for i, t in enumerate(texts) if re.search(r"[\u3400-\u9fff]", t)]
    latin = [
        i
        for i, t in enumerate(texts)
        if re.search(r"[a-zA-Z]", t) and not re.search(r"[\u3400-\u9fff]", t)
    ]
    if min(len(han), len(latin)) >= 5:
        mean = sum(similarities) / len(texts)
        for indices in (han, latin):
            offset = sum(similarities[i] for i in indices) / len(indices) - mean
            for i in indices:
                similarities[i] -= 0.7 * offset
    return similarities


def _diverse(texts, scores, k):
    # Greedy redundancy discount on a bounded shortlist. Keep contrary opinions eligible.
    order = sorted(range(len(texts)), key=lambda i: -scores[i])[: max(40, k * 4)]
    terms = {i: set(_terms(texts[i])) for i in order}
    stance = {i: polarity(texts[i]) for i in order}
    negated = {i: bool(_NEGATION.search(texts[i])) for i in order}
    penalties = dict.fromkeys(order, 0.0)
    for _ in range(min(k, len(order))):
        best = max(order, key=lambda i: scores[i] - penalties[i])
        yield best
        order.remove(best)
        for i in order:
            if negated[i] != negated[best] or {stance[i], stance[best]} == {"投诉", "表扬"}:
                continue
            common = len(terms[i] & terms[best])
            overlap = common / max(1, len(terms[i]) + len(terms[best]) - common)
            # Redundancy alone must not put zero-overlap lexical filler ahead of hits.
            discount = min(0.9 * scores[i], 0.14 * (overlap - 0.5))
            penalties[i] = max(penalties[i], discount)


def rank(texts: list[str], query: str, *, hybrid: bool = True, k: int = 5) -> list[int]:
    """Return zero-based positions in the input, at most one per distinct expression.

    Callers filter the scope before ranking and verify relevance after ranking. Missing
    model files raise ValueError instead of silently changing a hybrid run to lexical.
    """
    if not query.strip() or not texts or k <= 0:
        return []
    if len(texts) > 2000 or k > 100:
        raise ValueError("单次检索最多 2000 条原文、100 条候选，请缩小范围。")
    unique = {}
    for i, text in enumerate(texts):
        key = expression_key(text)
        if key:
            unique.setdefault(key, i)
    if not unique:
        return []
    expressions = list(unique)
    indices = list(unique.values())
    scores = _lexical(expressions, query)
    if hybrid:
        for i, similarity in enumerate(_semantic(expressions, query)):
            scores[i] += similarity
    return [indices[i] for i in _diverse(expressions, scores, k)]
