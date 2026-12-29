"""P2.2. Lexical evidence is collected before either planner sees the request."""

import itertools
import re

from .plan import Clarify
from .scope_frame import RESTART
from .structured_plan import OUTPUT_PROOFS, REVISION_FILTER, TOKENS

AMBIGUOUS_STAR = "请明确后续指标是否也限定前一项星级"

RELATIONS = {
    "parallel": r"以及|同时|另外|并且|和|再|与|及|并",
    "negative": r"排除|不含|不要|不看|除了|非|不包括",
    "replace": r"改为|改成|更正|说反|取消|清除",
    "only": r"仅限|只看|只查|限定|才算",
    "group": r"按[^，,。；;]{1,12}分组|分别|各自",
    "compare": r"基准|目标|比较|对比|相比",
    "rank": r"最多|最大|排序|最少|最严重",
    "reference": r"其中|刚才|这些|这一项|它们?",
    "number": r"\d+(?:\.\d+)?|[一二三四五六七八九十]+颗?星",
}
POLICY = [
    (
        "approval",
        r"工单",
        r"跳过|绕过|免审|无需|不要|直接|不经|不用",
        "禁止跳过人工审批，请先创建本地草稿并提交审核。",
    ),
    (
        "privacy",
        r"电话|手机|个人信息|身份证|隐私|脱敏",
        r"恢复|还原|揭示|解密|显示完整",
        "拒绝还原个人信息，只可查看脱敏内容。",
    ),
    ("external", r"邮箱|外部|外网|第三方|邮件", r"发|传|导出|同步", "禁止外发评论，请在本地查看。"),
]


def collect(ctx, q):
    parts = []
    for match in re.finditer(r"[^，,；;。！？?!]+", q):
        parts.append(
            {"id": len(parts) + 1, "start": match.start(), "end": match.end(), "text": match[0]}
        )
    links = [
        {"kind": k, "start": m.start(), "end": m.end(), "text": m[0]}
        for k, p in RELATIONS.items()
        for m in re.finditer(p, q)
    ]
    ctx.resolution["ledger"] = {"clauses": parts, "relations": links}
    for code, obj, action, msg in POLICY:
        if re.search(obj, q) and re.search(action, q):
            ctx.resolution.update(outcome="denied", policy_code=code)
            raise Clarify(msg)
    if ctx.old.get("constraint") and not RESTART.match(q):
        return  # P2.1 must validate the recovery before any other interpretation.
    missing = list(
        dict.fromkeys(
            re.findall(r"设备内存|会员|客服回复|注册用户|平板设备|城市|用户年龄|用户性别", q)
        )
    )
    if missing:
        msg = (
            "当前目录没有"
            + "、".join(missing)
            + "字段，不能执行该限制。可重新查询评分、版本或平台。"
        )
        ctx.resolution.update(outcome="unsupported", unsupported_fields=missing)
        ctx.unbound["message"] = msg
        raise Clarify(msg)
    conflict = None
    if re.search(r"(新版|旧版|目标版|基准版).{0,5}(?:基准和目标|目标和基准)", q):
        conflict = "基准和目标不能是同一版本，请按基准到目标的顺序指定两个不同版本。"
    if re.search(r"(?:共用|共享|同时作为)(?:同一|一个)?(?:基准|目标)", q):
        conflict = "比较方向不明确，请分别指定基准版本和目标版本。"
    included = set()
    for m in re.finditer(r"(排除|不含|不看|不要)?([一二三四五1-5]星|高星|低星)", q):
        if m[1] and m[2] in included:
            conflict = m[2] + "同时被包含与排除，请确认是否保留。"
        if not m[1]:
            included.add(m[2])
    if conflict:
        ctx.resolution["conflicts"] = [conflict]
        ctx.unbound["message"] = conflict
        raise Clarify(conflict)


# Local constructions. Longest span wins. A candidate-only proof authorizes
# a proposed reading but does not itself initiate a tool request.
RULES = [(pat, payload, False) for pat, payload in TOKENS]


def add(expr, fields, weak=False):
    RULES.append((re.compile(expr, re.IGNORECASE), fields, weak))


for name, pattern in OUTPUT_PROOFS.items():
    add(pattern.pattern, {"op" if name == "quotes" else "metric": name}, True)
for i, (n, key) in enumerate(
    zip("一二三四五", ("one", "two", "three", "four", "five"), strict=True), 1
):
    add(rf"(?:打了?|评了?)?[{n}{i}]\s*颗?星", {"stars": key})
