import pytest

from feedback_lens.topics.lexical import (
    UNKNOWN,
    Tfidf,
    cosine,
    keyword,
    nearest,
    training,
    word_match,
)


def test_baselines():
    assert keyword("不能登录") == "登录"
    assert keyword("通知说可退款") == UNKNOWN
    assert keyword("无法判断") == UNKNOWN
    assert nearest([0.01], ["通知"], 0.2) == UNKNOWN
    assert len(training()[0]) == 60
    assert word_match("订单退费", "申请退费") == pytest.approx(1 / 3)


def test_weighting():
    enc = Tfidf(["课程播放", "课程通知"])
    assert enc.df["课程"] == 2 and enc.df["播放"] == 1
    x = enc.encode("播放课程")
    assert x["播放"] > x["课程"]
    assert cosine(x, x) == pytest.approx(1)
    assert cosine(x, enc.encode("?!")) == 0
    assert cosine(x, enc.encode("课件")) < 1
