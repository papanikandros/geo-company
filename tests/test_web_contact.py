"""Stage 3e — websites from contact data: e-mail domain, phone, imprint name (no network)."""
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from geoextract import paths
from geoextract.web import contact, impressum


def test_email_domain_and_phone_key():
    assert contact.email_domain("Info@Windpark-Kniphagen.DE ") == "windpark-kniphagen.de"
    assert contact.email_domain("kein-at-zeichen") is None and contact.email_domain(None) is None
    assert contact.email_domain("a@b") is None                      # no top-level domain
    assert contact.phone_key("+49 421 123456-0") == "4211234560"
    assert contact.phone_key("0421/1234560") == "4211234560"        # same number, other spelling
    assert contact.phone_key("0049 (0)421 1234560") == "4211234560"
    assert contact.phone_key("110") is None


def test_learned_providers():
    # a provider: its users' websites are all different; a manager: one site for everybody
    doms = pd.Series(["post.example"] * 6 + ["manager.example"] * 6)
    hosts = pd.Series([f"firma{i}.de" for i in range(6)] + ["www.manager.example"] * 6)
    assert contact.learned_providers(doms, hosts) == {"post.example"}


def test_label_and_relation():
    assert contact.label_names_company("www.windpark-kniphagen.de", "Windpark Kniphagen GmbH & Co. KG")
    assert not contact.label_names_company("windpark-verwaltung.de", "Windpark Kniphagen GmbH & Co. KG")   # shared words only
    ok = {"status": "ok", "tokens": ["anumar", "ingolstadt"], "postcodes": ["85049"], "imp_legal_name": "Anumar GmbH"}
    assert contact.relation(ok, "mismatch", "anumar.de", "Solarpark Göda GmbH & Co. KG") == "group"
    assert contact.relation(ok, "name", "anumar.de", "Anumar GmbH") == "own"
    adviser = {"status": "ok", "tokens": [], "postcodes": [], "imp_legal_name": "Kropf & Grieger Treuhand GbR"}
    assert contact.relation(adviser, "mismatch", "dg-recht.de", "Solarpark Göda GmbH & Co. KG") is None
    assert contact.relation({"status": "dead"}, "dead", "anumar.de", "Solarpark Göda GmbH & Co. KG") is None
    assert contact.relation({"status": "blocked"}, "blocked", "sachsen-solar.de", "Solarpark Göda GmbH & Co. KG") is None
    assert contact.relation({"status": "blocked"}, "blocked", "kniphagen-wind.de", "Windpark Kniphagen GmbH") == "own"
    home = {"status": "no_impressum", "tokens": ["weser", "stahl", "bremen"], "postcodes": []}
    assert contact.relation(home, "no_impressum", "ws-bremen.de", "Weser Stahl GmbH") == "own"
    assert contact.label_names_company("prosolar-gmbh.de", "Pro Solar GmbH")            # the whole name key
    # generic words in an imprint are not the company: a "name" verdict needs the legal-name line to agree
    other = {"status": "ok", "tokens": ["recycling", "markt", "oekonet"], "postcodes": [], "imp_legal_name": "ÖkoNet gGmbH"}
    assert contact.relation(other, "name", "oekonet.de", "Recycling Markt") == "group"
    # one address for many small operators is their installer
    assert contact.relation(ok, "mismatch", "anumar.de", "Meier Solar GbR", users=40, small_share=0.9) is None
    # website and e-mail agree: own for a domain of its own, group when many companies share it
    assert contact.relation(ok, "mismatch", "anumar.de", "Wassersportverein Hemelingen", declared_site=True) == "own"
    assert contact.relation(ok, "mismatch", "anumar.de", "Solarpark Uhyst KG", users=141, declared_site=True) == "group"


