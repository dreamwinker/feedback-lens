from datetime import date

import pytest
from sqlalchemy import delete

from feedback_lens.analytics.compare import Scope, compare, evidence
from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA
from feedback_lens.storage.schema import assignments


def scope(snap, platform=""):
    return Scope(
        snapshot_id=snap,
        base="3.1",
        target="3.2",
        start=date(2026, 11, 2),
        end=date(2026, 11, 8),
        platform=platform,
    )


def test_fixed_and_secondary_tags(engine, demo):
    with engine.connect() as c:
        r = compare(c, scope(demo))
        assert [(g["low"], g["rated"], g["rate"]) for g in r["groups"]] == [
            (20, 200, 10),
            (54, 300, 18),
        ]
        assert r["delta"] == 8 and r["checked"] and r["complete_week"]
        assert r["summary"] == {"issue": "播放卡顿", "change": 7, "rest": 1}
        assert r["issues"][0] == {
            "issue": "播放卡顿",
            "counts": [6, 30],
            "shares": [3, 10],
            "delta": 7,
        }
        assert sum(i["counts"][1] for i in r["issues"]) == 54
        assert evidence(c, scope(demo), "3.2", "播放卡顿")["total"] == 30
        assert evidence(c, scope(demo), issue="未分类")["total"] == 4


def test_android_evidence(engine, demo):
    import csv

    with (DATA / "reviews.csv").open(encoding="utf-8") as f:
        rows = [
            r for r in csv.DictReader(f) if r["platform"] == "Android" and r["version"] == "3.2"
        ]
    with engine.connect() as c:
        s = scope(demo, "Android")
        g = compare(c, s)["groups"][1]
        assert g["rated"] == len(rows) < 300
        assert g["low"] == sum(int(r["rating"]) <= 2 for r in rows)
        results = evidence(c, s, "3.2", "播放卡顿")
        assert 0 < results["total"] < 30
        for row in results["rows"]:
            assert row["platform"] == "Android" and row["version"] == "3.2"
            assert row["text"] == next(
                r["text"] for r in rows if r["external_id"] == row["external_id"]
            )
        with pytest.raises(ValueError, match="超出"):
            evidence(c, s, "3.3")


def test_half_open_and_zero(engine):
    data = """app,channel,external_id,version,posted_at,rating,text
learn,time,a,3.1,2026-11-01T16:00:00Z,1,左端
learn,time,b,3.1,2026-11-08T23:59:59.999999,3,周日
learn,time,c,3.1,2026-11-09T00:00:00,1,右端
learn,time,d,3.2,2026-11-08,,空评分
learn,time,e,,2026-11-05,1,无版本
learn,time,f,3.1,2026-11-01T23:59:59,2,左端之前"""
    s = scope(confirm(engine, data.encode()))
    with engine.connect() as c:
        r = compare(c, s)
        assert r["unknown"] == 1 and len(r["warnings"]) == 2
        assert r["groups"][0]["rate"] == 50
        assert r["groups"][1]["missing"] == 1
        assert r["groups"][1]["rate"] is r["delta"] is r["issues"][0]["delta"] is None
        assert evidence(c, s)["rows"][0]["external_id"] == "a"
        with pytest.raises(ValueError, match="无法筛选"):
            compare(c, scope(s.snapshot_id, "Android"))


def test_missing_label_stops_output(engine, demo):
    with engine.begin() as c:
        c.execute(delete(assignments))
        with pytest.raises(ValueError, match="主问题"):
            compare(c, scope(demo))


@pytest.mark.parametrize("name,delta", [("volume", 0), ("mix", 9)])
def test_counterexamples(engine, name, delta):
    snap = confirm(engine, (DATA / f"{name}.csv").read_bytes())
    with engine.connect() as c:
        r = compare(c, scope(snap))
        assert r["delta"] == delta
        if name == "mix":
            assert "构成差异" in r["warnings"][0]
            assert [g["rate"] for g in r["groups"]] == [8, 17]
            assert all(compare(c, scope(snap, p))["delta"] == 0 for p in ["Android", "iOS"])
        else:
            assert [g["low"] for g in r["groups"]] == [10, 20] and not r["warnings"]
