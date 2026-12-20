"""显式指定此文件执行。真实 Chrome + 本机 Qwen，使用与 pytest 相同的隔离库。"""

import json
import os
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from evals.a6.probe import scope
from feedback_lens.agent.model import LocalPlanner
from feedback_lens.api import create_app
from tests.test_a6_r1 import CASES


def test_chrome(engine, demo):
    out = Path(os.environ["A6_R1"]) / ("chrome-" + engine.dialect.name)
    out.mkdir()
    url = "http://127.0.0.1:8795"
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(engine, LocalPlanner()), host="127.0.0.1", port=8795, log_level="warning"
        )
    )
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    rows = []
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome")
        p = b.new_page(viewport={"width": 1440, "height": 930})
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            g = p.locator
            p.goto(url + f"/?snapshot={demo}")
            for k in ["base", "target", "platform"]:
                g("#" + k).select_option(scope[k])
            for k in ["start", "end"]:
                g("#" + k).fill(scope[k])
            for i, q in enumerate(
                ["只看两星", "只看满分评价", "查看登录原文", "只看投诉", "只看评分为4或5的评论"]
            ):
                g("#question").fill(q)
                with p.expect_response(lambda r: r.url.endswith("/runs")) as response:
                    g("#sendScoped").click()
                expect(g("#send")).to_be_enabled()
                r = response.value.json()
                expect(g("#answer")).to_have_text(r["answer"])
                visible = g("#turnReport").is_visible()
                rows.append(
                    {
                        "q": q,
                        "answer": r["answer"],
                        "button": visible,
                        "calls": r["model_requests"],
                        "ok": visible == (i == 2) and (i == 2 or not g("#report").is_visible()),
                    }
                )
                p.screenshot(path=str(out / f"home-{i}.png"))
                if not visible and i in (0, 1, 4):
                    assert [x["hit"] for x in r["ratings"]["groups"]] == {
                        0: [11, 21],
                        1: [64, 85],
                        4: [120, 157],
                    }[i]
                if i == 2:
                    g("#platform").select_option("Android")
                    expect(g("#turnReport")).to_be_hidden()
                    g("#platform").select_option("")
                    rows[-1]["stale_cleared"] = True
                if i == 1 and visible:
                    with p.expect_response(lambda r: r.url.endswith("/reports")) as resp:
                        g("#turnReport").click()
                    rows[-1]["write"] = resp.value.status
                    p.wait_for_url("**/view")
                    p.screenshot(path=str(out / "wrong-report.png"))
                    break
            for i, q in enumerate([*list(CASES)[:6], "1分到2分"]):
                p.goto(url + "/analysis")
                expect(g("#count")).to_contain_text("500 条")
                g("#q").fill(q)
                with p.expect_response(lambda r: r.url.endswith("/runs")) as resp:
                    g("#ask").click()
                r = resp.value.json()
                expect(g("#answer")).to_have_text(r["answer"])
                stars = g("#stars").input_value()
                n = [149, 0, None, None, None, 277, 74][i]
                ok = (
                    (r["status"] == "needs_input" and stars == "")
                    if n is None
                    else stars == ["5", "0", "", "", "", "4,5", "1,2"][i]
                    and f"· {n} 条" in g("#count").inner_text()
                )
                rows.append(
                    {
                        "analysis": q,
                        "answer": r["answer"],
                        "filter": stars,
                        "detail": g("#count").inner_text(),
                        "ok": ok,
                    }
                )
                p.screenshot(path=str(out / f"analysis-{i}.png"))
            assert len(rows) == 12 and all(x["ok"] for x in rows)
        finally:
            (out / "browser.json").write_text(
                json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf8"
            )
            b.close()
            server.should_exit = True
            t.join(10)
