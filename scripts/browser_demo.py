"""本机独立临时库，真实 HTTP 和无头 Chrome，不修改日常演示快照。"""

import argparse
import json
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright

from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, ROOT, database
from feedback_lens.storage.schema import metadata


def run(page, out):
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on(
        "request",
        lambda r: (
            errors.append("non-local request")
            if not r.url.startswith("http://127.0.0.1:8766/")
            else None
        ),
    )
    page.set_default_timeout(6000)
    page.goto("http://127.0.0.1:8766/")
    get = page.locator
    expect(get("#delta")).to_have_text("+8")
    expect(get("#total")).to_have_text("· 74 条")
    expect(get("#topics tr").first).to_contain_text("+7")
    page.screenshot(path=out / "overview.png")
    # 点击渲染出来的第二根柱，验证事件及关联原文。
    box = get("#chart").bounding_box()
    page.mouse.click(box["x"] + 85, box["y"] + box["height"] * 0.6)
    expect(get("#total")).to_have_text("· 54 条")
    get("#next").click()
    expect(get("#page")).to_have_text("2 / 6")
    get("#platform").select_option("Android")
    expect(get("#report")).to_be_hidden()
    get("#filters button").click()
    expect(get("#report")).to_be_visible()
    get("#topics button").get_by_text("播放卡顿").click()
    get("#quoteVersion").select_option("3.2")
    expect(get("#records article").first).to_be_visible()
    expect(get("#records article").first).to_contain_text("Android")
    expect(get("#total")).to_have_text("· 15 条")
    result = {"android": get("#counts").inner_text(), "playback": get("#total").inner_text()}
    page.screenshot(path=out / "android.png")
    get("#snap").select_option("2")
    expect(get("#delta")).to_have_text("0")
    expect(get("#total")).to_contain_text("30 条")
    page.screenshot(path=out / "volume.png")
    get("#snap").select_option("3")
    expect(get("#warning")).to_contain_text("平台构成差异")
    get(".summary summary").click()
    page.screenshot(path=out / "mix.png")
    get("#open").click()
    previous = page.url
    get("#file").set_input_files(DATA / "conflict.csv")
    get("#importForm button").first.click()
    expect(get("#preview")).to_contain_text("冲突 2")
    expect(get("#confirm")).to_be_disabled(timeout=1200)
    expect(get("#preview")).to_contain_text("无有效行")
    expect(get("#upload")).to_be_visible()
    assert page.url == previous
    page.screenshot(path=out / "conflict.png")
    get("#file").set_input_files(DATA / "edges.csv")
    get("#importForm button").first.click()
    expect(get("#preview")).to_contain_text("冲突 2")
    page.screenshot(path=out / "preview.png")
    expect(get("#preview")).to_contain_text("新增 4")
    get("#confirm").click()
    page.wait_for_url("**/?snapshot=4")
    expect(get("#delta")).to_have_text("不可计算")
    expect(get("#exclusions")).to_contain_text("未知版本 1 条")
    expect(get("#total")).to_have_text("· 2 条")
    expect(get("#records")).to_contain_text("[手机]")
    page.screenshot(path=out / "zero.png")
    get("#open").click()
    get("#file").set_input_files(DATA / "reviews.csv")
    get("#importForm button").first.click()
    expect(get("#preview")).to_contain_text("重复 500")
    get("#confirm").click()
    page.wait_for_url("**/?snapshot=1")
    expect(get("#delta")).to_have_text("+8")
    get('[data-q="新版差评是不是更多了"]').click()
    expect(get("#bindScope")).to_be_visible(timeout=45000)
    expect(get("#report")).to_be_hidden()
    page.screenshot(path=out / "clarify.png")
    get("#bindScope").click()
    expect(get("#answer")).to_contain_text("+8 个百分点", timeout=45000)
    get('[data-q="只看 Android"]').click()
    expect(get("#answer")).to_contain_text("+8.69", timeout=45000)
    get('[data-q="只看 3.2 的卡顿原文"]').click()
    expect(get("#answer")).to_contain_text("15 条", timeout=45000)
    expect(get("#total")).to_have_text("· 15 条")
    expect(get("#records article").first).to_contain_text("Android")
    expect(get("#quoteVersion")).to_have_value("3.2")
    expect(get("#trace")).to_contain_text("find_evidence")
    page.screenshot(path=out / "dialogue.png")
    get('[data-q="就是播放器改版造成的吗"]').click()
    expect(get("#answer")).to_contain_text("无法确认", timeout=45000)
    expect(get("#report")).to_be_hidden()
    expect(get("#trace")).to_contain_text("依据修订")

    def ask(question):
        get("#question").fill(question)
        with page.expect_response(lambda r: r.url.endswith("/runs"), timeout=45000):
            get("#send").click()
        expect(get("#send")).to_be_enabled()

    for question, name in [
        ("是退款流程改版造成的吗", "cross-topic"),
        ("比较 2026-12 的差评", "partial-date"),
    ]:
        ask("只看 3.2 的卡顿原文")
        expect(get("#report")).to_be_visible()
        expect(get("#total")).to_have_text("· 15 条")
        ask(question)
        page.screenshot(path=out / (name + ".png"))
        expect(get("#bindScope")).to_be_visible()
        expect(get("#report")).to_be_hidden()
        expect(get("#trace")).not_to_contain_text("依据修订")
        expect(get("#trace")).not_to_contain_text("query_metrics")
        expect(get("#plan")).not_to_contain_text("revision_ids")
        expect(get("#answer")).not_to_contain_text("+8")
        expect(get("#answer")).not_to_contain_text("播放器")
        if name == "partial-date":
            expect(get("#answer")).to_contain_text("日期")
    ask("改看 iOS 的原文")
    expect(get("#total")).to_have_text("· 15 条")
    expect(get("#quoteVersion")).to_have_value("3.2")
    expect(get("#quoteTopic")).to_have_value("播放卡顿")
    expect(get("#records article").first).to_contain_text("iOS")
    get("#question").fill("比较 3.1 和 9.9 的差评")
    get("#send").click()
    expect(get("#answer")).to_contain_text("可选版本", timeout=45000)
    get("#question").fill("比较 2026-12-01 至 2026-12-07 的低分率")
    get("#send").click()
    expect(get("#answer")).to_contain_text("不可计算", timeout=45000)
    get("#resetChat").click()
    get("#platform").select_option("")
    ask("只看 Android")
    expect(get("#bindScope")).to_be_visible()
    expect(get("#platform")).to_have_value("Android")
    get("#start").fill("2026-11-02")
    get("#end").fill("2026-11-08")
    get("#bindScope").click()
    expect(get("#answer")).to_contain_text("+8.69", timeout=45000)
    ask("只看 3.2 的退款原文")
    expect(get("#answer")).to_contain_text("0 条")
    expect(get("#total")).to_have_text("· 0 条")
    expect(get("#quoteTopic")).to_have_value("课程退款")
    expect(get("#records article")).to_have_count(0)
    page.screenshot(path=out / "empty-topic.png")

    # 每个复现点从独立会话开始。即使一个失败，也记录另外两个的实际页面状态。
    scope_checks = {}
    for name, question in [
        ("R4a", "只看 3.2 的升级原文"),
        ("R5a", "比较前两天的差评"),
        ("R5b", "比较 2026-11-02 和 2026-11-08 这两天的差评"),
    ]:
        get("#resetChat").click()
        ask("确认主样本同周两版")
        expect(get("#report")).to_be_visible()
        expect(get("#total")).to_have_text("· 74 条")
        ask(question)
        page.screenshot(path=out / (name + ".png"))
        state = {
            "question": question,
            "answer": get("#answer").inner_text(),
            "trace": get("#trace").inner_text(),
            "clarify": get("#bindScope").is_visible(),
            "report_hidden": get("#report").is_hidden(),
            "no_revisions": "revision_ids" not in get("#plan").text_content()
            and "依据修订" not in get("#trace").inner_text(),
        }
        scope_checks[name] = state
        ask("比较 2026-11-02 至 2026-11-08 的差评")
        expect(get("#report")).to_be_visible()
        expect(get("#answer")).to_contain_text("+8 个百分点")
        state["recovered"] = True
    (out / "scope.json").write_text(
        json.dumps(scope_checks, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for name, state in scope_checks.items():
        assert state["clarify"] and state["report_hidden"] and state["no_revisions"], name
        assert not any(tool in state["trace"] for tool in ("query_metrics", "find_evidence"))
        assert "+8" not in state["answer"]

    get("#resetChat").click()
    get("#filters button").click()
    expect(get("#report")).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(350)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "mobile overflow"
    page.screenshot(path=out / "mobile.png")
    assert not errors, errors
    result.update(
        verified=[
            "chart-click",
            "page-2",
            "android",
            "volume",
            "mix",
            "conflict-blocked",
            "edge-preview",
            "new-confirm",
            "zero-denominator",
            "replay",
            "mobile-width",
            "clarify",
            "bind",
            "change-platform",
            "scoped-quotes",
            "cause",
            "cross-topic",
            "partial-date",
            "inherit-evidence",
            "unknown-version",
            "empty-window",
            "pending-platform",
            "empty-topic",
        ],
        scope_verified=list(scope_checks),
        errors=errors,
    )
    (out / "browser.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(result, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--a3", action="store_true")
    parser.add_argument("--a4", action="store_true")
    parser.add_argument("--a46", action="store_true")
    parser.add_argument("--out", type=Path, default=ROOT / "work/browser")
    args = parser.parse_args()
    args.out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=args.out) as folder:
        db = database(f"sqlite:///{folder}/browser.db")
        metadata.create_all(db)
        for filename in ["reviews.csv", "volume.csv", "mix.csv"]:
            confirm(db, (DATA / filename).read_bytes())
        server = uvicorn.Server(
            uvicorn.Config(create_app(db), host="127.0.0.1", port=8766, log_level="warning")
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if not thread.is_alive():
                    raise RuntimeError("演示服务启动失败")
                if server.started:
                    break
                time.sleep(0.1)
            assert server.started
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chrome", headless=True)
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                if args.a46:
                    from browser_a46 import walkthrough

                    walkthrough(page, args.out, db)
                elif args.a4:
                    from browser_a4 import walkthrough

                    walkthrough(page, args.out)
                elif args.a3:
                    from browser_a3 import walkthrough

                    walkthrough(page, args.out)
                else:
                    run(page, args.out)
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            assert not thread.is_alive()
            db.dispose()
    print("browser test passed, server stopped and temp db removed")


if __name__ == "__main__":
    main()