def _table(tmp_path):
    rows = [
        # 0 own site through the e-mail domain
        dict(id="a", name="Weser Stahl GmbH", email="info@weserstahl.de", phone=None, website=None, website_host=None,
             website_kind=None, website_source=None, website_verified=None, address_postcode="28237"),
        # 1 + 2 project companies writing from their manager's domain
        dict(id="b", name="Solarpark Göda GmbH & Co. KG", email="betrieb@anumar.de", phone=None, website=None,
             website_host=None, website_kind=None, website_source=None, website_verified=None, address_postcode="02633"),
        dict(id="c", name="Solarpark Demitz GmbH & Co. KG", email="betrieb@anumar.de", phone=None, website=None,
             website_host=None, website_kind=None, website_source=None, website_verified=None, address_postcode="01877"),
        # 3 a freemail address proves nothing
        dict(id="d", name="Biogas Meier GbR", email="meier@gmx.de", phone=None, website=None, website_host=None,
             website_kind=None, website_source=None, website_verified=None, address_postcode="27404"),
        # 4 dead site from the source, the e-mail domain is the live own site
        dict(id="e", name="Hansa Druck GmbH", email="post@hansadruck.de", phone=None, website="https://hansa-alt.de",
             website_host="hansa-alt.de", website_kind="own", website_source="extract", website_verified="dead",
             address_postcode="28195"),
        # 5 the phone donor and 6 the row that shares its number
        dict(id="f", name="Nordlicht Energie GmbH", email=None, phone="+49 421 555 0", website="https://nordlicht-energie.de",
             website_host="nordlicht-energie.de", website_kind="own", website_source="extract", website_verified="name+plz",
             address_postcode="28199"),
        dict(id="g", name="Nordlicht Energie GmbH Werk Zwei", email=None, phone="0421 5550", website=None, website_host=None,
             website_kind=None, website_source=None, website_verified=None, address_postcode="28199"),
        # 7 present site = e-mail domain, imprint names the manager → relation only
        dict(id="h", name="Solarpark Uhyst GmbH & Co. KG", email="betrieb@anumar.de", phone=None, website="https://anumar.de",
             website_host="anumar.de", website_kind="own", website_source="extract", website_verified="mismatch",
             address_postcode="02694"),
    ]
    gdf = gpd.GeoDataFrame(pd.DataFrame(rows), geometry=[Point(8.8, 53.08)] * len(rows), crs="EPSG:4326")
    for c in ("legal_form", "legal_name"):
        gdf[c] = pd.array([None] * len(gdf), dtype="string")
    for c in ("email", "phone", "website", "website_host", "website_kind", "website_source", "website_verified"):
        gdf[c] = gdf[c].astype("string")
    gdf["is_industrial"] = True
    gdf["state"], gdf["source"] = "Bremen", "mastr"
    gdf.to_parquet(paths.merged_parquet(tmp_path, "bremen", "4326"))


RECS = {
    "weserstahl.de": {"host": "weserstahl.de", "status": "ok", "tokens": ["weser", "stahl", "bremen"], "postcodes": ["28237"],
                      "imp_plz": "28237", "imp_legal_name": "Weser Stahl GmbH"},
    "anumar.de": {"host": "anumar.de", "status": "ok", "tokens": ["anumar", "ingolstadt"], "postcodes": ["85049"],
                  "imp_plz": "85049", "imp_legal_name": "Anumar GmbH"},
    "hansadruck.de": {"host": "hansadruck.de", "status": "ok", "tokens": ["hansa", "druck"], "postcodes": ["28195"],
                      "imp_plz": "28195", "imp_legal_name": "Hansa Druck GmbH"},
    "nordlicht-energie.de": {"host": "nordlicht-energie.de", "status": "ok", "tokens": ["nordlicht", "energie", "werk", "zwei"],
                             "postcodes": ["28199"], "imp_plz": "28199", "imp_legal_name": "Nordlicht Energie GmbH"},
}


def test_run_routes_repair_and_rerun(tmp_path, monkeypatch):
    _table(tmp_path)
    dead = {"host": "hansa-alt.de", "status": "dead", "tokens": [], "postcodes": []}
    pd.DataFrame([*RECS.values(), dead]).to_parquet(impressum.cache_parquet(tmp_path), index=False)
    asked = []

    def fake_fetch(data_root, hosts, workers=8, tag=""):
        asked.append(sorted(hosts))
        return {h: RECS[h] for h in hosts if h in RECS}

    from geoextract import export
    monkeypatch.setattr(impressum, "fetch_hosts", fake_fetch)
    monkeypatch.setattr(export, "write_summary", lambda *a, **k: tmp_path / "summary.json")   # needs the full contract
    out = contact.run(tmp_path, "bremen").set_index("id")
    assert "gmx.de" not in asked[0] and "anumar.de" in asked[0]
    assert out.at["a", "website"] == "https://weserstahl.de" and out.at["a", "website_source"] == "email"
    assert out.at["a", "website_relation"] == "own" and out.at["a", "website_verified"] == "name+plz"
    assert out.at["a", "legal_name"] == "Weser Stahl GmbH"
    for i in ("b", "c"):                                   # the manager's site, marked as such
        assert out.at[i, "website"] == "https://anumar.de" and out.at[i, "website_relation"] == "group"
        assert out.at[i, "website_kind"] == "group" and out.at[i, "website_verified"] == "mismatch"
        assert pd.isna(out.at[i, "legal_name"])            # the manager's name is not the company's
    assert pd.isna(out.at["d", "website"])
    assert out.at["e", "website"] == "https://hansadruck.de" and out.at["e", "website_replaced"] == "https://hansa-alt.de"
    assert out.at["e", "website_replaced_source"] == "extract" and out.at["e", "website_relation"] == "own"
    assert out.at["g", "website"] == "https://nordlicht-energie.de" and out.at["g", "website_source"] == "phone"
    assert out.at["f", "website_relation"] == "own" and out.at["f", "website_source"] == "extract"
    assert out.at["h", "website_source"] == "extract" and out.at["h", "website_relation"] == "group"   # three companies share it
    # a second run undoes the first and arrives at the same table
    again = contact.run(tmp_path, "bremen").set_index("id")
    cols = ["website", "website_kind", "website_source", "website_relation", "website_verified", "website_replaced"]
    pd.testing.assert_frame_equal(out[cols], again[cols])
