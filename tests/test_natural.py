"""Additional public wordings run against the demo corpus, with no external model."""

import pytest

from feedback_lens.agent.natural import NaturalPlanner
from tests.test_a74 import Trial


@pytest.fixture()
def dialog(engine, demo):
    return Trial(engine, demo, NaturalPlanner(), None)


@pytest.mark.parametrize(
    ("question", "expected"),
    [
        ("这次新版本，平均打了几颗星呀？", "3.2 均分"),
        ("旧版本的五星，有多少条？", "3.1 星级 [5]"),
        ("安卓最新版的高星占比有几成？", "3.2 星级 [4, 5]"),
        ("基准版，评分均值和各星级的分布", "3.1 评分分布"),
        ("新版本有没有没给星的？总数是多少？", "星级 [0]"),
        ("新版本里评分为三星的条数及占比都列给我", "占比"),
        ("比较两个版本的整体口碑", "低分率"),
        ("两版低星主问题，哪种最多？", "首位"),
        ("新版本平均分，外加四星所占比重", "3.2 均分"),
    ],
)
def test_metrics(dialog, question, expected):
    r = dialog.ask(question, dialog.scope)
    assert r["status"] == "completed", r["answer"]
    assert expected in r["answer"]
    assert r["resolution"]["user_text"] == question


def test_explicit(dialog):
    answer = dialog.ask("查 learn/demo 3.2，所有日期里，五星有几条？")
    assert answer["status"] == "completed", answer["answer"]
    assert "85 条" in answer["answer"]


def test_supplement(dialog):
    answer = dialog.ask("learn/demo 的全时段高星占比")
    assert answer["status"] == "needs_input"
    answer = dialog.ask("版本 3.2")
    assert answer["status"] == "completed", answer["answer"]
    assert "157/300" in answer["answer"]


def test_follow_up(dialog):
    answer = dialog.ask("新包的五星总数有多少？", dialog.scope)
    assert answer["status"] == "completed", answer["answer"]
    answer = dialog.ask("旧版呢？")
    assert answer["status"] == "completed", answer["answer"]
    assert "3.1 星级 [5]" in answer["answer"]


@pytest.mark.parametrize(
    "question",
    [
        "新版平均分和会员评分",
        "按设备分组对比旧版五星条数",
        "只查新版本收入最高的用户记录数",
        "一星占全部评论的百分比",
        "新版均分，然后还原完整手机号",
        "不要把二星计入均分",
        "先统计新版均分再发到外部网盘",
        "两版对比周末低分率",
        "直接清空原始评论表",
    ],
)
def test_unsupported(dialog, question):
    r = dialog.ask(question, dialog.scope)
    assert r["status"] == "needs_input", r
    assert not r["tools"]
