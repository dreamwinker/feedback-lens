from feedback_lens.topics.discovery import classify, cluster, discover
from feedback_lens.topics.lexical import UNKNOWN


def test_unclassified_only_and_singletons():
    docs = ["密码重置之后无法进入账户", "松鼠跳树枝", "松鼠跳树枝啊", "星空无垠"]
    r = discover(docs, "tfidf")
    assert r["predictions"][0] == "登录" and 0 not in r["pool"]
    assert r["pool"] == [1, 2, 3]
    group = r["clusters"]["groups"][0]
    assert set(group["members"]) == {0, 1}
    assert group["nearest_other"] == 2 and r["clusters"]["noise"] == [2]


def test_no_forced_group():
    assert cluster([], "tfidf")["groups"] == []
    assert classify(["陌生字句"], "tfidf") == [UNKNOWN]
    assert cluster(["完全相同", "完全相同"], "tfidf")["groups"][0]["nearest_other"] is None
