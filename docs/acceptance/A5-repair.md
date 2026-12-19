# Feedback Lens A5 定向返修 · R1–R3

2026-12-19，开发自验，等待独立复验。[复跑步骤](../A5-reproduce.md) · [学习笔记](../learning/A5.md) · [本轮清单](evidence/a5-repair/freeze.json) · [返修前逐文件 SHA-256](evidence/a5-repair/before.json)

分支 codex/feedback-lens-a5，HEAD c4a8f4e67368812a7407d0e03af4c2311a0a4aa6。A4 后续已推送且核对同一 SHA，旧报告保留当时的认证失败记录。本轮未提交、推送、部署或进入 A6。返修前用已有 ZIP 逐字节核对 660 个文件，原件另存于 evidence/a5-repair/original。已通过 [恢复脚本](../../evals/a5/restore_baseline.py) 在新目录重建全部 660 文件并逐个验哈希。原文件只改 [范围判断](../../src/feedback_lens/agent/plan.py)、[网页按钮](../../src/feedback_lens/web/index.html)、[提交逻辑](../../src/feedback_lens/web/static/chat.js)、学习笔记及复跑指南。原两版冻结清单、数据、标准答案、评分器和历史证据均未改。

## R1 · 新探针独立计分

| 同轮问题与筛选 | 返修前规则与 Qwen | 返修后规则与 Qwen |
|---|---|---|
| 七天范围内只问首日 | 误报整周上涨 4.58 个百分点 | 提示选择单日。改选 6 月 1 日、按单日提问，7/19 → 6/22，下降 9.57 个百分点 |
| 明确要求未评分计入分母 | 擅用 120、144 作分母 | 说明仅支持 1–5 星有评分分母，等待确认 |
| 分端列低分数 | 只答合计 22 → 33 | 要求指定单一平台或确认合计。CSV 对照为 Android 8 → 27、iOS 14 → 6 |

[规则修复前](evidence/a5-repair/red/rules.json)和[真实模型修复前](evidence/a5-repair/red/qwen.json)各 6/12，[规则修复后](evidence/a5-repair/green/rules.json)和[真实模型修复后](evidence/a5-repair/green/qwen.json)各 12/12。包括末日、整周、排除缺评、有效星评与汇总对照。模型组实际调用 8 次，另外 4 次在调用前拦截。所有 6 个应澄清场景均未执行 query_metrics。[独立 CSV 复核](evidence/a5-repair/checked.json)覆盖原始分子、分母、缺评与日期。另用[双库会话测试](../../tests/test_a5_repair.py)在已有原文后追问，确认无旧指标或引用，澄清轮生成报告返回 400。未新增分母或分端统计，规则仍限可识别的中文表达。

## R2 · 真实 Chrome 与本地 Qwen

新按钮“按当前筛选提问”一次发送原问题与所选范围。普通发送只传原问，旧确认仍单独发送“确认当前筛选”。每题独立 SQLite，Chrome 实际发出的请求体与原题逐字段核对。

| 场景 | 旧流程复现 | 新按钮实测 |
|---|---|---|
| N08 | [再次发问被拦截](evidence/a5-repair/red/N08.json) | [请求与响应](evidence/a5-repair/green/N08.json) · [截图](evidence/a5-repair/green/N08-success.png)。Android，6 月 7 日，2/8 → 4/14，+3.57 个百分点。模型提议 all，程序按用户双重指定收窄 |
| E02 | [再次发问被拦截](evidence/a5-repair/red/E02.json) | [请求与响应](evidence/a5-repair/green/E02.json) · [截图](evidence/a5-repair/green/E02-success.png)。iOS，3.1，播放卡顿，11 月 3–6 日，0 条，未回退到其他范围 |

两题均复查了相反平台、重置、新会话普通发送、含缺评分母追问和隐藏报告入口。普通发送仍可在模型平台冲突时被拦下。E02 新按钮这次模型直接提议 iOS，独立 API 复跑则提议 all，所以只将浏览器记录中实际发生的收窄归给程序。53 个对话场景中 51 个首轮已传 confirmed，7 个纯事务另计。网页仅定向核对上述两题及边界，不能把 API 成绩称为网页通过率。

## R3 · 只追加显示校验

[补充评分器](../../evals/a5/display_score.py)先复核原判分，再对可见贡献、其余合计的方向与未舍入真值核对，容差 0.01 个百分点。原文按平台、版本、主题和条数精确核对，含空结果、全部平台、两版与全部主问题。只改 answer 的 [12 个变异](../../evals/a5/display_mutations.py)中，[原评分器](evidence/a5-repair/red/mutations.json)漏判 11 个，[补充校验](evidence/a5-repair/green/mutations.json)全部拒绝。旧四组共复核 12 个贡献摘要与 44 个原文回答。

| 对照 | 规则原分 → 补充后 | Qwen 系统原分 → 补充后 |
|---|---|---|
| 首次历史输出 | [50 → 50](evidence/a5-repair/display-first-rules.json) | [41 → 41](evidence/a5-repair/display-first-qwen.json) |
| 历史同题回归 | [58 → 58](evidence/a5-repair/display-regression-rules.json) | [57 → 57](evidence/a5-repair/display-regression-qwen.json) |
| 本轮同题复跑 | [58 → 58](evidence/a5-repair/display-replay-rules.json) | [57 → 57](evidence/a5-repair/display-replay-qwen.json) |

各组分母 60。本轮[规则](evidence/a5-repair/replay/rules/score.json)与[真实 Qwen](evidence/a5-repair/replay/qwen/score.json)都保留 M05、X04 时间歧义，模型组还保留 X02 动作错误。真实模型原始动作 39/63，系统成绩含程序纠正。首次查数未达标的事实不变。[结果复核](evidence/a5-repair/audit-replay.txt)每组 66 处原文、3 处追因、12 处报告引用和 3 张获批工单。近重复候选首次为 0，返修前回归版有 M06、B05，本轮再增加 N19、X07，来自首次之后写的回归测试。D20 和 E07 的重试是事务回归，文本筛查无法证明语义完全隔离。

## 工程复验

[SQLite](evidence/a5-repair/sql.txt) 185/185，146.95 秒。[Docker PostgreSQL 16.4](evidence/a5-repair/pg.txt) 185/185，300.23 秒，迁移与结构检查通过，临时容器、网络及卷已移除。双库固定 CSV 对 HTTP 各 84/84，10 连接同键和异键均仅一个决定、一张单。浏览器通过 [A2 离线](evidence/a5-repair/a2.txt)、[真实模型](evidence/a5-repair/local.txt)、[A3 E5](evidence/a5-repair/a3.txt)、[A4 报告](evidence/a5-repair/a4.txt)、[A4.6 Worker 与重试](evidence/a5-repair/a46.txt)。[Qwen 历史八轮](evidence/a5-repair/a2-real.json) 8/8。Ruff、格式、pip check、recount 通过。部分测试并行，耗时不作性能对比。旧录屏使用普通发送和确认，流程仍可复现，未重录。合成样本、独立人工标签缺失及生产环境未验证的限制不变。
