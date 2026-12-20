import json
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from playwright.sync_api import expect, sync_playwright
from probe import app, questions, scope


def run(out):
    with tempfile.TemporaryDirectory() as folder, sync_playwright() as pw:
        db, a = app(folder, True)
        base = "http://127.0.0.1:8789"
        server = uvicorn.Server(uvicorn.Config(a, host="127.0.0.1", port=8789, log_level="warning"))
        t = threading.Thread(target=server.run, daemon=True)
        t.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            assert server.started
            b = pw.chromium.launch(channel="chrome")
            page = b.new_page(viewport={"width": 1440, "height": 940})
            page.goto(base + "/?snapshot=1")
            get = page.locator
            rows = []
            for k in ["base", "target", "platform"]:
                get("#" + k).select_option(scope[k])
            for k in ["start", "end"]:
                get("#" + k).fill(scope[k])
            for i, q in enumerate([questions[-1], "查看天气", *questions]):
                get("#question").fill(q)
                with page.expect_response(lambda r: r.url.endswith("/runs")) as response:
                    get("#sendScoped" if i == 0 or i % 2 else "#send").click()
                expect(get("#send")).to_be_enabled()
                r = response.value.json()
                expect(get("#answer")).to_have_text(r["answer"])
                codes = [
                    page.request.post(base + url, data={"run_id": r["run_id"]}).status
                    for url in ["/reports", "/reports/tasks"]
                ]
                rows.append([q, r["answer"], get("#turnReport").is_visible(), codes])
                if i in [2, 7]:
                    page.screenshot(path=str(out / f"{i}.png"))
            (out / "chrome.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1))
            print(rows[2])
            if (out / "check-ui").exists():
                from ui import check

                check(page, base, out, db)
            b.close()
        finally:
            server.should_exit = True
            t.join(10)
            db.dispose()


if __name__ == "__main__":
    run(Path(sys.argv[1]))
