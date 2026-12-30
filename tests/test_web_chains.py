"""Chain copies: a real chain passes, namesakes, small firms and platform domains do not."""
import pandas as pd

from geoextract.web import chains


def _rows(key, host, n, start=0):
    reg = ".".join(host.split(".")[-2:])
    return [{"key": key, "host": host, "reg": reg, "postcode": f"{28000 + start + k}"} for k in range(n)]


def test_plan():
    donors = pd.DataFrame(
        _rows("rossmann", "www.rossmann.de", 9) + _rows("rossmann", "rossmann-fotowelt.de", 1, 50)
        # namesakes: every "pizzeria roma" has its own site
        + [{"key": "pizzeria roma", "host": f"roma-{k}.de", "reg": f"roma-{k}.de", "postcode": f"1000{k}"} for k in range(8)]
        # many unrelated cafés on a social network
        + _rows("café central", "www.facebook.com", 7)
        # one firm entered six times at one address
        + [{"key": "müller gmbh", "host": "mueller.de", "reg": "mueller.de", "postcode": "28195"}] * 6
        # too few
        + _rows("kleinkette", "kleinkette.de", 4)
        + _rows("dm", "www.dm.de", 6)
        + _rows("deutsche post filiale", "www.deutschepost.de", 6))
    got = chains.plan(donors)
    assert set(got) == {"rossmann", "dm", "deutsche post filiale"}
    assert got["rossmann"]["host"] == "www.rossmann.de"
    assert got["rossmann"]["donors"] == 9
    assert got["rossmann"]["share"] == 0.9


def test_belongs():
    assert chains.belongs("rossmann", "rossmann.de")
    assert chains.belongs("dm", "dm.de")
    assert chains.belongs("bäckerei müller", "baeckerei-mueller.de")
    assert not chains.belongs("café central", "facebook.com")
    assert not chains.belongs("eis", "jimdosite.com")


def test_small_chain_is_regional():
    small = {"donors": 7, "regions": ["76", "75"]}
    assert chains.reaches(small, "76133")
    assert not chains.reaches(small, "20095")
    assert not chains.reaches(small, None)
    assert chains.reaches({"donors": 40, "regions": ["76"]}, "20095")
