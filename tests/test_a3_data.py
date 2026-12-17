import json

import pytest

from scripts.a3_data import DATA, audit, build, key, read_tsv


def test_manifest_and_qrels():
    assert build() == json.loads((DATA / "manifest.json").read_text(encoding="utf8"))["records"]
    docs = read_tsv("test.tsv")
    ids = {r["id"] for r in docs}
    assert len(docs) == len(ids) == 108
    assert all(key(r["text"])[:16] == r["id"] for r in docs)
    assert len(read_tsv("answers.tsv")) == len(ids)
    assert {r["id"] for r in read_tsv("answers.tsv")} == ids
    qs = read_tsv("queries.tsv")
    assert len({r["query"] for r in qs}) == 23
    assert sum(bool(q["relevant"]) for q in qs) == 20
    assert all(set(q["relevant"].split()) <= ids for q in qs)


@pytest.mark.parametrize(
    "family,text", [("a", "不同句子"), ("b", "手机学习进度没了！"), ("b", "手机学习进度没啦")]
)
def test_split_guard(family, text):
    with pytest.raises(ValueError):
        audit([("train", "a", "手机学习进度没了"), ("test", family, text)])
