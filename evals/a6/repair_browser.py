"""Chrome + Qwen，真实 Worker 子进程，复现编辑与范围错位。"""

import csv
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright
from probe import app, scope

from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA


def check(p, base, folder, out, red):
    g = p.locator
    log = {}
    p.on("dialog", lambda d: d.accept("人工核对") if d.type == "prompt" else d.accept())
    p.set_default_timeout(12000)

    def cmd(id, action):
        with p.expect_response(lambda r: r.url.endswith("/command/" + action)) as res:
            g("#" + id).click()
        assert res.value.ok, res.value.text()
        return res.value.json()

    def wait(id, n):
        expect(g("#" + id)).to_contain_text(n)

    def capture(name):
        p.screenshot(path=str(out / (name + ".png")), full_page=True)

    p.goto(base + "/?snapshot=1")
    for k in ["base", "target", "platform"]:
        g("#" + k).select_option(scope[k])
    for k in ["start", "end"]:
        g("#" + k).fill(scope[k])
    g("#question").fill("只看两星")
    with p.expect_response(lambda r: r.url.endswith("/runs")) as r:
        g("#sendScoped").click()
    expect(g("#send")).to_be_enabled()
    log["stars"] = [r.value.json()["answer"], g("#turnReport").is_visible()]
    capture("stars")
    p.goto(base + "/analysis")
    g("#snap").select_option("1")
    wait("count", "500 条")
    g("#q").fill("只看五星")
    g("#ask").click()
    wait("answer", "149/500")
    log["ask"] = [g("#count").inner_text(), g("#stars").input_value()]
    capture("ask")
    if not red:
        assert "149 条" in log["ask"][0] and log["ask"][1] == "5" and not log["stars"][1]
        assert "11/200" in log["stars"][0] and "21/300" in log["stars"][0]
        g("#stars").select_option("")
        wait("count", "500 条")
    g("#mode").select_option("pair")
    wait("summary", "8 个百分点")
    source = list(csv.DictReader((DATA / "reviews.csv").open(encoding="utf8")))
    for v, n in [("3.2", 85), ("3.1", 64)]:
        g("#stats tr").filter(has_text=v).get_by_role(
            "button", name=f"{n} ·", exact=False
        ).first.click()
        wait("count", f"{149 if red else n} 条")
        log[v] = g("#count").inner_text()
        capture("v" + v)
        if red:
            break
        actual = []
        for page in range(1, (n + 19) // 20 + 1):
            wait("count", f"第 {page} 页")
            for tr in g("#rows tr").all()[1:]:
                cells = tr.locator("td").all_text_contents()
                actual.append([int(cells[0]), cells[1], cells[2], cells[5]])
            if g("#next").is_enabled():
                g("#next").click()
        expected = [
            [i, r["version"], r["rating"], r["text"]]
            for i, r in enumerate(source, 1)
            if r["version"] == v and r["rating"] == "5"
        ]
        assert sorted(actual) == expected, (actual[:2], expected[:2])
        log[v + "ids"] = [r[0] for r in actual]
        g("#backScope").click()
        wait("count", "500 条")
        assert g("#mode").input_value() == "pair"
    g("#snap").select_option("2")
    wait("count", "2 条")
    if not red:
        # 保留第一个真实响应，第二次切换完成后再送达。
        held = []
        p.route("**/ratings?page=1", lambda route: held.append((route, route.fetch())), times=1)
        g("#stars").select_option("5")
        for _ in range(100):
            if held:
                break
            p.wait_for_timeout(50)
        route, response = held[0]
        g("#stars").select_option("0")
        wait("rows", "离线课程打不开")
        with p.expect_event(
            "requestfinished", predicate=lambda r: r.url.endswith("/ratings?page=1")
        ):
            route.fulfill(response=response)
        p.wait_for_timeout(200)
        expect(g("#rows")).to_contain_text("离线课程打不开")
        expect(g("#stars")).to_have_value("0")
        log["late"] = g("#rows").inner_text()
        g("#stars").select_option("2")
        wait("count", "· 0 条")
        expect(g("#rows td")).to_have_count(0)
        g("#stars").select_option("")
        wait("count", "2 条")
    cmd("startJob", "start")
    wait("progress", "排队 2")
    for _ in range(2):
        subprocess.run(
            [sys.executable, "-m", "feedback_lens.worker", "--once"],
            check=True,
            env={**os.environ, "LENS_DATABASE_URL": f"sqlite:///{folder}/probe.db"},
        )
    g("#refresh").click()
    wait("progress", "已完成 2")
    g("#candidates").check()
    v1 = cmd("publish", "publish")
    expect(g("#release")).to_have_value(v1)
    wait("coverage", "已执行成功 2")

    def detail():
        g("#rows tr").filter(has_text="课程讲得好").get_by_role("button").click()
        wait("quote", "倍速播放会卡")

    detail()
    log["options"] = g("#editTopic option").count()
    if not red:
        g("#editTopic").select_option("播放")
    g("#editIntent").select_option("投诉")
    g("#editQuote").fill("倍速播放会卡")
    g("#replaceOpinion").click()
    capture("editor")
    if red:
        with p.expect_response(lambda r: r.url.endswith("/decide")) as resp:
            g("#review").click()
        log["review"] = resp.value.status
    else:
        g("#editTopic").select_option("课程")
        g("#editIntent").select_option("建议")
        g("#editQuote").fill("课程讲得好")
        g("#appendOpinion").click()
        log["review"] = cmd("review", "decide")
        wait("jobHistory", "人工核对")
        v2 = cmd("publish", "publish")
        expect(g("#release")).to_have_value(v2)
        g("#view").select_option("human")
        g("#intent").select_option("建议")
        wait("count", "· 1 条")
        detail()
        wait("facets", "建议")
        capture("manual")
        log["undo"] = cmd("undo", "decide")
        wait("jobHistory", "撤销")
        v3 = cmd("publish", "publish")
        expect(g("#release")).to_have_value(v3)
        wait("count", "· 0 条")
        p.reload()
        expect(g("#release option")).to_have_count(4)
        g("#release").select_option(v2)
        g("#view").select_option("human")
        g("#intent").select_option("建议")
        wait("count", "· 1 条")
        g("#view").select_option("prediction")
        wait("count", "· 0 条")
        g("#release").select_option(v1)
        g("#intent").select_option("表扬")
        g("#topic").select_option("课程")
        wait("count", "· 1 条")
        log["versions"] = [v1, v2, v3]
        g("#platform").select_option("iOS")
        wait("count", "· 1 条")
        keys = ["start", "end", "platform", "topic", "intent", "view", "release"]
        before = {k: g("#" + k).input_value() for k in keys}
        g("#q").fill("只看五星")
        g("#ask").click()
        wait("answer", "语义命中 1")
        expect(g("#stars")).to_have_value("5")
        assert before == {k: g("#" + k).input_value() for k in keys}
        log["preserved"] = before
        g("#flag").select_option("高星投诉")
        wait("msg", "冲突")
        g("#intent").select_option("")
        wait("count", "· 0 条")
        g("#topic").select_option("播放")
        wait("count", "· 1 条")
        capture("joint")
    (out / "browser.json").write_text(json.dumps(log, ensure_ascii=False, indent=1))
    print(log["stars"], log["ask"], log["options"], log["review"])


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        db, a = app(folder, True)
        confirm(
            db,
            (
                "app,channel,external_id,version,posted_at,platform,rating,language,text\na,b,x,v,2026-11-05,iOS,5,zh,课程讲得好，但是倍速播放会卡。\na,b,y,v,2026-11-05,iOS,,zh,离线课程打不开。"
            ).encode(),
        )
        server = uvicorn.Server(uvicorn.Config(a, host="127.0.0.1", port=8796, log_level="warning"))
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        b = pw.chromium.launch(channel="chrome")
        p = b.new_page(viewport={"width": 1440, "height": 930})
        try:
            assert server.started
            check(p, "http://127.0.0.1:8796", folder, out, "--before" in sys.argv)
        finally:
            p.screenshot(path=str(out / "last.png"))
            b.close()
            server.should_exit = True
            t.join(10)
            db.dispose()
