"""Read-only cross-check of public A7.4 evidence against the CSV, without the app or DB."""

import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def csv_rows(name):
    with (Path("data/fixtures") / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def counts(rows, labels, version):
    selected = [
        r
        for r in rows
        if r["version"] == version and "2026-11-02" <= r["posted_at"][:10] <= "2026-11-08"
    ]
    low = [r for r in selected if r["rating"] in ("1", "2")]
    return {
        "total": len(selected),
        "rated": sum(bool(r["rating"]) for r in selected),
        "low": len(low),
        "playback": sum(labels[r["external_id"]] == "播放卡顿" for r in low),
        "score": sum(int(r["rating"] or 0) for r in selected),
    }


def cell(path, rows, expected):
    report = read(path / "report.json")
    body = (path / "review.md").read_bytes()
    assert sha256(body).hexdigest() == report["sha256"] and body.decode() == report["markdown"]
    for group in report["metrics"]["groups"]:
        data = expected[group["version"]]
        assert all(group[k] == data[k] for k in ("total", "rated", "low", "score"))
        assert f"{data['playback']}/{data['rated']}" in report["markdown"]
    for ref in report["citations"]:
        source = rows[ref["id"] - 1]
        assert source["text"][ref["start"] : ref["end"]] == ref["text"]
        assert all(source[k] == ref[k] for k in ["platform", "version"])
        assert int(source["rating"]) == ref["rating"]
        assert ref["text"] in report["markdown"]
    roles = Counter(ref["role"] for ref in report["citations"])
    assert roles == {"support": 2, "related": 2, "counter": 3}
    runs = [r["run"] for r in read(path / "test_public.json") if "run" in r]
    assert len(runs) == 20 and sum(r["status"] == "needs_input" for r in runs) == 4
    assert runs[12]["source_run_id"] == runs[11]["run_id"] == report["run_id"]
    assert runs[19]["source_run_id"] == runs[18]["run_id"] != runs[15]["run_id"]
    traces = [r.get("model_trace") or {} for r in runs]
    actions = {}
    for p in sorted(path.glob("test_*.json")):
        entries = [x for x in read(p) if "delta" in x]
        for event in entries:
            before = event["before"]
            after = event["after"]
            assert [b - a for a, b in zip(before["counts"], after["counts"], strict=True)] == event[
                "delta"
            ]
            if event["action"] == "双连接同时批准":
                assert sorted(x[0] for x in event["result"]) == [200, 409]
                assert len(after["targets"]) == len(after["decisions"]) == 1
                assert (
                    after["decisions"][0]["receipt"]["ticket_id"]
                    == after["targets"][0]["ticket_id"]
                )
                assert sorted(d["status"] for d in after["drafts"]) == ["approved", "pending"]
        actions[p.stem] = len(entries)
    assert len(actions) == 9
    return {
        "report": report["id"],
        "sha256": report["sha256"],
        "roles": roles,
        "actions": actions,
        "public_requests": len(runs),
        "model_calls": sum(r.get("model_requests", 0) for r in runs),
        "raw_proposals": sum(bool(t.get("raw")) for t in traces),
        "with_corrections": sum(bool(t.get("corrections")) for t in traces),
    }


def audit(root):
    rows = csv_rows("reviews.csv")
    labels = {r["external_id"]: r["primary"] for r in csv_rows("labels-v1.csv")}
    expected = {v: counts(rows, labels, v) for v in ["3.1", "3.2"]}
    browser = root / "browser"
    trace = read(browser / "responses.json")
    checksum = sha256((browser / "review.md").read_bytes()).hexdigest()
    assert checksum == trace[-1]["sha256"]
    assert not trace[-1]["errors"]
    matrix = {
        f"{db}/{mode}": cell(root / db / mode, rows, expected)
        for db in ("sqlite", "pg-final")
        for mode in ("rules", "qwen")
    }
    print(
        json.dumps(
            {"csv": expected, "browser": trace[-1], "cells": matrix}, ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    audit(Path(sys.argv[1]))
