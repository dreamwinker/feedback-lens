import json

from playwright.sync_api import expect
from special import seed

from feedback_lens.semantics import step


def check(p, base, out, db):
    seed(db)
    errors = []
    p.on("pageerror", lambda e: errors.append(str(e)))
    p.on("dialog", lambda d: d.accept("本地复核") if d.type == "prompt" else d.accept())
    p.set_default_timeout(12000)
    p.goto(base + "/analysis")
    g = p.locator

    def cmd(id, action):
        with p.expect_response(lambda r: r.url.endswith("/command/" + action)) as res:
            g(id).click()
        assert res.value.ok, res.value.text()
        return res.value.json()

    try:
        expect(g("#count")).to_contain_text("519")
        g("#mode").select_option("pair")
        expect(g("#summary")).to_contain_text("12.01")
        g("#stars").select_option("5")
        expect(g("#count")).to_contain_text("150")
        g("#next").click()
        expect(g("#count")).to_contain_text("第 2 页")
        cmd("#startJob", "start")
        expect(g("#progress")).to_contain_text("519")
        cmd("#cancel", "cancel")
        expect(g("#progress")).to_contain_text("已取消 519")
        cmd("#retry", "retry")
        expect(g("#progress")).to_contain_text("排队 519")
        while step(db):
            pass
        g("#refresh").click()
        expect(g("#progress")).to_contain_text("已完成 519")
        g("#candidates").check()
        v = cmd("#publish", "publish")
        expect(g("#release")).to_have_value(v)
        g("#intent").select_option("投诉")
        expect(g("#count")).to_contain_text("· 1 条")
        expect(g("#rows")).to_contain_text("闪退")
        g("#q").fill("五星里有哪些投诉原文")
        g("#ask").click()
        expect(g("#answer")).to_contain_text("闪退")
        p.screenshot(path=str(out / "opinion.png"), full_page=True)
        g("#rows button").first.click()
        expect(g("#body")).to_contain_text("spec-00")
        cmd("#review", "decide")
        expect(g("#jobHistory")).to_contain_text("本地复核")
        cmd("#undo", "decide")
        g("#intent").select_option("")
        g("#stars").select_option("")
        expect(g("#count")).to_contain_text("519")
        cmd("#detect", "detect")
        expect(g("#comparison")).to_contain_text("9.48")
        group = g("#groups details").filter(has_text="更新后视频").first
        group.locator("summary").click()
        with p.expect_response(lambda r: r.url.endswith("/command/decide")) as r:
            group.get_by_text("排除", exact=True).click()
        assert r.value.ok
        expect(g("#comparison tr").last).to_contain_text("9.48")
        p.screenshot(path=str(out / "review.png"), full_page=True)
        key = cmd("#freeze", "freeze")
        expect(g("#frozen")).to_have_value(key)
        group.locator("summary").click()
        group.get_by_text("撤销", exact=True).click()
        expect(g("#comparison tr").last).to_contain_text("12.01")
        g("#openRecord").click()
        expect(g("#log")).to_contain_text('"verified": true')
        with p.expect_download() as download:
            g("#export").click()
        download.value.save_as(out / "export.json")
        exported = json.loads((out / "export.json").read_text())
        assert exported["columns"]["human"]["delta"] == 9.48
        assert all("rows" not in v for v in exported["columns"].values())
        assert not errors, errors
        (out / "ui.json").write_text(
            json.dumps({"release": v, "record": key, "errors": errors, "verified": True})
        )
    finally:
        print(g("#msg").inner_text(), errors, flush=True)
        p.screenshot(path=str(out / "last.png"))
