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
from tests.test_a6_tail import BAD, LOW


def test_chrome(engine, demo):
    out = Path(os.environ["A6_R1"]) / ("tail-chrome-" + engine.dialect.name)
    out.mkdir()
    url = "http://127.0.0.1:8796"
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(engine, LocalPlanner()), host="127.0.0.1", port=8796, log_level="warning"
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
            for i, q in enumerate([*BAD[:2], LOW, "查看登录原文"]):
                g("#question").fill(q)
                with p.expect_response(lambda r: r.url.endswith("/runs")) as resp:
                    g("#sendScoped").click()
                expect(g("#send")).to_be_enabled()
                r = resp.value.json()
                expect(g("#answer")).to_have_text(r["answer"])
                visible = g("#turnReport").is_visible()
                ok = (
                    visible and r["status"] == "completed"
                    if i >= 2
                    else not visible
                    and not g("#report").is_visible()
                    and r["status"] == "needs_input"
                    and not r.get("metrics")
                )
                rows.append(
                    {
                        "q": q,
                        "answer": r["answer"],
                        "button": visible,
                        "calls": r["model_requests"],
                        "ok": ok,
                    }
                )
                p.screenshot(path=str(out / f"home-{i}.png"))
                if visible and i == 1:
                    with p.expect_response(lambda r: r.url.endswith("/reports")) as report:
                        g("#turnReport").click()
                    rows[-1]["write"] = report.value.status
                    p.wait_for_url("**/view")
                    p.screenshot(path=str(out / "wrong-report.png"))
                    break
            p.goto(url + "/analysis")
            expect(g("#count")).to_contain_text("500 条")
            for i, q in enumerate(BAD[:2]):
                g("#q").fill(q)
                with p.expect_response(lambda r: r.url.endswith("/runs")) as resp:
                    g("#ask").click()
                r = resp.value.json()
                expect(g("#answer")).to_have_text(r["answer"])
                stars = g("#stars").input_value()
                detail = g("#count").inner_text()
                rows.append(
                    {
                        "analysis": q,
                        "answer": r["answer"],
                        "detail": detail,
                        "stars": stars,
                        "ok": r["status"] == "needs_input" and not stars and "500 条" in detail,
                    }
                )
                p.screenshot(path=str(out / f"analysis-{i}.png"))
            assert len(rows) == 6 and all(x["ok"] for x in rows)
        finally:
            (out / "browser.json").write_text(
                json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf8"
            )
            b.close()
            server.should_exit = True
            t.join(10)
