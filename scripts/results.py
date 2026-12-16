"""在独立内存库复现合成集统计。运行结果来自业务查询，不能用作预期答案。"""

import json
from datetime import date

from feedback_lens.analytics.compare import Scope, compare
from feedback_lens.seed import seed
from feedback_lens.storage.db import database
from feedback_lens.storage.schema import metadata


def main():
    engine = database("sqlite://")
    metadata.create_all(engine)
    snaps = seed(engine)
    output = {}
    with engine.connect() as conn:
        for name, info in snaps.items():
            for platform in ["", "Android"] if name == "reviews" else [""]:
                scope = Scope(
                    snapshot_id=info["snapshot"],
                    start=date(2026, 11, 2),
                    end=date(2026, 11, 8),
                    base="3.1",
                    target="3.2",
                    platform=platform,
                )
                output[name + platform] = {
                    "scope": scope.model_dump(mode="json"),
                    "batch": info["batch"],
                    "result": compare(conn, scope),
                }
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
