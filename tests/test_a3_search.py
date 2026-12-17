import os

import pytest

from feedback_lens.topics.search import rank
from feedback_lens.topics.vectors import vector


def test_rank_never_fills_missing_slots():
    docs = ["订单取消后怎么退费", "完全无关"]
    for mode in ["keyword", "tfidf"]:
        assert rank("退费", docs, mode)[0][0] == 0
        assert rank("找工作", docs, mode) == []
        assert rank("!!!", docs, mode) == []
        assert rank("退费", [], mode) == []


@pytest.mark.skipif(os.getenv("LENS_TEST_E5") != "1", reason="需要可选 E5 文件")
def test_real_encoder():
    v = vector("手机验证")
    assert v.shape == (384,) and float(v @ v) == pytest.approx(1)
    docs = ["验证短信过期也没送达", "每天几十条广告通知"]
    for mode in ("vector", "hybrid"):
        assert rank("收不到手机验证短信", docs, mode)[0][0] == 0
        assert not rank("请问如何寄快递", docs, mode)
