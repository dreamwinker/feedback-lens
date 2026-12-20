# A6 R1 定向返修报告 · 第 23 号

2026-12-20 · 开发自验完成，等待独立复验。分支 codex/feedback-lens-a6，基线 dc4b98bdda2f0797405c3379928f23f958e01e31。保留未提交的 A6 工作树和[上次交付](A6-R1-closeout.md)，未提交、推送或部署，未启动 A7。

[复跑命令](../A6-R1-tail-reproduce.md) · [学习笔记第 10 节](../learning/A6.md) · [汇总](evidence/a6-r1-tail/final/summary.json) · [工作树文件校验](evidence/a6-r1-tail/manifest.json)

## 结论与修复前证据

“只看差评和热门反馈”和“查看差评和热门反馈”在首页、评论分析页均要求澄清。合法的低分率仍显示 10% → 18%，登录原文仍为 13 条。旧错误轮及其范围切换不能重试生成报告。

修复前先在同一工作树增加测试，使用 learn / demo、3.1 → 3.2、11 月 2–8 日、全部平台，临时 SQLite，规则与本机 Qwen。分析页使用同一快照全部 500 条。下面是本次重新取得的结果，独立验收的数字未并入。

- [动词替换](evidence/a6-r1-tail/red/sqlite-verbs.json)中 48 个组合有 27 个误走 low。[接口失败日志](evidence/a6-r1-tail/red/sqlite.txt)、[规则](evidence/a6-r1-tail/red/sqlite-tail-rules.json)、[本机模型](evidence/a6-r1-tail/red/sqlite-tail-qwen.json)共 96 轮，40 个首页错误轮各放行 200/202，六表增量均为 [2,1,1,0,0,0]。其中原四个失败问法占 16 轮。另外 20 个分析页错误轮返回 74 条。入队不代表后台任务已执行。
- [Chrome 记录](evidence/a6-r1-tail/red/tail-chrome-sqlite/browser.json)单列。[只看](evidence/a6-r1-tail/red/tail-chrome-sqlite/home-0.png)已澄清，[查看](evidence/a6-r1-tail/red/tail-chrome-sqlite/home-1.png)误放行，点击后 HTTP 200 并打开[错误报告](evidence/a6-r1-tail/red/tail-chrome-sqlite/wrong-report.png)。[分析页](evidence/a6-r1-tail/red/tail-chrome-sqlite/analysis-1.png)误选 1、2 星。

## 变更范围

唯一业务源码改动在[计划解析器](../../src/feedback_lens/agent/plan.py)。删除依赖七种动词的提前返回。评分、低分及贡献计划都要从首字符连续匹配到末尾。动作词仅用于解释普通表述，无法识别的片段使整轮澄清。保留原文与原因的主题校验、范围切换和祖先检查。两入口与报告复核继续使用同一解析结果。没有为热门、广告或点赞增加字段和工具。

[中间轮](evidence/a6-r1-tail/iteration/quick.txt)通过 89 项，随后增加正例时发现“查一下满分评价”中的“一”被当作多余数字。修正数字归一化并保留日期右边界后重新跑完整套件。未修改原测试、冻结数据、评分器或历史成绩。

## 最终实测

