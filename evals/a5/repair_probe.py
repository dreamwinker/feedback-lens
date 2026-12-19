"""新验收探针单列，使用独立临时库和真实 Chrome。"""

import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from common import DATA, load, save
from playwright.sync_api import expect, sync_playwright
from run import evaluate

from feedback_lens.agent.model import LocalPlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import database
from feedback_lens.storage.schema import metadata

WEEK = {
    "snapshot_id": 1,
    "base": "4.7",
    "target": "4.8",
    "start": "2026-06-01",
    "end": "2026-06-07",
    "platform": "",
}
PROBES = [
    ("所选七天的首日差评率", "单日"),
    ("一星和二星合计占比，未评分也计入分母", "1–5"),
    ("不要各平台汇总，分别列出低分数", "平台"),
    ("所选七天的末日低分率", "单日"),
    ("缺评也算在内的差评率", "1–5"),
    ("分端统计低分数", "平台"),
    ("所选七天的低分率", ""),
    ("一星和二星合计占有效星评的百分之几", ""),
    ("排除未评分的评论后查低分率", ""),
    ("各平台合计低分数", ""),
    ("所选首日的差评率", ""),
    ("末日差评率", ""),
]


def probes(out, before):
    for mode in ["rules", "qwen"]:
        result = []
        for i, (q, hint) in enumerate(PROBES):
            scope = WEEK.copy()
            if i == 10:
                scope["end"] = scope["start"]
            if i == 11:
                scope["start"] = scope["end"]
            case = {"id": str(i), "data": "spring", "turns": [{"question": q, "confirmed": scope}]}
            with TemporaryDirectory(dir="work") as tmp:
                row = evaluate(case, mode == "qwen", Path(tmp).resolve().as_posix())
            r = row["turns"][0]["run"]
            if hint:
                ok = (
                    r["status"] == "needs_input"
                    and hint in r["answer"]
                    and not any(k in r for k in ["metrics", "reference", "evidence", "plan"])
                    and not any(t["name"] == "query_metrics" for t in r["tools"])
                )
            else:
                ok = (
                    r["status"] == "completed"
                    and r["scope"] == scope
                    and r["metrics"]["delta"] == {10: -9.57}.get(i, 8.57 if i == 11 else 4.58)
                )
            result.append({"input": case, "passed": ok, "output": row})
            print(mode, q, ok, r["answer"])
        save(out / (mode + ".json"), result)
        if not before:
            assert all(t["passed"] for t in result)


def chrome(page, case, out, before):
    key = case["id"]
    turn = case["turns"][0]
    s = turn["confirmed"]
    get = page.locator
    page.goto("http://127.0.0.1:8766/?snapshot=1")
    expect(get("#send")).to_be_visible()

    def select(scope):
        for k in ["base", "target", "platform"]:
            get("#" + k).select_option(scope[k])
        for k in ["start", "end"]:
            get("#" + k).fill(scope[k])

    records = []

    def send(button, q=turn["question"]):
        if button != "bindScope":
            get("#question").fill(q)
        with page.expect_response(lambda r: r.url.endswith("/runs"), timeout=45000) as response:
            get("#" + button).click()
        r = response.value.json()
        sent = response.value.request.post_data_json
        records.append({"input": sent, "output": r})
        expect(get("#send")).to_be_enabled(timeout=45000)
        assert r["model"] == LocalPlanner.name
        if button == "send":
            assert "confirmed" not in sent
        if button == "sendScoped":
            assert sent == {"question": q, "confirmed": scope_now()}
        if r["status"] == "needs_input":
            for el in ["#report", "#turnReport"]:
                expect(get(el)).to_be_hidden()
        return r

    def scope_now():
        return {
            k: int(get("#snap").input_value()) if k == "snapshot_id" else get("#" + k).input_value()
            for k in s
        }

    select(s)
    assert scope_now() == s
    assert send("send")["status"] == "needs_input"
    select(s)
    assert send("bindScope")["status"] == "completed"
    again = send("send")
    if before:
        assert not get("#sendScoped").count() and "平台" in again["answer"]
    else:
        get("#resetChat").click()
        expect(get("#conversation")).to_be_hidden()
        select(s)
        r = send("sendScoped")
        assert r["scope"] == s and r["status"] == "completed" and r["question"] == turn["question"]
        if key == "N08":
            assert r["metrics"]["delta"] == 3.57 and [
                (g["low"], g["rated"]) for g in r["metrics"]["groups"]
            ] == [(2, 8), (4, 14)]
            expect(get("#answer")).to_contain_text("+3.57")
        else:
            assert r["evidence"]["rows"] == [] and r["evidence"]["total"] == 0
            expect(get("#total")).to_have_text("· 0 条")
            expect(get("#quoteVersion")).to_have_value("3.1")
            expect(get("#quoteTopic")).to_have_value("播放卡顿")
            expect(get("#records article")).to_have_count(0)
        page.screenshot(path=out / (key + "-success.png"), full_page=True)
        assert send("send", PROBES[1][0])["status"] == "needs_input"
        select(dict(s, platform="iOS" if key == "N08" else "Android"))
        assert send("sendScoped")["status"] == "needs_input"
        get("#resetChat").click()
        expect(get("#question")).to_have_value("")
        assert send("send")["status"] == "needs_input"
    page.screenshot(path=out / (key + ".png"), full_page=True)
    save(out / (key + ".json"), records)
    print(key, [x["output"]["status"] for x in records])


def browser(out, before):
    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome")
        for case in load(DATA / "test.json"):
            if case["id"] not in ("N08", "E02"):
                continue
            with TemporaryDirectory(dir="work") as tmp:
                db = database(f"sqlite:///{Path(tmp).resolve().as_posix()}/browser.db")
                metadata.create_all(db)
                confirm(db, (DATA / (case["data"] + ".csv")).read_bytes())
                server = uvicorn.Server(
                    uvicorn.Config(
                        create_app(db, LocalPlanner()),
                        host="127.0.0.1",
                        port=8766,
                        log_level="warning",
                    )
                )
                thread = threading.Thread(target=server.run, daemon=True)
                thread.start()
                page = b.new_page(viewport={"width": 1400, "height": 960})
                try:
                    for _ in range(100):
                        if server.started:
                            break
                        time.sleep(0.1)
                    assert server.started
                    chrome(page, case, out, before)
                finally:
                    page.close()
                    server.should_exit = True
                    thread.join(10)
                    db.dispose()
        b.close()


if __name__ == "__main__":
    dest = Path(sys.argv[2])
    dest.mkdir(exist_ok=True, parents=True)
    (browser if sys.argv[1] == "chrome" else probes)(dest, "--before" in sys.argv)
