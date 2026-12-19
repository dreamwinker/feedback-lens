# A5 本地复跑 · Windows PowerShell 5.1

**版本提示。** 下方原流程针对返修前工作树。当前版请优先使用本页末尾的返修流程，原 regression 清单不应匹配已修改的源码。原始 0 个近重复候选对应首次清单。返修前回归版多出 M06、B05，返修版扫描还会识别新增测试里的 N19、X07。这些回归用例写在首次测评之后。

以下从仓库根目录运行。沿用 [README](../README.md) 的 Python 3.12 虚拟环境、requirements-dev、embeddings.ps1 已核验的 E5 和 local-model.ps1 已核验的 Qwen 缓存。本轮使用现有模型，未下载外部评论。测试写入隔离库，复跑选新目录。不要把正式数据库或密钥放进证据目录。

## 先复算，不运行模型

```powershell
Set-Location D:\AIpd\feedback-lens
$py='.\.venv\Scripts\python.exe'
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src;scripts;evals/a5'
$env:LENS_MODEL='offline'
$env:LENS_TEST_E5='1'
Remove-Item Env:LENS_TEST_PG -ErrorAction SilentlyContinue
$a='evals/a5'
$ev='docs/acceptance/evidence/a5'
$run='work/replay-'+[guid]::NewGuid().ToString('N')
New-Item -ItemType Directory -Path $run | Out-Null
& $py scripts/recount.py
& $py $ev/inventory.py
& $py $ev/audit_results.py
& $py $a/verify.py audit $ev
& $py $a/verify.py check "$ev/regression"
```

最后一步需完整 Git 工作树、本地 A4 分支和模型文件。单独解压材料时可先做前四项。两份清单对文本换行统一为 LF，模型及可执行文件按字节计算。完整提示词示例、采样约束和 JSON schema 在 model.py，instructions 字段单独覆盖系统说明。清单包含工作树源码和数据，排除文档、运行结果及缓存目录中的无关文件。

[题目输入](../evals/a5/data/test.json) 和 [标准答案](../evals/a5/data/test-gold.json) 可分开查看。题源 txt 每行依次为题号、数据集、场景族、按竖线分隔的步骤。前两位是从首日算起的起止日序号，第三位 A、I、- 为安卓、苹果、全部。r 反序，n 无手动确认，e 拆解，v 原文，c 追因，! 后是澄清关键词，@ 表示事务。生成器另为 B09 留空范围。首轮是否手动确认以 JSON 为准。题源和答案均不传给模型。oracle.py 独立按 CSV 顺序和日期复算，限定本次无重复 ID、无修订冲突的单次隔离导入，不能直接移植到历史快照。以下在副本重建并逐项核对。

```powershell
New-Item -ItemType Directory "$run/build/data" | Out-Null
Copy-Item "$a/*.py" "$run/build"
Copy-Item "$a/data/*.txt" "$run/build/data"
& $py "$run/build/datasets.py"
& $py "$run/build/oracle.py"
& $py "$run/build/themes.py" prepare $run
Get-ChildItem "$a/data" -File | ForEach-Object {
  $copy=Join-Path "$run/build/data" $_.Name
  if ((Get-FileHash $_.FullName).Hash -ne (Get-FileHash $copy).Hash) {throw $_.Name}
}
```

## 再执行预测与评分

另开窗口执行以下命令，保持服务运行。只监听 127.0.0.1，演示结束后在服务窗口按 Ctrl+C。

```powershell
Set-Location D:\AIpd\feedback-lens
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\local-model.ps1
```

回到首个窗口。当前源码复跑的是同题回归。需要复现首轮时，先在副本替换两个文件，再运行下面的评测命令。保留仓库本身不动。

```powershell
# 可选，仅首次版本需要这四行
New-Item -ItemType Directory "$run/initial" | Out-Null
Copy-Item src,data "$run/initial" -Recurse
Copy-Item "$ev/initial-code/*.py" "$run/initial/src/feedback_lens/agent"
$env:PYTHONPATH="$run/initial/src;scripts;evals/a5"
```

```powershell
& $py $a/run.py dev "$run/dev"
& $py $a/score.py dev "$run/dev"
& $py $a/verify.py audit $run
& $py $ev/extra_dev.py "$run/extra"
& $py $a/run.py test "$run/rules"
if ($LASTEXITCODE) {throw 'rules'}
& $py $a/run.py test "$run/qwen" --local
if ($LASTEXITCODE) {throw 'qwen'}
& $py $a/score.py test "$run/rules"
& $py $a/score.py test "$run/qwen"
$env:PYTHONPATH='src;scripts;evals/a5'
& $py $a/themes.py predict $run
& $py $a/themes.py score $run
```

