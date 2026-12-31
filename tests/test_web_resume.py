"""Long fetching steps continue after a stop: progress file, saved results, map-organisation filter."""
import pandas as pd

from geoextract.web import impcache, recheck


def test_progress_file(tmp_path):
    p = impcache.Progress(tmp_path, "t")
    assert p.done == set()
    p.add(["a.de", "b.de"])
    p.add(["b.de", "c.de"])
    assert impcache.Progress(tmp_path, "t").done == {"a.de", "b.de", "c.de"}
    p.clear()
    assert impcache.Progress(tmp_path, "t").done == set()


def test_pool_saves_and_skips_tried_hosts(tmp_path):
    hosts = [f"h{k}.de" for k in range(250)]
    saved, calls = [], []

    def fn(h):
        calls.append(h)
        return h, ({"host": h} if h.endswith("0.de") else None), None

    prog = impcache.Progress(tmp_path, "r")
    out = recheck._pool(fn, hosts, 4, "static", saved.extend, prog)
    assert len(out) == 25 and len(saved) == 25
    assert len(impcache.Progress(tmp_path, "r").done) == 250
    calls.clear()
    again = recheck._pool(fn, hosts + ["new.de"], 4, "static", saved.extend, impcache.Progress(tmp_path, "r"))
    assert calls == ["new.de"] and again == {}
    # the other step has its own list of tried hosts
    recheck._pool(fn, hosts[:3], 1, "browser", None, impcache.Progress(tmp_path, "r"))
    assert len(calls) == 4


def test_map_organisations():
    df = pd.DataFrame({"source": ["osm", "overture", "mastr+osm", "osm", None],
                       "entity_kind": ["organisation", "object", "organisation", "unclear", "organisation"]})
    assert recheck.map_organisations(df).tolist() == [True, False, False, False, True]
