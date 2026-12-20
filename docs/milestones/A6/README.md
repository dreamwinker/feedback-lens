# Feedback Lens · 用户反馈与版本分析

[A0 数据基线](../../../docs/milestones/A0/README.md) · [A1 统计工作台](../../../docs/milestones/A1/README.md) · [A2 自然语言查询](../../../docs/milestones/A2/README.md) · [A3 反馈发现](../../../docs/milestones/A3/README.md) · [A4 版本报告与本地工单](../../../docs/milestones/A4/README.md) · [A5 评测与演示](../../../docs/milestones/A5/README.md) · [A6 评论分析与复核](../../../docs/milestones/A6/README.md)

## A6 评论分析与复核 · 2026-12-20 通过本地合成数据独立终验

**[最终复跑指南](../../../docs/A6-R1-tail-reproduce.md)** · [第 23 号定向返修报告](../../../docs/acceptance/A6-R1-tail.md) · [开发复跑汇总](../../../docs/acceptance/evidence/a6-r1-tail/final/summary.json) · [原始交付清单](../../../docs/acceptance/evidence/a6-r1-tail/manifest.json)

[第 22 号 R1 收尾报告](../../../docs/acceptance/A6-R1-closeout.md) · [第 22 号复跑指南](../../../docs/A6-R1-reproduce.md)

[R1–R5 返修报告](../../../docs/acceptance/A6-repair-2026-12-20.md) · [返修复跑指南](../../../docs/A6-repair-reproduce.md)

[阶段报告](../../../docs/acceptance/A6-2026-12-20.md) · [设计](../../../docs/A6-design.md) · [启动与复跑](../../../docs/A6-reproduce.md) · [学习笔记](../../../docs/learning/A6.md)

本地服务迁移后，从顶部“评论分析与复核”进入全星级统计。语义任务需要另开 Worker，默认规则候选，人工确认后发布。按原始、暂排疑似和人工确认三列核对影响。疑似刷屏仅作人工复核线索。旧低分报告只接受符合原口径的已完成查询，其他星级查询不生成旧报告。

- 独立终验在 SQLite 和 Docker PostgreSQL 16.4 各通过 255 项，每库 CSV 对 HTTP 84/84，真实 Chrome 各 18 轮。交付矩阵 192 轮。独立补测另计 228 轮，其中 168 轮未知条件均澄清，212 轮应拒绝的报告请求共 424 次均返回 400，六表无新增。16 轮合法首页低分查询均可生成报告和入队。
- “只看新版好评”可查 3.2 版四、五星 157/300。“新版有哪些好评”“什么类型的差评最多了？”仍需澄清。A5 原题回归规则 58/60，M05、X04 未通过。本地 Qwen 系统 57/60，另有 X02 未通过。模型原始动作命中 38/59，部分问题在调用前已拦截，与 A5 的 39/63 分母不同。
- 预登记的公开文件受站点验证阻碍。真实评论试点、双人盲标、真实误报率、生产容量和全新安装均未验证。合成样本成绩不能推算真实用户效果。
- 原始清单按验收包字节记录。归档后根 README 已更新，另增里程碑副本。Git 会将部分文本的 CRLF 规范化为 LF，逐字节复核请使用原始交付包。旧错轮重试还需复跑指南指定的前版 ZIP。

## A5 评测与演示 · 2026-12-19 通过本地合成场景独立验收

[首次验收报告](../../../docs/acceptance/A5.md) · [逐题结果与失败记录](../../../docs/acceptance/evidence/a5/cases.md) · [三分钟演示](../../../docs/acceptance/evidence/a5/demo.mp4) · [中文学习笔记与定向返修](../../../docs/learning/A5.md)

