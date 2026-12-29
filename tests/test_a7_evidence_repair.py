import json
import os
from pathlib import Path
from re import sub

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from feedback_lens.api import create_app
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.schema import items


@pytest.fixture
def search(engine, request):
    def execute(texts, query, intent, *, platform="Android", topic="播放", mode="tfidf"):
        head = "app,channel,external_id,version,posted_at,platform,rating,language,text"
        rows = [
            f"a,b,r{i},3.2,2026-11-06T11:00:00,{side},5,zh,{text}"
            for i, (side, text) in enumerate(texts)
        ]
        sid = confirm(engine, "\n".join([head, *rows]).encode())
        client = TestClient(create_app(engine))
        response = client.post(
            "/analysis/evidence/search",
            json={
                "scope": {
                    "snapshot_id": sid,
                    "mode": "single",
                    "versions": ["3.2"],
                    "platform": platform,
                    "stars": [5],
                },
                "mode": mode,
                "topic": topic,
                "intent": intent,
                "query": query,
            },
        )
        assert response.status_code == 200, response.text
        data = response.json()
        if target := os.getenv("A71_REPAIR_RESPONSES"):
            filename = sub(r"[^A-Za-z0-9_\[\]-]", "_", request.node.name)
            path = Path(target) / f"{filename[:140]}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf8")
        for bucket in data["evidence"].values():
            for e in bucket:
                assert e["platform"] == platform and e["version"] == "3.2" and e["rating"] == 5
                if span := e["span"]:
                    assert e["text"][span["start"] : span["end"]] == span["quote"]
        return data

    return execute


@pytest.mark.parametrize(
    ("name", "text", "query", "intent"),
    [
        ("negation", "视频播放不太流畅。", "视频播放流畅", "表扬"),
        ("attribution", "网友说视频播放卡住。", "视频播放卡住", "投诉"),
        ("recovery", "视频播放卡住，重启后完全正常了。", "视频播放卡住", "投诉"),
    ],
    ids=["negation", "attribution", "recovery"],
)
def test_r1_direction(search, name, text, query, intent):
    data = search([("Android", text)], query, intent)
    assert not data["evidence"]["support"], name


@pytest.mark.parametrize(
    ("query", "intent", "support", "counter"),
    [
        ("视频卡住", "投诉", "视频卡住。", "播放很流畅。"),
        ("视频卡住", "表扬", "播放很流畅。", "视频卡住。"),
    ],
    ids=["complaint", "praise"],
)
def test_r2_independent_counter(search, query, intent, support, counter):
    data = search(
        [
            ("Android", "视频卡住。"),
            ("Android", "播放很流畅。"),
            ("Android", "播放时声音很清晰。"),
            ("iOS", "视频播放十分流畅。"),
        ],
        query,
        intent,
    )
    assert data["count"] == 3
    assert [e["text"] for e in data["evidence"]["counter"]] == [counter]
    # A positive request may use the opposite experience as its lexical query.
    if intent == "投诉":
        assert [e["text"] for e in data["evidence"]["support"]] == [support]


def test_r3_normalized_members(search):
    texts = ["视频播放卡住。"] * 3 + [
        "视频播放卡住！",
        "视频播放卡住",
        "视频播放三秒卡住。",
        "视频播放两秒卡住。",
        "视频播放不卡住。",
        "视频播放卡住？",
    ]
    data = search([("Android", t) for t in texts] + [("iOS", texts[0])], "视频播放卡住", "投诉")
    assert data["count"] == len(texts)
    evidence = data["evidence"]["support"]
    groups = [e for e in evidence if e["text"] in texts[:5]]
    assert len(groups) == 1 and groups[0]["frequency"] == 5
    assert len(set(groups[0]["member_ids"])) == 5
    assert {"视频播放三秒卡住。", "视频播放两秒卡住。"} <= {e["text"] for e in evidence}
    assert not set(texts[-2:]).intersection(e["text"] for e in evidence)


