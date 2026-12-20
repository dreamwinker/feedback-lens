"""独立 CSV 对照、重复检测及范围内审核历史。"""

import csv
import json
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright
from probe import app
from special import BASE, extra, seed


def matrix(request, url, sid):
    rows = [
        r
        for data in (BASE, extra())
        for r in csv.DictReader(data.decode().splitlines())
        if r["text"]
    ]
    assert len(rows) == 519
    trace = []
    for versions in [["3.1", "3.2"], ["3.2", "3.1"]]:
        for stars in [[], [0], [5], [4, 5], [1, 2]]:
            expected = {
                i: (r["external_id"], r["text"])
                for i, r in enumerate(rows, 1)
                if not stars or int(r["rating"] or 0) in stars
            }
            seen = []
            for page in range(1, (len(expected) + 19) // 20 + 1):
                body = {"snapshot_id": sid, "mode": "pair", "versions": versions, "stars": stars}
                d = request.post(f"{url}/ratings?page={page}", data=body).json()
                assert d["count"] == len(expected)
                assert [g["version"] for g in d["groups"]] == versions
                for r in d["rows"]:
                    assert expected[r["id"]] == (r["external_id"], r["text"])
                    seen.append(r["id"])
                trace.append({"scope": body, "page": page, "ids": [r["id"] for r in d["rows"]]})
            assert sorted(seen) == sorted(expected)
    assert len(trace) == 108
    return trace


def audit(p, url, sid, out):
    p.on("dialog", lambda d: d.accept("模拟审核") if d.type == "prompt" else d.accept())
    p.set_default_timeout(15000)
    p.goto(url + "/analysis")
    g = p.locator
    expect(g("#count")).to_contain_text("519 条")
    g("#mode").select_option("pair")
    expect(g("#summary")).to_contain_text("12.01")

    def detect():
        with p.expect_response(lambda r: r.url.endswith("/command/detect")) as res:
            g("#detect").click()
        assert res.value.ok
        expect(g("#comparison")).to_contain_text("9.48")
        return res.value.json()

    owner = detect()
    group = g("#groups details").filter(has_text="更新后视频").first
    group.locator("summary").click()
    group.get_by_text("排除", exact=True).click()
    expect(g("#comparison tr").last).to_contain_text("9.48")
    assert detect() == owner
    expect(g("#comparison tr").last).to_contain_text("9.48")
    expect(g("#quality option")).to_have_count(1)
    results = {"owner": owner, "same_id": True, "checks": []}
    for stars, platform, base, matched in [
        ("5", "", 10, 0),
        ("1", "", 10, 10),
        ("1", "Android", 0, 0),
        ("5", "", 10, 0),
    ]:
        g("#platform").select_option(platform)
        g("#stars").select_option(stars)
        with p.expect_response(lambda r: "/analysis/compare/" in r.url) as res:
            g("#compare").click()
        d = res.value.json()
        expect(g("#comparison tr").last).to_contain_text(f"{base} / {matched}")
        for name in ["scenario", "human"]:
            col = d["columns"][name]
            assert col["removed"] == base and col["matched_removed"] == matched
            assert len(col["excluded"]) == matched and col["excluded"] == d["sets"][name]
        assert sum(len(h["body"]["ids"]) for h in d["history"]) == matched
        if stars == "5":
            assert col["count"] == d["columns"]["original"]["count"] == 150
        results["checks"].append(
            {
                "stars": stars,
                "platform": platform,
                "sets": d["sets"],
                "base": base,
                "matched": matched,
                "human_count": col["count"],
            }
        )
    p.screenshot(path=str(out / "impact.png"), full_page=True)
    results["pages"] = matrix(p.request, url, sid)
    return results


if __name__ == "__main__":
    out = Path(sys.argv[1])
    out.mkdir(parents=True)
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        db, a = app(folder, True)
        sid = seed(db)
        url = "http://127.0.0.1:8797"
        server = uvicorn.Server(uvicorn.Config(a, host="127.0.0.1", port=8797, log_level="warning"))
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        b = pw.chromium.launch(channel="chrome")
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            result = audit(b.new_page(), url, sid, out)
            (out / "scope.json").write_text(json.dumps(result, indent=1))
        finally:
            b.close()
            server.should_exit = True
            t.join(10)
            db.dispose()