| 评测批次 | 规则系统 | 本地 Qwen 系统 | 复核入口 |
|---|---:|---:|---|
| 首次独立测试 | 50/60 | 41/60 | [首次与返修复跑](../../../docs/A5-reproduce.md) |
| 同题最终回归 | 58/60 | 57/60 | [R1–R3 返修](../../../docs/acceptance/A5-repair.md) · [R1 收尾与最终复跑](../../../docs/acceptance/A5-R1-final.md) |
| 另列的已知边界 | 16/16 | 16/16 | [逐题对照](../../../docs/acceptance/evidence/a5-r1-final/comparison.tsv) · [收尾学习笔记](../../../docs/learning/A5-R1-final.md) |

首次查数分别为 15/20、12/20，均低于 18/20 目标。最终回归仍有 M05、X04 未通过，Qwen 系统另有 X02。60 题中 7 题为纯事务，其余 53 题有 51 题首轮带人工确认筛选。模型原始动作匹配 39/63。已知题回归无法估计真实用户成功率。模型业务评测使用 SQLite，工程回归在 SQLite 和 PostgreSQL 16.4 各通过 206 项。

核验[最终冻结清单](../../../docs/acceptance/evidence/a5-r1-final/freeze.json)时，需在 A5 版本准备本地 A4 分支和复跑指南指定的模型缓存。Git 按 LF 存储文本，最终校验器会统一换行。历史 before.json 记录原始字节，逐字节核对请使用归档前的原始交付包。复现旧行为请在独立副本根目录执行并检查实际加载的解析器路径，pytest 会自动加入项目 src。

**A4 · 版本报告与本地工单**　[设计](../../../docs/A4-design.md) · [学习](../../../docs/learning/A4.md) · [报告检查点已通过](../../../docs/acceptance/A4.2.md) · [A4.6 自测与独立复验](../../../docs/acceptance/A4.6.md)

从对话完成轮或反馈发现页生成报告。在发现页更新范围，可先检索并加入引用，生成后可在报告历史查看、复算和下载 Markdown。已有数据库先执行下方 demo.ps1 迁移。支持同步和后台两种方式。A4 功能已通过独立验收。[默认模板查重](../../../docs/acceptance/A4-similarity.md)原问题已复验通过。[尾部标点补修](../../../docs/acceptance/A4-tail.md)已完成开发自测，限本地合成样本。

**A3 反馈发现已通过独立验收。** 从未分类低分评论找相似组，按自然语言检索原文，逐条审核后发布新标签。可以在同一导入快照上切换新旧标签，核对应用两版的数量和贡献。

[三分钟演示与 A3 实测](../../../docs/acceptance/A3-2026-12-17.md) · [A3 中文学习文档](../../../docs/learning/A3.md) · [数据与版本设计](../../../docs/A3-design.md) · [语料说明](../../../data/a3/README.md)

![审核发布后的版本回算](../../../docs/acceptance/evidence/a3/published.png)

A0–A2 已通过独立验收。用中文询问两个版本的低分率、主问题贡献和原文。服务端把已确认的筛选条件编译为固定查询。数据为虚构学习应用的中文合成评论。默认离线规则，可选 Qwen 本机推理。首次安装需要联网，运行无需模型密钥或 Docker。

![A2 对话工作台](../../../docs/acceptance/evidence/a2/dialogue.png)

## Windows 启动

安装 64 位 Python 3.12 和 Python Launcher。在 PowerShell 运行下面两行。脚本在仓库内创建 .venv、按 requirements-dev.txt 安装依赖、执行迁移、写入四个演示批次，再仅监听本机。已有同批数据会复用快照。日常数据在 var/lens.db。建议预留 learn 下的 demo、volume、mix、edge 四个演示渠道，个人 CSV 另用应用或渠道，防止增量混入演示。

```powershell
Set-Location D:\AIpd\feedback-lens
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\demo.ps1
```

