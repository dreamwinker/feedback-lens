"""只将仓库中的合成样例写入本地库。"""

import json

from feedback_lens.ingest.service import confirm, prepare
from feedback_lens.storage.db import DATA, database


def seed(engine):
    result = {}
    for name in ["reviews", "volume", "mix", "edges"]:
        data = (DATA / f"{name}.csv").read_bytes()
        with engine.connect() as conn:
            preview = prepare(conn, data)
        result[name] = {
            "snapshot": confirm(engine, data, token=preview.token),
            "counts": dict(preview.counts),
            "batch": preview.batch_hash,
        }
    return result


if __name__ == "__main__":
    print(json.dumps(seed(database()), ensure_ascii=False, indent=2))