@pytest.mark.parametrize(
    ("text", "query", "intent", "expected"),
    [
        ("视频播放不是很顺畅。", "播放顺畅", "表扬", "counter"),
        ("视频播放不够顺畅。", "播放顺畅", "投诉", "support"),
        ("我这边播放很顺畅。", "播放顺畅", "表扬", "support"),
        ("用户说视频播放卡顿，但我这里播放很流畅。", "播放流畅", "表扬", "support"),
        ("别人反馈播放流畅，可我这边视频卡住。", "视频卡住", "投诉", "support"),
        ("视频播放卡顿。重新打开后播放顺畅。", "播放卡顿", "投诉", "counter"),
        ("昨天播放卡住，今天视频仍然卡顿。", "播放卡顿", "投诉", "support"),
        ("视频播放卡住，但下载恢复了。", "视频卡住", "投诉", "support"),
        ("另一款视频播放卡住，不过我用这个播放流畅。", "播放流畅", "表扬", "support"),
        ("视频播放卡住，重启后并未恢复。", "视频播放卡住", "投诉", "support"),
        ("视频播放卡住，重启后正常了，但又卡住了。", "视频播放卡住", "投诉", "support"),
        ("播放卡顿。恢复后顺畅。但后来又卡顿。", "播放卡顿", "表扬", "counter"),
    ],
)
def test_r1_positive_and_negative_variations(search, text, query, intent, expected):
    data = search([("Android", text)], query, intent)
    (hit,) = data["evidence"][expected]
    if expected == "counter" and "重新打开后" in text:
        assert hit["span"]["quote"] == text.rstrip("。")
    other = "counter" if expected == "support" else "support"
    assert not data["evidence"][other]


@pytest.mark.parametrize(
    ("text", "query", "topic", "intent", "support", "counter"),
    [
        ("视频卡住。", "视频卡住", "播放", "投诉", 1, 0),
        ("播放很流畅。", "视频卡住", "播放", "投诉", 0, 1),
        ("视频卡住。", "播放很流畅", "播放", "表扬", 0, 1),
        ("播放很流畅。", "火车票", "播放", "投诉", 0, 0),
        ("播放很流畅。", "视频卡住", None, None, 0, 0),
        ("播放时声音清晰。", "视频卡住", "播放", "投诉", 0, 0),
    ],
    ids=[
        "only-support",
        "only-counter",
        "only-reverse-counter",
        "irrelevant",
        "raw",
        "other-property",
    ],
)
def test_r2_counter_boundaries(search, text, query, topic, intent, support, counter):
    result = search([("Android", text)], query, intent, topic=topic)
    assert len(result["evidence"]["support"]) == support
    assert len(result["evidence"]["counter"]) == counter
    if counter:
        assert result["qualified"] == 0
        assert result["counter_scan"]["beyond_query_threshold"] == 1


def test_r3_key_keeps_semantic_characters():
    from feedback_lens.topics.evidence import expression_key

    same = [
        " 视频播放卡住。 ",
        "视频播放卡住！",
        "视频播放卡住.",
        "视频播放卡住",
        "视频播放卡住 。",
    ]
    assert len({expression_key(t) for t in same}) == 1
    distinct = [
        "视频播放不卡住。",
        "视频播放卡住？",
        "视频播放卡住?",
        "播放3.2秒卡住。",
        "播放3.3秒卡住。",
        "以前播放卡住。",
    ]
    assert len({expression_key(t) for t in distinct + same}) == 7