打开 [本机工作台](http://127.0.0.1:8765/)。在启动窗口按 Ctrl+C 停止。命令中的执行策略仅作用于这次脚本进程。若端口已占用，先检查是否已有演示服务。切换数据库前检查当前终端的 LENS_DATABASE_URL，未设置时使用 SQLite。应用不会自动加载 .env。

想逐步运行时，以下命令与一键入口作用相同。每次打开新 PowerShell 都需要设置当前目录和前三个变量。

```powershell
Set-Location D:\AIpd\feedback-lens
$py = '.\.venv\Scripts\python.exe'
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
# 首次安装时运行下面两行
py -3.12 -m venv .venv
& $py -m pip install -r requirements-dev.txt
& $py -m alembic upgrade head
& $py -m feedback_lens.seed
& $py -m uvicorn feedback_lens.api:create_app --factory --host 127.0.0.1 --port 8765
```

## A4 从原文到本地工单

1. 在[发现页](http://127.0.0.1:8765/discovery)选择 learn/demo、3.1 对 3.2、11 月 2 日至 8 日。更新范围。选 3.2、播放卡顿、关键词检索，输入“播放卡顿”，点“加入所选原文”。再按版本与主题取样并加入。两个来源允许引用同一修订。
2. “生成报告”直接返回。“后台生成”先入队，允许关页。在[报告历史](http://127.0.0.1:8765/reports)查看排队、执行、取消和结果。后台任务需要在 Web 完成迁移后，另开一个 PowerShell 窗口启动 Worker。两个窗口都不设 LENS_DATABASE_URL 时使用同一份默认 SQLite。改用 PostgreSQL 时在两边设置完全相同的本地连接地址。
3. 在报告选择主题，创建草稿，核对报告数字与原文，再改标题、现象、假设、验收步骤或引用，保存后重新检查相似项。同应用同主题会提示。文本比较排除默认模板，双方没有足够的自填内容时不显示相似分。发现联系方式请删去后重试，历史报告未自动清理，分享前须人工检查。
4. 勾选确认后选择批准新建、关联或拒绝。只写[本地工单箱](http://127.0.0.1:8765/tickets)。没收到回执时先查看草稿状态，或在原页按原决定重试。换一个草稿重新批准可能创建另一张单。

```powershell
Set-Location D:\AIpd\feedback-lens
$env:PYTHONPATH = 'src'
& .\.venv\Scripts\python.exe -m feedback_lens.worker
```

按 Ctrl+C 停止。加 `--once` 最多领取一次。一直排队时检查 Worker 和数据库地址。领取后进程中断，运行中的 Worker 可在 60 秒租期到期后接管。任务失败请先检查引用和输入，再新建任务。仅限本机可信操作，确认框不提供身份认证。

## A3 反馈发现与审核

启动后打开[反馈发现](http://127.0.0.1:8765/discovery)，点「载入合成演示」。单独的 learn / lab 渠道含 24 条刻意筛选的低分样例，不能代表真实低分率。也可以先在版本对比页导入自己的脱敏 CSV，再选择快照。

1. 选择 3.1、3.2 和时间窗，点「更新范围」。输入“学习进度”，用 TF-IDF 检索，点修订号核对原文。没有足够相关的结果会提示用户。
2. 点「分析未分类」。先看两版数量、代表原文与组外近例。对照“从头再学一遍很方便”等噪声。可先勾选确认并拒绝，验证原统计不变。
3. 重新分析。对认可的候选组填入“学习进度异常”，点击「填入本组」。逐条核对并修改，同名合并、异名拆分、留空不变。确认后「发布并回算」。标签版本选回 fixed-v1，再点「更新范围」核对旧值。A2 对话继续按初始标签查数。
4. 在审核历史中打开旧记录，可以看到该轮来源范围、候选与最终决定。新标签只影响明确使用它的分析，不产生新导入。

基础流程不需模型。E5 向量与融合检索需额外安装。先按上节启动一次以创建虚拟环境，再在仓库根目录执行下列命令。首次下载约 135 MB 模型文件及 Python 包，SHA-256 校验后缓存在 work/e5。仅本机 CPU 推理，无需 API 密钥。Qwen 名称建议需另行启动下面的本机服务，输出仅展示。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\embeddings.ps1
$env:PYTHONPATH='src'
$env:PYTHONUTF8='1'
$env:LENS_TEST_E5='1'
$py='.\.venv\Scripts\python.exe'
& $py -m pytest -q --tb=short
& $py scripts/browser_demo.py --a3 --out work/a3-browser
& $py scripts/a3_predict.py --e5 --out work/predictions.json
& $py scripts/a3_score.py --predictions work/predictions.json --out work/scores.json
```

不安装 E5 时去掉 `--e5`，不设置 `LENS_TEST_E5`。分类和检索成绩只衡量中文合成一致性。完整端到端向量流程对隐藏主题漏检较多，需先看失败样例。详情和独立人工复评入口见 [A3 报告](../../../docs/acceptance/A3-2026-12-17.md)。

## A2 本地模型与对话

默认启动使用离线规则。真实模型模式需要两个 PowerShell 窗口。第一个窗口执行以下命令，保持运行。脚本下载并核验 llama.cpp b13368 的 Windows x64 CPU 包和 Qwen2.5-0.5B-Instruct Q5_K_M 文件，共约 550 MB，缓存到 work。已缓存时直接核验。模型只监听 127.0.0.1:18765。

```powershell
Set-Location D:\AIpd\feedback-lens
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\local-model.ps1
```

第二个窗口在 8765 空闲时启动应用。若原来已运行规则版，先在原启动窗口按 Ctrl+C。返回规则模式时将 LENS_MODEL 设为 offline 后重启应用。

```powershell
Set-Location D:\AIpd\feedback-lens
$env:LENS_MODEL='local'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\demo.ps1
```

在「对话查数」输入“新版差评是不是更多了”。收到澄清后，确认筛选条为 learn / demo、3.1 → 3.2、2026-11-02 至 11-08、全部平台，然后点「确认上方筛选并查询」。继续问“主要集中在哪”“只看 Android”“只看 3.2 的卡顿原文”“就是播放器改版造成的吗”。展开 QueryPlan 查看工具和模型提议。手动更改筛选后请重新确认，切换平台也可直接输入追问。

在另一个窗口独立复算对话。真实模式命令要求上述模型进程可用。两个脚本均在独立 SQLite 中写入合成数据。

```powershell
Set-Location D:\AIpd\feedback-lens
$env:PYTHONPATH='src'
$env:PYTHONUTF8='1'
$py='.\.venv\Scripts\python.exe'
& $py scripts/agent_demo.py --out work/offline.json
& $py scripts/agent_demo.py --local --out work/local.json
$env:LENS_MODEL='local'
& $py scripts/browser_demo.py --out work/browser-local
```

[返修说明](../../../docs/learning/R1-R2.md) · [A2 学习文档](../../../docs/learning/A2.md) · [返修验收](../../../docs/acceptance/R1-R2-2026-12-16.md) · [A2 验收](../../../docs/acceptance/A2-2026-12-16.md)

## 三分钟手动演示

1. 选择 learn / demo 主样本。2026-11-02 到 11-08 同一自然周，3.1 的 20/200 对比 3.2 的 54/300，低分率 10% → 18%。播放卡顿 6/200 → 30/300，贡献 +7 个百分点，其他主问题合计 +1。点击柱形查看该版低分原文，点击主问题可跨两版查看。
2. 选 Android 后点「更新对比」。确认 7/103 与 24/155。点「播放卡顿」，再在原文区选 3.2，得到 15 条。对照外部 ID 和修订号。全量有 30 条同类记录，不能套用。
3. 切换 volume 查看两版均为 10%。再选 mix，展开平台分布，Android 20%、iOS 5% 各自持平，整体从 8% 变成 17%。最后看 edge 的零分母、缺评分和未知版本。
4. 点「导入 CSV」，选择 data/fixtures/edges.csv 或 reviews.csv，预览后确认。已导入的演示文件只会回到原快照。若要体验首次导入，将样例复制到仓库外，更换 channel，再导入。表头不同可展开映射，例如在 rating 框填源列名 stars。上传前自行去除姓名、账号、地址等可识别信息。样本外低分统一归入未分类，不能据此评价主题识别。

[口径与字段字典](../../../docs/metrics.md) · [A0 初学笔记](../../../docs/learning/A0.md) · [A1 初学笔记](../../../docs/learning/A1.md) · [验收清单](../../../docs/cases.md) · [A0 报告](../../../docs/acceptance/A0-2026-12-16.md) · [A1 报告](../../../docs/acceptance/A1-2026-12-16.md)

## 复算与测试

完成安装后，在第二个 PowerShell 窗口运行。下列测试不修改日常演示库。浏览器回归使用本机 Chrome、临时 SQLite 和端口 8766，默认将截图写入 work/browser。

```powershell
Set-Location D:\AIpd\feedback-lens
$py = '.\.venv\Scripts\python.exe'
$env:PYTHONPATH = 'src'
$env:PYTHONUTF8 = '1'
& $py scripts/recount.py
& $py scripts/results.py
& $py -m pytest -v --tb=short
& $py scripts/browser_demo.py
& $py -m ruff check src tests scripts
& $py -m alembic check
```

recount.py 独立读 CSV 和标签并核对手写 expected.json。results.py 走真实 SQL，在独立内存库导入后打印结果。用 `& $py scripts/generate.py` 可按种子重新生成四份样例和标签中的生成部分（reviews、labels-v1、volume、mix），会覆盖这四个同名文件。边界文件 edges 与手写 expected 不会覆盖。测试 test_reproducible 会在临时目录重建，无须改仓库文件。

### PostgreSQL 路径

Windows 临时测试命令如下。首次下载 pgserver 0.1.4 到 work/pg，使用其中 PostgreSQL 16.2 二进制。在回环地址 55438 启动独立测试库，执行 Alembic 迁移和检查，每个 pytest 用例用随机 schema，最后停止服务。测试库文件位于 work/pg-*，可在服务停止后按需清理。仅用于本地验证。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\pg-test.ps1
```

可选持久 PostgreSQL 使用 compose.yaml 和 .env.example。复制示例为 .env 并设置自己的本地密码，两处需一致。用 `docker compose up -d db` 启动，等待数据库就绪，将 LENS_DATABASE_URL 设为当前进程环境变量后运行 demo.ps1。不要直接指向其他项目的数据库。已在 Docker Compose 的 postgres:16.4-alpine 上验证迁移与回归。独立测试命令会创建随机项目和临时卷，结束时移除该项目的资源，需要 55439 端口空闲。

```powershell
$env:LENS_PG_IMAGE='postgres:16.4-alpine'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\scripts\compose-test.ps1
```

## A2 返修复验

[返修报告与 Windows 命令](../../../docs/acceptance/A2-R3-R6-2026-12-16.md) · [初学者调用链和面试练习](../../../docs/learning/A2-R3-R6.md)

点「新对话」，依次输入“只看 Android”“确认主样本同周两版”“只看 3.2 的卡顿原文”“改看 iOS 的原文”。两个平台各 15 条，原文记录和筛选编号应当不同。再问“是退款流程改版造成的吗”或“比较 2026-12 的差评”，应看到澄清，旧报表和引用不再显示。[A2 最终返修证据](../../../docs/acceptance/A2-R4-R5-2026-12-17.md)。

## 证据边界

合成固定标签可以验证统计、查询和原文一致性，不能证明真实分类准确率、播放器故障原因或业务收益。A2 的 8 轮同题演示用于开发回归，过程含程序纠正，详见报告。离线图表使用 Apache ECharts 5.6.0，发行包中的 LICENSE 和 NOTICE 随静态文件保存。
