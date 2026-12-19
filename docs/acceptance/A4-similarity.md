# A4 终验后 · 默认工单查重改进

**A4 功能已经独立验收，本次查重改动待复验。** 仓库 D:\AIpd\feedback-lens，分支 codex/feedback-lens-a4，HEAD 仍为 1c40b8f。检查整个工作树，包含未跟踪文件。未提交、推送或部署。没有进入 A5。

[原验收报告](A4.6.md) · [归档 README](../milestones/A4/README.md) · [学习手册第 11 节](../learning/A4.md) · [查重实现](../../src/feedback_lens/tickets/service.py) · [回归用例](../../tests/test_a4_tickets.py)

## 1. 相同输入的前后对照

先在 SQLite 和 Windows 原生 PostgreSQL 16.2 上分别复现。用 learn/demo 合成主样本 3.1 与 3.2，2026-11-02 至 08，全部平台，fixed-v1。先批准一张未编辑的播放卡顿单，创建退款、登录草稿。再为其余主题各批准一张默认工单。每个主题重新创建一份默认草稿，按候选工单主题核对。全部通过本地 API 操作，使用隔离数据库，批准由脚本模拟。

| 检查 | 修复前 | 修复后 |
| --- | --- | --- |
| 只有播放卡顿单，发起课程退款 | 推荐，0.7020 | 无推荐 |
| 只有播放卡顿单，发起登录 | 推荐，0.7439 | 无推荐 |
| 六个默认主题，各自候选数 | 每份 6 张 | 每份 1 张 |
| 同主题提示 | 6/6，均为 1.0000 | 6/6，均为同主题提示，无文本分数 |
| 跨主题有向组合 | 30/30，0.7015–0.8035 | 0/30 |
| 六主题复查后的决定数 / 正式单数 | 6 / 6 | 6 / 6 |

[SQLite 修复前](evidence/a4-similarity/before.txt) · [原生 PG 修复前](evidence/a4-similarity/before-pg.txt) · [SQLite 修复后](evidence/a4-similarity/after.txt) · [完整对照 JSON](evidence/a4-similarity/matrix.json)。下表为旧分数，行是新草稿，列是已有单。修复后每行仅保留对角线，score 为 null。未推荐的项不会出现在 JSON 对象中。

| 草稿 / 工单 | 播放卡顿 | 未分类 | 课程退款 | 登录 | 离线下载 | 通知 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 播放卡顿 | 1 | .7028 | .7020 | .7439 | .7015 | .7439 |
| 未分类 | .7028 | 1 | .7164 | .7591 | .7159 | .7591 |
| 课程退款 | .7020 | .7164 | 1 | .7582 | .7150 | .7582 |
| 登录 | .7439 | .7591 | .7582 | 1 | .7577 | .8035 |
| 离线下载 | .7015 | .7159 | .7150 | .7577 | 1 | .7159 |
| 通知 | .7439 | .7591 | .7582 | .8035 | .7577 | 1 |

六个主题共 6 × 5 个有向跨主题组合，反向配对共用相同分数。此处检查模板区分度，没有真实客户标注，不报告真实误报率。

## 2. 修复与反例

[修复前四项失败](evidence/a4-similarity/red.txt) · [针对性复跑](evidence/a4-similarity/green.txt)。先复现，再写测试并替换旧测试中依赖模板打出 1.0 的预期。保留原审批与计数断言，另用真实自填标题相同的样例检查 1.0。最终全量多三项测试。

- 新旧两侧分别按自己的主题剔除标题、现象里的完整默认文案。保留追加内容，不修改数据库原文。任一侧没有有效字符向量时不计算余弦，候选只可能来自同应用同主题。score 可为空，对外 JSON 的消费者应支持 null。
- 只改标题，对照“断网后课程视频无法恢复播放”与“清理缓存后容量仍满”，跨主题不推荐。将标题改为同一句，得分 1.0。只在默认现象后追加同一句也得到 1.0，换为纯标点后无推荐。
- 将离线下载草稿的标题、现象均改写为断网恢复后播放异常，与播放卡顿单匹配 0.5662。保留原阈值 0.35。同主题但描述不同、分数低于 0.35 仍提示。跨应用即使文字完全相同也不推荐，强行关联返回 400。
- 推荐不会自动关联，草稿保持 pending。无推荐时同应用合法目标仍可通过明确确认的决定 API 人工关联，结果是两次决定、一张单。页面下拉框仍列出推荐项，未新增手动输入编号入口。未改审批事务、数据库结构、Worker、报告或分类算法。
- 完整字符串识别不能覆盖任意重写的模板。历史工单若使用不同格式，可能残留套话。字符相似度也不能保证召回没有字面重合的同义表达。

![默认退款草稿只提示同主题](evidence/a4-similarity/same-topic.png)

![自填文本匹配和同主题提示并存](evidence/a4-similarity/cross-topic.png)

## 3. 验证结果

- [SQLite](evidence/a4-similarity/sqlite.txt) 166 通过，102.92 秒。[Windows 原生 PostgreSQL 16.2](evidence/a4-similarity/postgres.txt) 166 通过，149.92 秒。两库退出码均为 0，各含 CSV 84/84、历史升级、审批竞争与回滚、Worker 接管与故障回归。原生库停服完成。
- [真实 Chrome A4.6](evidence/a4-similarity/chrome.txt) 退出 0，关页取回、丢失响应后同键重试、关联与拒绝通过，最终仅一张正式工单。另在临时库拍摄上述两张截图。第一张取自六张默认单，第二张额外批准一张自填播放卡顿单，页面未自动选择关联目标。
- Ruff 检查、70 文件格式、pip check、git diff --check、recount.py 通过。CSV 主样本低分率变化 +8 个百分点，播放卡顿贡献 +7，其余 +1。未运行 Docker、真实模型、生产负载或真实客户准确率评测。

## 4. Windows PowerShell 复跑

新窗口使用已有虚拟环境和本地 E5。先单独跑差异用例，再做双库回归。浏览器脚本需要 Chrome 与空闲 8766。原生 PG 用 work/pg 的 16.2 二进制，测试时只监听本机 55438，脚本停止服务后保留随机测试目录。无需启动 Docker。逐条检查 $LASTEXITCODE。

```powershell
Set-Location D:\AIpd\feedback-lens
$py = '.\.venv\Scripts\python.exe'
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
$env:LENS_MODEL = 'offline'
Remove-Item Env:LENS_TEST_PG -ErrorAction SilentlyContinue
& $py -m pytest tests/test_a4_tickets.py -qs -k "default_matrix or business_text or manual_link or local_decision or other_app" --tb=short
$env:LENS_TEST_E5 = '1'
& $py -m pytest -qs --tb=short
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\pg-test.ps1 -s
& $py scripts/browser_demo.py --a46 --out work/recheck-similarity
& $py -m ruff check src scripts tests migrations/versions/25672bbf24ce_reports.py migrations/versions/e5b079d0d334_local_reviews.py
& $py -m ruff format --check src scripts tests migrations/versions/25672bbf24ce_reports.py migrations/versions/e5b079d0d334_local_reviews.py
& $py -m pip check
& $py scripts/recount.py
git diff --check
```

沿用 A4.6 的 100 文件指纹算法。改动前 bdac54cd2943fd63459dd2bfc6bd5be881f4deaa32fc829c85e6b4464af21da7；改动后 3cb61f647f4ca1a209e2b9e198b21275de53b866b3a465c98bf67c9420201e59。A4 归档取优化前 README，更新验收状态与相对链接。
