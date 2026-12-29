"""Explicit browser smoke for both A7.2 entry buttons and the legacy entry."""

import json
import os
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app


def test_structured_browser(engine, demo):
    out = Path(os.environ["A72_BROWSER_OUT"])
    out.mkdir(parents=True, exist_ok=True)
    url = "http://127.0.0.1:8797"
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(engine, OfflinePlanner()), host="127.0.0.1", port=8797, log_level="warning"
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    responses = {}
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(0.1)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1440, "height": 930})
            home = page.locator
            page.goto(f"{url}/?snapshot={demo}")
            home("#base").select_option("3.1")
            home("#target").select_option("3.2")
            home("#start").fill("2026-11-02")
            home("#end").fill("2026-11-08")
            home("#question").fill("新版有哪些好评？")
            with page.expect_response(lambda r: r.url.endswith("/runs")) as request:
                home("#sendStructured").click()
            responses["structured_home"] = request.value.json()
            expect(home("#answer")).to_contain_text("157/300")
            expect(home("#structuredEvidence a").first).to_be_visible()
            href = home("#structuredEvidence a").first.get_attribute("href")
            assert page.request.get(url + href).ok
            expect(home("#turnReport")).to_be_hidden()
            page.screenshot(path=str(out / "home.png"))
            home("#question").fill("查两版低分率")
            with page.expect_response(lambda r: r.url.endswith("/runs")) as request:
                home("#sendScoped").click()
            responses["legacy_home"] = request.value.json()
            expect(home("#turnReport")).to_be_visible()

            page.goto(f"{url}/analysis")
            expect(page.locator("#count")).to_contain_text("500")
            page.locator("#q").fill("只看五星")
            with page.expect_response(lambda r: r.url.endswith("/runs")) as request:
                page.locator("#askStructured").click()
            responses["structured_analysis"] = request.value.json()
            expect(page.locator("#answer")).to_contain_text("149/500")
            expect(page.locator("#structured")).to_be_visible()
            page.screenshot(path=str(out / "analysis.png"))

            def check(name, q, *texts):
                home("#q").fill(q)
                with page.expect_response(lambda r: r.url.endswith("/runs")) as request:
                    home("#askStructured").click()
                responses[name] = request.value.json()
                for text in texts:
                    expect(home("#answer")).to_contain_text(text)
                expect(home("#answer")).not_to_contain_text("None")
                page.screenshot(path=str(out / (name + ".png")))

            home("#mode").select_option("pair")
            home("#base").select_option("3.1")
            home("#target").select_option("3.2")
            check("late_mean", "新版均分，再给我五星占比", "1055/300", "85/300")
            check(
                "late_distribution",
                "先看新版评分分布，然后给我四星占比",
                "一星 33",
                "五星 85",
                "72/300",
            )
            check("mean", "新版好评平均分", "713/157", "4.54")
            check(
                "compound", "新版好评占比、均分和评分分布", "157/300", "713/157", "四星 72、五星 85"
            )
            check("issue", "新版登录差评有多少，给我原文", "「登录」8 条", "过阈值 4 条")
            home("#start").fill("2026-10-01")
            home("#end").fill("2026-10-02")
            check("empty", "新版评分分布", "无记录", "不可计算")
            from feedback_lens.ingest.service import confirm

            sid = confirm(
                engine,
                b"app,channel,external_id,version,posted_at,platform,rating,language,text\na,b,e,1,2026-11-02,iOS,,zh,ok",
            )
            page.reload()
            home("#snap").select_option(str(sid))
            check("missing", "评分分布、均分", "缺评 1", "不可计算")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=6)
        (out / "responses.json").write_text(
            json.dumps(responses, ensure_ascii=False, indent=2), encoding="utf8"
        )
