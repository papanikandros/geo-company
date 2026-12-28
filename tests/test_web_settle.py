"""Stage 3i: settled answers for register operators without a website (no network)."""
import sqlite3

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from geoextract import export, paths, schema
from geoextract.web import impressum, settle


def _ops(rows):
    return pd.DataFrame(rows, columns=["name", "form", "street", "number", "plz", "town", "email"])


def test_plan_seat_needs_the_imprint_to_show_the_seat():
    ops = _ops([("Planer GmbH", "GmbH", "Poetenweg", "49", "04155", "Leipzig", None),
                ("Windpark Eins GmbH & Co. KG", "GmbH & Co. KG", "Poetenweg", "49", "04155", "Leipzig", None),
                ("Kanzlei Nachbar", "GbR", "Hauptstraße", "1", "10115", "Berlin", None),
                ("Solar Zwei GbR", "GbR", "Hauptstr.", "1", "10115", "Berlin", None)])
    site_of = {"Planer GmbH": "planer.de", "Kanzlei Nachbar": "kanzlei.de"}
    text = {"planer.de": "Planer GmbH, Poetenweg 49, 04155 Leipzig", "kanzlei.de": "Kanzlei, Urmitzer Weg 8, 56220 Urmitz"}
    plan = settle.plan_seat(ops, site_of, {"Windpark Eins GmbH & Co. KG", "Solar Zwei GbR"}, text)
    assert plan == {"Windpark Eins GmbH & Co. KG": "planer.de"}      # the namesake site at another address is refused


def test_plan_seat_two_domains_at_one_seat_or_a_site_builder():
    ops = _ops([("A GmbH", "GmbH", "Ring", "5", "20095", "Hamburg", None), ("B GmbH", "GmbH", "Ring", "5", "20095", "Hamburg", None),
                ("Offen KG", "KG", "Ring", "5", "20095", "Hamburg", None),
                ("Hof GbR", "GbR", "Dorfweg", "2", "17291", "Seelübbe", None), ("Offen Zwei", "GbR", "Dorfweg", "2", "17291", "Seelübbe", None)])
    text = {"a.de": "Ring 5, 20095 Hamburg", "b.de": "Ring 5, 20095 Hamburg", "jimdosite.com": "Dorfweg 2, 17291"}
    plan = settle.plan_seat(ops, {"A GmbH": "a.de", "B GmbH": "b.de", "Hof GbR": "jimdosite.com"}, {"Offen KG", "Offen Zwei"}, text)
    assert plan == {}


def _sites():
    return pd.DataFrame([
        {"label": "Sarstedt", "site": "https://www.sarstedt.de", "plz": "31157", "kind": "municipality", "qid": "Q1"},
        {"label": "Neustadt", "site": "https://neustadt-a.de", "plz": "11111", "kind": "municipality", "qid": "Q2"},
        {"label": "Neustadt", "site": "https://neustadt-b.de", "plz": "22222", "kind": "municipality", "qid": "Q3"},
        {"label": "Landkreis Passau", "site": "https://www.landkreis-passau.de", "plz": None, "kind": "district", "qid": "Q4"},
        {"label": "Bochum", "site": "https://www.bochum.de", "plz": "44787–44894", "kind": "municipality", "qid": "Q5"}])


def test_match_public():
    idx = settle.public_index(_sites())
    assert settle.match_public("Stadt Sarstedt", "Körperschaft des öffentlichen Rechts", "Sarstedt", "31157", idx) == ("https://www.sarstedt.de", "own")
    assert settle.match_public("Landkreis Passau", None, "Passau", "94032", idx) == ("https://www.landkreis-passau.de", "own")
    assert settle.match_public("Stadt Bochum Zentrale Dienste", None, "Bochum", "44801", idx) == ("https://www.bochum.de", "group")
    assert settle.match_public("Stadtentwässerung Bochum", "Eigenbetrieb", "Bochum", "44801", idx) == ("https://www.bochum.de", "group")
    assert settle.match_public("Stadt Neustadt", None, "Neustadt", "22222", idx) == ("https://neustadt-b.de", "own")
    assert settle.match_public("Stadt Neustadt", None, "Neustadt", "33333", idx) is None          # namesake towns, no postcode hit
    assert settle.match_public("Zweckverband Abwasser Bochum", "Körperschaft des öffentlichen Rechts", "Bochum", "44787", idx) is None
    assert settle.match_public("Bochumer Solar GmbH", "GmbH", "Bochum", "44787", idx) is None
    assert settle.match_public("Ruhr-Universität Bochum", "Körperschaft des öffentlichen Rechts", "Bochum", "44801", idx) is None
    assert settle.match_public("Stadt Sarstedt", None, "Sarstedt", "99999", idx) is None           # a town needs its postcode


