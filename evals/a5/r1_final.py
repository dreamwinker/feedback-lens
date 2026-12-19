"""第 15 号交接的独立对照。每次使用空库，读取原始接口与报告结果。"""

import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from common import DATA, save
from fastapi.testclient import TestClient
from playwright.sync_api import expect, sync_playwright
from repair_probe import WEEK

from feedback_lens.agent.model import LocalPlanner, OfflinePlanner
from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import database
from feedback_lens.storage.schema import metadata

CASES = [
    line.split("\t")
    for line in Path(__file__).with_suffix(".tsv").read_text(encoding="utf8").splitlines()
]
BOUNDARIES = [
    "未评分的评论也要计入分母，查一下低分率",
    "未评分的评论，也要计入分母，查一下低分率",
    "把评分为空的记录也计入分母，低分率是多少",
    "各平台分别列出低分数",
    "全平台分别列出低分数",
]
TOTAL = "全平台合计低分数"


@contextmanager
def app(local):
    with TemporaryDirectory(dir="work") as folder:
        db = database(f"sqlite:///{Path(folder).resolve().as_posix()}/spring.db")
        try:
            metadata.create_all(db)
            snapshot = confirm(db, (DATA / "spring.csv").read_bytes())
            assert snapshot == 1
            yield create_app(db, LocalPlanner() if local else OfflinePlanner())
        finally:
            db.dispose()


def passed(r, code, clarify):
    tools = [t["name"] for t in r["tools"]]
    if clarify:
        return (
            r["status"] == "needs_input"
            and "query_metrics" not in tools
            and code == 400
            and not {"metrics", "plan", "scope", "reference", "evidence"} & r.keys()
            and not any(w in r["answer"] for w in ["22/120", "33/144", "4.58", "条低分原文"])
        )
    return (
        r["status"] == "completed"
        and r["scope"] == WEEK
        and code == 200
        and "query_metrics" in tools
        and [(g["low"], g["rated"], g["missing"]) for g in r["metrics"]["groups"]]
        == [(22, 120, 3), (33, 144, 7)]
        and all(t in r["answer"] for t in ["22/120", "33/144", "+4.58"])
    )


def api(out, local):
    results = []
    for q, goal in CASES:
        with app(local) as application, TestClient(application) as c:
            sid = c.post("/sessions").json()["session_id"]
            body = {"question": q, "confirmed": WEEK}
            r = c.post(f"/sessions/{sid}/runs", json=body).json()
            report = c.post("/reports", json={"run_id": r["run_id"]})
            results.append(
                {
                    "input": body,
                    "expected": goal,
                    "run": r,
                    "report": report.status_code,
                    "detail": report.json().get("detail"),
                    "passed": passed(r, report.status_code, goal == "澄清"),
                }
            )
    save(out / ("qwen.json" if local else "rules.json"), results)
    print(
        "local",
        local,
        "failed",
        [i for i, x in enumerate(results, 1) if not x["passed"]],
        flush=True,
    )
    return len(results) == 16 and all(x["passed"] for x in results)


def browse(out):
    base = "http://127.0.0.1:8766"
    results = []
    with app(True) as application, sync_playwright() as pw:
        server = uvicorn.Server(
            uvicorn.Config(application, host="127.0.0.1", port=8766, log_level="warning")
        )
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            assert server.started
            b = pw.chromium.launch(channel="chrome")
            page = b.new_page(viewport={"width": 1400, "height": 950})
            get = page.locator
            page.goto(base + "/?snapshot=1")
            for k in ["base", "target", "platform"]:
                get("#" + k).select_option(WEEK[k])
            for k in ["start", "end"]:
                get("#" + k).fill(WEEK[k])

            def send(q, scoped):
                get("#question").fill(q)
                with page.expect_response(lambda r: r.url.endswith("/runs"), timeout=45000) as resp:
                    get("#sendScoped" if scoped else "#send").click()
                expect(get("#send")).to_be_enabled(timeout=45000)
                body = resp.value.request.post_data_json
                assert body == ({"question": q, "confirmed": WEEK} if scoped else {"question": q})
                r = resp.value.json()
                assert r["model"] == LocalPlanner.name
                expect(get("#answer")).to_have_text(r["answer"])
                return r

            for follow in (False, True):
                for q in [*BOUNDARIES, "各平台合计低分数", TOTAL]:
                    get("#resetChat").click()
                    prior = None
                    if follow:
                        prior = send("查看全部主题原文", True)
                        assert prior["evidence"]["rows"]
                        expect(get("#turnReport")).to_be_visible()
                    r = send(q, not follow)
                    if prior:
                        assert r["parent_id"] == prior["run_id"]
                    report = page.request.post(base + "/reports", data={"run_id": r["run_id"]})
                    visible = get("#turnReport").is_visible()
                    panel = get("#report").is_visible()
                    clarify = q in BOUNDARIES
                    ok = (
                        passed(r, report.status, clarify)
                        and visible != clarify
                        and panel != clarify
                    )
                    if clarify:
                        ok = ok and get("#records article").count() == 0
                    n = len(results) + 1
                    if q in BOUNDARIES[1:3] or q in (BOUNDARIES[-1], TOTAL):
                        page.screenshot(path=out / f"chrome-{n}.png")
                    results.append(
                        {
                            "question": q,
                            "scoped": not follow,
                            "prior": prior,
                            "run": r,
                            "report": report.status,
                            "button": visible,
                            "panel": panel,
                            "passed": ok,
                        }
                    )
                    if not follow and q == BOUNDARIES[1] and report.ok:
                        (out / "wrong-report.md").write_text(
                            report.json()["markdown"], encoding="utf8"
                        )
            b.close()
        finally:
            server.should_exit = True
            thread.join(10)
    save(out / "chrome.json", results)
    print("chrome failed", [i for i, x in enumerate(results, 1) if not x["passed"]])
    return all(x["passed"] for x in results)


if __name__ == "__main__":
    dest = Path(sys.argv[1])
    dest.mkdir(parents=True, exist_ok=True)
    checks = [api(dest, False), api(dest, True), browse(dest)]
    if not all(checks) and "--before" not in sys.argv:
        raise SystemExit(1)
