# 本机复跑与结果核验

以下命令采用 Windows PowerShell 5.1。使用 Python 3.12，当前目录为项目根目录。演示脚本自建临时 SQLite 数据库。请勿把开发服务指向已有业务库。

## 准备环境

~~~powershell
py -3.12 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
$env:PYTHONPATH = "$PWD\src;$PWD"
$env:PYTHONUTF8 = "1"
& $python -m pip install -r requirements-dev.txt
& $python scripts/a76_demo.py --mode rules
powershell.exe -NoProfile -File .\scripts\embeddings.ps1
& $python scripts/a76_demo.py --mode vectors
~~~

使用项目已有的 multilingual-e5-small ONNX 模型。已经准备好 `work/e5` 时可以只安装 `requirements-embeddings.txt`。

## 运行 Qwen 与研究问答

需自行准备 llama.cpp 和 Qwen3-4B-Instruct-2507 的 Q4_K_M GGUF。另开一个终端执行下方命令。按实际位置调整程序和模型路径。仅绑定本机，模型无业务库连接，关闭终端即停。

~~~powershell
& .\work\llama\llama-server.exe -m .\work\models\Qwen3-4B-Instruct-2507-Q4_K_M.gguf --alias qwen3-4b-instruct-2507-q4_k_m --host 127.0.0.1 --port 18766 -c 4096 -np 1 -t 8 -tb 8 -ngl 0 --no-context-shift --no-webui
~~~

回到第一个终端，按需选择模式。导出路径必须尚不存在。

~~~powershell
$env:LENS_MODEL = "qwen4b"
& $python scripts/a76_demo.py --mode full --out work/full-demo
& $python scripts/a76_demo.py --mode lexical-model
& $python scripts/a76_demo.py --question "离线时下载的课能打开吗？" --question "只看新版安卓端" --question "写工单草稿"
~~~

- `rules` 使用规则解析和 BM25，`vectors` 保留规则解析并引入 E5。两者直接展示候选原文，可能含无关评论。
- `lexical-model` 用模型提取检索主题、判别候选、拟定验证建议，候选由 BM25 提供。`full` 同时启用 E5 及模型。请求失败会明确报错。
- 对照时固定问题和数据，留意每轮 JSON 的 query、stars、platform、version、hits、judgments、evidence 和 model_seconds。hits 是当前输入数组下标。evidence.id 是数据库修订号，可用它核对原文。模型判断不代替人工复核。

## 浏览器

在保留 `LENS_MODEL=qwen4b` 的终端执行下方命令。脚本会迁移本地开发库并载入演示数据。

~~~powershell
powershell.exe -NoProfile -File .\scripts\demo.ps1
~~~

访问 [127.0.0.1:8765](http://127.0.0.1:8765/)，选择 learn / demo、基准 3.1、对比 3.2、2026-11-02 至 2026-11-08、全部平台。展开「原文研究」。在无版本顺序的快照上需要手动选择两个版本。点击原文链接可查看相同外部记录的历史，核对时须匹配修订号。

1. 输入“新版视频播放时老是转圈，用户怎么描述，有相反体验吗？”。
2. 追问“对比新旧两个版本，这个问题之前也有吗？”。
3. 点击「根据上轮拟工单草稿」，展开筛选和原始结果核对引用，再下载。未生成证据时无法下载。
4. 「逐条复核」每页处理 12 条，展示模型候选、正文片段及星文冲突。同文计数仅指该页。「发现未分类主题」按未分类池去重后聚类，点击候选主题可回到检索。两项都不变更统计或标签。

## 真实商品短评补测

使用 [UCI Sentiment Labelled Sentences](https://archive.ics.uci.edu/dataset/331/sentiment+labelled+sentences)，Kotzias, D. (2015)，[DOI 10.24432/C57604](https://doi.org/10.24432/C57604)，[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)。原论文 *From Group to Individual Labels Using Deep Features*，Kotzias、Denil、de Freitas、Smyth，KDD 2015。仅使用 Amazon 英文子集。下列命令下载原压缩包到本地，脚本校验 SHA-256 后读取指定文件，不解压其他内容。

~~~powershell
New-Item -ItemType Directory -Force work | Out-Null
Invoke-WebRequest -UseBasicParsing -Uri "https://archive.ics.uci.edu/static/public/331/sentiment+labelled+sentences.zip" -OutFile work/uci.zip
& $python scripts/a76_public.py work/uci.zip work/sentiment.json
& $python scripts/a76_public.py work/uci.zip work/research.json --question "电池耐用吗？找找续航方面的不同使用体验"
~~~

分类用固定随机种子 7601 从 1000 句无放回抽 120 句，正文原样传入，标签留在评测端。五分类输出仅与原始二分类完全一致才算对。问答使用该文件全部 1000 句，Amazon 仅指数据源，不存在真实版本、评分或平台信息，不能用来测版本变化。不要把商品短句、中文合成问题和正式客户流量混算。

## 回归

~~~powershell
$env:LENS_TEST_E5 = "1"
& $python -m pytest -q
& $python -m ruff check src/feedback_lens/insights tests/test_insights*.py tests/a76_chrome.py scripts/a76*.py
$env:A76_BROWSER_OUT = "work/chrome-" + [guid]::NewGuid().ToString("N")
& $python -m pytest -q tests/a76_chrome.py
~~~

Chrome 单独执行，需要本机 Chrome 和 Playwright。Qwen 模式会实际调用模型。离线测试先移除当前终端的 `LENS_MODEL` 环境变量。PostgreSQL 集成测试可在独立测试库上设置 `LENS_TEST_PG`，测试夹具为每次测试建立独立 schema。
