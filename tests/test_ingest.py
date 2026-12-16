import pytest
from sqlalchemy import func, select

from feedback_lens.ingest.parse import parse
from feedback_lens.ingest.service import StalePreview, confirm, prepare
from feedback_lens.storage.db import DATA
from feedback_lens.storage.schema import assignments, batches, items, reviews, snapshots
from scripts.generate import generate
from scripts.recount import recount


def test_reproducible(tmp_path):
    generate(tmp_path)
    for path in tmp_path.glob("*.csv"):
        assert path.read_bytes() == (DATA / path.name).read_bytes()
    assert recount()["playback_delta_pp"] == 7
    assert b"primary" not in (DATA / "reviews.csv").read_bytes()


def test_replay(engine, demo):
    source = (DATA / "reviews.csv").read_bytes()
    assert confirm(engine, source) == demo
    assert confirm(engine, source.replace(b"\n", b"\r\n")) == demo
    with engine.connect() as c:
        assert prepare(c, source).counts["重复"] == 500
        assert [
            c.scalar(select(func.count()).select_from(t))
            for t in (reviews, assignments, items, batches, snapshots)
        ] == [500, 74, 500, 1, 1]


def test_edges(engine):
    content = (DATA / "edges.csv").read_bytes()
    p = parse(content)
    assert set(p.rows) == set("abcd")
    assert [p.counts[k] for k in ("重复", "隔离", "疑似重复", "冲突")] == [1, 3, 1, 2]
    assert "13800000000" not in str(p.public())
    snap = confirm(engine, content)
    with engine.connect() as c:
        assert c.scalar(select(func.count()).where(items.c.snapshot_id == snap)) == 4
        assert (
            c.scalar(select(reviews.c.text).where(reviews.c.external_id == "a"))
            == "联系我 [手机] 和 [邮箱]"
        )
        assert c.scalar(select(reviews.c.rating).where(reviews.c.external_id == "d")) is None


def test_revision_and_stale_preview(engine):
    a = (DATA / "edges.csv").read_bytes()
    b = a.replace("不知道版本".encode(), b"edited")
    with engine.connect() as c:
        token = prepare(c, b).token
    old = confirm(engine, a)
    with pytest.raises(StalePreview):
        confirm(engine, b, token=token)
    with engine.connect() as c:
        p = prepare(c, b)
        assert p.counts["修订"] == 1
    new = confirm(engine, b, token=p.token)
    assert confirm(engine, a) == old
    with engine.connect() as c:
        assert list(
            c.scalars(
                select(reviews.c.text)
                .join(items)
                .where(items.c.external_id == "c")
                .order_by(items.c.snapshot_id)
            )
        ) == ["不知道版本", "edited"]
        assert c.scalar(select(func.count()).select_from(reviews)) == 5
        assert c.scalar(select(func.max(snapshots.c.id))) == new


def test_mapped_and_separate_sources(engine):
    a = (DATA / "edges.csv").read_bytes()
    b = a.replace(b",edge,", b",other,").replace(b"rating", b"stars")
    with pytest.raises(ValueError, match="映射"):
        parse(b)
    assert confirm(engine, a) != confirm(engine, b, {"rating": "stars"})
    with pytest.raises(ValueError, match="分批"):
        parse(a.replace(b",edge,", b",other,", 1))


def test_rollback(engine, monkeypatch):
    def fail():
        raise RuntimeError("simulated")

    monkeypatch.setattr("feedback_lens.ingest.service.fixed_labels", fail)
    with pytest.raises(RuntimeError):
        confirm(engine, (DATA / "edges.csv").read_bytes())
    with engine.connect() as c:
        assert c.scalar(select(func.count()).select_from(batches)) == 0
