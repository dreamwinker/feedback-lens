"""18号定向样本，仅供回归。"""

import csv
import io

from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA

BASE = (DATA / "reviews.csv").read_bytes()
SOURCE = {
    "name": "合成对照",
    "complete": True,
    "zone": "Asia/Shanghai",
    "precision": "minute",
    "start": "2026-11-02T00:00:00",
    "end": "2026-11-09T00:00:00",
}
EXTRA = [
    (5, "给五星让大家看见，更新后一直闪退。"),
    (1, "手滑点了一星，这次播放不卡了，很好用。"),
    (1, "垃圾垃圾垃圾"),
    (1, "什么破软件，付款后课程一直没开通。"),
    (1, "加群领取优惠券，限时促销。"),
    (1, "登录报错 E42"),
    (4, "课程讲得好，但是倍速播放会卡。"),
    (1, "@#%^^"),
    (1, ""),
    ("", "离线课程打不开。"),
] + [(1, "更新后视频一直转圈，课程根本没法看。")] * 10


def extra():
    first = next(csv.DictReader(io.StringIO(BASE.decode())))
    f = io.StringIO()
    writer = csv.DictWriter(f, first.keys())
    writer.writeheader()
    for i, (rating, text) in enumerate(EXTRA):
        writer.writerow(
            dict(
                first,
                external_id=f"spec-{i:02}",
                posted_at=f"2026-11-05T15:{i:02}:00",
                rating=rating,
                text=text,
            )
        )
    return f.getvalue().encode()


def seed(db):
    confirm(db, BASE, source=SOURCE)
    return confirm(db, extra(), source=SOURCE)
