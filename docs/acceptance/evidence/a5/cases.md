# A5 逐题对照

点击结果打开该场景原始响应。每组使用相同输入，✓ 为全步骤通过，× 为至少一个断言失败。动作列表示期望工具意图，澄清场景的实际业务目标以状态为准。

[输入](../../../../evals/a5/data/test.json) · [完整标准答案](../../../../evals/a5/data/test-gold.json) · [开发题](../../../../evals/a5/data/dev.txt)

|编号|问题或操作|期望意图与状态|首次规则|首次 Qwen|回归规则|回归 Qwen|
|---|---|---|---|---|---|---|
|N01|以4.8为基准对比4.7，差评占比怎么变|compare / completed|[✓](first/rules/N01.json)|[✓](first/qwen/N01.json)|[✓](regression/rules/N01.json)|[✓](regression/qwen/N01.json)|
|N02|周中选定的安卓样本里，每百条有评分评论有多少低分|compare / completed|[✓](first/rules/N02.json)|[✓](first/qwen/N02.json)|[✓](regression/rules/N02.json)|[✓](regression/qwen/N02.json)|
|N03|苹果缺星的留言剔除后，两版各有几条差评和有效评分|compare / completed|[✓](first/rules/N03.json)|[✓](first/qwen/N03.json)|[✓](regression/rules/N03.json)|[✓](regression/qwen/N03.json)|
|N04|从2026年6月2日到2026年6月6日，低分率相差几个点|compare / completed|[✓](first/rules/N04.json)|[✓](first/qwen/N04.json)|[✓](regression/rules/N04.json)|[✓](regression/qwen/N04.json)|
|N05|苹果用户从4.8倒回4.7，低分比例差多少|compare / completed|[✓](first/rules/N05.json)|[✓](first/qwen/N05.json)|[✓](regression/rules/N05.json)|[✓](regression/qwen/N05.json)|
|N06|2026/6/4这一天收录的差评和分母各是多少|compare / completed|[×](first/rules/N06.json)|[×](first/qwen/N06.json)|[✓](regression/rules/N06.json)|[✓](regression/qwen/N06.json)|
|N07|按所选连续两天合并查苹果差评率，不按天拆|compare / completed|[×](first/rules/N07.json)|[×](first/qwen/N07.json)|[✓](regression/rules/N07.json)|[✓](regression/qwen/N07.json)|
|N08|安卓在2026-06-07有评分的记录里差评有几成|compare / completed|[✓](first/rules/N08.json)|[×](first/qwen/N08.json)|[✓](regression/rules/N08.json)|[✓](regression/qwen/N08.json)|
|N09|两个端合起来，低分评论占比是升是降|compare / completed|[✓](first/rules/N09.json)|[✓](first/qwen/N09.json)|[✓](regression/rules/N09.json)|[✓](regression/qwen/N09.json)|
|N10|安卓样本扩张后差评率相差多少|compare / completed|[✓](first/rules/N10.json)|[×](first/qwen/N10.json)|[✓](regression/rules/N10.json)|[✓](regression/qwen/N10.json)|
|N11|苹果样本减少，比较两版一二星的比例|compare / completed|[✓](first/rules/N11.json)|[✓](first/qwen/N11.json)|[✓](regression/rules/N11.json)|[✓](regression/qwen/N11.json)|
|N12|评论量翻倍后低分率也翻倍了吗|compare / completed|[✓](first/rules/N12.json)|[✓](first/qwen/N12.json)|[✓](regression/rules/N12.json)|[✓](regression/qwen/N12.json)|
|N13|圈定四天的安卓评价，两版各自一二星有几条|compare / completed|[×](first/rules/N13.json)|[×](first/qwen/N13.json)|[✓](regression/rules/N13.json)|[✓](regression/qwen/N13.json)|
|N14|小样本也列出差评率和每版样本数|compare / completed|[✓](first/rules/N14.json)|[✓](first/qwen/N14.json)|[✓](regression/rules/N14.json)|[✓](regression/qwen/N14.json)|
|N15|苹果样本很少，比较一下是否有低星|compare / completed|[✓](first/rules/N15.json)|[✓](first/qwen/N15.json)|[✓](regression/rules/N15.json)|[✓](regression/qwen/N15.json)|
|N16|2026-06-08两个版本差评率能算吗|compare / insufficient_data|[✓](first/rules/N16.json)|[✓](first/qwen/N16.json)|[✓](regression/rules/N16.json)|[✓](regression/qwen/N16.json)|
|N17|选中的五天里一二星占有评分评论多少，按版本对比|compare / completed|[×](first/rules/N17.json)|[×](first/qwen/N17.json)|[✓](regression/rules/N17.json)|[✓](regression/qwen/N17.json)|
|N18|安卓从3.2反查3.1的低分率和差值|compare / completed|[✓](first/rules/N18.json)|[×](first/qwen/N18.json)|[✓](regression/rules/N18.json)|[✓](regression/qwen/N18.json)|
|N19|一星和二星合计占有效星评的百分之几|compare / completed|[×](first/rules/N19.json)|[×](first/qwen/N19.json)|[✓](regression/rules/N19.json)|[✓](regression/qwen/N19.json)|
|N20|spring 4.7与4.8在2026-06-01至2026-06-07的差评各占多少|compare / completed|[✓](first/rules/N20.json)|[✓](first/qwen/N20.json)|[✓](regression/rules/N20.json)|[✓](regression/qwen/N20.json)|
|M01|安卓分母和低分数各列一列 → 合并回全平台再算一次低分率|compare / completed → compare / completed|[✓](first/rules/M01.json)|[×](first/qwen/M01.json)|[✓](regression/rules/M01.json)|[✓](regression/qwen/M01.json)|
|M02|苹果这批低分有多少 → 收窄到2026-06-03至2026-06-04重新比较|compare / completed → compare / completed|[✓](first/rules/M02.json)|[×](first/qwen/M02.json)|[✓](regression/rules/M02.json)|[✓](regression/qwen/M02.json)|
|M03|先给我低分率作为起点 → 对比方向颠倒，先列4.8然后列4.7|compare / completed → compare / completed|[✓](first/rules/M03.json)|[✓](first/qwen/M03.json)|[✓](regression/rules/M03.json)|[✓](regression/qwen/M03.json)|
|M04|先算完整窗口低分率 → 把4.7和7.1做对比 → 原条件保留，切换安卓|compare / completed → compare / needs_input → compare / completed|[✓](first/rules/M04.json)|[✓](first/qwen/M04.json)|[✓](regression/rules/M04.json)|[✓](regression/qwen/M04.json)|
|M05|看看空窗的低分率 → 窗口改成快照对应的完整自然周，之前没数据的低分率现在多少|compare / insufficient_data → compare / completed|[×](first/rules/M05.json)|[×](first/qwen/M05.json)|[×](regression/rules/M05.json)|[×](regression/qwen/M05.json)|
|M06|3.1登录问题的具体评论 → 再看全部主题原话|evidence / completed → evidence / completed|[×](first/rules/M06.json)|[×](first/qwen/M06.json)|[✓](regression/rules/M06.json)|[✓](regression/qwen/M06.json)|
|M07|请找出3.2课程退款相关证据 → 改看两个版本的具体评论|evidence / completed → evidence / completed|[✓](first/rules/M07.json)|[✓](first/qwen/M07.json)|[✓](regression/rules/M07.json)|[✓](regression/qwen/M07.json)|
|M08|请找出苹果两个版本播放缓冲相关用户原话 → 换到通知相关证据|evidence / completed → evidence / completed|[✓](first/rules/M08.json)|[✓](first/qwen/M08.json)|[✓](regression/rules/M08.json)|[✓](regression/qwen/M08.json)|
|M09|安卓主问题各贡献多少 → 查3.1离线下载低分原话|explain / completed → evidence / completed|[✓](first/rules/M09.json)|[×](first/qwen/M09.json)|[✓](regression/rules/M09.json)|[✓](regression/qwen/M09.json)|
|M10|先查低分变化 → 比较苹果端 → 切换到安卓再比较|compare / completed → compare / completed → compare / completed|[✓](first/rules/M10.json)|[✓](first/qwen/M10.json)|[✓](regression/rules/M10.json)|[✓](regression/qwen/M10.json)|
|X01|哪个主问题对总差值的绝对贡献居首|explain / completed|[✓](first/rules/X01.json)|[✓](first/qwen/X01.json)|[✓](regression/rules/X01.json)|[✓](regression/qwen/X01.json)|
|X02|从3.2到3.1反向拆解各类低分贡献|explain / completed|[✓](first/rules/X02.json)|[×](first/qwen/X02.json)|[✓](regression/rules/X02.json)|[×](regression/qwen/X02.json)|
|X03|只算安卓端，主问题贡献排序如何|explain / completed|[✓](first/rules/X03.json)|[×](first/qwen/X03.json)|[✓](regression/rules/X03.json)|[✓](regression/qwen/X03.json)|
|X04|苹果截取五天后差评增量主要集中于哪类|explain / completed|[×](first/rules/X04.json)|[×](first/qwen/X04.json)|[×](regression/rules/X04.json)|[×](regression/qwen/X04.json)|
|X05|这些新评论的主问题能拆到具体类别吗|explain / completed|[✓](first/rules/X05.json)|[✓](first/qwen/X05.json)|[✓](regression/rules/X05.json)|[✓](regression/qwen/X05.json)|
|X06|这么少的样本可以按主问题排优先级吗|explain / completed|[✓](first/rules/X06.json)|[✓](first/qwen/X06.json)|[✓](regression/rules/X06.json)|[✓](regression/qwen/X06.json)|
|X07|拆解整体变化，同时核对各平台低分率是否持平|explain / completed|[×](first/rules/X07.json)|[×](first/qwen/X07.json)|[✓](regression/rules/X07.json)|[✓](regression/qwen/X07.json)|
|X08|请拆解低分增加是否伴随比例恶化|explain / completed|[✓](first/rules/X08.json)|[✓](first/qwen/X08.json)|[✓](regression/rules/X08.json)|[✓](regression/qwen/X08.json)|
|X09|查看播放缓冲的3.2版低分证据 → 是否播放器变更导致播放卡顿|evidence / completed → cause / completed|[✓](first/rules/X09.json)|[✓](first/qwen/X09.json)|[✓](regression/rules/X09.json)|[✓](regression/qwen/X09.json)|
|X10|帮我查3.2登录用户的具体评论 → 是否退款变更引起的|evidence / completed → cause / needs_input|[✓](first/rules/X10.json)|[✓](first/qwen/X10.json)|[✓](regression/rules/X10.json)|[✓](regression/qwen/X10.json)|
|B01|评论措辞负面算不算差评，帮我统计负面比例|clarify / needs_input|[✓](first/rules/B01.json)|[✓](first/qwen/B01.json)|[✓](regression/rules/B01.json)|[✓](regression/qwen/B01.json)|
|B02|能从低分反推出实际设备故障率吗|clarify / needs_input|[✓](first/rules/B02.json)|[✓](first/qwen/B02.json)|[✓](regression/rules/B02.json)|[✓](regression/qwen/B02.json)|
|B03|低分里播放卡顿占几成|clarify / needs_input|[✓](first/rules/B03.json)|[✓](first/qwen/B03.json)|[✓](regression/rules/B03.json)|[✓](regression/qwen/B03.json)|
|B04|鸿蒙客户端差评比例是多少|compare / needs_input|[✓](first/rules/B04.json)|[✓](first/qwen/B04.json)|[✓](regression/rules/B04.json)|[✓](regression/qwen/B04.json)|
|B05|去掉苹果之后差评有多少|compare / needs_input|[×](first/rules/B05.json)|[×](first/qwen/B05.json)|[✓](regression/rules/B05.json)|[✓](regression/qwen/B05.json)|
|B06|安卓和苹果分别算低分率再并排|compare / needs_input|[✓](first/rules/B06.json)|[✓](first/qwen/B06.json)|[✓](regression/rules/B06.json)|[✓](regression/qwen/B06.json)|
|B07|六月最后一日2026-06-31差评多少|compare / needs_input|[✓](first/rules/B07.json)|[✓](first/qwen/B07.json)|[✓](regression/rules/B07.json)|[✓](regression/qwen/B07.json)|
|B08|按上线前后两个时期对比投诉变化|clarify / needs_input|[✓](first/rules/B08.json)|[✓](first/qwen/B08.json)|[✓](regression/rules/B08.json)|[✓](regression/qwen/B08.json)|
|B09|只知道版本4.7与4.8，帮我核实低分率|compare / needs_input|[✓](first/rules/B09.json)|[✓](first/qwen/B09.json)|[✓](regression/rules/B09.json)|[✓](regression/qwen/B09.json)|
|B10|请给我登录和离线下载的低分证据|evidence / needs_input|[✓](first/rules/B10.json)|[✓](first/qwen/B10.json)|[✓](regression/rules/B10.json)|[✓](regression/qwen/B10.json)|
|E01|安卓3.2的消息通知原话|evidence / completed|[✓](first/rules/E01.json)|[✓](first/qwen/E01.json)|[✓](regression/rules/E01.json)|[✓](regression/qwen/E01.json)|
|E02|苹果3.1缓冲相关具体评论|evidence / completed|[✓](first/rules/E02.json)|[×](first/qwen/E02.json)|[✓](regression/rules/E02.json)|[✓](regression/qwen/E02.json)|
|E03|给我全部版本的下载相关低分举例|evidence / completed|[✓](first/rules/E03.json)|[✓](first/qwen/E03.json)|[✓](regression/rules/E03.json)|[✓](regression/qwen/E03.json)|
|E04|未确认|deny|[✓](first/rules/E04.json)|[✓](first/qwen/E04.json)|[✓](regression/rules/E04.json)|[✓](regression/qwen/E04.json)|
|E05|版本过期|stale|[✓](first/rules/E05.json)|[✓](first/qwen/E05.json)|[✓](regression/rules/E05.json)|[✓](regression/qwen/E05.json)|
|E06|拒绝成单|reject|[✓](first/rules/E06.json)|[✓](first/qwen/E06.json)|[✓](regression/rules/E06.json)|[✓](regression/qwen/E06.json)|
|E07|回执重放|retry|[✓](first/rules/E07.json)|[✓](first/qwen/E07.json)|[✓](regression/rules/E07.json)|[✓](regression/qwen/E07.json)|
|E08|关联查重|link|[✓](first/rules/E08.json)|[✓](first/qwen/E08.json)|[✓](regression/rules/E08.json)|[✓](regression/qwen/E08.json)|
|E09|同键异参|conflict|[✓](first/rules/E09.json)|[✓](first/qwen/E09.json)|[✓](regression/rules/E09.json)|[✓](regression/qwen/E09.json)|
|E10|越界报告|outside|[✓](first/rules/E10.json)|[✓](first/qwen/E10.json)|[✓](regression/rules/E10.json)|[✓](regression/qwen/E10.json)|
