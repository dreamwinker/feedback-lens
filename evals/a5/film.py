"""在临时库中录制真实 Chrome 操作，字幕仅解释当前步骤。"""

import json
import subprocess
import time

import browser_demo
from playwright.sync_api import expect


def film(_, out):
    browser = _.context.browser
    context = browser.new_context(
        viewport={"width": 1440, "height": 960},
        record_video_dir=out,
        record_video_size={"width": 1440, "height": 960},
    )
    page = context.new_page()
    page.set_default_timeout(45000)
    video = page.video
    get = page.locator
    page.goto("http://127.0.0.1:8766/?snapshot=1")
    expect(get("#delta")).to_have_text("+8")

    def show(selector, caption, seconds=7):
        get(selector).first.evaluate("el=>el.scrollIntoView({block:'center',behavior:'smooth'})")
        page.evaluate(
            """s=>{
        let b=document.querySelector('#caption5')||document.body.appendChild(document.createElement('div'));
        b.id='caption5'; b.style='position:fixed;bottom:16px;left:5%;width:90%;background:#092a3e;color:white;padding:15px 24px;font:24px Microsoft YaHei;z-index:99999;pointer-events:none;border-radius:12px;border-left:8px solid #51dcc2';
        b.textContent=s}""",
            caption,
        )
        time.sleep(seconds * speed)

    def ask(q, word, caption):
        get("#question").fill(q)
        show("#question", "对话  /  " + q, 3)
        get("#send").click()
        expect(get("#answer")).to_contain_text(word)
        show("#answer", caption, 9)

    show("#question", "Feedback Lens    /    在线学习应用 · 500 条合成评论 · 本地规则演示")
    ask(
        "新版差评是不是更多了",
        "选择",
        "01    先核对范围    /    应用、版本与时间不明确时，暂停查询。",
    )
    get("#bindScope").click()
    expect(get("#answer")).to_contain_text("+8 个百分点")
    show("#delta", "02    同周对比    /    20 ÷ 200 → 54 ÷ 300，低分率从 10% 升至 18%。", 10)
    ask(
        "主要集中在哪",
        "贡献",
        "03    拆解变化    /    播放卡顿贡献 7 个百分点，其他问题合计贡献 1 个百分点。",
    )
    ask(
        "只看 Android",
        "+8.69",
        "04    切换平台    /    分母重新计算，Android 的低分率变化为 +8.69 个百分点。",
    )
    ask(
        "只看 3.2 的卡顿原文",
        "15 条",
        "05    下钻原文    /    当前平台、版本、主问题共同限定了 15 条低分评论。",
    )
    show(
        "#records article",
        "逐条核对    /    留意版本、平台、外部编号与修订号。相同文案可能来自不同记录。",
        9,
    )
    ask(
        "就是播放器改版造成的吗",
        "无法确认",
        "06    因果边界    /    评论只能提示关联，仍需核对播放失败日志、版本变更和设备分布。",
    )
    show("#turnReport", "07    生成评审报告    /    追问沿用已核验的证据，保留来源。")
    get("#turnReport").click()
    page.wait_for_url("**/reports/*/view")
    show("h1", "报告复核    /    确认范围仍是 Android，避免混入其他平台。", 9)
    get("#draftIssue").select_option("播放卡顿")
    show("#draftIssue", "08    选择播放卡顿    /    生成可编辑的本地草稿。", 6)
    get("#newDraft button").click()
    page.wait_for_url("**/drafts/*/view")
    show("#phenomenon", "草稿审核    /    核对现象和证据，假设仍需验证。", 8)
    get("#title").fill("核查 Android 3.2 播放卡顿反馈")
    show("#title", "09    编辑标题    /    保存新版本后重新查重。", 6)
    with page.expect_navigation():
        get("#saveDraft").click()
    expect(get("#confirm")).not_to_be_checked()
    show("#target", "查重结果    /    演示库初始为 0 张工单。系统没有预选关联目标。", 8)
    get("#approve").click()
    expect(get("#feedback")).to_contain_text("勾选")
    show("#feedback", "10    未勾选确认    /    本次操作被阻止。", 6)
    receipts = []

    def drop(route):
        r = route.fetch()
        assert r.ok
        receipts.append(r.json())
        if len(receipts) == 1:
            route.abort("failed")
        else:
            route.fulfill(response=r)

    page.route("**/decision", drop)
    get("#confirm").check()
    show("#approve", "11    模拟人工确认    /    服务端将正常保存，浏览器将丢失首次响应。", 6)
    get("#approve").click()
    expect(get("#retry")).to_be_visible()
    show("#retry", "12    回执丢失    /    操作可能已成功，沿用同一操作键重试。", 8)
    get("#retry").click()
    expect(get("#receipt")).to_be_visible()
    assert len(receipts) == 2 and receipts[0] == receipts[1]
    show("#receipt", "两次返回同一回执    /    核对本地工单编号。", 8)
    page.goto("http://127.0.0.1:8766/tickets")
    expect(get(".ticket")).to_have_count(1)
    show(".ticket", "13    最终核对    /    0 → 1 张本地工单。重复请求没有重复成单。", 9)
    (out / "receipts.json").write_text(json.dumps(receipts, ensure_ascii=False))
    context.close()
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-i",
            str(video.path()),
            "-pix_fmt",
            "yuv420p",
            "-threads",
            "4",
            "-preset",
            "veryfast",
            "-movflags",
            "+faststart",
            str(out / "demo.mp4"),
        ],
        check=True,
    )


if __name__ == "__main__":
    import os

    speed = float(os.environ.get("DEMO_SPEED", "1"))
    os.environ["LENS_MODEL"] = "offline"
    browser_demo.run = film
    browser_demo.main()
