# A5 R1 收尾复验材料 · 2026-12-19

[16 项逐题对照](evidence/a5-r1-final/comparison.tsv) · [学习笔记](../learning/A5-R1-final.md) · [原解析文件](evidence/a5-r1-final/plan.before.txt) · [本轮清单](evidence/a5-r1-final/freeze.json)

本轮只改动已有文件中的 [plan.py](../../src/feedback_lens/agent/plan.py)。[修复前指纹](evidence/a5-r1-final/before.json)覆盖 833 个文件，其他 832 个内容未变。保留原评分器、标准答案、冻结清单与历史成绩。新增[测试](../../tests/test_a5_r1_final.py)和[探针](../../evals/a5/r1_final.py)独立存放。

## 失败与修复

旧逻辑按逗号切断“未评分的评论，也要计入分母”，又漏掉“评分为空”，两者均能[错误生成报告](evidence/a5-r1-final/red/wrong-report.md)。现在关联相邻对象与动作，局部处理否定。全平台只指定范围，分别列数要求分组，不能用合计回答。三种请求均先澄清。正常合计仍为 22/120 → 33/144，上升 4.58 个百分点。含缺评时约上升 3.97 个百分点仅作算术对照。Android 8 → 27、iOS 14 → 6 方向相反。

| 独立补测 | 修复前 | 修复后 |
|---|---|---|
| 规则 | [13/16](evidence/a5-r1-final/red/rules.json) | [16/16](evidence/a5-r1-final/green/rules.json) |
| 本地 Qwen 系统 | [13/16](evidence/a5-r1-final/red/qwen.json) | [16/16](evidence/a5-r1-final/green/qwen.json) |
| 真实 Chrome + Qwen | [8/14](evidence/a5-r1-final/red/chrome.json) | [14/14](evidence/a5-r1-final/green/chrome.json) |

两组修复前均错第 8、10、15 项。逐题新建 SQLite，仅导入 spring.csv。模型组修复后实际调用 8 次，其余提前拦截。补测只描述已知边界，单列于原题之外。Chrome 对 7 个问法分别同轮确认和在已有原文后追问。10 次澄清均未执行 query_metrics，无旧指标、原话或引用，报告入口隐藏，按本轮 run_id 请求报告返回 400。4 次合计返回 200。[逗号修复前](evidence/a5-r1-final/red/chrome-2.png) · [修复后](evidence/a5-r1-final/green/chrome-2.png) · [分端追问](evidence/a5-r1-final/green/chrome-12.png)

## 原题与工程检查

原 60 题[规则 58/60](evidence/a5-r1-final/replay/rules/score.json)，M05、X04 未通过。[Qwen 系统 57/60](evidence/a5-r1-final/replay/qwen/score.json)，另有 X02 未通过，均停在澄清。模型原始动作匹配 39/63。引用审计通过，补充展示核验后两组通过数不变。未扩展到开放域中文理解。

[旧版定向测试](evidence/a5-r1-final/red21.txt) 13 失败、8 通过。修复后 21 项全部通过，计入 [SQLite](evidence/a5-r1-final/sql.txt) 与 [Docker PostgreSQL 16.4](evidence/a5-r1-final/pg.txt) 各 206 项通过。[离线 Chrome](evidence/a5-r1-final/chrome-offline.txt) 和[本地模型 Chrome](evidence/a5-r1-final/chrome-local.txt) 既有路径也通过。

## PowerShell 5.1 复跑

在项目目录另开窗口运行 .\scripts\local-model.ps1，等待就绪。以下命令使用已有环境和独立输出目录。

```powershell
Set-Location D:\AIpd\feedback-lens
$py='.\.venv\Scripts\python.exe'
$env:PYTHONPATH='src;scripts;evals/a5'
$env:PYTHONUTF8='1'
$env:LENS_MODEL='offline'
$env:LENS_TEST_E5='1'
$env:LENS_PG_IMAGE='postgres:16.4-alpine'
$f='docs/acceptance/evidence/a5-r1-final'
$run='work/final-'+[guid]::NewGuid().ToString('N')
& $py evals/a5/verify.py check $f
& $py evals/a5/r1_final.py "$run/green"
& $py evals/a5/run.py test "$run/rules"
& $py evals/a5/run.py test "$run/qwen" --local
& $py evals/a5/score.py test "$run/rules"
& $py evals/a5/score.py test "$run/qwen"
& $py -m pytest -q
.\scripts\compose-test.ps1
# 只在副本中复现旧行为
New-Item -ItemType Directory "$run/old"
Copy-Item src,data "$run/old" -Recurse
Copy-Item "$f/plan.before.txt" "$run/old/src/feedback_lens/agent/plan.py"
$env:PYTHONPATH="$run/old/src;scripts;evals/a5"
try { & $py evals/a5/r1_final.py "$run/red" --before }
finally { $env:PYTHONPATH='src;scripts;evals/a5' }
```