def test_scope_matrix_keeps_order_counts_and_spans(engine):
    head = "app,channel,external_id,version,posted_at,platform,rating,language,text"
    rows = [
        ("3.1", "2026-11-06", "Android", "", "视频卡住。"),
        ("3.1", "2026-11-06", "Android", "1", "视频卡住！"),
        ("3.1", "2026-11-06", "Android", "5", "播放很流畅。"),
        ("3.2", "2026-11-06", "Android", "", "视频卡住。"),
        ("3.2", "2026-11-06", "Android", "2", "视频播放画面卡顿。"),
        ("3.2", "2026-11-06", "Android", "5", "播放很流畅。"),
        ("3.2", "2026-11-06", "iOS", "5", "播放很流畅。"),
        ("3.2", "2026-11-07", "Android", "5", "播放很流畅。"),
    ]
    csv_rows = [
        f"a,b,r{i},{v},{day},{platform},{rating},zh,{text}"
        for i, (v, day, platform, rating, text) in enumerate(rows)
    ]
    sid = confirm(engine, "\n".join([head, *csv_rows]).encode())
    client = TestClient(create_app(engine))
    with engine.connect() as conn:
        revision_ids = dict(
            conn.execute(
                select(items.c.external_id, items.c.revision_id).where(items.c.snapshot_id == sid)
            ).all()
        )
    for versions in [["3.1"], ["3.2"], ["3.1", "3.2"], ["3.2", "3.1"]]:
        for stars in [[], [0], [1, 2], [5]]:
            payload = {
                "scope": {
                    "snapshot_id": sid,
                    "mode": "pair" if len(versions) == 2 else "single",
                    "versions": versions,
                    "stars": stars,
                    "platform": "Android",
                    "start": "2026-11-06",
                    "end": "2026-11-06",
                },
                "query": "视频卡住",
                "topic": "播放",
                "intent": "投诉",
            }
            response = client.post("/analysis/evidence/search", json=payload)
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["scope"]["versions"] == versions
            visible = {
                f"r{i}"
                for i, (v, date, p, rating, _) in enumerate(rows)
                if v in versions
                and date == "2026-11-06"
                and p == "Android"
                and (not stars or int(rating or 0) in stars)
            }
            assert data["count"] == data["counter_scan"]["scanned"] == len(visible)
            for role in ("support", "counter"):
                for entry in data["evidence"][role]:
                    span = entry["span"]
                    assert entry["text"][span["start"] : span["end"]] == span["quote"]
                    assert set(entry["member_ids"]) <= {revision_ids[eid] for eid in visible}
                    assert entry["id"] in entry["member_ids"]
                    for rid in entry["member_ids"]:
                        history = client.get(f"/analysis/revision/{sid}/{rid}")
                        assert history.status_code == 200
                        revision = history.json()[-1]
                        assert revision["text"] in {
                            t for i, (*_, t) in enumerate(rows) if f"r{i}" in visible
                        }
                        assert (revision["rating"] or 0) in (stars or list(range(6)))


@pytest.mark.parametrize(
    ("topic", "query", "negative", "positive"),
    [
        ("登录", "账号登录报错", "账号登录时报错。", "账号登录成功。"),
        ("课程", "课程讲解太慢", "课程讲解太慢。", "课程讲解很清楚。"),
    ],
)
def test_counter_property_generalizes(search, topic, query, negative, positive):
    data = search([("Android", negative), ("Android", positive)], query, "投诉", topic=topic)
    assert [e["text"] for e in data["evidence"]["support"]] == [negative]
    assert [e["text"] for e in data["evidence"]["counter"]] == [positive]


@pytest.mark.parametrize("mode", ["keyword", "tfidf", "vector", "hybrid"])
@pytest.mark.parametrize(
    ("text", "query", "intent", "role", "quote"),
    [
        ("视频播放谈不上流畅。", "视频播放流畅", "表扬", "counter", "视频播放谈不上流畅"),
        (
            "视频播放卡住了，现在已经好了。",
            "视频播放卡住",
            "投诉",
            "counter",
            "视频播放卡住了，现在已经好了",
        ),
        (
            "视频播放卡住了，重启后正常了，过了五分钟又卡住了。",
            "视频播放卡住",
            "投诉",
            "support",
            "视频播放卡住了，重启后正常了，过了五分钟又卡住了",
        ),
        ("群友说视频播放卡住。", "视频播放卡住", "投诉", "uncertain", None),
        ("视频播放根本就没卡住。", "视频播放卡住", "投诉", "counter", "视频播放根本就没卡住"),
    ],
    ids=["05-weak-negation", "07-recovery", "08-timed-recurrence", "11-reported", "16-denial"],
)
def test_r1_independent_recheck(search, mode, text, query, intent, role, quote):
    if mode in ("vector", "hybrid") and os.getenv("LENS_TEST_E5") != "1":
        pytest.skip("需要本机 E5 文件")
    result = search([("Android", text)], query, intent, mode=mode)
    (hit,) = result["evidence"][role]
    assert hit["span"] == ({"quote": quote, "start": 0, "end": len(quote)} if quote else None)
    assert all(not result["evidence"][r] for r in ("support", "counter", "uncertain") if r != role)


