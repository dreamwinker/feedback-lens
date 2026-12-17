# A1 阶段归档 · `764a913`

已通过。[R1 和 R2 返修证据](../../acceptance/R1-R2-2026-12-16.md)

---

以下为验收提交中的历史说明，仅调整相对链接。

# Feedback Lens · 用户反馈与版本分析

先在本机验证一条链路，从 CSV 导入、去重修订、固定标签统计，到点图回查原文。当前完成 A0 和 A1。输入为虚构学习应用的中文合成评论，不需要模型密钥、Docker、Agent Harness 或前端构建工具。首次安装 Python 包需要联网。无真实评论、外部发单或模型调用。

![工作台](../../acceptance/evidence/ui/overview.png)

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

## 三分钟演示

1. 选择 learn / demo 主样本。2026-11-02 到 11-08 同一自然周，3.1 的 20/200 对比 3.2 的 54/300，低分率 10% → 18%。播放卡顿 6/200 → 30/300，贡献 +7 个百分点，其他主问题合计 +1。点击柱形查看该版低分原文，点击主问题可跨两版查看。
2. 选 Android 后点「更新对比」。确认 7/103 与 24/155。点「播放卡顿」，再在原文区选 3.2，得到 15 条。对照外部 ID 和修订号。全量有 30 条同类记录，不能套用。
3. 切换 volume 查看两版均为 10%。再选 mix，展开平台分布，Android 20%、iOS 5% 各自持平，整体从 8% 变成 17%。最后看 edge 的零分母、缺评分和未知版本。
4. 点「导入 CSV」，选择 data/fixtures/edges.csv 或 reviews.csv，预览后确认。已导入的演示文件只会回到原快照。若要体验首次导入，将样例复制到仓库外，更换 channel，再导入。表头不同可展开映射，例如在 rating 框填源列名 stars。上传前自行去除姓名、账号、地址等可识别信息。样本外低分统一归入未分类，不能据此评价主题识别。

[口径与字段字典](../../metrics.md) · [A0 初学笔记](../../learning/A0.md) · [A1 初学笔记](../../learning/A1.md) · [验收清单](../../cases.md) · [A0 报告](../../acceptance/A0-2026-12-16.md) · [A1 报告](../../acceptance/A1-2026-12-16.md)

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

可选持久 PostgreSQL 使用 compose.yaml 和 .env.example。复制示例为 .env 并设置自己的本地密码，两处需一致。用 `docker compose up -d db` 启动，等待数据库就绪，将 LENS_DATABASE_URL 设为当前进程环境变量后运行 demo.ps1。不要直接指向其他项目的数据库。此机 Docker Desktop 未能启动，Compose 路径未验证。SQLite 和临时 PostgreSQL 已验证。

## 证据边界

合成固定标签可以验证统计、查询和原文一致性，不能证明真实分类准确率、播放器故障原因或业务收益。A2 再做自然语言澄清与受限工具。离线图表使用 Apache ECharts 5.6.0，发行包中的 LICENSE 和 NOTICE 随静态文件保存。
