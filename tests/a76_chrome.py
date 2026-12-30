"""Explicit integration smoke test. Uses real local Chrome, optional E5 and llama.cpp."""

import json
import os
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from feedback_lens.api import create_app


def test_research_chrome(engine, demo):
    live = os.getenv("LENS_MODEL") == "qwen4b"
    out = Path(os.environ["A76_BROWSER_OUT"])
    out.mkdir(exist_ok=False, parents=True)
    server = uvicorn.Server(
        uvicorn.Config(create_app(engine), host="127.0.0.1", port=8796, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        for _ in range(200):
            if server.started:
                break
            time.sleep(0.05)
        assert server.started
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1280, "height": 970})
            page.set_default_timeout(190000)
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(f"http://127.0.0.1:8796/?snapshot={demo}")
            l = page.locator
            l("#base").select_option("3.1")
            l("#target").select_option("3.2")
            l("#research > summary").click()
            if not live:
                l("#researchMode").select_option("rules")

            def submit(step, selector, question=None):
                if question:
                    l("#researchQuestion").fill(question)
                with page.expect_response(lambda r: r.url.endswith("/research")) as event:
                    l(selector).click()
                response = event.value
                assert response.ok, response.text()
                data = response.json()
                data.pop("cursor", None)
                (out / (step + ".json")).write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                return data

            first = submit(
                "first",
                "#researchForm button:first-of-type",
                "新版视频播放时老是转圈，用户怎么描述，有相反体验吗？",
            )
            assert first["total"] == 300 and first["claims"]
            if live:
                assert len(first["model_seconds"]) >= 2
                assert {c["role"] for c in first["claims"]} == {"正面", "负面"}
                assert any("播放不卡了" in e["text"] for e in first["evidence"])
            else:
                assert first["model_seconds"] == []
            expect(l("#researchResults article").first).to_contain_text("3.52")
            follow = submit(
                "follow",
                "#researchForm button:first-of-type",
                "对比新旧两个版本，这个问题之前也有吗？",
            )
            assert follow["paired"] and {r["version"] for r in follow["evidence"]} == {"3.1", "3.2"}
            result = submit("draft", "#researchDraft")
            assert result["intent"] == "brief" and result["claims"]
            article = l("#researchResults article").first
            expect(article).to_contain_text("尚未建单")
            with page.expect_download() as download:
                article.get_by_text("下载待审核草稿").click()
            download.value.save_as(out / "draft.md")
            assert (out / "draft.md").read_text(encoding="utf-8") == result["draft"]
            article.screenshot(path=str(out / "draft.png"))
            with page.expect_popup() as popup:
                article.locator("a").first.click()
            popup.value.wait_for_load_state()
            assert "/analysis/revision/" in popup.value.url
            popup.value.close()
            l("#researchMode").select_option("rules" if live else "vectors")
            expect(l("#researchDraft")).to_be_disabled()
            expect(l("#researchResults article")).to_have_count(0)
            l("#researchMode").select_option("rules")
            inspected = submit("inspect", "#researchInspect")
            assert len(inspected["reviews"]) == 12
            expect(l("#researchResults article").first).to_contain_text("正文复核")
            if live:
                l("#researchMode").select_option("full")
                discovered = submit("discovery", "#researchDiscover")
                assert "groups" in discovered
            browser.close()
            assert not errors
    finally:
        server.should_exit = True
        thread.join(8)
