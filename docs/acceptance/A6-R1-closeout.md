# Feedback Lens A6 · R1 收尾返修报告

2026-12-20 · 分支 codex/feedback-lens-a6 · HEAD dc4b98bdda2f0797405c3379928f23f958e01e31 · 未提交工作树

**开发自验完成，等待独立复验。** 本轮仅修改评分意图、旧查询准入、报告来源校验和相应页面状态。R2–R5 沿用已验收的实现。未启动 A7/A8，未扩大模型或数据范围。

[复跑命令](../A6-R1-reproduce.md) · [学习笔记第 9 节](../learning/A6.md) · [机器汇总](evidence/a6-r1/accepted-run/summary.json) · [文件清单](evidence/a6-r1/manifest.json) · [上轮报告](A6-repair-2026-12-20.md)

## 1. 先复现，再修复

原工作树已有可恢复的 Feedback-Lens-A6-repair.zip。逐项比对其 2,189 个路径，本轮无删除，2,181 个文件逐字节相同。另 8 个是根 README、学习笔记、4 个 Python 文件和 2 个首页文件。保留原评分器、标准答案、历史清单与首次成绩。

首次在 [SQLite](evidence/a6-r1/red/sql.txt) 和 [Docker PostgreSQL 16.4](evidence/a6-r1/red/pg.txt) 重现失败。每题新会话，按当前筛选确认或先查登录原文再无确认追问。前五题共 40 次误答且均放行，同步生成 40 份错误报告，后台入队 40 次。每次六表增量为 [2, 1, 1, 0, 0, 0]。第六题 8 次只取四星，报告都被拒绝。此数不含另做的 Chrome 点击、分析页和补充探针。所有写入均在测试库，未消费错误队列。

| 初始逐题证据 | 规则 | Qwen 配置 |
|---|---|---|
| SQLite | [记录](evidence/a6-r1/red/sqlite-rules.json) | [记录](evidence/a6-r1/red/sqlite-qwen.json) |
| PostgreSQL | [记录](evidence/a6-r1/red/postgresql-rules.json) | [记录](evidence/a6-r1/red/postgresql-qwen.json) |

真实 Chrome 在 PostgreSQL 与本地 Qwen 上先问两星，再问满分，第二轮调用模型 1 次，误答 +8 个百分点。点击生成报告返回 200。见 [错答](evidence/a6-r1/red/chrome-postgresql/home-1.png)、[实际打开的低分报告](evidence/a6-r1/red/chrome-postgresql/wrong-report.png) 和 [分析页错误明细](evidence/a6-r1/red/chrome-postgresql/browser.json)。

## 2. 两个入口的修复结果

[解析器](../../src/feedback_lens/agent/plan.py) 将星级集合、明确的低分合计、合法范围切换、原文、贡献、引用和未知意图区分开。先处理共用评分单位，再检查未解释的数字及限定词。否定、正文、星级间比较和无法执行的语义条件先澄清。[执行器](../../src/feedback_lens/agent/runner.py) 将同一解析结果传给[分析页查询](../../src/feedback_lens/agent/ratings.py)，移除了二次猜星级的正则。模型动作和传入的筛选范围都不能独立授权查低分。

主样本 learn / demo，2026-11-02 至 08，全部平台。按 CSV 独立计数，3.1 有评分 200 条，3.2 有评分 300 条，缺评均为 0。下表只列第 22 号文档指定的六题。

| 问题 | 首页 3.1 → 3.2 | 分析页 | 旧报告 |
|---|---|---|---|
| 只看满分评价 | 64 → 85 | 5 星，149 条 | 拒绝 |
| 只看未打星的评价 | 0 → 0 | 无评分，0 条 | 拒绝 |
| 只看去除差评的评价 | 澄清筛选方向 | 澄清 | 拒绝 |
| 只看正文包含差评的评价 | 澄清正文与打分区别 | 澄清 | 拒绝 |
| 只看1星比2星多多少 | 澄清，不合计 | 澄清 | 拒绝 |
| 只看评分为 4 或 5 的评论 | 120 → 157 | 4、5 星，277 条 | 拒绝 |

另测“1分到2分”，分析页选择 1、2 星共 74 条，首页走新评分契约。明确的“一星和二星合计占比”仍可走原低分契约。两星对照为 11 → 21，登录原文 13 条。

| 最终逐题证据 | 规则 | Qwen 配置 | 额外剩余条件 |
|---|---|---|---|
| SQLite | [64 轮](evidence/a6-r1/accepted-run/sqlite-rules.json) | [64 轮](evidence/a6-r1/accepted-run/sqlite-qwen.json) | [20 轮](evidence/a6-r1/accepted-run/sqlite-partial.json) |
| PostgreSQL | [64 轮](evidence/a6-r1/accepted-run/postgresql-rules.json) | [64 轮](evidence/a6-r1/accepted-run/postgresql-qwen.json) | [20 轮](evidence/a6-r1/accepted-run/postgresql-partial.json) |

