import pytest
from fastapi.testclient import TestClient

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app


class BroadPlanner:
    name = "test-double"

    def propose(self, q):
        return {"action": "compare", "platform": "all"}


@pytest.fixture
def ask(engine, demo):
    def send(q, platform="", model=False, days=3):
        confirmed = {
            "snapshot_id": demo,
            "platform": platform,
            "base": "3.1",
            "target": "3.2",
            "start": "2026-11-02",
            "end": f"2026-11-{1 + days:02}",
        }
        with TestClient(create_app(engine, BroadPlanner() if model else OfflinePlanner())) as c:
            sid = c.post("/sessions").json()["session_id"]
            return c.post(
                f"/sessions/{sid}/runs", json={"question": q, "confirmed": confirmed}
            ).json()

    return send


def test_explicit_platform(ask):
    r = ask("苹果端差评率", "iOS", True)
    assert r["proposal"]["platform"] == "all" and r["scope"]["platform"] == "iOS"
    assert r["platform_correction"]
    for q in ["查差评", "安卓差评", "苹果和安卓低分", "排除苹果低分", "全平台苹果差评"]:
        assert ask(q, "iOS", True)["status"] == "needs_input"


@pytest.mark.parametrize(
    "q", ["所选连续三天的低分率", "选中的3天内差评有多少", "圈定三天的低分数", "一星与二星合计占比"]
)
def test_confirmed_duration(ask, q):
    assert ask(q)["status"] == "completed"


@pytest.mark.parametrize(
    "q",
    [
        "近三天低分",
        "所选两天的低分",
        "所选三天之后的差评",
        "2026-11-02这一天低分",
        "选中的三天和上周比较",
        "之前三天差评",
        "去掉安卓之后的差评",
    ],
)
def test_date_conflict(ask, q):
    assert ask(q)["status"] == "needs_input"


def test_day_and_evidence(ask):
    assert ask("2026年11月2日这一天低分率", days=1)["status"] == "completed"
    assert ask("再看两版全部主题原话")["status"] == "completed"
    assert ask("拆解各平台低分率")["metrics"]["platforms"]
    assert ask("拆解各平台低分率", "iOS")["status"] == "needs_input"
