# A6 第 23 号复跑

对应[定向报告](acceptance/A6-R1-tail.md)。在现有 Windows 环境、PowerShell 5.1、已安装的 Python 虚拟环境、真实 Chrome、Docker 和本机模型上执行。使用合成数据与隔离库，保留之前所有输出。不要在指定了已有数据库地址的窗口执行。

## 窗口一

如果相同模型服务已运行就复用。否则仅在本机启动已有文件，全部复跑后按 Ctrl+C 关闭自己启动的服务。

~~~powershell
Set-Location D:\AIpd\feedback-lens
Get-FileHash work/qwen-ready.gguf -Algorithm SHA256
& .\work\llama\llama-server.exe -m work/qwen-ready.gguf --alias qwen2.5-0.5b-instruct-q5_k_m --host 127.0.0.1 --port 18765 -c 2048 -np 1 -t 4
~~~

预期模型 SHA-256 为 041474553fcabfc2a2d67903f9d2c2e50bd92528e670da4f33b5d0ce6e59fd55。

## 窗口二

以下各块顺序执行。旧包是第 22 号返修交付物。若本地移动过文件，只改 $prior，脚本核实 SHA-256 后在临时目录中启动旧进程。不要将旧包解压到工作树。

~~~powershell
Set-Location D:\AIpd\feedback-lens
$py='.\.venv\Scripts\python.exe'
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src;evals/a6'
$env:LENS_TEST_E5='1'
$env:LENS_MODEL='offline'
$env:LENS_PG_IMAGE='postgres:16.4-alpine'
$env:A6_LOCAL='1'
if ($env:LENS_TEST_PG -or $env:LENS_DATABASE_URL) { throw '请在没有指定数据库的窗口执行' }
Invoke-RestMethod http://127.0.0.1:18765/health
$run='work/tail-'+[guid]::NewGuid().ToString('N')
New-Item -ItemType Directory $run | Out-Null
$env:A6_R1=$run
$env:A6_EVIDENCE=$run
$prior='D:\codex\2026-12-19\feedback-lens-a5-d-codex-agent\outputs\Feedback-Lens-A6-R1-closeout.zip';
function Assert-LensTailExit { if ($LASTEXITCODE -ne 0) { throw "上一步失败，退出码 $LASTEXITCODE" } }
~~~

### 双库、真实浏览器、历史错轮

显式加入两个 Chrome 文件，否则 pytest 默认搜集会遗漏。默认测试用规则，A6_LOCAL 打开专用本机模型测试。本轮两库并行且 SQLite 先跑页面，以下复跑顺序执行即可。浏览器服务使用 8795 与 8796，Docker 测试库使用 55439，脚本退出时销毁临时项目卷。

~~~powershell
$paths=@((Get-ChildItem tests/test_*.py).FullName)+@('tests/r1_chrome.py','tests/tail_chrome.py')
& $py -m pytest -v -s --tb=short @paths *>&1 | Out-File -Encoding utf8 "$run/sqlite.txt"
Assert-LensTailExit
.\scripts\compose-test.ps1 @paths *>&1 | Out-File -Encoding utf8 "$run/postgresql.txt"
Assert-LensTailExit
Remove-Item Env:A6_R1
Remove-Item Env:A6_EVIDENCE
& $py evals/a6/r1_history.py $prior "$run/old.json"
Assert-LensTailExit
& $py evals/a6/tail_probe.py "$run/probe.json"
Assert-LensTailExit
~~~

### 业务对照及核对

~~~powershell
$env:PYTHONPATH='src;scripts;evals/a5'
foreach($mode in 'rules','qwen'){
 $extra=@()
 if($mode -eq 'qwen'){$extra=@('--local')}
 & $py evals/a5/run.py test "$run/business/$mode" @extra
 if($LASTEXITCODE){throw 'run'}
 & $py evals/a5/score.py test "$run/business/$mode"
 if($LASTEXITCODE){throw 'score'}
}
& $py evals/a5/r1_final.py "$run/business/extra"
if($LASTEXITCODE){throw 'extra'}
& $py evals/a6/tail_summary.py $run
Assert-LensTailExit
& .\.venv\Scripts\ruff.exe check src tests evals/a6 scripts/a6_audit.py
Assert-LensTailExit
& $py -m pip check
Assert-LensTailExit
git diff --check
Assert-LensTailExit
Get-Content -Encoding utf8 "$run/summary.json"
~~~

查看输出中两库各 255 项、重点 192 轮、历史矩阵和 A5 失败清单。汇总器直接读取评分器的业务成绩，不能只看退出码。A5 原题已知未通过项仍需单列。时长、ID、模型输出可能有差异。

### 只复现修复前的错误

另开隔离目录，核实 $prior 与[历史重试记录](acceptance/evidence/a6-r1-tail/final/old.json)中的 SHA-256 相同后解压。仅把新文件 tests/test_a6_tail.py 和 tests/tail_chrome.py 复制到旧副本 tests。保留当前虚拟环境的绝对路径，切换到旧副本，设置同样的环境变量及新的空输出目录，用该解释器执行下列命令。预期出现失败，不能把该轮并入正式成绩。原始红灯轮保存时尚未增加正例函数和工具断言。

~~~powershell
& D:\AIpd\feedback-lens\.venv\Scripts\python.exe -m pytest -q --tb=short tests/test_a6_tail.py tests/tail_chrome.py
~~~
