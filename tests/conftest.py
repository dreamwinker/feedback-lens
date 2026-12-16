import os
import uuid

import pytest
from sqlalchemy.schema import CreateSchema, DropSchema

from feedback_lens.ingest.service import confirm
from feedback_lens.storage.db import DATA, database
from feedback_lens.storage.schema import metadata


@pytest.fixture
def engine(tmp_path):
    url = os.getenv("LENS_TEST_PG")
    if not url:
        db = database(f"sqlite:///{tmp_path / 'test.db'}")
        metadata.create_all(db)
        yield db
        db.dispose()
        return
    # 每项测试只操作新建的随机 schema，不清空已有数据。
    db = database(url)
    schema = "test_" + uuid.uuid4().hex
    with db.begin() as conn:
        conn.execute(CreateSchema(schema))
    isolated = db.execution_options(schema_translate_map={None: schema})
    try:
        metadata.create_all(isolated)
        yield isolated
    finally:
        with db.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        db.dispose()


@pytest.fixture
def demo(engine):
    return confirm(engine, (DATA / "reviews.csv").read_bytes())
