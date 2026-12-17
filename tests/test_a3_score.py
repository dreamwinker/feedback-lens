import json
from pathlib import Path

import pytest

from scripts.a3_score import DATA, classification, clustering, read, retrieval, score, template


def test_scoring_denominators():
    result = classification({"a": "登录", "b": "通知"}, {"a": "通知", "b": "通知"})
    assert result["classes"]["通知"]["f1"] == pytest.approx(2 / 3)
    assert result["macro_f1"] == pytest.approx(2 / 3 / 6)
    m = retrieval({"q": {"a", "b"}, "none": set()}, {"q": [{"id": "b"}], "none": []})
    assert m["recall_at_5"] == 0.5 and m["empty_correct"] == 1
    groups = clustering(
        {"a": "学习进度", "b": "其他", "c": "学习进度"},
        {"ids": ["a", "b"], "groups": [{"members": [0, 1]}], "noise": []},
    )
    assert groups["missed"] == ["c"] and groups["wrong_merge"] == ["b"]


def test_unfilled_annotations_cannot_be_scored(tmp_path):
    template(tmp_path)
    assert all(not r["target"] for r in read(tmp_path / "answers.tsv"))
    with pytest.raises(ValueError):
        score({}, tmp_path)
    with pytest.raises(FileExistsError):
        template(tmp_path)


def test_frozen_ids_and_questions():
    questions = (DATA / "questions.txt").read_text(encoding="utf8").splitlines()
    assert questions == [r["query"] for r in read(DATA / "queries.tsv")]
    prediction = Path("docs/acceptance/evidence/a3/predictions.json")
    scores = score(json.loads(prediction.read_text(encoding="utf8")))
    assert all(r["n"] == 20 and r["negative_n"] == 3 for r in scores["retrieval"].values())