| 检查 | 结果 |
| --- | --- |
| [SQLite](evidence/a6-r1-tail/final/sqlite.txt) | 255/255，291.26 秒，CSV 对 HTTP 84/84 |
| [Docker PostgreSQL 16.4](evidence/a6-r1-tail/final/postgresql.txt) | 255/255，545.07 秒，迁移与结构检查通过，CSV 对 HTTP 84/84 |
| [新测试](../../tests/test_a6_tail.py)和[真实 Chrome](../../tests/tail_chrome.py) | 每库原 250 项加 5 项。两个套件并行运行，耗时不可作为性能比较 |
| [SQLite 浏览器](evidence/a6-r1-tail/final/tail-chrome-sqlite/browser.json)与[PostgreSQL 浏览器](evidence/a6-r1-tail/final/tail-chrome-postgresql/browser.json) | 每库原 12 轮加 6 轮。首页[只看](evidence/a6-r1-tail/final/tail-chrome-postgresql/home-0.png)、[查看](evidence/a6-r1-tail/final/tail-chrome-postgresql/home-1.png)都隐藏报告按钮，[分析页](evidence/a6-r1-tail/final/tail-chrome-postgresql/analysis-1.png)保持 500 条且星级为空。低分率与原文均显示报告按钮 |
| [旧包真实重试](evidence/a6-r1-tail/final/old.json) | 旧包 SQLite 的“查看差评和热门反馈”、切换安卓、切换苹果共 3 个原 ID 由 200/202 变为 400/400，六表无新增。再切全部平台要求澄清，明确重查低分率后同步报告 200 |
| [静态检查](evidence/a6-r1-tail/final/checks.txt) | Ruff、pip check、git diff --check、PowerShell 复跑块语法检查通过。Git 提示解析器的 CRLF 将来会转为 LF，清单按当前工作树的原始字节计算 |

### 逐轮核对

[SQLite 规则](evidence/a6-r1-tail/final/sqlite-tail-rules.json) · [SQLite 本机 Qwen](evidence/a6-r1-tail/final/sqlite-tail-qwen.json) · [PostgreSQL 规则](evidence/a6-r1-tail/final/postgresql-tail-rules.json) · [PostgreSQL 本机 Qwen](evidence/a6-r1-tail/final/postgresql-tail-qwen.json)

- 每题独立会话。原 10 题各跑同轮确认和先查登录原文再追问，共 80 轮，分析页另 40 轮。空前缀与另外三种动作共 6 题同样跑三种入口方式，另 72 轮。合计 192 轮。原四种失败问法对应的 32 个首页轮均已澄清。
- 156 轮未知条件全部澄清，无计划、统计结果和统计工具调用。24 轮满分为双版 64、85 或全量 149，4 轮分析页合法低分为 74。上述 184 轮的两个报告接口均返回 400，共 368 次，六表前后计数一致。依次核对报告任务、后台队列、报告、引用、草稿、工单。8 轮首页合法低分统计均为 +8 个百分点，接口返回 200/202。
- Qwen 组目标问题实际调用 4 次，准备轮 32 次。未知条件在模型前拦截。原 256 轮中 240 轮拒绝，16 轮合法放行，另 40 与 132 轮沿用原断言。以上历史对照不计入新增 192 轮。
- [解析对照](evidence/a6-r1-tail/final/sqlite-verbs.json)每库 16 种前缀含空前缀，三类未知请求 48/48 澄清。原 13 种前缀的低分及满分均正确识别。[固定代码后抽查](evidence/a6-r1-tail/final/probe.json)仅测试解析，展示、拉取、麻烦整理和空前缀的未知条件均澄清。三个新动词的合法低分与满分也保守澄清，空前缀能正常选择。该抽查由开发方执行，不属于独立盲测。

### A5 业务回归

[规则](evidence/a6-r1-tail/final/business/rules/score.json) 58/60，[本机 Qwen 配置的系统](evidence/a6-r1-tail/final/business/qwen/score.json) 57/60。M05 空窗恢复和 X04 截窗贡献仍因日期范围澄清未通过，Qwen 另有 X02 将拆解建议为比较。与上轮失败集合一致。[定向规则](evidence/a6-r1-tail/final/business/extra/rules.json)与[本机模型](evidence/a6-r1-tail/final/business/extra/qwen.json)各 16/16，[Chrome](evidence/a6-r1-tail/final/business/extra/chrome.json) 14/14。

本机 Qwen2.5-0.5B 的原始动作命中 38/59，上轮 39/63。逐题比对发现 B04–B07 的平台、排除与日期问题提前澄清，减少四次模型调用，两次统计的分母不同。不能据此判断模型能力变化。

### 边界

仅验证现有合成数据和本机环境。连续匹配能拒绝未覆盖的文本，不能证明任意词序或复合语义都能正确解释。真实用户误判率、生产容量、全新安装未验证。R2–R5 沿用原回归，未重做专项验收。没有清理历史报告或执行旧错轮的后台队列。