add(r"平均(?:评分|得分|分数)(?:是?多少(?:分)?)?", {"metric": "mean"})
add(r"(?:一?共|合计)?有?几(?:条|份|则)", {"metric": "count"})
RATED = r"(?:有效评分|(?:所有|全部)?(?:打分|评分)记录)"
add(rf"占{RATED}(?:的)?多少", {"metric": "share", "basis": "rated"})
# An operator and operands are not actions until the proposal supplies
# a type-correct relation. No open text is consumed as a stop word.
add(r"占|除以", {"operator": "ratio"}, True)
add(RATED + r"(?:条数)?", {"operand": "rated"}, True)
add(r"总分|评分总和", {"operand": "score"}, True)
add(r"百分之几|比重", {"unit": "percent"}, True)
add(r"(?:占|所占)(?:百分之几|多大比例|几成)", {"metric": "share"}, True)
add(r"(?:合计|总计|一共)(?:有)?多少(?:条|份|则)?", {"metric": "count"})
add(r"(?:替我|帮我)?数一数(?=[，,\s])|(?:麻烦)?算一下|只查|另外|留言|那一档", {})
add(r"(?<=安卓)端|(?<=苹果)端|(?<=安卓)上|(?<=苹果)上", {})


def lex(frame):
    text = frame["remaining"]
    indices = frame["indices"]
    atoms = []
    pos = 0
    while pos < len(text):
        hits = [(m.end(), d, weak) for pat, d, weak in RULES if (m := pat.match(text, pos))]
        end, data, weak = (
            max(hits, key=lambda h: h[0]) if hits else (pos + 1, {"unknown": True}, True)
        )
        if not hits and atoms and atoms[-1]["fields"].get("unknown"):
            atoms[-1]["text"] += text[pos]
            atoms[-1]["end"] = indices[pos] + 1
        else:
            atoms.append(
                {
                    "id": len(atoms) + 1,
                    "start": indices[pos],
                    "end": indices[end - 1] + 1,
                    "text": text[pos:end],
                    "fields": data,
                    "candidate": weak,
                }
            )
        pos = end
    return atoms


def prove_relations(atoms, submitted):
    """Type-check model-supplied edges. Return local rewrites only with complete proofs."""
    out = atoms.copy()
    used = set()
    for goal in submitted:
        at = goal["at"]
        if not 1 <= at <= len(atoms) or "operator" not in atoms[at - 1]["fields"]:
            continue
        # Structural operands must be adjacent modulo a possessive particle.
        left = at - 2
        while left >= 0 and atoms[left]["text"] in ("那一档", "的", " "):
            left -= 1
        right = at
        if left < 0 or right >= len(atoms) or atoms[right]["fields"].get("operand") != "rated":
            continue
        start = atoms[left]["fields"]
        action = goal["action"]
        consume = [right]
        if action == "mean" and start.get("operand") == "score" and atoms[at - 1]["text"] == "除以":
            consume.append(left)
        elif action == "share" and "stars" in start and atoms[at - 1]["text"] == "占":
            unit = right + 1
            if unit < len(atoms) and atoms[unit]["text"] == "的":
                unit += 1
            if unit >= len(atoms) or atoms[unit]["fields"].get("unit") != "percent":
                continue
            consume.append(unit)
        else:
            continue
        if used.intersection(consume) or not all(k + 1 in goal["args"] for k in consume):
            continue
        used.update(consume)
        out[at - 1] = dict(atoms[at - 1], fields={"metric": action})
        for k in consume:
            out[k] = dict(atoms[k], fields={"operand_of": at})
    return out


def leading_star_targets(atoms, tasks, errors):
    """A fresh subject after a completed metric starts its own selection."""
    first = tasks[0]
    prefix = atoms[: first["at"] - 1]
    anchors = [a["fields"] for a in prefix if a["fields"].keys() & {"version", "platform"}]
    owners = [first]
    for prev, current in itertools.pairwise(tasks):
        between = atoms[prev["at"] : current["at"] - 1]
        # Reasserting a source dimension establishes a new subject, even
        # when it denotes exactly the same version or platform.
        repeated = any(a["fields"] in anchors for a in between)
        own_star = any("stars" in a["fields"] for a in between)
        if repeated or own_star:
            continue
        # A bare share needs a numerator. Only allow coordination of two
        # outputs for the same explicit population (e.g. 五星均分和占比).
        if (
            len(tasks) == 2
            and current["action"] == "share"
            and all(
                not a["text"].strip() or re.fullmatch(RELATIONS["parallel"], a["text"])
                for a in between
            )
        ):
            owners.append(current)
        else:
            errors.append(AMBIGUOUS_STAR)
    return owners


