"""与 browser_demo.py 共用临时库和 Chrome。"""

import json
import os

from playwright.sync_api import expect


def walkthrough(page, out):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(15000)
    get = page.locator
    page.goto("http://127.0.0.1:8766/")
    page.get_by_text("反馈发现", exact=True).click()
    get("#load").click()
    page.wait_for_url("**/discovery?snapshot=4")
    expect(get("#metrics")).to_contain_text("8 / 8")
    get("#breakdown").evaluate("(el)=>el.open=true")
    expect(get("#issues")).to_contain_text("未分类")
    old = get("#issues").inner_text()
    get("#query").fill("学习进度")
    get("#searchForm button").click()
    expect(get("#hits .cite").first).to_be_visible()
    get("#hits .cite").first.click()
    expect(get("#revision")).to_be_visible()
    get("#revision button").click()
    get("#version").select_option("3.2")
    expect(get("#hits")).to_be_empty()
    get("#discover").click()
    expect(get("#runTitle")).to_contain_text("待审核")
    block = get("#groups section").first
    expect(block.locator(".contrast")).to_be_visible()
    expect(block).to_contain_text("代表原文")
    suggestion = None
    if os.getenv("LENS_MODEL") == "local":
        block.get_by_text("本机 Qwen 建议名称").click()
        expect(block).to_contain_text("模型建议", timeout=45000)
        suggestion = block.locator(".row small").first.inner_text()
        assert block.locator("[data-id]").first.input_value() == ""
    page.screenshot(path=out / "discovery.png", full_page=True)
    get("#reject").click()
    expect(get("#notice")).to_contain_text("勾选")
    get("#approval").check()
    get("#reject").click()
    expect(get("#notice")).to_contain_text("已拒绝")
    assert get("#issues").inner_text() == old
    get("#discover").click()
    expect(get("#runTitle")).to_contain_text("待审核")
    expect(get("#runTitle")).to_be_visible()
    run = get("#history").input_value()
    assert run and run in get("#runTitle").inner_text()
    block.locator("input").first.fill("学习进度异常")
    block.get_by_text("填入本组").click()
    get("#approval").check()
    get("#publish").click()
    expect(get("#transition")).to_contain_text("不变")
    expect(get("#issues")).to_contain_text("学习进度异常")
    new = get("#issues").inner_text()
    change = get("#transition").inner_text()
    expect(get("#label")).to_have_value(run)
    page.screenshot(path=out / "published.png")
    get("#label").select_option("")
    expect(get("#workspace")).to_be_hidden()
    get("#refresh").click()
    expect(get("#workspace")).to_be_visible()
    assert get("#issues").inner_text() == old
    get("#history").select_option(run)
    get("#restore").click()
    expect(get("#runTitle")).to_contain_text("已发布")
    expect(get("#actions")).to_be_hidden()
    if os.getenv("LENS_TEST_E5") == "1":
        get("#mode").select_option("hybrid")
        get("#query").fill("两台设备的学习进度对不上")
        get("#searchForm button").click()
        expect(get("#hits")).to_contain_text("两台设备的学习进度对不上", timeout=35000)
        get("#method").select_option("vector")
        get("#discover").click()
        expect(get("#runTitle")).to_contain_text("待审核 · vector", timeout=35000)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), "mobile overflow"
    assert not errors, errors
    report = {
        "source": "automated browser on synthetic lab",
        "before": old,
        "after": new,
        "change": change,
        "restored": True,
        "suggestion": suggestion,
        "e5": os.getenv("LENS_TEST_E5") == "1",
        "errors": errors,
    }
    (out / "results.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8"
    )
    print(report)
