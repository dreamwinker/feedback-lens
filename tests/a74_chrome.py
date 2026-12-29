"""Real local Chrome, including a byte-for-byte download and local decisions."""

import json
import os
import threading
import time
from hashlib import sha256
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from feedback_lens.agent.plan import OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.reports import jobs


def test_report_chrome(engine, demo):
    out = Path(os.environ["A74_BROWSER_OUT"])
    out.mkdir(exist_ok=True, parents=True)
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(engine, None if os.getenv("A74_DEFAULT") else OfflinePlanner()),
            host="127.0.0.1",
            port=8799,
            log_level="warning",
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    log = []
    errors = []
    try:
        for _ in range(120):
            if server.started:
                break
            time.sleep(0.05)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome")
            page = browser.new_page(viewport={"width": 1440, "height": 980})
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.set_default_timeout(15000)
            l = page.locator
            home = f"http://127.0.0.1:8799/?snapshot={demo}"
            page.goto(home)
            l("#base").select_option("3.1")
            l("#target").select_option("3.2")

            def ask(question, first=False):
                l("#multiQuestion").fill(question)
                with page.expect_response(lambda r: r.url.endswith("/runs")) as res:
                    l("#multiConfirm" if first else "#multiSend").click()
                log.append(res.value.json())
                expect(l("#multiSend")).to_be_enabled()
                return log[-1]

            ask("什么类型的差评最多了？", True)
            ask("是新版才出现的吗？")
            cause = ask("这个问题是不是更新导致的？")
            expect(l("#multiStatus")).to_contain_text("是否由更新导致仍待日志、上线时间与对照验证")
            l("#multi").screenshot(path=str(out / "dialogue.png"))
            result = ask("帮我出报告")
            assert result["source_run_id"] == cause["run_id"]
            expect(l("#multiReceipt")).to_contain_text(result["report_id"])
            page.reload()
            l("#multiReceipt a").click()
            report = page.url
            expect(l("pre")).to_contain_text("因果未证")
            expect(l("pre")).to_contain_text("30/300")
            with page.expect_download() as download:
                l("#download").click()
            file = out / "review.md"
            download.value.save_as(file)
            checksum = sha256(file.read_bytes()).hexdigest()
            expect(l("code")).to_have_text(checksum)
            assert file.read_text(encoding="utf8") == l("pre").text_content()
            l("#verify").click()
            expect(l("#notice")).to_contain_text("核对一致")
            page.screenshot(path=str(out / "report.png"), full_page=True)

            def draft():
                l("#draftIssue").select_option("播放卡顿")
                l("#newDraft button").click()
                expect(l("#title")).to_be_visible()

            def choose(button):
                l("#confirm").check()
                with page.expect_response(lambda r: r.url.endswith("/decision")) as res:
                    l(button).click()
                assert res.value.status == 200
                expect(l("#receipt")).to_be_visible()
                receipt = page.request.get(page.url.removesuffix("/view")).json()["receipt"]
                expect(l("#receipt")).to_contain_text(receipt["operation_key"])
                log.append(receipt)
                return log[-1]

            draft()
            l("#title").fill("复核倍速播放停画面")
            l("#saveDraft").click()
            expect(l(".pill").first).to_contain_text("第 2 版")
            # Let the server commit, then drop only the response seen by Chrome.
            observed = []
            committed = []

            def observe(request):
                if request.url.endswith("/decision") or "/decisions/" in request.url:
                    observed.append([request.method, request.url])

            def lose(route):
                response = route.fetch()
                assert response.status == 200
                committed.append(response.json())
                route.abort()

            page.on("request", observe)
            page.route("**/decision", lose, times=1)
            l("#confirm").check()
            l("#approve").click()
            expect(l("#retry")).to_be_visible()
            l("#retry").click()
            expect(l("#receipt")).to_be_visible()
            first = committed[0]
            expect(l("#receipt")).to_contain_text(first["operation_key"])
            assert [x[0] for x in observed] == ["POST", "GET"]
            assert observed[1][1].endswith("/decisions/" + first["operation_key"])
            log.append({"lost_response": first, "recovery": observed.copy()})
            page.remove_listener("request", observe)
            assert first["ticket_id"]
            page.goto(report)
            draft()
            expect(page.get_by_text("本报告同主题已有工单", exact=False)).to_be_visible()
            l("#target").select_option(first["ticket_id"])
            assert choose("#link")["ticket_id"] == first["ticket_id"]
            page.screenshot(path=str(out / "linked.png"), full_page=True)
            page.goto(report)
            draft()
            assert choose("#rejectDraft")["ticket_id"] is None
            page.goto(home)
            expect(l("#multiReceipt")).to_contain_text(result["report_id"])
            ask("重新查双版低分")
            ask("再按点赞数排")
            assert ask("帮我出报告")["status"] == "needs_input"
            fresh = ask("重新查双版低分")
            with page.expect_response(lambda r: r.url.endswith("/reports/tasks")) as res:
                l("#multiQueue").click()
            queued = res.value.json()
            log.append(queued)
            assert res.value.status == 202 and queued["source_run_id"] == fresh["run_id"]
            l("#multiReceipt a").click()
            job = l("#job-" + queued["task_id"])
            expect(job).to_contain_text("排队中")
            assert jobs.execute(engine, *jobs.claim(engine))
            expect(job).to_contain_text("已完成")
            job.locator("a").click()
            expect(l("pre")).to_contain_text(fresh["run_id"])
            log.append({"browser": browser.version, "errors": errors, "sha256": checksum})
            assert not errors
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=8)
        (out / "responses.json").write_text(
            json.dumps(log, ensure_ascii=False, indent=1), encoding="utf8"
        )
