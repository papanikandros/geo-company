"""web/operators.py: sites of the operating companies behind industrial-emissions plants."""
import pandas as pd

from geoextract.web import operators, siblings


def test_wanted_skips_the_plants_own_name_and_known_donors():
    ops = {"ied_1": "Abfall Nord GmbH", "ied_2": "Abfall Nord GmbH", "ied_3": "Stadtwerke Süd AG", "ied_4": "Hof Meier"}
    rows = [
        ("Deponie Nordfeld", "ied_1", None, "24103", "Kiel"),
        ("Kompostwerk Ost", "osm_way/5", "osm_way/5|ied_2", "24103", "Kiel"),
        ("Heizkraftwerk", "ied_3", None, "80331", "München"),          # the company is a donor already
        ("Hof Meier", "ied_4", None, "49393", "Lohne"),                # the row carries the company's own name
    ]
    want = operators.wanted(rows, ops, {"stadtwerke sud": "sw-sued.de"} | {siblings.normalize_name("Stadtwerke Süd AG", strip_noise=True): "sw-sued.de"})
    assert len(want) == 1
    d = next(iter(want.values()))
    assert d["operator"] == "Abfall Nord GmbH" and d["plants"] == 2 and d["postcode"] == "24103" and d["town"] == "Kiel"


def test_accepted_takes_imprint_proof_or_a_domain_that_is_the_name(tmp_path):
    p = operators.sites_parquet(tmp_path)
    p.parent.mkdir(parents=True)
    pd.DataFrame([
        {"key": "a", "reg": "a.de", "url": "https://a.de", "verdict": "name", "label": False},
        {"key": "b", "reg": "b.de", "url": "https://b.de", "verdict": "search_title", "label": True},
        {"key": "c", "reg": "portal.de", "url": "https://portal.de", "verdict": "site_mention", "label": False},
        {"key": "d", "reg": None, "url": None, "verdict": None, "label": False},
    ]).to_parquet(p)
    keys, urls = operators.accepted(tmp_path)
    assert keys == {"a": "a.de", "b": "b.de"} and urls["b.de"] == "https://b.de"
