# Feedback Lens

**从一条版本投诉，追到原始评价和可审批的工单。** Feedback Lens 是一个本地运行的反馈分析 Agent，用自然语言查评分、追问版本差异、检索原文，并把核实过的结果保存为 Markdown 报告。

[运行演示](#运行演示) · [实际导出的报告](docs/a7/report.md) · [架构与边界](#架构与边界) · [评测记录](docs/a7/results.md)

![Chrome 中的连续追问、版本统计与原文证据](docs/a7/dialogue.png)

## 一次产品复盘

演示数据来自仓库内的 [500 条合成评价](data/fixtures/reviews.csv)。应用为 learn，渠道为 demo，时间窗为 2026 年 11 月 2 日至 8 日，平台不限。

| 产品经理追问 | 系统查到了什么 |
|---|---|
| 什么类型的差评最多了？ | 74 条低分中，36 条主问题是播放卡顿，排名第一。 |
| 是新版才出现的吗？ | 旧版已有 6 条。占有效评分的比例从 3.1 版的 6/200 升至 3.2 版的 30/300，增加 7 个百分点。 |
| 这个问题是不是更新导致的？ | 有版本关联，仍需用发布时间、日志和设备分布验证因果。报告同时引用“播放两分钟就卡住”和“这次播放不卡了”。 |
| 帮我出报告 | 将本轮范围、数字、7 条引用和限制冻结，支持下载、重新核验和人工审批。 |

数字来自范围内的全部有效记录。原文用于解释结果，重复表达在展示时折叠，频次仍按原始记录计。高星与表扬分开统计，分析高星投诉或低星表扬时需先选择正文审核发布版本。集中同文只标为风险线索，不能推断发帖者身份或给出水军概率。

## 运行演示

需要 Python 3.12。以下命令适用于 Windows PowerShell 5.1，在仓库根目录执行。默认模式无需下载模型，也无需云端密钥。

~~~powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r requirements-dev.txt
$env:PYTHONPATH = "$PWD\src;$PWD"
$env:PYTHONUTF8 = "1"
& $python scripts/a7_demo.py --out "work/demo-01"
~~~

脚本用临时 SQLite 库经过真实应用接口，检查排名、跨版本指标、报告摘要与原文。导出目录中的 report.md 不会被覆盖，重复运行时请换目录或省略 --out。

### 在浏览器里操作

~~~powershell
powershell.exe -NoProfile -File .\scripts\demo.ps1
~~~

打开 [本机应用](http://127.0.0.1:8765/)，选择 learn / demo 快照，基准版本 3.1、对比版本 3.2。进入 **连续分析**，首轮点击“确认筛选并查询”，后续使用“追问”。点击证据可回到具体修订。生成报告后，在“报告与任务”中核对内容，选定主题生成草稿。审批只创建或关联本地工单。

脚本会执行迁移并导入示例数据，默认写入本地开发库。请在独立开发环境中运行，勿指向已有业务库。同步报告不需要后台进程。如需后台生成，在第二个终端运行以下命令。

~~~powershell
$env:PYTHONPATH = "$PWD\src;$PWD"
& .\.venv\Scripts\python.exe -m feedback_lens.worker
~~~

### 可选的本地模型与混合检索

[演示脚本](scripts/a7_demo.py) 将两种模型用途分开验证。E5 用于独立原文检索，Qwen 只在本地解析器无法确定目标时尝试生成受限提议。可单独开启其中一项。

1. 在已创建虚拟环境后运行 `powershell.exe -NoProfile -File .\scripts\embeddings.ps1`，下载并校验本地 E5 文件及依赖。运行 `& $python scripts/a7_demo.py --mode hybrid`。
2. 如已有 llama.cpp 和 Qwen3-4B-Instruct-2507-Q4_K_M GGUF 文件，另开终端启动服务。模型文件路径按本机调整。

~~~powershell
llama-server.exe -m .\work\models\Qwen3-4B-Instruct-2507-Q4_K_M.gguf --alias qwen3-4b-instruct-2507-q4_k_m --host 127.0.0.1 --port 18766 -c 4096 -np 1 -t 8 -tb 8 -ngl 0 --no-context-shift --no-webui
~~~

~~~powershell
& $python scripts/a7_demo.py --mode hybrid --qwen
~~~

本地 4B 演示实测将“新版评分的算术均值”提议为均分查询，应用按 1055/300 算出 3.52 分。模型版本或后端不同可能导致该断言失败。若想让网页使用相同的后备模型，在启动网页进程前设置 `$env:LENS_MODEL = "qwen4b"`。网页默认 `hybrid` 指混合规划策略，演示参数 `--mode hybrid` 控制的是 E5 与词法检索融合。

## 架构与边界

~~~mermaid
flowchart LR
  A[CSV 预览与确认] --> B[(快照和评价修订)]
  C[问题与会话焦点] --> D{策略与范围校验}
  D --> E[确定性规划]
  E -->|目标仍不明确| F[指标解析和可选本机 Qwen]
  F --> G[受限计划编译]
  E --> G
  G --> H[统计和排名]
  B --> H
  B --> I[原文检索和反例核对]
  H --> I
  I --> J[成员与证据校验]
  J --> K[答案和冻结报告]
  K --> L[人工审批和本地工单]
~~~

| 关键模块 | 工程设计 |
|---|---|
| [会话编排](src/feedback_lens/agent/conversation.py) | 仅当前代次的有效完成轮能更新焦点。未开始业务工具调用且允许继续解析时，使用独立上下文尝试后备规划。 |
| [规划器](src/feedback_lens/agent/hybrid.py) · [指标绑定](src/feedback_lens/agent/natural.py) | 规则覆盖常用操作。可选本地 Qwen 使用严格 JSON Schema，提议由程序核对。模型无数据库连接，不能提交 SQL 或直接建单。 |
| [范围保护](src/feedback_lens/agent/focus_edit.py) | 区分保留、替换和清除。举例前再次核对前轮星级、版本与平台，指代不清时要求补充。 |
| [工具执行](src/feedback_lens/agent/structured.py) | SQLAlchemy 查全集，按依赖执行统计、质量对照、排名、取证和核验。程序用核实结果生成答案，避免模型自行编造数字。 |
| [检索](src/feedback_lens/topics/evidence.py) | 连续分析的主问题证据使用关键词检索，单独扫描相反体验。独立 /analysis/evidence/search 另支持 TF-IDF、E5 和混合排序。证据保留修订、原文位置和角色。 |
| [报告](src/feedback_lens/reports) · [审批](src/feedback_lens/tickets) | 绑定有效来源、冻结引用，支持同步和队列。操作键与审批回执用于恢复响应丢失场景，避免重复建单。 |

## 结果与复验

- **内部合成评测**覆盖 60 段会话、100 轮。首跑 91 轮正确、52 段全对。修复局部星级误作用于整体均分后，同题回归 92 轮、53 段。开启和关闭 Qwen 的首跑成绩相同，未证明模型有净增益。
- **检索对照**覆盖 5 种公开场景、4 种检索模式。在重复表达样本中，混合检索前五名原始结果覆盖 1/4 个相关表达组，同池重排后覆盖 4/4。超过 100 候选的压力样本仍只覆盖 1/2。详见[完整对照表](docs/a7/retrieval.json)。
- **能力边界**为本地单用户原型。数据是合成样本，缺少真实流量、外部人工双标和生产负载验证。复杂跨轮指代可能触发多余澄清。未对接外部工单系统。

~~~powershell
& $python -m pytest -q
& $python -m pytest -q tests/test_a74.py tests/test_hybrid.py tests/test_evidence_continuity.py
# 已安装 E5 时
& $python scripts/a7_search_eval.py --out work/search.json
~~~

更多信息见[验收记录与已知问题](docs/a7/results.md)、[评测协议](docs/A7-evaluation-protocol.md)和[真实浏览器流程](tests/a74_chrome.py)。
