# A6 R1 收尾复跑指南

对应 [第 22 号返修报告](acceptance/A6-R1-closeout.md)。使用现有 Windows 环境、PowerShell 5.1、Python 3.12、真实 Chrome、已缓存 E5、Docker Desktop 与本机 Qwen。全程只用已有合成数据，不需要外部评论或网络模型。

## 第一个窗口

已有相同模型服务时可直接复用。否则只启动本机已有文件。

~~~powershell
Set-Location D:\AIpd\feedback-lens
Get-FileHash work/qwen-ready.gguf -Algorithm SHA256
& .\work\llama\llama-server.exe -m work/qwen-ready.gguf --alias qwen2.5-0.5b-instruct-q5_k_m --host 127.0.0.1 --port 18765 -c 2048 -np 1 -t 4
~~~

模型 SHA-256 为 041474553fcabfc2a2d67903f9d2c2e50bd92528e670da4f33b5d0ce6e59fd55。复跑结束后仅关闭自己启动的进程。

## 第二个窗口

下面各块顺序执行。每次新建目录，证据采用独占创建。不要在生产库或手工指定已有 PostgreSQL 测试地址的窗口执行。

~~~powershell
Set-Location D:\AIpd\feedback-lens
$py='.\.venv\Scripts\python.exe'
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src;evals/a6'
$env:LENS_TEST_E5='1'
$env:LENS_MODEL='offline'
$env:LENS_PG_IMAGE='postgres:16.4-alpine'
$env:A6_LOCAL='1'
if ($env:LENS_TEST_PG) { throw '请使用未指定 LENS_TEST_PG 的窗口' }
Invoke-RestMethod http://127.0.0.1:18765/health
$run='work/r1-'+[guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path $run | Out-Null
$env:A6_R1=$run
$env:A6_EVIDENCE=$run
$prior='D:\codex\2026-12-19\feedback-lens-a5-d-codex-agent\outputs\Feedback-Lens-A6-repair.zip'
function Assert-LensR1Exit { if ($LASTEXITCODE -ne 0) { throw "上一步失败，退出码 $LASTEXITCODE" } }
~~~

### 双库与真实 Chrome

显式展开 tests 下的测试文件，再加单独执行的 Chrome 文件。只写 tests 和 tests/r1_chrome.py 两个参数可能被 pytest 目录去重，导致漏跑真实页面。本轮应收集 250 项，包括上轮 245 项、4 项新增接口测试和 1 项真实页面测试。浏览器占用 8795 端口，两库顺序执行。LENS_MODEL 的默认离线设置保护普通测试，A6_LOCAL 启用专用本地模型用例。

~~~powershell
$paths=@((Get-ChildItem tests/test_*.py).FullName)+@('tests/r1_chrome.py')
& $py -m pytest --collect-only -q @paths | Select-Object -Last 4
Assert-LensR1Exit
& $py -m pytest -v -s --tb=short @paths *>&1 | Out-File -Encoding utf8 "$run/sqlite.txt"
Assert-LensR1Exit
.\scripts\compose-test.ps1 @paths *>&1 | Out-File -Encoding utf8 "$run/postgresql.txt"
Assert-LensR1Exit
Remove-Item Env:A6_R1
Remove-Item Env:A6_EVIDENCE
~~~

Compose 脚本为测试建立随机项目、临时口令和卷，每个用例单独创建 schema。默认端口 55439。本次开发中为隔离不同迭代，另在 work 中临时将 Compose 和脚本的宿主端口一致换为 55440、55441。正式数据取 55441 的最终轮。顺序执行原脚本即可复现。

### 旧错轮重试与 R2–R5 回归

第一个命令需上次原始交付 ZIP，脚本限定其 SHA-256，使用临时目录和两个独立 Python 进程，在相同 SQLite 库上先写后读。若交付目录移动，请更新 $prior。记录中包含错误原轮、两次平台切换和修复后的重新查询。模拟错误引用链检查另在 [test_legacy_chain](../tests/test_a6_r1.py) 中完成，两库都执行。

~~~powershell
& $py evals/a6/r1_history.py $prior "$run/old.json"
Assert-LensR1Exit
& $py evals/a6/repair_browser.py "$run/editor"
Assert-LensR1Exit
& $py evals/a6/repair_scope.py "$run/scope"
Assert-LensR1Exit
& $py evals/a6/replay.py "$run/history.json"
Assert-LensR1Exit
& $py evals/a6/probe.py "$run/paths"
Assert-LensR1Exit
New-Item -ItemType File "$run/paths/check-ui" | Out-Null
& $py evals/a6/browser.py "$run/paths"
Assert-LensR1Exit
~~~

### A5 和汇总

~~~powershell
$env:PYTHONPATH='src;scripts;evals/a5'
& $py evals/a5/run.py test "$run/business/rules"
Assert-LensR1Exit
& $py evals/a5/score.py test "$run/business/rules"
Assert-LensR1Exit
& $py evals/a5/run.py test "$run/business/qwen" --local
Assert-LensR1Exit
& $py evals/a5/score.py test "$run/business/qwen"
Assert-LensR1Exit
& $py evals/a5/r1_final.py "$run/business/extra"
Assert-LensR1Exit
& $py evals/a6/r1_summary.py $run
Assert-LensR1Exit
& .\.venv\Scripts\ruff.exe check src tests evals/a6 scripts/a6_audit.py
Assert-LensR1Exit
& $py -m pip check
Assert-LensR1Exit
git diff --check
Assert-LensR1Exit
Get-Content "$run/summary.json" -Encoding UTF8
~~~

## 核对口径

- sqlite-rules、sqlite-qwen、postgresql-rules、postgresql-qwen 各有 64 条。每条保存入口、问题、CSV 独立预期、分版命中、状态、回答、模型调用、报告状态和写入前后计数。六表按报告任务、后台队列、报告、报告引用、草稿、工单排列。
- 核心 72 轮只统计 core 为真且 entry 非 analysis 的记录。另有分析页 28 轮和补充 156 轮。partial 文件单列剩余条件检查。检查错误轮时应同时核对状态、内容、两个 HTTP 400 和六表无新增。合法对照要求 200 和 202。
- 如需重新观察旧行为，可在单独目录解压原 ZIP，复制新增的 tests/test_a6_r1.py、tests/r1_chrome.py 到旧副本，使用当前虚拟环境的绝对路径和旧副本 src，另建输出目录。在旧副本运行这两个文件即可观察失败。原截图与逐题记录见 [首次反例](acceptance/evidence/a6-r1/red/chrome-postgresql/browser.json)。不要回退现有工作树。
- 运行耗时、主键和个别模型输出可能变化。汇总器不改动评分器，原题残余失败见 failed，模型原始动作见 raw_action。
