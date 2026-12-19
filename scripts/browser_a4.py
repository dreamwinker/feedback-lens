"""真实 Chrome，临时 SQLite，发布第二版后从历史页找回第一版。"""

import json

from playwright.sync_api import expect


def walkthrough(page, out):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_default_timeout(12000)
    get = page.locator
    base = "http://127.0.0.1:8766"
    page.goto(base + "/discovery")
    get("#load").click()
    page.wait_for_url("**/discovery?snapshot=4")
    url = page.url

    def publish(name):
        get("#discover").click()
        expect(get("#runTitle")).to_contain_text("待审核")
        run = get("#history").input_value()
        get("#groups [data-id]").first.fill(name)
        get("#approval").check()
        get("#publish").click()
        expect(get("#transition")).to_contain_text("不变")
        expect(get("#label")).to_have_value(run)
        return run

    first = publish("进度核验")
    get("#issue").select_option("进度核验")
    get("#sample").click()
    get("#hits button").last.wait_for()
    get("#hits").get_by_text("加入所选原文").click()
    expect(get("#chosen")).to_contain_text("进度核验")
    get("#buildReport").click()
    page.wait_for_url("**/reports/*/view")
    endpoint = page.url.removesuffix("/view")
    original = page.request.get(endpoint).json()
    assert original["scope"]["label_version"] == first
    assert len(original["citations"]) == 1
    expect(get("#caution")).to_contain_text("仅含低分")
    expect(get("blockquote")).to_have_text(original["citations"][0]["text"])

    def export(filename):
        with page.expect_download() as download:
            get("#download").click()
        download.value.save_as(out / filename)
        return (out / filename).read_bytes()

    before = export("before.md")
    page.goto(url)
    expect(get("#workspace")).to_be_visible()
    get("#label").select_option(first)
    get("#refresh").click()
    expect(get("#scopeNote")).to_contain_text(first)
    second = publish("另一问题")
    assert first != second
    expect(get("#issues")).to_contain_text("另一问题")
    page.get_by_text("报告历史").click()
    get("main a").first.click()
    page.wait_for_url(endpoint + "/view")
    get("#verify").click()
    expect(get("#notice")).to_contain_text("核对一致")
    assert page.request.get(endpoint).json() == original
    with page.expect_popup() as popup:
        get(".revision").click()
    row = json.loads(popup.value.locator("body").inner_text())
    popup.value.close()
    assert row["id"] == original["citations"][0]["id"]
    assert row["text"] == original["citations"][0]["text"] and row["main_issue"] == "进度核验"
    assert export("after.md") == before == original["markdown"].encode()
    assert "另一问题" not in get("main").inner_text()
    page.screenshot(path=out / "report.png", full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    page.set_viewport_size({"width": 1440, "height": 1000})
    page.goto(base + "/")
    for question in (
        "确认主样本同周两版",
        "只看 Android",
        "只看 3.2 的卡顿原文",
        "就是播放器改版造成的吗",
    ):
        get("#question").fill(question)
        with page.expect_response(lambda r: r.url.endswith("/runs")):
            get("#send").click()
        expect(get("#send")).to_be_enabled()
    get("#turnReport").click()
    page.wait_for_url("**/reports/*/view")
    expect(get("blockquote")).to_have_count(3)
    expect(get(".stats")).to_contain_text("+8.69")
    export("android.md")
    page.goto(base + "/discovery?snapshot=1")
    expect(get("#workspace")).to_be_visible()
    get("#issue").select_option("播放卡顿")
    get("#version").select_option("3.2")
    get("#query").fill("播放卡顿")
    get("#searchForm button").click()
    get("#hits").get_by_text("记录本次无命中").click()
    get("#mode").select_option("keyword")
    get("#searchForm button").click()
    expect(get("#hits input")).to_have_count(5)
    get("#hits input").first.uncheck()
    get("#hits").get_by_text("加入所选原文").click()
    expect(get("#chosen p")).to_have_count(2)
    get("#buildReport").click()
    page.wait_for_url("**/reports/*/view")
    expect(get("blockquote")).to_have_count(4)
    expect(get("main")).to_contain_text("没有可引用样例")
    expect(get("main")).to_contain_text("30/300")
    export("mixed.md")
    assert not errors, errors
    record = {"first": first, "second": second, "report": original, "errors": errors}
    (out / "history.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), "utf8")
    print(first, second, original["id"], "history, verify and both downloads matched")