- 72 轮首页主对照全部符合预期。六题 48 轮与两星 8 轮拒绝旧报告，低分合计和登录原文 16 轮均保留 200 / 202。202 只代表入队。
- 另有分析页 28 轮和同义、换序、缺单位、语义等 156 轮。以上总计 256 轮，其中 240 轮应拒绝，480 个报告请求均为 400，每轮前后六表计数相同。
- 剩余条件补测单列。初版仍会把“哪个更多”理解为合计，或漏掉“内容里有”“4星加5”的部分条件。[修复前 20 轮](evidence/a6-r1/iteration/sqlite-partial.json) 全部不符合预期。修复后两库规则模式 40 轮全部澄清，80 个请求均拒绝，六表无新增。
- 上一轮 132 次评分对照全部通过，264 个同步与后台请求均拒绝。两库各 250 项由原 245 项、新增 4 项接口测试及 1 项真实 Chrome 测试组成。
- 六表依次是报告任务、后台队列、报告、引用、草稿、工单。计数只覆盖独立测试库。评分路径可直接执行，Qwen 配置不等于目标轮实际推理。逐轮 calls 和 prior_calls 单列模型请求。最终每库 Qwen 配置下 64 个目标轮中有 6 次请求，另有 22 次前置原文请求。

## 3. 旧错轮、依赖链与 Chrome

[报告入口](../../src/feedback_lens/reports/sources.py) 从保存的用户问题重新核对计划和动作。范围切换与原因追问追溯同一会话的来源。[前端](../../src/feedback_lens/web/static/chat.js) 在发问或变更筛选后清除旧报告引用，只有完整低分计划带统计或合法引用才显示生成入口。

- [原版真实写入再重试](evidence/a6-r1/accepted-run/old.json) 使用校验过的旧 ZIP 和独立 Python 进程。满分错轮以及切换安卓、苹果两轮在修复前均可生成报告。保留数据库与运行 ID，换用新代码后六次请求均为 400，六表不再增长。再追问切换全平台时澄清，明确重新查询低分率后报告恢复 200。既有历史只读保留。
- [SQLite 引用链](evidence/a6-r1/accepted-run/sqlite-history.json) 和 [PostgreSQL 引用链](evidence/a6-r1/accepted-run/postgresql-history.json) 先验证合法原文、原因引用、平台切换可生成报告，再在隔离库模拟原问题与旧计划不符，三轮均拒绝。与上述原版真实写入分开统计。
- [SQLite Chrome](evidence/a6-r1/accepted-run/chrome-sqlite/browser.json) 和 [PostgreSQL Chrome](evidence/a6-r1/accepted-run/chrome-postgresql/browser.json) 均实际操作首页 5 轮、分析页 7 轮。登录原文实际调用本地模型并显示报告按钮，修改平台后旧按钮隐藏。见 [满分](evidence/a6-r1/accepted-run/chrome-postgresql/home-1.png)、[语义澄清](evidence/a6-r1/accepted-run/chrome-postgresql/home-3.png)、[四或五星](evidence/a6-r1/accepted-run/chrome-postgresql/analysis-5.png)、[一到二分](evidence/a6-r1/accepted-run/chrome-postgresql/analysis-6.png)。

## 4. 回归、失败记录和边界

| 回归 | 实测 |
|---|---|
| [SQLite](evidence/a6-r1/accepted-run/sqlite.txt) | 250/250，无跳过，353.99 秒，CSV 对 HTTP 84/84 |
| [PostgreSQL 16.4](evidence/a6-r1/accepted-run/postgresql.txt) | 250/250，无跳过，602.94 秒，迁移及结构检查通过，CSV 对 HTTP 84/84 |
| [规则原题](evidence/a6-r1/accepted-run/business/rules/score.json) | 58/60，保留 M05、X04 |
| [真实 Qwen 原题](evidence/a6-r1/accepted-run/business/qwen/score.json) | 系统 57/60，另有 X02，原始动作 39/63 |
| A5 补充对照 | [规则](evidence/a6-r1/accepted-run/business/extra/rules.json)与[模型](evidence/a6-r1/accepted-run/business/extra/qwen.json)各 16/16，[Chrome](evidence/a6-r1/accepted-run/business/extra/chrome.json) 14/14 |
| R2–R5 | [编辑、发布与撤销](evidence/a6-r1/accepted-run/editor/browser.json)、[108 页与复核](evidence/a6-r1/accepted-run/scope/scope.json)、[历史命中 2 → 4 → 3 → 4](evidence/a6-r1/accepted-run/history.json)、[冻结导出](evidence/a6-r1/accepted-run/paths/ui.json) 均通过 |
| [静态检查](evidence/a6-r1/static.txt) | Ruff、pip check、git diff --check 通过，复跑指南 5 个命令块通过 PowerShell 5.1 语法检查 |

最初的[定向回归](evidence/a6-r1/iteration/targeted.txt)中，“是不是”误触否定，使原对话失去快照选项。另有三题虽澄清但理由错位，导致中间成绩为[规则 55/60](evidence/a6-r1/business/rules/score.json)、[Qwen 54/60](evidence/a6-r1/business/qwen/score.json)。修正平台与评分的否定作用范围，优先解释不支持的业务口径，未改标准答案或评分器。

本轮证据目录中 red 是修复前，iteration、green、business 和 final 是中间复跑，**accepted-run 为最终开发自验数据**。有并行执行，耗时不作性能比较。报告权限测试与旧历史回放不重复累计。

仍未验证真实评论试点、真实误判率、双人盲标、生产容量和全新安装。本轮没有重训或扩大语义实验，模型和异常检测的已知局限见[上次报告](A6-repair-2026-12-20.md)。有限表达集不能证明任意自然语言正确。未提交、推送或部署，等待独立复验。
