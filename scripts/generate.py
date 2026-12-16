"""只生成虚构输入和固定标签。预期答案由另一份文件独立维护。"""

import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data/fixtures"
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
PHRASES = {
    "播放卡顿": [
        "视频老是转圈，听课总被打断。",
        "讲得挺好，可是播放两分钟就卡住。",
        "画面一顿一顿的，声音还在走。",
        "不是网络慢，换了 Wi-Fi 还是一直缓冲。",
        "倍速播放时画面停住了，得重新进课。",
    ],
    "登录": ["验证码等了很久也没来。", "登录后马上又退回登录页。"],
    "离线下载": ["下好的课在地铁里打不开。", "下载到一半就停了，在线播放不卡。"],
    "课程退款": ["申请退课，一周了还没退款。", "退款进度在哪里看？一直没消息。"],
    "通知": ["半夜还在推送开课提醒。", "关了通知还有营销消息。"],
    "未分类": ["课程很好，手滑给了一星。", "感觉不太好，说不上哪里。"],
    "": [
        "这次播放不卡了，复习很方便。",
        "课程内容不错。",
        "下载后通勤路上也能学。",
        "希望增加夜间模式。",
        "提醒很及时，没错过直播。",
    ],
}


def write(path, header, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def generate(folder=DATA):
    rng = random.Random(20261216)
    pairs = []
    for version, counts in [("3.1", [6, 5, 4, 2, 2, 1, 180]), ("3.2", [30, 8, 6, 4, 3, 3, 246])]:
        for topic, n in zip(PHRASES, counts, strict=True):
            for i in range(n):
                key = rng.randbytes(10).hex()
                time = datetime(2026, 11, 2) + timedelta(minutes=rng.randrange(7 * 1440))
                rating = rng.randint(1, 2) if topic else rng.randint(3, 5)
                row = [
                    "learn",
                    "demo",
                    key,
                    version,
                    time.isoformat(),
                    rng.choice(["Android", "iOS"]),
                    rating,
                    "zh",
                    rng.choice(PHRASES[topic]),
                ]
                tags = "视频|课堂" if topic == "播放卡顿" and i % 2 == 0 else ""
                pairs.append((row, [key, topic, tags]))
    rng.shuffle(pairs)
    write(folder / "reviews.csv", FIELDS, [row for row, _ in pairs])
    write(
        folder / "labels-v1.csv",
        ["external_id", "primary", "tags"],
        [label for _, label in pairs if label[1]],
    )
    for name in ["volume", "mix"]:
        rows = []
        # mix: 每个平台内部固定为 20% 和 5%，Android 权重从 20% 升至 80%。
        for version, android, ios in [("3.1", 20, 80), ("3.2", 80, 20)]:
            groups = [("Android", android, 5), ("iOS", ios, 20)]
            if name == "volume":
                groups = [("Android", 100 if version == "3.1" else 200, 10)]
            for platform, total, step in groups:
                for i in range(total):
                    rows.append(
                        [
                            "learn",
                            name,
                            rng.randbytes(10).hex(),
                            version,
                            "2026-11-05T09:00:00",
                            platform,
                            2 if i % step == 0 else 4,
                            "zh",
                            "合成反例",
                        ]
                    )
        write(folder / f"{name}.csv", FIELDS, rows)


if __name__ == "__main__":
    generate()