def test_plan_absent():
    ops = _ops([("Sonne GbR", "GbR", "Weg", "1", "1", "X", "a@t-online.de"),
                ("Dach GbR", "GbR", "Weg", "2", "1", "X", None),
                ("Elektro Meier", "Einzelunternehmen", "Weg", "3", "1", "X", None),            # a trade without e-mail: not presumed
                ("Hof Meier", "Einzelunternehmen", "Weg", "4", "1", "X", "m@gmx.de"),
                ("Firma GbR", "GbR", "Weg", "5", "1", "X", "info@firma-gbr.de"),               # own mail domain: a site may exist
                ("Windpark KG", "GmbH & Co. KG", "Weg", "6", "1", "X", "w@web.de"),
                ("Doppelt GbR", "GbR", "Weg", "7", "1", "X", "d@web.de"), ("Doppelt GbR", "GmbH", "Weg", "8", "1", "X", None)])
    names = set(ops["name"])
    assert settle.plan_absent(ops, names, {"t-online.de", "gmx.de", "web.de"}) == {"Sonne GbR", "Dach GbR", "Hof Meier"}


def _table(tmp_path, rows):
    df = pd.DataFrame(rows)
    df["source"] = "mastr"
    df["source_count"] = 1
    df["confidence_score"] = 0.5
    df["is_industrial"] = True
    df = schema.conform(df)
    for c in ("website_kind", "website_host", "website_source", "website_verified", "website_verified_at"):
        df[c] = df[c].astype("string") if c in df.columns else pd.array([None] * len(df), dtype="string")
    gdf = gpd.GeoDataFrame(df, geometry=[Point(8.8, 53.1)] * len(df), crs="EPSG:4326")
    p = paths.merged_parquet(tmp_path, "bremen", "4326")
    p.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(p)


def _row(i, name, host=None, verified=None, relation=None):
    return {"id": f"mastr_{i}", "name": name, "latitude": 53.1, "longitude": 8.8,
            "website": f"https://{host}" if host else None, "website_host": host, "website_kind": "own" if host else None,
            "website_source": "extract" if host else None, "website_verified": verified, "website_relation": relation}


def test_run_writes_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "write_summary", lambda *a, **k: tmp_path / "summary.json")
    _table(tmp_path, [_row(1, "Planer GmbH", "planer.de", "name+plz", "own"), _row(2, "Windpark Eins GmbH & Co. KG"),
                      _row(3, "Stadt Sarstedt"), _row(4, "Sonne GbR"), _row(5, "Sonne GbR"), _row(6, "Rest GmbH")])
    db = tmp_path / "mastr.db"
    con = sqlite3.connect(db)
    ops = pd.DataFrame([
        ("Planer GmbH", "GmbH", "Poetenweg", "49", "04155", "Leipzig", None), ("Windpark Eins GmbH & Co. KG", "GmbH & Co. KG", "Poetenweg", "49", "04155", "Leipzig", None),
        ("Stadt Sarstedt", "Körperschaft des öffentlichen Rechts", "Steinstr.", "22", "31157", "Sarstedt", None),
        ("Sonne GbR", "GbR", "Weg", "1", "27283", "Verden", "a@t-online.de"), ("Rest GmbH", "GmbH", "Weg", "9", "27283", "Verden", None)],
        columns=["Firmenname", "Rechtsform", "Strasse", "Hausnummer", "Postleitzahl", "Ort", "Email"])
    ops["Personenart"] = "Organisation"
    ops.to_sql("market_actors", con, index=False)
    con.close()
    cache = impressum.cache_parquet(tmp_path)
    cache.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame([{"host": "planer.de", "text": "Planer GmbH Poetenweg 49 04155 Leipzig"}]).to_parquet(cache)
    _sites().to_parquet(settle.public_sites_parquet(tmp_path))
    monkeypatch.setattr(settle.config, "WEBSITE_MAIL_PROVIDER_HOSTS", ["t-online.de"])

    for _ in range(2):                           # the second run resets and rewrites the same
        out = settle.run(tmp_path, "bremen", db=db).set_index("id")
        assert out.at["mastr_2", "website"] == "https://planer.de" and out.at["mastr_2", "website_relation"] == "group"
        assert out.at["mastr_2", "website_source"] == settle.SEAT_SOURCE and pd.isna(out.at["mastr_2", "website_verified"])
        assert out.at["mastr_3", "website"] == "https://www.sarstedt.de" and out.at["mastr_3", "website_relation"] == "own"
        assert out.at["mastr_3", "website_verified"] == settle.PUBLIC_SOURCE
        assert out.at["mastr_4", "website_absent"] == settle.ABSENT and out.at["mastr_5", "website_absent"] == settle.ABSENT
        assert pd.isna(out.at["mastr_6", "website"]) and pd.isna(out.at["mastr_6", "website_absent"])
        assert out.at["mastr_1", "website_source"] == "extract"
        assert int(settle.settled(out).sum()) == 5


