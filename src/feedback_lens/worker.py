"""在与 Web 相同的数据库上处理本地报告任务。"""

import argparse
import time

from sqlalchemy.exc import SQLAlchemyError

from feedback_lens.reports.jobs import claim, execute
from feedback_lens.storage.db import database


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--once", action="store_true", help="最多领取一次后退出")
    args = parser.parse_args()
    db = database()
    try:
        while True:
            try:
                job = claim(db)
            except ValueError as exc:
                print("claim failed", str(exc), flush=True)
                if args.once:
                    raise SystemExit(1) from None
                continue
            if not job:
                from .semantics import step

                if step(db):
                    if args.once:
                        return
                    continue
            if job:
                try:
                    completed = execute(db, *job)
                    print(job[0], "completed" if completed else "no longer owned", flush=True)
                except (SQLAlchemyError, ValueError, RuntimeError) as exc:
                    print(job[0], "failed", type(exc).__name__, flush=True)
                    if args.once:
                        raise SystemExit(1) from None
            if args.once:
                break
            if not job:
                time.sleep(1)
    finally:
        db.dispose()


if __name__ == "__main__":
    main()
