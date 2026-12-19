"""只在空目录创建合成输入，不向应用暴露标签。"""

import csv
import hashlib
import random
from pathlib import Path

from common import DATA, rows


def write(name, items):
    with (DATA / (name + ".csv")).open("x", newline="", encoding="utf8") as f:
        writer = csv.DictWriter(f, fieldnames=list(items[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(items)


def main():
    rng = random.Random(52177)
    for name, counts in {
        "pilot": [(38, 6), (37, 7), (45, 9), (42, 4)],
        "spring": [(64, 8), (56, 14), (96, 27), (48, 6)],
        "shift": [(20, 5), (80, 4), (80, 20), (20, 1)],
        "double": [(20, 4), (40, 2), (40, 8), (80, 4)],
        "thin": [(12, 1), (9, 0), (16, 3), (14, 2)],
    }.items():
        records = []
        for i, (n, low) in enumerate(counts):
            ratings = [rng.choice([1, 2]) for _ in range(low)] + [
                rng.choice([3, 4, 5]) for _ in range(n - low)
            ]
            if name in ("spring", "pilot"):
                ratings += [""] * (i + 1)
            rng.shuffle(ratings)
            for j, rating in enumerate(ratings):
                key = hashlib.sha256(f"{name}/{i}/{j}".encode()).hexdigest()[:16]
                day = 1 + j % 7
                records.append(
                    {
                        "app": "learn",
                        "channel": name,
                        "external_id": key[:8] + "_" + key[8:],
                        "version": ["4.7", "4.8"][i // 2],
                        "posted_at": f"2026-06-{day:02}T{j % 24:02}:{(j * 13) % 60:02}:00",
                        "platform": ["Android", "iOS"][i % 2],
                        "rating": rating,
                        "language": "zh",
                        "text": rng.choice(
                            [
                                "练习页字太密了",
                                "课后题希望有解析",
                                "目录折叠挺方便",
                                "听完一节又接着听",
                                "首页想换个配色",
                                "音质不太稳定",
                                "讲义排版很舒服",
                                "希望增加书签",
                            ]
                        ),
                    }
                )
        rng.shuffle(records)
        write(name, records)
    base = rows(Path("data/fixtures/reviews.csv"))
    for name, part in [("trial", base[:90]), ("subset", base[90:])]:
        write(name, part)


if __name__ == "__main__":
    main()
