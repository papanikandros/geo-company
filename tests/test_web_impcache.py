"""The imprint cache in parts: split of the old file, read by host, upsert of single parts."""
import pandas as pd
import pytest

from geoextract.web import impcache


def _rec(host, status="ok", text="Impressum", score=1.0):
    return {"host": host, "status": status, "text": text, "tokens": ["a", "b"], "postcodes": ["28195"], "imp_score": score}


def test_split_read_upsert(tmp_path):
    old = tmp_path / "geoextract" / "web" / "impressum_cache.parquet"
    old.parent.mkdir(parents=True)
    hosts = [f"firma{k}.de" for k in range(600)]
    pd.DataFrame([_rec(h) for h in hosts]).to_parquet(old, index=False)

    assert len(impcache.read(tmp_path)) == 600                       # the first access moves the old file into parts
    assert not old.exists()
    assert (old.parent / "impressum_cache.pre_split.parquet").exists()
    assert len(list(impcache.folder(tmp_path).glob("part_*.parquet"))) > 100

    some = impcache.read(tmp_path, hosts=["firma1.de", "firma599.de", "unknown.de"])
    assert sorted(some["host"]) == ["firma1.de", "firma599.de"]
    assert list(some.iloc[0]["tokens"]) == ["a", "b"]
    assert list(impcache.read(tmp_path, hosts=["firma1.de"], columns=["status"]).columns) == ["host", "status"]

    before = {p.name: p.stat().st_mtime_ns for p in impcache.folder(tmp_path).glob("part_*.parquet")}
    impcache.upsert(tmp_path, [_rec("firma1.de", status="dead", text=None), _rec("neu.de")])
    after = {p.name: p.stat().st_mtime_ns for p in impcache.folder(tmp_path).glob("part_*.parquet")}
    assert sum(1 for n in after if after[n] != before.get(n)) <= 2   # only the parts of the two hosts were rewritten
    got = impcache.read(tmp_path, hosts=["firma1.de", "neu.de"]).set_index("host")
    assert got.at["firma1.de", "status"] == "dead"
    assert got.at["neu.de", "status"] == "ok"
    assert len(impcache.read(tmp_path)) == 601
    assert impcache.hosts(tmp_path) == {*hosts, "neu.de"}
    assert not list(impcache.folder(tmp_path).glob("*.tmp*"))


def test_empty_cache_and_double_state(tmp_path):
    assert len(impcache.read(tmp_path)) == 0
    assert impcache.upsert(tmp_path, []) == 0
    impcache.upsert(tmp_path, [_rec("a.de")])
    old = tmp_path / "geoextract" / "web" / "impressum_cache.parquet"
    pd.DataFrame([_rec("b.de")]).to_parquet(old, index=False)
    with pytest.raises(RuntimeError):                                # never guess which of the two is the truth
        impcache.read(tmp_path)
