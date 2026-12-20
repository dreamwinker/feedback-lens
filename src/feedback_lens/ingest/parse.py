import csv
import hashlib
import io
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

SHANGHAI = ZoneInfo("Asia/Shanghai")
FIELDS = [
    "app",
    "channel",
    "external_id",
    "version",
    "posted_at",
    "platform",
    "rating",
    "language",
    "text",
]
REQUIRED = {"app", "channel", "external_id", "posted_at", "rating", "text"}
EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")
PHONE = re.compile(r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}(?!\d)")


def redact(text):
    return EMAIL.sub("[邮箱]", PHONE.sub("[手机]", text))


def require_no_contact(text):
    if redact(text) != text:
        raise ValueError("请删除联系方式（手机或邮箱），修改后再提交。")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def local_time(value):
    try:
        date = datetime.fromisoformat(value)
        if date.tzinfo:
            date = date.astimezone(SHANGHAI).replace(tzinfo=None)
        return date
    except (ValueError, OverflowError):
        raise ValueError("时间无效") from None


@dataclass
class Preview:
    app: str = ""
    channel: str = ""
    rows: dict = field(default_factory=dict)
    counts: Counter = field(
        default_factory=lambda: Counter(
            dict.fromkeys(["新增", "修订", "重复", "冲突", "隔离", "疑似重复"], 0)
        )
    )
    notes: list = field(default_factory=list)
    samples: list = field(default_factory=list)
    head: int | None = None
    replay: int | None = None
    batch_hash: str = ""
    token: str = ""

    def note(self, line, kind, reason):
        self.counts[kind] += 1
        self.notes.append({"line": line, "kind": kind, "reason": reason})

    non_utc: bool = False
    imprecise: bool = False
    valid_count: int = 0

    @property
    def status(self):
        if self.rows:
            return "write"
        if self.replay:
            return "replay"
        if self.valid_count:
            return "unchanged"
        return "empty"

    def public(self):
        messages = {
            "write": "确认后仅写入新增和修订行",
            "replay": f"整批已导入，确认将打开原快照 #{self.replay}",
            "unchanged": f"有效行与当前数据一致，未新增。确认将打开快照 #{self.head}",
            "empty": "无有效行，请按下方原因修正文件并重新预览",
        }
        return {
            "app": self.app,
            "channel": self.channel,
            "counts": dict(self.counts),
            "notes": self.notes,
            "samples": self.samples,
            "token": self.token,
            "replay": self.replay,
            "can_confirm": self.status != "empty",
            "status": self.status,
            "message": messages[self.status],
        }


def clean(row):
    if (
        any(len(v) > 80 for k, v in row.items() if k not in ("text", "external_id"))
        or len(row["external_id"]) > 120
    ):
        raise ValueError("字段过长")
    if not row["text"]:
        raise ValueError("空文本")
    if row["rating"] not in ("", "1", "2", "3", "4", "5"):
        raise ValueError("评分必须是 1–5 星或留空")
    if not row["app"] or not row["channel"]:
        raise ValueError("缺应用或渠道")
    if any(redact(v) != v for k, v in row.items() if k != "text"):
        raise ValueError("元数据含手机号或邮箱，请先匿名化")
    row["rating"] = int(row["rating"]) if row["rating"] else None
    row["posted_at"] = local_time(row["posted_at"])
    for key in ("platform", "version", "language"):
        row[key] = row[key] or None
    row["fingerprint"] = digest(row)
    row["text"] = redact(row["text"])
    return row


def parse(content: bytes, mapping=None):
    if len(content) > 2_000_000 or b"\x00" in content:
        raise ValueError("仅接受 2 MB 内的 UTF-8 CSV")
    mapping = mapping or {}
    reader = csv.reader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    header = [s.strip() for s in next(reader, [])]
    if not header or len(set(header)) != len(header):
        raise ValueError("缺少表头或存在重复列")
    columns = {k: mapping.get(k, k) for k in FIELDS}
    if any(columns[k] not in header for k in REQUIRED | mapping.keys()):
        raise ValueError("必填列或指定的源列不存在，请检查字段映射")
    used = [v for v in columns.values() if v in header]
    if len(set(used)) != len(used):
        raise ValueError("同一列不能重复映射")
    p = Preview()
    groups = defaultdict(list)
    for line, values in enumerate(reader, 2):
        if line > 10001:
            raise ValueError("单批最多 10000 行")
        if len(values) != len(header):
            p.note(line, "隔离", "列数不符")
            continue
        raw = dict(zip(header, values))
        row = {k: raw.get(col, "").strip() for k, col in columns.items()}
        if not row["external_id"]:
            p.note(line, "疑似重复", "缺外部 ID，需人工确认后补齐")
            continue
        try:
            if not re.search(r"[T ]\d\d:\d\d", row["posted_at"]):
                p.imprecise = True
            if not re.search(r"(Z|[+]00:?00)$", row["posted_at"]):
                p.non_utc = True
            row = clean(row)
        except ValueError as e:
            p.note(line, "隔离", str(e))
            continue
        app, channel = row.pop("app"), row.pop("channel")
        if p.app and (p.app, p.channel) != (app, channel):
            raise ValueError("请按应用和渠道分批上传")
        p.app, p.channel = app, channel
        groups[row["external_id"]].append((line, row))
    for key, group in groups.items():
        if len({r["fingerprint"] for _, r in group}) > 1:
            for line, _ in group:
                p.note(line, "冲突", "同批 ID 对应多份内容，整组不写入")
            continue
        for line, _ in group[1:]:
            p.note(line, "重复", "批内重复")
        line, row = group[0]
        p.rows[key] = (line, row)
        if len(p.samples) < 3:
            p.samples.append(
                {
                    "line": line,
                    "text": row["text"][:100],
                    "version": row["version"],
                    "rating": row["rating"],
                }
            )
        for k, reason in [
            ("rating", "无评分，排除分母"),
            ("version", "未知版本，不比较"),
            ("platform", "无平台，仅可在全量查看"),
        ]:
            if row[k] is None:
                p.notes.append({"line": line, "kind": "提示", "reason": reason})
    p.valid_count = len(p.rows)
    p.batch_hash = digest({key: row["fingerprint"] for key, (_, row) in p.rows.items()})
    return p