@pytest.mark.parametrize(
    ("text", "query", "intent", "role", "span_suffix"),
    [
        ("视频播放称不上顺畅。", "视频播放顺畅", "表扬", "counter", "称不上顺畅"),
        ("视频播放压根没出现卡顿。", "视频播放卡顿", "投诉", "counter", "没出现卡顿"),
        ("视频播放不是完全没有卡顿。", "视频播放卡顿", "投诉", "uncertain", None),
        ("邻居告诉我视频播放卡住。", "视频播放卡住", "投诉", "uncertain", None),
        (
            "维护人员反馈视频播放卡住，但其实我这里播放流畅。",
            "视频播放流畅",
            "表扬",
            "support",
            "我这里播放流畅",
        ),
        ("同学说：“它很好用。视频播放卡住。”", "视频播放卡住", "投诉", "uncertain", None),
        ("视频播放卡顿，隔了半小时已经恢复。", "视频播放卡顿", "投诉", "counter", "已经恢复"),
        (
            "视频播放卡顿，好了，三十秒后再次卡顿。",
            "视频播放卡顿",
            "投诉",
            "support",
            "三十秒后再次卡顿",
        ),
        ("视频播放卡顿，后来恢复了，过一会儿又那样了。", "视频播放卡顿", "投诉", "uncertain", None),
        (
            "视频播放卡顿，后来恢复了，现在说不准是否还卡。",
            "视频播放卡顿",
            "投诉",
            "uncertain",
            None,
        ),
        ("视频播放卡顿，下载后来已经恢复。", "视频播放卡顿", "投诉", "support", "视频播放卡顿"),
        ("视频播放卡顿，播放声音恢复了。", "视频播放卡顿", "投诉", "support", "视频播放卡顿"),
        ("视频播放很流畅。", "视频播放流畅", "表扬", "support", "视频播放很流畅"),
    ],
    ids=[
        "weak-synonym",
        "denial-operator",
        "nested-negation",
        "report-verb",
        "explicit-self",
        "multisentence-quote",
        "timed-recovery",
        "timed-recurrence",
        "unresolved-recurrence",
        "uncertain-current-state",
        "other-topic",
        "other-property",
        "clear-praise",
    ],
)
def test_r1_compositional_variants(search, text, query, intent, role, span_suffix):
    result = search([("Android", text)], query, intent)
    (hit,) = result["evidence"][role]
    if span_suffix:
        assert hit["span"]["quote"].endswith(span_suffix)
    else:
        assert hit["span"] is None
    assert all(not result["evidence"][r] for r in ("support", "counter", "uncertain") if r != role)


@pytest.mark.parametrize(
    "text",
    ["视频播放卡顿。现在恢复了吗？", "视频播放未必卡顿。", "视频播放并没有不流畅。"],
    ids=["questioned-recovery", "nonasserted-fault", "nested-predicate"],
)
def test_r1_uncertain_scope_preserves_no_strong_claim(search, text):
    data = search([("Android", text)], "视频播放卡顿流畅", "投诉")
    assert data["evidence"]["uncertain"]
    assert not (data["evidence"]["support"] or data["evidence"]["counter"])
