"""从原始 CSV 独立构造应有的证据全集，包含分页和主题范围。"""

from fastapi.testclient import TestClient

from feedback_lens.api import create_app
from scripts.recount import read


def test_all_quotes_match_independent_csv(engine, demo):
    labels = {r["external_id"]: r["primary"] for r in read("labels-v1.csv")}
    source = {r["external_id"]: r for r in read("reviews.csv") if int(r["rating"]) <= 2}
    with TestClient(create_app(engine)) as client:
        for platform in ("", "Android", "iOS"):
            scope = {
                "snapshot_id": demo,
                "base": "3.1",
                "target": "3.2",
                "start": "2026-11-02",
                "end": "2026-11-08",
                "platform": platform,
            }
            result = client.post("/compare", json=scope).json()
            for version, issue in [("", ""), ("3.2", "播放卡顿"), ("3.1", "播放卡顿")]:
                expected = {
                    key: r
                    for key, r in source.items()
                    if (not platform or r["platform"] == platform)
                    and (not version or r["version"] == version)
                    and (not issue or labels[key] == issue)
                }
                found = []
                for page in range(1, (len(expected) + 9) // 10 + 1):
                    data = client.post(
                        "/evidence",
                        json=scope,
                        params={"version": version, "issue": issue, "page": page},
                    ).json()
                    assert data["query_id"] == result["query_id"]
                    assert data["total"] == len(expected)
                    for row in data["rows"]:
                        key = row["external_id"]
                        found.append(key)
                        assert row["main_issue"] == labels[key]
                        for field in ["text", "platform", "version", "posted_at", "rating"]:
                            assert str(row[field]) == expected[key][field]
                assert sorted(found) == sorted(expected)
