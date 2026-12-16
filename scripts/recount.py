"""独立验算器：不导入业务包，不访问数据库。"""

import csv
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path

folder = Path(__file__).resolve().parents[1] / "data/fixtures"


def read(name):
    with (folder / name).open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def recount():
    reviews = read("reviews.csv")
    labels = read("labels-v1.csv")
    mapping = {row["external_id"]: row["primary"] for row in labels}
    assert len(mapping) == len(labels)
    assert len({r["external_id"] for r in reviews}) == len(reviews) == 500
    assert set(mapping) == {r["external_id"] for r in reviews if r["rating"] in ("1", "2")}
    counts = {}
    for version in ["3.1", "3.2"]:
        group = [r for r in reviews if r["version"] == version and 1 <= int(r["rating"]) <= 5]
        issues = Counter(mapping[r["external_id"]] for r in group if int(r["rating"]) <= 2)
        counts[version] = {
            "rated": len(group),
            "low": issues.total(),
            "playback_low": issues["播放卡顿"],
        }

    def delta(key):
        a, b = counts["3.1"], counts["3.2"]
        return 100 * (Fraction(b[key], b["rated"]) - Fraction(a[key], a["rated"]))

    for key, value in zip(
        ["low_delta_pp", "playback_delta_pp", "others_delta_pp"],
        [delta("low"), delta("playback_low"), delta("low") - delta("playback_low")],
    ):
        assert value.denominator == 1
        counts[key] = int(value)
    assert counts == json.loads((folder / "expected.json").read_text(encoding="utf-8"))
    return counts


if __name__ == "__main__":
    print(json.dumps(recount(), indent=2))
