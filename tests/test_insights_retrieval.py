"""Public development probes, never part of an unseen acceptance set."""

import pytest

from feedback_lens.insights import retrieval
from feedback_lens.topics.vectors import MODEL_DIR


def test_empty_and_bounds():
    assert retrieval.rank([], "foo") == []
    assert retrieval.rank(["  "], "foo") == []
    assert retrieval.rank(["foo"], "  ") == []
    assert retrieval.rank(["foo"], "foo", k=0) == []
    with pytest.raises(ValueError, match="2000"):
        retrieval.rank(["x"] * 2001, "test")
    with pytest.raises(ValueError, match="100"):
        retrieval.rank(["x"], "test", k=101)


def test_preserve_indices_and_questions():
    texts = [" ", "退款已到账！", "退款已到账。", "退款已到账？", "推送太多"]
    assert retrieval.rank(texts, "退款", hybrid=False, k=10) == [1, 3, 4]
    assert retrieval.rank(["支付成功"] * 2000, "支付", hybrid=False) == [0]


def test_no_silent_fallback(monkeypatch):
    def missing(*args):
        raise ValueError("缺少 E5")

    monkeypatch.setattr(retrieval, "vector", missing)
    texts = ["App crashed.", "Crash reports.", "The app keeps CRASHING after the update"]
    assert retrieval.rank(texts, "APP crashing", hybrid=False, k=1) == [2]
    with pytest.raises(ValueError, match="缺少 E5"):
        retrieval.rank(texts, "APP crashing")


def test_template_variants_leave_room_for_contrary_experience():
    copies = ["软件更新以后每次看视频总是卡顿，完全没法用了" + str(i) for i in range(30)]
    others = [
        "软件更新以后每次看视频不再卡顿，终于能用了",
        "视频卡顿到像放幻灯片",
        "不好用",
        "视频清晰",
    ]
    top = retrieval.rank(copies + others, "视频卡顿", hybrid=False, k=3)
    assert set(top) == {0, 30, 31}


def test_preserve_counterexamples_during_diversification():
    for texts in [
        ["视频开头总是卡顿", "视频开头总是卡顿好烦", "视频开头总是不卡顿", "其他"],
        ["Cannot download my files", "Cannot download my files!", "Can download my files", "Other"],
    ]:
        assert list(retrieval._diverse(texts, [0.92, 0.91, 0.90, 0.89], 2)) == [0, 2]


@pytest.mark.skipif(not (MODEL_DIR / "model_quantized.onnx").is_file(), reason="请安装本机 E5")
def test_e5_retrieves_paraphrases():
    # Synthetic development examples used for tuning. A hit is a relevant expression,
    # not verification of the speaker, the polarity or any attributed cause.
    groups = {
        "夜间模式": [
            "屏幕到了晚上太刺眼了，想要暗色主题。",
            "黑暗环境下打开应用会自动调低亮度，看着舒服。",
            "切换夜间模式后按钮颜色还是太亮。",
        ],
        "意外扣费": [
            "上了几节课之后自动给我续了一年，钱收不回来。",
            "没点支付为何又从我的卡上划走两笔",
            "也没见我同意，它就把钱从余额里拿走了。",
        ],
        "密码正确也无法登录": [
            "我已经输对了密码，还是提示账户信息不匹配。",
            "明明登录密码是对的，输完就报错",
            "Cannot sign in even with the correct credentials.",
        ],
        "离线播放": [
            "没有网络就看不了存到手机里的视频",
            "断网后下载的内容也能看。",
            "离线播放缓存的课程很方便",
        ],
        "软件经常闪退吗": [
            "打开就被踢回桌面，重进还是这样。",
            "屏幕一黑，刚打开又退出去了。",
            "app keeps crashing on startup.",
        ],
        "耗电太快": [
            "什么都没操作，一小时就从百分之八十掉到一半。",
            "在后台开着根本撑不到下班，充电宝都不够。",
            "battery draining faster after new update",
        ],
        "refunds": [
            "退款超快，已到账。",
            "Refund took almost a month to process.",
            "客服联系不上，退钱都过了七天了还在处理中。",
        ],
        "通知太频繁": [
            "已经关掉消息提示了，怎么又弹出来这么多？",
            "每天要推送几十次，还都是重复内容。",
            "too many notifications, especially at night",
        ],
        "字体太小": [
            "字能再大点吗，我爸得戴老花镜才能看清。",
            "看着费眼，能加个字号设置吗",
            "text size is way too small to read",
        ],
        "无法连接耳机": [
            "蓝牙总是断开，要把耳塞放回盒子重新拿出来。",
            "蓝牙耳机连接失败",
            "my new headset won't pair.",
        ],
        "地图定位偏差": [
            "导航时明明在家，地图上显示我在十公里外。",
            "更新后经纬度一直不准。",
            "GPS 坐标飘到马路对面了。",
        ],
        "站内搜索": [
            "查个关键词总显示没有结果。",
            "点右上角放大镜输入标题，一直找不到这本书。",
            "search only returns sponsored results.",
        ],
        "视频卡顿": [
            "每隔一会视频就变成一张照片，声音还在放。",
            "听老师说了一句后就没动静，画面也不动。",
            "app playback keeps stopping every five seconds",
        ],
    }
    texts = [t for ts in groups.values() for t in ts]
    texts += [
        "好好好好好好好好好",
        "真心不错。",
        "收不到验证码，根本进不去。",
        "登录按钮没有反应",
        "缓存栏目藏得太深了",
        "购买了会员却看不到权限",
        "付款时卡住，界面一直转圈",
        "视频暂停按钮很小。",
    ]
    hits = []
    for hybrid in (False, True):
        count = 0
        for query, relevant in groups.items():
            found = [texts[i] for i in retrieval.rank(texts, query, hybrid=hybrid, k=5)]
            count += len(set(found) & set(relevant))
        hits.append(count)
    print(f"Recall@5 (development) BM25 {hits[0]}/39, hybrid {hits[1]}/39")
    assert hits[1] > hits[0]
    assert hits[1] >= 32
