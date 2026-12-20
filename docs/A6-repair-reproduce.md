# A6 集中返修复跑指南

本页对应 [R1–R5 验收报告](acceptance/A6-repair-2026-12-20.md)。使用现有 Windows 环境、PowerShell 5.1、Python 3.12、Chrome、Docker Desktop 和已缓存的 E5 及 Qwen。不要对业务库运行测试。所有脚本只需合成样本，临时数据库和端口与真实导入分离。

## 1. 仅启用本机已有模型

在单独的 PowerShell 窗口运行，若已在同一地址运行相同模型则复用。复跑完毕仅关闭自己启动的进程。

~~~powershell
Set-Location D:\AIpd\feedback-lens
Get-FileHash work/qwen-ready.gguf -Algorithm SHA256
& .\work\llama\llama-server.exe -m work/qwen-ready.gguf --alias qwen2.5-0.5b-instruct-q5_k_m --host 127.0.0.1 --port 18765 -c 2048 -np 1 -t 4
~~~

本次文件 SHA-256 为 041474553fcabfc2a2d67903f9d2c2e50bd92528e670da4f33b5d0ce6e59fd55。下面代码块按顺序在第二个窗口运行。每次重新执行都创建新目录，输出文件使用独占创建，避免改写历史。端口 55439、8789、8796、8797 和旧版 Chrome 脚本所用端口须空闲。

## 2. 双库全量与报告写入

~~~powershell
Set-Location D:\AIpd\feedback-lens
$ErrorActionPreference='Stop'
$py='.\.venv\Scripts\python.exe'
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src;evals/a6'
$env:LENS_MODEL='offline'
$env:LENS_TEST_E5='1'
$env:A6_LOCAL='1'
$env:LENS_PG_IMAGE='postgres:16.4-alpine'
if ($env:LENS_TEST_PG) { throw '请使用未预设 LENS_TEST_PG 的测试窗口' }
Invoke-RestMethod http://127.0.0.1:18765/health
$run='work/repair-'+[guid]::NewGuid().ToString('N')
$env:A6_EVIDENCE="$run/rc"
New-Item -ItemType Directory -Path "$run/rc","$run/verified" -Force | Out-Null
function Assert-LensExit { if ($LASTEXITCODE -ne 0) { throw "复跑失败，退出码 $LASTEXITCODE" } }
& $py -m pytest -v -s --tb=short *>&1 | Out-File -Encoding utf8 "$run/rc/sqlite.txt"
Assert-LensExit
.\scripts\compose-test.ps1 *>&1 | Out-File -Encoding utf8 "$run/rc/postgresql.txt"
Assert-LensExit
Remove-Item Env:A6_EVIDENCE
~~~

数据库测试会由 fixture 分别创建临时文件和随机 schema。Compose 脚本使用独立项目、随机测试口令，执行迁移与结构检查后清理该项目。同一宿主端口只能运行一套 Compose 测试。本次最终轮在 work 下使用仅把 55439 替换为 55440 的临时 Compose 文件和脚本副本，顺序复跑时使用原文件即可。默认 offline 保护非模型用例，标记 A6_LOCAL 后 [返修测试](../tests/test_a6_repair.py) 显式选择 LocalPlanner。文件名中的 True 表示本机模型配置，False 表示规则。主对照每个问题都在新会话测同轮和先查登录原文后追问。boundary 单列补充的同轮澄清测试。六个计数按 report_tasks、jobs、reports、report_evidence、drafts、tickets 排列。

## 3. 浏览器、历史和异常

~~~powershell
& $py evals/a6/repair_browser.py "$run/rc/chrome"
Assert-LensExit
& $py evals/a6/repair_scope.py "$run/scope"
Assert-LensExit
& $py evals/a6/replay.py "$run/verified/history.json"
Assert-LensExit
& $py evals/a6/probe.py "$run/rc/paths"
Assert-LensExit
New-Item -ItemType File "$run/rc/paths/check-ui" | Out-Null
& $py evals/a6/browser.py "$run/rc/paths"
Assert-LensExit
& $py evals/a6/anomalies.py "$run/inject"
Assert-LensExit
Copy-Item docs/acceptance/evidence/a6/calibrated "$run/calibrated" -Recurse
& $py evals/a6/audit.py $run
Assert-LensExit
~~~

Chrome 使用 Playwright 的 chrome 通道。编辑场景启动两次独立 Worker，每次只执行一条。repair_scope 的四组切换走网页，108 页通过浏览器请求上下文直连真实 HTTP 核查。repair_browser 的 9 页五星下钻逐页点击。旧版 browser 需要 check-ui 标记才能继续完成 519 条任务、改判、撤销与下载。

## 4. 模型和历史业务题

~~~powershell
& $py evals/a6/challenge.py "$run/challenge"
Assert-LensExit
& $py evals/a6/model_check.py "$run/challenge"
Assert-LensExit
foreach ($m in 'sample-rules','sample-qwen') {
    & $py evals/a6/semantic_eval.py "$run/models" $m
    Assert-LensExit
}
$env:PYTHONPATH='src;scripts;evals/a5'
& $py evals/a5/run.py test "$run/rc/business/rules"
Assert-LensExit
& $py evals/a5/score.py test "$run/rc/business/rules"
Assert-LensExit
& $py evals/a5/run.py test "$run/rc/business/qwen" --local
Assert-LensExit
& $py evals/a5/score.py test "$run/rc/business/qwen"
Assert-LensExit
& $py evals/a5/r1_final.py "$run/rc/business/extra"
Assert-LensExit
& $py evals/a6/repair_summary.py $run
Assert-LensExit
& .\.venv\Scripts\ruff.exe check src tests evals/a6 scripts/a6_audit.py
Assert-LensExit
& $py -m pip check
Assert-LensExit
git diff --check
Assert-LensExit
Get-Content "$run/summary.json" -Encoding UTF8
~~~

汇总器只读已有输出并新建 summary.json，按本轮 245 项套件校验。复跑成绩要检查 failed、raw_action、模型运行失败数和误报，脚本退出成功不能代替业务判定。冷启动耗时、主键和时间戳会变化。

## 5. 回看失败

首次工作树已保留在交付目录的 Feedback-Lens-A6-review.zip，SHA-256 为 64be5a87c0d8d79814fdca5b79eda05369e45aa9291c0f7df92fe607f1159e77。若需复现，请在单独目录解压，复用现有虚拟环境的绝对路径，复制新增的 tests/test_a6_repair.py 和 evals/a6/repair_browser.py，设置 PYTHONPATH 指向解压目录的 src 和 evals/a6。浏览器命令添加 --before。旧代码缺少后增接口，应按 [首次失败清单](acceptance/evidence/a6-repair/red/sql.txt) 中的测试名选择原 13 项。不要在当前工作树回退文件。原始截图、测试输出和错误写入结果均在 [报告](acceptance/A6-repair-2026-12-20.md) 中可查。
