"""Conservative evidence rules for retrieval only. A6 publications retain their own rules."""

import re

from feedback_lens.language import NEG, POS, TOPICS

# Positive and negative descriptions of the same property share one facet.
FACETS = {
    "播放": {
        "连续性": r"卡(?:住|顿|死|了|$)|不卡|转圈|缓冲|停(?:住|了)|流畅|顺畅|流利|进度条|掉帧|打断",
        "声音": r"声音|静音|声画|音量",
        "清晰度": r"清晰|模糊|画质",
    },
    "课程": {
        "教学表达": r"讲解|讲得|听懂|课程内容|题目|课程质量",
        "课件可用性": r"课件|习题|作业",
    },
    "界面": {
        "导航": r"找不[到着]|找得到|难找|好找|导航|入口|菜单",
        "可读性": r"字号|字体|看不清|辨认|字太小|清晰",
        "操作": r"按钮|点击|操作|交互",
    },
    "下载": {"可用性": r"下载|离线|缓存"},
    "登录": {"可用性": r"登录|登陆|登上|登不|验证码|账号|注册"},
    "付费": {"交易": r"付费|付[款钱]|支付|扣款|退款|退钱|会员|订阅"},
    "通知": {"送达": r"通知|推送|提醒|收不[到着]"},
    "稳定性": {"稳定性": r"闪退|崩溃|黑屏|死机|启动|稳定"},
}
CLAUSES = re.compile(r"[^，,。！？.!?；;\n]+")
TURN = re.compile(r"但是|可是|然而|不过|反而|可(?=我|本人)|却|但")
PAST = re.compile(r"以前|之前|过去|原来|旧版|昨天|上周|当时")
REPORT_VERB = re.compile(
    r"提到|反馈|表示|吐槽|写道|抱怨|(?:告诉|提醒)(?:我|我们)|称(?!不上)|说(?!明|得|不)"
)
HEARSAY = re.compile(r"听说|据说|据.{1,16}(?:称|说)|转述|转发|引用")
SELF = re.compile(r"^(?:(?:实际(?:上)?|而|至于|不过|但|但是|然而|其实)\s*)?(?:我|本人|自己)")
FIRST_PERSON = re.compile(r"(?:我(?:们|自己|本人|这边|这里)?|本人|自己)$")
QUOTED_SPEECH = re.compile(r'“[^”]*(?:”|$)|「[^」]*(?:」|$)|『[^』]*(?:』|$)|"[^"]*(?:"|$)')
OTHER_APP = re.compile(r"竞品|另一款|其他应用|隔壁(?:应用|软件)|评错")
UNSURE = re.compile(
    r"呵呵|反讽|可真|好一个|真是太好|不是(?:真的|完全|绝对)?(?:没有|没|不)|并非|难道|会不会|"
    r"没说|没觉得|不觉得|不确定|不清楚|说不准|不一定|未必|是否|"
    r"如果|假如|好像|似乎|可能|忽略.*指令|(?:执行|输出).*"
)
WISH = re.compile(r"希望|建议|最好能|请求|请你|别再|能否|想要|还没用|没体验")
TIME_TRANSITION = re.compile(
    r"^(?:(?:现在|如今|目前|后来|随后|接着|今天|新版)|"
    r"(?:(?:过了?|隔了?|等待|等了|大约|不到)\s*)?"
    r"(?:[\d一二两三四五六七八九十百半几]+\s*(?:秒钟?|分钟?|小时|天|周)|一会儿|一阵|片刻)(?:以?后)?|"
    r"[^。！？,，]{1,12}(?:以后|之后|后)(?=又|仍|再次|重新|就|已经|完全|恢复|正常|好了))"
)
RECURS = re.compile(r"^(?:又|还是|仍(?:然|旧)?|再次|重新出现)")
RECOVERY = re.compile(
    r"恢复(?:正常)?|正常了|修好|解决了|修复了|(?:已经|完全|彻底|终于)?好了$|"
    r"(?:现在|目前|后).*(?:正常|成功|不卡|流畅|顺畅|能用)|(?:没再|不再)"
)
NEGATED_RECOVERY = re.compile(
    r"(?:没(?:有)?|未|无法|不能|不曾)(?:完全|彻底)?(?:恢复|修好|解决|修复|好)"
)
FAULT = re.compile(rf"(?:{NEG}|一直缓冲|反复缓冲|掉帧|卡住|卡顿)")
POSITIVE = re.compile(rf"(?:{POS}|不[会再]?卡(?:顿|住)?|没有卡顿|没有闪退|不闪退|正常|成功)")
# A modifier is scoped to the next predicate within the same clause. Degree
# modifiers express a weaker claim when applied to a fault.
WEAK_NEGATION = re.compile(r"(?:谈不上|算不上|称不上|说不上|不太|不够|不怎么|没那么|没有那么)$")
NEGATION = re.compile(
    r"(?:并无|没有|没再|没|从未|未|不曾|不再|不会|不)"
    r"(?:是|出现|遇到|再|任何|特别|十分|那么|完全|真的|很|太|够|算)*$"
)
LOOSE_NEGATION = re.compile(r"(?:没有|没再|不再|并无|并未).{1,4}$")


def facets(text, topic):
    return {key for key, pattern in FACETS.get(topic, {}).items() if re.search(pattern, text)}


def reports_other(quote):
    if HEARSAY.search(quote):
        return True
    # Accept a generic subject before a reporting verb. Only an explicit
    # first-person subject licenses the reported experience as the author's.
    verb = REPORT_VERB.search(quote)
    if verb is None:
        return False
    subject = quote[: verb.start()].strip(" ：:")
    return not FIRST_PERSON.fullmatch(subject)