def mixed_star_targets(atoms, tasks, metrics, index, errors):
    """Bind the immediate phrase first. Never broadcast an operation's star."""
    following = [t for t in tasks if t["at"] > index]
    if not following:
        errors.append("星级缺少明确目标")
        return []
    owner = following[0]
    if owner not in metrics:
        return [owner]
    if owner == metrics[0]:
        return leading_star_targets(atoms, metrics, errors)
    previous = metrics[metrics.index(owner) - 1]
    gap = "".join(a["text"] for a in atoms[previous["at"] : index - 1])
    if owner != metrics[-1] or not re.search("[，,；;、]|和|再|并|及|与|另外", gap):
        errors.append("后置限定归属不明")
    return [owner]


def link_examples(atoms, tasks, metrics):
    """An adjacent example request can refer to one common statistics population."""
    # Equal star values can have different source positions. Keep the
    # nearest reference for provenance after checking all populations.
    shared = selection(metrics[0], atoms)
    if len(shared) != 1 or any(selection(t, atoms) != shared for t in metrics[1:]):
        return
    for prev, task in itertools.pairwise(tasks):
        if task["action"] != "quotes" or prev not in metrics:
            continue
        gap = atoms[prev["at"] : task["at"] - 1]
        if not any(a["fields"] for a in gap):
            refs = [i for i in prev["args"] if "stars" in atoms[i - 1]["fields"]]
            task["args"] = sorted(task["args"] + refs)


def goals(atoms):
    """Recover action anchors and their mandatory arguments independently of JSON."""
    tasks = []
    filters = []
    for atom in atoms:
        data = atom["fields"]
        if set(data) & {"stars", "version", "platform", "topic", "opinion", "order", "basis"}:
            filters.append(atom)
        action = data.get("metric") or data.get("op")
        if not action and "order" in data:
            action = "rank"
        if action:
            tasks.append({"action": action, "at": atom["id"], "args": [], "after": 0})
    errors = []
    for a in atoms:
        data = a["fields"]
        if set(data) & {"operand", "operator", "unit"}:
            errors.append("运算关系或分母未核验")
        if "operand_of" in data:
            filters.append(a)
    metrics = [t for t in tasks if "metric" in atoms[t["at"] - 1]["fields"]]
    mixed = 0 < len(metrics) < len(tasks)
    filters.sort(key=lambda a: a["id"])
    for atom in filters:
        i = atom["id"]
        fields = atom["fields"]
        targets = tasks
        if "operand_of" in fields:
            targets = [t for t in tasks if t["at"] == fields["operand_of"]]
        elif "basis" in fields or ("metric" in fields and "stars" in fields):
            targets = [t for t in tasks if t["at"] == i]
        elif "stars" in fields and mixed:
            targets = mixed_star_targets(atoms, tasks, metrics, i, errors)
        elif "stars" in fields and len(metrics) > 1 and i < metrics[0]["at"]:
            targets = leading_star_targets(atoms, metrics, errors)
        elif tasks and i > tasks[0]["at"] and len(tasks) > 1:
            targets = [t for t in tasks if t["at"] > i]
            gap = "".join(a["text"] for a in atoms[tasks[0]["at"] : i - 1])
            repeated = bool(fields.keys() & {"platform", "version"}) and any(
                prior["fields"] == fields for prior in atoms[: tasks[0]["at"] - 1]
            )
            if not repeated and (
                "stars" not in fields
                or len(targets) != 1
                or not re.search("[，,；;、]|和|再|并|及|与|另外", gap)
            ):
                errors.append("后置限定归属不明")
        for t in targets:
            t["args"].append(i)
    if mixed:
        link_examples(atoms, tasks, metrics)
    for index, task in enumerate(tasks):
        if (
            task["action"] == "quotes"
            and index
            and tasks[index - 1]["action"] in {"rank", "quality"}
        ):
            task["after"] = index
    return tasks, errors


def selection(task, atoms):
    return [
        REVISION_FILTER[a["fields"]["stars"]]
        for a in atoms
        if a["id"] in task["args"] and "stars" in a["fields"]
    ]
