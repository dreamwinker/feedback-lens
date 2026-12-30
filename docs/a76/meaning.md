# 识别星文矛盾与发现未归类问题

用户可以给五星，同时在正文投诉。直接按星级筛选会漏掉这条意见。这里先用脱敏正文判断作者当前体验，再与星级相交，两套口径都保留。

## 语义候选

[meaning.py](../../src/feedback_lens/insights/meaning.py) 中的 `analyze` 按输入顺序返回整条评论的倾向。传入 `generate` 时，每批最多 12 条，由本机 Qwen 读取完整正文，分别判断时序、转述、反讽、否定和多方面意见。只接受原请求编号与五类合法标签。模型未就绪、缺行、编号错位或非法标签会报错。省略模型时，采用 A6 的中文意见规则，补充无效内容和简短英文正负词、否定词判断，作为独立对照。

| 倾向 | 审核口径 |
|---|---|
| positive | 当前明确认可，包括以前有问题、现在已解决 |
| negative | 当前明确不满、故障或实质负向的反讽 |
| mixed | 当前同时有明确表扬和批评 |
| neutral | 产品相关咨询、客观信息或没有明确褒贬的建议 |
| invalid | 疑似无意义、纯广告、灌水或无关 |

`inspect_reviews` 在此基础上附加以下信息。

- 4 至 5 星包含批评标记“高星投诉”，1 至 2 星包含表扬标记“低星表扬”。混合意见可以触发星文冲突提示。没有星级不补分。
- 对多分句正文，将原文、整条倾向和待核分句一起交给本地模型，程序用原文切片填充 `quote`，`start` 含首位，`end` 不含末位。混合意见缺失任一方向的分句时，保留整条并提示“需核对原文”。位置可查不保证语义正确。
- 同批内至少两条、归一化后至少六个字符的重复表达会提示“同文待核”。这只提示复查，无法推断作者身份或组织行为。时间窗、覆盖完整性和星级集中度需另查原有 [quality.py](../../src/feedback_lens/quality.py)。
- 输出全部为待复核候选。不会自动删评、修改已发布标签、重算既有评分或建单。

## 未归类池

[discovery.py](../../src/feedback_lens/insights/discovery.py) 的 `discover` 收到的是调用方已限定范围、待挖掘的正文。将所有评论直接传入，只能得到候选簇，不能据此认定它们都是新问题。

1. 归一化后每种说法在聚类时只占一票，保留所有原始下标。
2. 对唯一表达计算 E5 向量和字符 TF-IDF。每对的向量余弦减去两项各自的相似度中位数均值，中位数限制在 0.85 到 0.88 之间，再加 0.10 倍的词法余弦。这个开发样本上的启发式分数用于减轻泛用词句与很多评论都相似的问题。
3. 每轮合并平均分最高且达到 0.028 的两个簇，单一表达不成簇。按簇内 E5 平均相似度选最多三条原文。未成簇的记录仍在原始输入中。
4. 可选的 Qwen 为代表原文拟题，不参与修改簇成员。名称超长或包含部分高风险表述时退回代表原文开头。审核人员仍需核对全部成员并决定是否拆分。每一组的 `indices` 都是相对原始输入从零起的下标，`expressions` 是唯一表达数。

## 在 Windows PowerShell 5.1 复跑

使用仓库的 Python 3.12 虚拟环境，先按 [README](../../README.md) 准备 E5 并启动本地 18766 端口的模型。下面是合成开发示例，不计入验收成绩。

~~~powershell
$python = ".\.venv\Scripts\python.exe"
$env:PYTHONPATH = "$PWD\src;$PWD"
$env:PYTHONUTF8 = "1"
$OutputEncoding = New-Object System.Text.UTF8Encoding($false)
& $python -m pytest -q tests/test_insights_meaning.py
@"
from feedback_lens.insights.local import generate
from feedback_lens.insights.meaning import inspect_reviews
from feedback_lens.insights.discovery import discover

comments = ["真是太贴心了，每隔一分钟就自动给我退出休息", "排版很漂亮，启动时却会黑屏", "过去总漏通知，目前已经能秒收了"]
for engine in (None, generate):
    for item in inspect_reviews(comments, [5, 4, 1], engine):
        print(item)
pool = ["错题本打开是空的", "我的错误答题记录不翼而飞", "做错的题都没存下来",
        "电量掉得太快了", "耗电惊人", "用两分钟就没电了",
        "导航栏挡住了底部的文字", "屏幕底部看不到文字", "文字被下方横条遮住",
        "哈哈哈", "出门忘带伞", "喜欢这款软件"]
for group in discover(pool, generate):
    print(group)
"@ | & $python -
~~~

正文每条最多 500 字，模型批次还受序列化后的字节预算限制。分句定位覆盖不超过 230 字且 2 至 12 个分句的正文。较长、多层转折或无标点混合意见需人工核对。主题挖掘一次最多 500 条，向量编码器最多 256 个 token，拟题时每条代表原文最多取前 100 字。长文本后半段的关键信息可能漏掉。域变化、批内上下文和短评歧义都可能影响结果。
