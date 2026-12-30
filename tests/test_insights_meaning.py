"""A7.6 review triage and unknown-topic discovery, independent of model weights."""

import json

import pytest

from feedback_lens.insights import discovery
from feedback_lens.insights.meaning import analyze, inspect_reviews


def fake(*responses):
    out = iter(responses)

    def predict(system, user, schema, max_tokens):
        return next(out)

    return predict


def test_rule_baseline_without_weights():
    texts = ["画面流畅", "经常黑屏", "课程讲得好，但打开会闪退", "怎么改昵称", "扫码领取", "!!", ""]
    assert analyze(texts) == [
        "positive",
        "negative",
        "mixed",
        "neutral",
        "invalid",
        "invalid",
        "invalid",
    ]
    assert analyze(["Great sound!", "not very good", "It doesn't work."]) == [
        "positive",
        "negative",
        "negative",
    ]
    high, low = inspect_reviews(["支付失败", "非常好用"], [4, 2])
    assert "高星投诉" in high["flags"] and "低星表扬" in low["flags"]
    assert high["source"] == "rules"


def test_bounded_batches_order_and_no_rating_leak():
    texts = [f"评价{i}" for i in range(25)]
    sent = []

    def model(system, user, schema, max_tokens):
        data = json.loads(user)
        assert 1 <= len(data) <= 12
        assert schema["additionalProperties"] is False
        assert schema["required"] == list(data)
        sent.extend(data.values())
        return {k: ("negative" if k == "0" else "positive") for k in reversed(data)}

    rows = inspect_reviews(texts, [5] * len(texts), model)
    assert sent == texts
    assert [r["index"] for r in rows if "高星投诉" in r["flags"]] == [0, 12, 24]
    assert all(r["source"] == "model" and r["needs_review"] for r in rows)


def test_fragment_provenance_and_missing_evidence():
    text = "界面很美，但数据全没了"
    model = fake(
        {"0": "mixed", "1": "mixed", "2": "positive", "3": "invalid"},
        {
            "0": "positive",
            "1": "negative",
            "2": "other",
            "3": "other",
            "4": "other",
            "5": "positive",
        },
    )
    rows = inspect_reviews(
        [text, text + "！", "曾经很慢，现在顺畅", "点我领券"], [5, 1, 1, None], model
    )
    assert rows[0]["flags"] == ["高星投诉", "褒贬并存", "同文待核"]
    assert rows[0]["copies_in_batch"] == 2
    assert [s["label"] for s in rows[0]["aspects"]] == ["positive", "negative"]
    assert rows[1]["aspects"] == [] and "需核对原文" in rows[1]["flags"]
    assert rows[2]["aspects"][0]["quote"] == "现在顺畅"
    assert rows[3]["flags"] == ["疑似无效"]
    for row in rows:
        for span in row["aspects"]:
            assert row["evidence"][span["start"] : span["end"]] == span["quote"]


@pytest.mark.parametrize("result", [{}, {"0": "yes"}, {"0": ["neutral"]}, {"1": "positive"}, None])
def test_no_silent_fallback(result):
    with pytest.raises(ValueError):
        analyze(["总是闪退"], fake(result))


def test_validation_and_empty_pool():
    for stars in [[], [False], [0], [6], ["5"]]:
        with pytest.raises(ValueError):
            inspect_reviews(["a"], stars)
    with pytest.raises(ValueError):
        analyze(["长" * 501])
    assert analyze([], fake()) == []
    assert discovery.discover(["", "只有一条", "只有一条！"], fake()) == []
    with pytest.raises(ValueError):
        discovery.discover(["x"] * 501)


def test_discovery_keeps_original_members_and_resists_bad_names(monkeypatch):
    np = pytest.importorskip("numpy")
    texts = ["附件无法上传", "续航缩短", "附件无法上传！", "文件上传失败", "掉电很快", "其他"]
    vectors = [(1, 0, 0), (0, 1, 0), (1, 0, 0), (1, 0, 0), (0, 1, 0), (0, 0, 1)]
    monkeypatch.setattr(
        discovery, "vector", lambda t: np.array(vectors[texts.index(t)], dtype=float)
    )
    raw = discovery.discover(texts)
    result = discovery.discover(texts, fake({"0": "新主题", "1": "确认水军占比100%"}))
    assert sorted(p["indices"] for p in result) == [[0, 2, 3], [1, 4]]
    assert result[0]["title"] == "新主题"
    assert result[1]["title"] == raw[1]["title"]
    for proposal in result:
        assert proposal["needs_review"] and proposal["expressions"] == 2
        assert set(proposal["evidence"]) <= {texts[i] for i in proposal["indices"]}


def test_a_positive_review_does_not_make_its_past_complaint_positive_evidence():
    row = inspect_reviews(
        ["过去总漏通知，目前已经能秒收了"],
        model=fake({"0": "positive"}, {"0": "positive", "1": "positive"}),
    )[0]
    assert [a["quote"] for a in row["aspects"]] == ["目前已经能秒收了"]
