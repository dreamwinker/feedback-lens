"""Explicit Chrome check with a controllable slow planner and real HTTP."""

import json
import os
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app


class Gate(OfflinePlanner):
    def __init__(self):
        self.hold = threading.Event()
        self.hold.set()
        self.started = threading.Event()

    def propose_tools(self, *args):
        self.started.set()
        self.hold.wait(12)
        raise TimeoutError()


def test_multiturn_chrome(engine, demo):
    out = Path(os.environ["A73_BROWSER_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    planner = Gate()
    url = "http://127.0.0.1:8798"
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(engine, planner), host="127.0.0.1", port=8798, log_level="warning"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    log = []
    errors = []
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.05)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            l = page.locator
            status = l("#multiStatus")

            def ask(q, expected, confirm=False):
                l("#multiQuestion").fill(q)
                with page.expect_response(lambda r: r.url.endswith("/runs")) as response:
                    l("#multiConfirm" if confirm else "#multiSend").click()
                log.append(response.value.json())
                expect(status).to_contain_text(expected)
                expect(l("#multiSend")).to_be_enabled()

            page.goto(url + f"/?snapshot={demo}&contract=a7.3")
            l("#base").select_option("3.1")
            l("#target").select_option("3.2")
            ask("新版登录差评有多少", "8/54", True)
            page.reload()
            expect(status).to_contain_text("8/54")
            ask("给我原文", "登录低分候选 8 条")
            ask("帮我出报告", "尚未生成正式报告")
            assert log[-1]["source_run_id"] == log[-2]["run_id"]
            ask("重新查新版均分，再给我五星占比", "85/300")
            page.reload()
            expect(status).to_contain_text("85/300")
            l("#multiMembers").get_by_text("均分计分成员（分母） 300").click()
            expect(l("#multiPage")).to_contain_text("300 条")
            l("#multi").screenshot(path=str(out / "metrics.png"))
            ask("条数", "多个指标范围")
            page.reload()
            expect(status).to_contain_text("多个指标范围")
            ask("帮我出报告", "没有当前可用")
            for follow in ("新版的原文", "只看安卓呢", "旧版有多少", "全平台呢"):
                ask(follow, "多个指标范围")
                assert not log[-1]["tools"] and not log[-1]["model_requests"]
                page.reload()
                expect(status).to_contain_text("多个指标范围")
                expect(l("#multiResult")).to_be_hidden()
                ask("出报告", "没有当前可用")
                assert not log[-1].get("source")
            l("#multi").screenshot(path=str(out / "pending.png"))
            ask("新版五星有多少", "85 条")
            ask("出报告", "尚未生成正式报告")
            assert log[-1]["source_run_id"] == log[-2]["run_id"]
            with page.expect_response(lambda r: r.url.endswith("/reset")):
                l("#multiReset").click()
            ask("什么类型的差评最多了？", "36/74", True)
            l("#multiMembers").get_by_text("播放卡顿 36", exact=True).click()
            expect(l("#multiPage")).to_contain_text("36 条")
            l("#multiPage").get_by_text("下一页").click()
            expect(l("#multiPage")).to_contain_text("第 2 页")
            page.screenshot(path=str(out / "members.png"))
            ask("是新版才出现的吗？", "旧版已有")
            page.reload()
            expect(status).to_contain_text("旧版已有")
            ask("这个问题是不是更新导致的？", "仍待")
            with page.expect_response(lambda r: r.url.endswith("/runs")) as response:
                l("#multiSource").click()
            log.append(response.value.json())
            expect(status).to_contain_text("尚未生成正式报告")
            page.screenshot(path=str(out / "source.png"))
            ask("按点赞数排", "未核实")
            expect(l("#multiResult")).to_be_hidden()
            page.reload()
            expect(status).to_contain_text("未核实")
            ask("帮我出报告", "没有当前可用")
            ask("重新查双版低分", "54/300")
            for action in ["cancel", "platform", "reset"]:
                planner.started.clear()
                planner.hold.clear()
                l("#multiQuestion").fill("版本更新整体评价如何")
                with page.expect_response(
                    lambda r: (
                        r.url.endswith("/runs")
                        and r.request.post_data_json["question"] == "版本更新整体评价如何"
                    )
                ) as late:
                    l("#multiSend").click()
                    assert planner.started.wait(5)
                    if action == "cancel":
                        l("#multiCancel").click()
                        expect(status).to_contain_text("已取消")
                    elif action == "platform":
                        l("#platform").select_option("Android")
                        expect(status).to_contain_text("筛选已修改")
                        ask("只看新版好评", "77/155", True)
                    else:
                        with page.expect_response(lambda r: r.url.endswith("/reset")):
                            l("#multiReset").click()
                    planner.hold.set()
                log.append(late.value.json())
                assert log[-1]["status"] == "cancelled"
                page.reload()
                if action == "platform":
                    expect(status).to_contain_text("77/155")
                    expect(l("#multiScope")).to_contain_text("Android")
                else:
                    expect(l("#multiResult")).to_be_hidden()
                    expect(status).to_contain_text("已取消" if action == "cancel" else "请先确认")
                    ask("帮我出报告", "没有当前可用")
            page.goto(url + "/analysis?contract=a7.3")
            expect(l("#count")).to_contain_text("500")
            l("#mode").select_option("pair")
            ask("版本更新整体评价如何", "20/200", True)
            ask("只看安卓呢？", "24/155")
            expect(l("#multiTable")).to_contain_text("155")
            ask("暂排这些疑似评论后还成立吗？", "交集为空")
            l("#multi").screenshot(path=str(out / "analysis.png"))
            assert not errors, errors
            log.append({"version": browser.version, "errors": errors})
            browser.close()
    finally:
        planner.hold.set()
        server.should_exit = True
        thread.join(timeout=6)
        (out / "responses.json").write_text(
            json.dumps(log, ensure_ascii=False, indent=1), encoding="utf8"
        )
