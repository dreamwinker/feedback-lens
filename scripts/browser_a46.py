"""离线验收。真实关页，独立 worker，服务端提交后只丢弃浏览器收到的响应。"""

import json
import os
import subprocess
import sys

from playwright.sync_api import expect


def walkthrough(page, out, db):
    base = "http://127.0.0.1:8766"
    browser = page.context.browser
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/discovery?snapshot=1")
    page.select_option("#issue", "播放卡顿")
    page.select_option("#version", "3.2")
    page.fill("#query", "播放卡顿")
    page.select_option("#mode", "keyword")
    page.click("#searchForm button")
    page.get_by_text("加入所选原文").click()
    page.click("#sample")
    page.get_by_text("加入所选原文").click()
    expect(page.locator("#chosen p")).to_have_count(2)
    page.click("#queueReport")
    expect(page.locator("[data-job] span")).to_contain_text("排队中")
    tid = page.locator("[data-job]").get_attribute("data-job")
    page.close()
    subprocess.run(
        [sys.executable, "-m", "feedback_lens.worker", "--once"],
        env=dict(os.environ, LENS_DATABASE_URL=str(db.url)),
        check=True,
        timeout=60,
    )
    page = browser.new_page(viewport={"width": 1280, "height": 920})
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(10000)
    page.goto(base + "/reports")
    get = page.locator
    expect(get("#job-" + tid + " span")).to_contain_text("已完成")
    get("#job-" + tid + " a").click()
    page.wait_for_url("**/reports/*/view")
    url = page.url
    with page.expect_download() as export:
        get("#download").click()
    export.value.save_as(out / "worker.md")

    def create():
        page.goto(url)
        get("#draftIssue").select_option("播放卡顿")
        get("#newDraft button").click()
        page.wait_for_url("**/drafts/*/view")
        return page.url.removesuffix("/view")

    did = create()
    original = page.request.get(did).json()
    assert original["revision_count"] < len(original["citations"]) == 15
    get("#title").fill("核对视频播放停顿")
    expect(get("#approve")).to_be_disabled()
    with page.expect_navigation():
        get("#saveDraft").click()
    expect(get("#title")).to_have_value("核对视频播放停顿")
    expect(get(".pill")).to_contain_text("第 2 版")
    get("#approve").click()
    expect(get("#feedback")).to_contain_text("勾选")
    page.screenshot(path=out / "draft.png", full_page=True)
    get("#confirm").check()
    receipts = []

    def drop_once(route):
        response = route.fetch()
        assert response.ok
        receipts.append(response.json())
        if len(receipts) == 1:
            route.abort("failed")
        else:
            route.fulfill(response=response)

    page.route("**/decision", drop_once)
    get("#approve").click()
    expect(get("#retry")).to_be_visible()
    assert page.request.get(did).json()["receipt"] == receipts[0]
    get("#retry").click()
    expect(get("#receipt")).to_be_visible()
    assert len(receipts) == 2 and receipts[0] == receipts[1]
    page.unroute("**/decision", drop_once)
    ticket = receipts[0]["ticket_id"]
    linked = create()
    get("#target").select_option(ticket)
    get("#confirm").check()
    get("#link").click()
    expect(get("#ticketId")).to_have_text(ticket)
    rejected = create()
    get("#confirm").check()
    get("#rejectDraft").click()
    expect(get("#receipt")).to_contain_text("未创建工单")
    page.goto(base + "/tickets")
    expect(get(".ticket")).to_have_count(1)
    expect(get(".draft")).to_have_count(3)
    page.screenshot(path=out / "tickets.png", full_page=True)
    get(".ticket").click()
    expect(get("#receipt a")).to_contain_text("关联草稿")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    assert not errors, errors
    record = {
        "task_id": tid,
        "report": url,
        "different_revisions": original["revision_count"],
        "source_links": len(original["citations"]),
        "responses": receipts,
        "errors": errors,
        "linked": page.request.get(linked).json()["receipt"],
        "rejected": page.request.get(rejected).json()["receipt"],
    }
    assert record["linked"]["decision"] == "linked" and record["rejected"]["decision"] == "rejected"
    (out / "flow.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf8")
    print("one ticket; two identical receipts; one link; one rejection")

    # 上述回执与计数已核对。另加一张登录工单，复查双方仅删句号的情况。
    page.set_viewport_size({"width": 1280, "height": 920})
    for topic in ["登录", "课程退款"]:
        page.goto(url)
        get("#draftIssue").select_option(topic)
        get("#newDraft button").click()
        page.wait_for_url("**/drafts/*/view")
        value = get("#phenomenon").input_value().removesuffix("。")
        get("#phenomenon").fill(value)
        with page.expect_navigation():
            get("#saveDraft").click()
        expect(get("#phenomenon")).to_have_value(value)
        expect(get("#target")).to_have_value("")
        expect(get("#confirm")).not_to_be_checked()
        if topic == "课程退款":
            expect(get("#target option")).to_have_count(1)
            page.screenshot(path=out / "tail.png", full_page=True)
            break
        get("#confirm").check()
        get("#approve").click()
        expect(get("#receipt")).to_be_visible()
    assert not errors, errors
