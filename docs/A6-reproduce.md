# A6 复跑与数据字典

## 本地工作台

沿用 [README](../README.md) 的 Python 3.12 环境。以下命令按 Windows PowerShell 5.1 编写。在仓库根目录开两个窗口，测试或演示使用单独库。先在第一个窗口执行以下命令，记下输出的临时库地址。

```powershell
Set-Location D:\AIpd\feedback-lens
$py='.\.venv\Scripts\python.exe'
$env:PYTHONUTF8='1'
$env:PYTHONPATH='src;evals/a6'
$env:LENS_DATABASE_URL='sqlite:///work/demo-'+[guid]::NewGuid().ToString('N')+'.db'
$env:LENS_DATABASE_URL
& $py -m alembic upgrade head
& $py -c "from special import seed; from feedback_lens.storage.db import database; print(seed(database()))"
& $py -m uvicorn feedback_lens.api:create_app --factory --host 127.0.0.1 --port 8765
```

第二个窗口进入同一目录，设置相同的库地址后启动 Worker。可选 Qwen 需另开窗口运行已有 scripts/local-model.ps1，已有模型可离线启动。整个流程不需真实数据。

```powershell
Set-Location D:\AIpd\feedback-lens
$env:PYTHONPATH='src'
$env:PYTHONUTF8='1'
$env:LENS_DATABASE_URL=Read-Host '粘贴第一窗口输出的 sqlite:///work/demo-...db'
& .\.venv\Scripts\python.exe -m feedback_lens.worker
```

打开[评论分析与复核](http://127.0.0.1:8765/analysis)。选择增量快照、双版比较，再筛五星。启动规则任务，待 519 条完成后确认发布。默认只采用人工意见，查看预测请选“原始预测”。筛投诉时应找到 spec-00 的闪退原话。展开详情，选择主题、意图、引用原文，按替换或追加，再提交更正并重新发布。原始预测独立保留。

清空星级和意见筛选，点击检测异常组，查看原始、暂排和人工列。打开同文十条组，核对成员与反证，确认排除后冻结。撤销排除，打开旧记录复算并下载聚合 JSON。关闭两个进程用 Ctrl+C。个人数据另建库，勿直接运行合成 seed。若导入普通 CSV，未声明完整时间时不会判定小时异常。

## PowerShell 复验

使用已配置本地模型、E5 缓存与 Docker Desktop。每次新建独立输出目录。命令中各阶段运行失败应先查看真实输出，不要把下一条的退出码当作上一条结果。

```powershell
Set-Location D:\AIpd\feedback-lens
$py='.\.venv\Scripts\python.exe'
$env:PYTHONPATH='src;evals/a6'
$env:PYTHONUTF8='1'
$env:LENS_MODEL='offline'
$env:LENS_TEST_E5='1'
$env:LENS_PG_IMAGE='postgres:16.4-alpine'
$run='work/a6-'+[guid]::NewGuid().ToString('N')
New-Item -ItemType Directory $run
& $py -m pytest -v -s --tb=short
.\scripts\compose-test.ps1
& $py evals/a6/probe.py "$run/ui"
New-Item -ItemType File "$run/ui/check-ui"
& $py evals/a6/browser.py "$run/ui"
& $py evals/a6/replay.py "$run/history.json"
& $py evals/a6/anomalies.py "$run/inject"
& $py evals/a6/challenge.py "$run/challenge"
& $py evals/a6/model_check.py "$run/challenge"
foreach($m in 'sample-rules','sample-qwen','dev','cal','freeze','test'){
    & $py evals/a6/semantic_eval.py "$run/models" $m
    if($LASTEXITCODE){throw "评测失败 $m"}
}
$env:PYTHONPATH='src;scripts;evals/a5'
& $py evals/a5/run.py test "$run/rules"
& $py evals/a5/score.py test "$run/rules"
& $py evals/a5/run.py test "$run/qwen" --local
& $py evals/a5/score.py test "$run/qwen"
& $py evals/a5/r1_final.py "$run/extra"
```

历史冻结清单只供对应版本复核。A6 首次留出前的语言模块、评测脚本按字节保存在 calibrated 目录的两个 .py.txt 文件中。后续格式整理导致文件 SHA 改变。要核对归档且不改原件，复制到新目录再运行 audit。它先验证归档 SHA，再用当前代码复算三组预测与成绩，忽略运行耗时差异。

```powershell
$env:PYTHONPATH='src;evals/a6'
Copy-Item docs/acceptance/evidence/a6/calibrated "$run/calibrated" -Recurse
& $py evals/a6/audit.py $run
```

## 数据与接口字典

| 名称 | 含义 |
|---|---|
| revision_sources | 修订所属批次的来源代码、时区、精度、覆盖起止、清洗或抽稀声明、文件级键。旧批次无声明按未知 |
| analysis_records | semantic 任务、release 逐条不可变结果、quality 原始组、comparison 三列冻结记录。按快照隔离 |
| semantic_work | 任务和修订联合键，状态、令牌、到期时间、尝试数、错误历史和当前预测。每次领一条，120 秒租期，最多 3 次 |
| analysis_actions | 按分析对象顺序追加更正或质量决定，同一请求键只允许相同参数。两个审核流程互不覆盖 |
| POST /ratings | snapshot_id 必填，mode 为 all、single 或 pair。versions 按基准到目标顺序，start/end 含首尾日，stars 为空选全部，0 代表缺评，1–5 为各星。明细每页 20 条 |
| release / view | 发布版本号以及 prediction、human、merged。topic、intent、flag 进一步筛选。H 是选中星级范围，D 可判定，C 命中。done 是处理成功数 |
| POST /analysis/command/{action} | start、cancel、retry、publish、detect、decide、freeze。需要 X-Lens-Confirm 为 1。decide 还需 owner、seq、key、ids、decision、reason |
| 查询 | history/{sid}、record/{owner}?sid=、revision/{sid}/{rid}、export/{key}?sid= 均在 /analysis 下。POST /analysis/compare/{key} 以完整组判定投影到当前范围 |
| 对话 | 旧 confirmed 仍用于低分双版范围，新增 analysis 与它互斥。新计划和结果为 ratings.v1，新查询拒绝旧同步及后台报告 |

原始评论文件如另获合法访问，只可存仓库外。scripts/a6_audit.py 接受经过白名单映射的外部 CSV，按 text、rating、posted_at 做离线初筛，仅输出聚合。未验证源 XLSX 的真实列名与版本，不能把此脚本当作已通过的真实适配器。