每次换空目录，输出使用排他创建。查看 score.json 的 passed 与 errors，脚本执行成功只表示完成评分。只复算历史结果时，将 first/rules 等目录中的题号 JSON 复制到新目录，跳过 score.json，再运行 score.py。分类预测使用冻结的 A3 训练数据和原阈值。人工复评可请独立标注者只读 texts.json 与 queries.json，在新目录提供 labels.json（ID 到主题）和 relevant.json（查询到相关 ID 列表），覆盖全部 ID 和 20 个查询。用 `& $py $a/themes.py score $run --labels 复评目录` 输出 human.json。沿用五类标签，其他细类在分类阶段归未分类，聚类保留细类名称。无人工复评时不得宣称人类准确率。

## 工程与演示

```powershell
& $py -m pytest -v -s --tb=short
$env:LENS_PG_IMAGE='postgres:16.4-alpine'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\compose-test.ps1
if ($LASTEXITCODE) {throw 'PostgreSQL'}
& $py -m ruff check src tests scripts evals
& $py -m ruff format --check src tests scripts evals
& $py -m pip check
& $py scripts/browser_demo.py --out "$run/a2"
& $py scripts/browser_demo.py --a3 --out "$run/a3"
& $py scripts/browser_demo.py --a4 --out "$run/a4"
& $py scripts/browser_demo.py --a46 --out "$run/a46"
& $py scripts/agent_demo.py --local --out "$run/a2-local.json"
$env:LENS_MODEL='local'
& $py scripts/browser_demo.py --out "$run/chrome-local"
$env:LENS_MODEL='offline'
$env:PLAYWRIGHT_BROWSERS_PATH=Join-Path (Get-Location) work\pw
# 首次录制需安装 Playwright 录制组件，另需系统 ffmpeg 命令
& $py -m playwright install ffmpeg
& $py $a/film.py --out "$run/movie"
```

Chrome 使用本机 8766，Compose 使用 55439 和临时卷。报告复算及下载由 --a4 验证，关页、重试及模板变体由 --a46 验证。录屏为规则模式、真实无头 Chrome、临时 SQLite、合成数据和程序模拟点击。首次审批的响应在浏览器侧被丢弃，第二次使用原操作键。录像采用字幕，无配音。

## R1–R3 定向复验

在仓库根目录使用本页开头的环境变量。新开窗口启动 local-model.ps1，Chrome 端口 8766 保持空闲。所有输出写入新目录。原三分钟录屏使用普通发送和独立确认，这两条路径保持不变。

```powershell
$d='docs/acceptance/evidence/a5-repair'
$rerun='work/repair-'+[guid]::NewGuid().ToString('N')
& $py $a/restore_baseline.py "$rerun/before"
& $py $a/repair_audit.py $d
& $py $a/verify.py check $d
& $py $a/repair_probe.py api "$rerun/green"
& $py $a/repair_probe.py chrome "$rerun/green"
& $py $a/run.py test "$rerun/replay/rules"
& $py $a/run.py test "$rerun/replay/qwen" --local
& $py $a/score.py test "$rerun/replay/rules"
& $py $a/score.py test "$rerun/replay/qwen"
& $py $a/display_mutations.py "$rerun/red/mutations.json"
& $py $a/display_score.py $rerun
& $py -m pytest tests/test_a5_repair.py -v
```

restore_baseline.py 按 before.json 在空目录恢复 660 个原始文件，使用返修前存档中的 5 个原件和指纹相同的其余文件。校验针对原始工作树字节，解压包可直接核对，其他换行设置可能改变摘要。verify.py check 需要原 Git 仓库与模型缓存。要重现红测，请在仓库根目录使用下列命令，导入临时副本的产品代码和原数据，探针使用新脚本。

```powershell
$env:PYTHONPATH="$rerun/before/src;scripts;evals/a5"
& $py $a/repair_probe.py api "$rerun/red" --before
& $py $a/repair_probe.py chrome "$rerun/red" --before
$env:PYTHONPATH='src;scripts;evals/a5'
```

完整双库与历史浏览器回归沿用上方“工程与演示”。评分器 score.py 与历史输出保持原版，display_score.py 使用原断言加显示检查，另写六份结果。每次换新目录，避免覆盖。历史近重复核对必须使用对应版本的 tests、scripts 和模型提示词，严禁以当前目录的新增测试反推首次泄漏。
