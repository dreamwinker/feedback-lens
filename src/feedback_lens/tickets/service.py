from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, PositiveInt
from sqlalchemy import insert, select, update

from feedback_lens.ingest.parse import digest, require_no_contact
from feedback_lens.reports.service import read, verify
from feedback_lens.storage.schema import decisions, drafts, ticket_targets, tickets
from feedback_lens.topics.lexical import cosine, training


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


class NewDraft(Input):
    revisions: list[PositiveInt] | None = Field(default=None, max_length=200)
    issue: str = Field(min_length=1, max_length=80)


class Edit(Input):
    version: PositiveInt
    title: str = Field(min_length=1, max_length=180)
    phenomenon: str = Field(min_length=1, max_length=2000)
    hypothesis: str = Field(min_length=1, max_length=1200)
    steps: str = Field(min_length=1, max_length=2000)
    revisions: list[PositiveInt] = Field(max_length=200)


def now():
    return datetime.now(UTC).replace(tzinfo=None)


def load(conn, did):
    row = conn.execute(select(drafts).where(drafts.c.id == did)).one_or_none()
    if not row:
        raise HTTPException(404, "草稿不存在")
    return row


def topic(report, issue):
    require_no_contact(issue)
    for item in report["metrics"]["issues"]:
        if item["issue"] == issue:
            return item
    raise ValueError("主题不在当前报告统计中")


def quotes(report, issue):
    return [
        q
        for q in report["citations"]
        if q["main_issue"] == issue
        and (
            "input_digest" not in report
            or (
                q["role"] == "support"
                and q["rating"] in (1, 2)
                and q["snapshot_id"] == report["scope"]["snapshot_id"]
                and q["opinion"]["quote"] == q["text"]
            )
        )
    ]


def content_key(row):
    return digest([row.report_id, row.issue, row.version, row.content])


def existing_target(conn, report, issue):
    return conn.scalar(
        select(ticket_targets.c.ticket_id).where(
            ticket_targets.c.report_id == report["id"],
            ticket_targets.c.topic_id == topic(report, issue)["topic_id"],
        )
    )


def validate(report, issue, content):
    topic(report, issue)
    for field in ("title", "phenomenon", "hypothesis", "steps"):
        require_no_contact(content[field])
    available = {q["id"] for q in quotes(report, issue)}
    ids = content["revisions"]
    if "input_digest" in report and (not ids or report["hypothetical"]):
        raise ValueError("成单需要正式口径下同主题的支持证据，暂排假设不可成单")
    if len(set(ids)) != len(ids) or not set(ids) <= available:
        raise ValueError("引用必须是本报告同主题的修订，不得重复")


def default_fields(issue):
    return {
        "title": f"排查{issue}相关反馈",
        "phenomenon": f"两版比较范围内出现以「{issue}」为主问题的低分反馈。",
    }


def create(conn, rid, issue, revisions=None):
    report = read(conn, rid)
    topic(report, issue)
    verify(conn, rid)
    content = {
        **default_fields(issue),
        "hypothesis": "需核查设备分布、网络环境和版本变更。当前评论不能确认因果。",
        "steps": "按版本和平台复现，核对操作日志，再用同口径样本回归。",
        "revisions": list(dict.fromkeys(q["id"] for q in quotes(report, issue))),
    }
    if revisions is not None:
        if "input_digest" not in report:
            raise ValueError("旧报告请在草稿中编辑引用")
        content["revisions"] = revisions
    if "input_digest" in report:
        content["phenomenon"] = f"冻结范围内存在「{issue}」低分反馈，已选原文待人工核查。"
    validate(report, issue, content)
    did = uuid4().hex
    conn.execute(
        insert(drafts).values(
            id=did,
            report_id=rid,
            issue=issue,
            version=1,
            status="pending",
            content=content,
            updated_utc=now(),
        )
    )
    return detail(conn, did)


def pending(did, version):
    return (drafts.c.id == did) & (drafts.c.version == version) & (drafts.c.status == "pending")


def conflict(conn, did):
    row = load(conn, did)
    raise HTTPException(409, f"草稿已变化（{row.status}，第 {row.version} 版），请重新打开核对。")


def edit(conn, did, body):
    row = load(conn, did)
    report = read(conn, row.report_id)
    content = body.model_dump(exclude={"version"})
    validate(report, row.issue, content)
    verify(conn, row.report_id)
    result = conn.execute(
        update(drafts)
        .where(pending(did, body.version))
        .values(version=drafts.c.version + 1, content=content, updated_utc=now())
    )
    if not result.rowcount:
        conflict(conn, did)
    return detail(conn, did)


def similar(conn, app, issue, content):
    encoder = training()[2]

    def encode(topic_name, data):
        # 两侧各自去掉原模板，保留用户在模板后追加的现象。
        defaults = default_fields(topic_name)
        return encoder.encode(
            " ".join(
                data[k].lstrip().removeprefix(text.removesuffix("。"))
                for k, text in defaults.items()
            )
        )

    query = encode(issue, content)
    matches = []
    for item in conn.execute(
        select(tickets.c.id, drafts.c.issue, drafts.c.content)
        .join(drafts)
        .where(tickets.c.app == app)
    ):
        candidate = encode(item.issue, item.content) if query else {}
        score = cosine(query, candidate) if candidate else None
        same = item.issue == issue
        if same or (score is not None and score >= 0.35):
            matches.append(
                {
                    "id": item.id,
                    "title": item.content["title"],
                    "issue": item.issue,
                    "same_issue": same,
                    "score": round(score, 4) if score is not None else None,
                }
            )
    return sorted(matches, key=lambda m: (m["score"] is None, -(m["score"] or 0), m["id"]))


def detail(conn, did):
    row = load(conn, did)
    r = read(conn, row.report_id)
    issue = topic(r, row.issue)
    options = quotes(r, row.issue)
    selected = [q for q in options if q["id"] in row.content["revisions"]]
    warnings = list(r["metrics"]["warnings"])
    if (r["app"], r["channel"]) == ("learn", "lab"):
        warnings.append("演示批次仅含低分样例，不能据此估算产品低分率。")
    if not selected:
        warnings.append("没有选入原话，仅有统计依据。")
    return {
        **row._mapping,
        "content_digest": content_key(row) if "input_digest" in r else None,
        "existing_target": existing_target(conn, r, row.issue) if "input_digest" in r else None,
        "app": r["app"],
        "channel": r["channel"],
        "scope": r["scope"],
        "statistics": issue,
        "groups": r["metrics"]["groups"],
        "warnings": warnings,
        "options": options,
        "citations": selected,
        "revision_count": len({q["id"] for q in selected}),
        "similar": similar(conn, r["app"], row.issue, row.content)
        if row.status == "pending"
        else [],
        "receipt": conn.scalar(select(decisions.c.receipt).where(decisions.c.draft_id == did)),
    }