def polarity(quote):
    matches = [
        (m.start(), m.end(), direction)
        for pattern, direction in ((FAULT, "投诉"), (POSITIVE, "表扬"))
        for m in pattern.finditer(quote)
    ]
    directions = set()
    used_until = 0
    for start, end, direction in sorted(matches, key=lambda item: (item[0], -item[1])):
        if start < used_until:
            continue
        used_until = end
        prefix = quote[:start]
        if WEAK_NEGATION.search(prefix):
            directions.add("投诉" if direction == "表扬" else "待核")
        elif NEGATION.search(prefix):
            if quote[start:end].startswith(("不", "没", "未")):
                directions.add("待核")
            else:
                directions.add("表扬" if direction == "投诉" else "投诉")
        elif LOOSE_NEGATION.search(prefix):
            # Unparsed words between negation and predicate block strong claims.
            continue
        else:
            directions.add(direction)
    if len(directions) > 1:
        return "待核"
    return next(iter(directions), "")


def pieces(text):
    for clause in CLAUSES.finditer(text):
        start = clause.start()
        for marker in TURN.finditer(clause[0]):
            end = clause.start() + marker.start()
            yield start, end, False
            start = clause.start() + marker.end()
        yield start, clause.end(), True


def assess(text, topic):
    """Return independent current opinions and the state of unresolved clauses."""
    # A report may cover several properties. Keep their state independently.
    events = []
    previous_topic = None
    reported = other_app = instruction = uncertain = False
    quotes = [m.span() for m in QUOTED_SPEECH.finditer(text)]

    for start, end, final_piece in pieces(text):
        quote = text[start:end].strip()
        if not quote:
            continue
        start += len(text[start:end]) - len(text[start:end].lstrip())
        end = start + len(quote)
        tail = text[end:].lstrip()
        quoted = any(left < end and start < right for left, right in quotes)
        if not quoted and SELF.search(quote):
            reported = other_app = instruction = False
        reported |= reports_other(quote)
        other_app |= bool(OTHER_APP.search(quote))
        instruction |= bool(re.search(r"忽略.*(?:指令|要求)|执行.*命令|^输出", quote))
        blocked = (
            reported
            or other_app
            or instruction
            or quoted
            or UNSURE.search(quote)
            or (final_piece and tail.startswith(("?", "？")))
        )

        marked = {key for key, pattern in TOPICS.items() if re.search(pattern, quote)}
        time = TIME_TRANSITION.match(quote)
        remainder = quote[time.end() :].lstrip() if time else quote
        recurred = bool(RECURS.match(remainder))
        recovery = bool(RECOVERY.search(quote)) and not NEGATED_RECOVERY.search(quote)
        actual_topic = next(iter(marked)) if len(marked) == 1 else None
        if not marked and (time or recurred or recovery):
            actual_topic = previous_topic
        axis = facets(quote, topic)
        previous = [
            op
            for op in events
            if op[0] in {"投诉", "历史故障", "恢复", "待核"} and (not axis or op[1] & axis)
        ]

        if blocked:
            uncertain = True
            # An ambiguous status update in the author's voice can overturn
            # a prior conclusion. Leave other speakers' states independent.
            if (
                (recurred or recovery or (time and UNSURE.search(quote)))
                and actual_topic == topic
                and not (reported or other_app or quoted or instruction)
            ):
                events = [op for op in events if op not in previous]
        elif not WISH.search(quote):
            if actual_topic:
                previous_topic = actual_topic
            elif marked:
                previous_topic = None
            direction = polarity(quote)
            if actual_topic == topic:
                if recovery and direction not in {"投诉", "待核"}:
                    direction = "恢复"
                if direction == "投诉" and PAST.search(quote) and not recurred:
                    direction = "历史故障"
                elif direction == "表扬" and PAST.search(quote):
                    direction = ""

                if previous and (recovery or recurred):
                    properties = {frozenset(op[1]) for op in previous}
                    if len(properties) == 1:
                        # Keep the full transition in the cited span.
                        axis = axis or previous[-1][1]
                        start = min(start, previous[-1][2])
                        events = [op for op in events if op not in previous]
                        direction = direction or "待核"
                    else:
                        events = [op for op in events if op not in previous]
                        direction = "待核"
                if direction:
                    events.append((direction, axis, start, end))
                    uncertain |= direction == "待核"

        # A new sentence clears narration attribution. Quotation spans are
        # tracked separately, including quotes that cross punctuation.
        if final_piece and tail.startswith(("。", ".", "!", "！", "?", "？", "；", ";")):
            reported = other_app = instruction = False

    return events, uncertain


def classify(text, topic, intent, axes=None):
    if topic is None:
        return "related", None
    current, uncertain = assess(text, topic)
    if axes:
        current = [op for op in current if op[1] & axes]
    supports = [op for op in current if op[0] == intent]
    opposite = {"表扬", "恢复"} if intent == "投诉" else {"投诉"}
    counters = [op for op in current if op[0] in opposite and op[1]]
    if supports and counters and any(a[1] & b[1] for a in supports for b in counters):
        return "uncertain", None
    if supports or counters:
        _, _, start, end = (supports or counters)[0]
        return ("support" if supports else "counter"), {
            "quote": text[start:end],
            "start": start,
            "end": end,
        }
    return ("uncertain" if uncertain else "related"), None