def test_plan_seat_wide_needs_the_imprints_own_address_and_no_adviser():
    ops = _ops([("Windpark Eins GmbH & Co. KG", "GmbH & Co. KG", "Poetenweg", "49", "04155", "Leipzig", None),
                ("Solar Zwei GmbH & Co. KG", "GmbH & Co. KG", "Marktplatz", "1", "49762", "Lathen", None),
                ("Wind Drei UG & Co. KG", "UG", "Ringallee", "5", "20095", "Hamburg", None),
                ("Bio Vier GmbH", "GmbH", "Dorfstraße", "7", "17291", "Prenzlau", None)])
    cache = pd.DataFrame([
        {"host": "planer.de", "reg": "planer.de", "text": "Planer GmbH, Poetenweg 49, 04155 Leipzig, Geschäftsführer Max Muster", "imp_street": "Poetenweg 49", "imp_plz": "04155", "imp_legal_name": "Planer GmbH"},
        {"host": "lathen.de", "reg": "lathen.de", "text": "Gemeinde Lathen, Erna-de-Vries-Platz 7, 49762 Lathen. Tourist-Info: Marktplatz 1, 49762 Lathen", "imp_street": "Erna-de-Vries-Platz 7", "imp_plz": "49762", "imp_legal_name": "Gemeinde Lathen"},
        {"host": "kanzlei-ring.de", "reg": "kanzlei-ring.de", "text": "Steuerberater Ring und Partner, Ringallee 5, 20095 Hamburg, Steuerberaterkammer Hamburg", "imp_street": "Ringallee 5", "imp_plz": "20095", "imp_legal_name": "Ring und Partner"},
        {"host": "a.de", "reg": "a.de", "text": "A GmbH, Dorfstr. 7, 17291 Prenzlau, vertreten durch den Geschäftsführer", "imp_street": "Dorfstr. 7", "imp_plz": "17291", "imp_legal_name": "A GmbH"},
        {"host": "b.de", "reg": "b.de", "text": "B GmbH, Dorfstraße 7, 17291 Prenzlau, vertreten durch die Geschäftsführerin", "imp_street": "Dorfstraße 7", "imp_plz": "17291", "imp_legal_name": "B GmbH"}])
    acc, cand = settle.plan_seat_wide(ops, set(ops["name"]), cache)
    assert acc == {"Windpark Eins GmbH & Co. KG": "planer.de"}
    # the seat stands in the text but is not the imprint's own address; an adviser; two domains at one address → nothing
    assert cand == {"Solar Zwei GmbH & Co. KG": "lathen.de", "Wind Drei UG & Co. KG": "kanzlei-ring.de"}


def test_plan_seat_wide_with_places_wants_a_tie_beyond_the_address():
    ops = _ops([("Alster Solarpark GmbH & Co. KG", "GmbH & Co. KG", "Parkallee", "8", "02625", "Bautzen", None),
                ("Westhoff Energy GmbH", "GmbH", "Fresenhorst", "24", "46354", "Südlohn", None),
                ("Krevese 17 GmbH & Co. KG", "GmbH & Co. KG", "Stahltwiete", "21", "22761", "Hamburg", None)])
    cache = pd.DataFrame([
        {"host": "gruenderzentrum.de", "reg": "gruenderzentrum.de", "text": "Gründerzentrum Bautzen GmbH, Parkallee 8, 02625 Bautzen. Wir vermieten Büros.",
         "imp_street": "Parkallee 8", "imp_plz": "02625", "imp_legal_name": "Gründerzentrum Bautzen GmbH"},
        {"host": "westflowers.de", "reg": "westflowers.de", "text": "Westhoff Vertriebsgesellschaft mbH, Fresenhorst 24, 46354 Südlohn",
         "imp_street": "Fresenhorst 24", "imp_plz": "46354", "imp_legal_name": "Westhoff Vertriebsgesellschaft mbH"},
        {"host": "eurowindenergy.com", "reg": "eurowindenergy.com", "text": "Eurowind Energy GmbH, Stahltwiete 21, 22761 Hamburg",
         "imp_street": "Stahltwiete 21", "imp_plz": "22761", "imp_legal_name": "Eurowind Energy GmbH"}])
    acc, cand = settle.plan_seat_wide(ops, set(ops["name"]), cache, places={"bautzen", "hamburg"})
    # family name in the site's legal name; an energy firm and its project company; a tenant of an office centre → candidate
    assert acc == {"Westhoff Energy GmbH": "westflowers.de", "Krevese 17 GmbH & Co. KG": "eurowindenergy.com"}
    assert cand == {"Alster Solarpark GmbH & Co. KG": "gruenderzentrum.de"}
