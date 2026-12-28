"""Stage 3f: websites from rows with the same name / the same brand word (no network)."""
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from geoextract import export, paths, schema
from geoextract.web import siblings


def _table(tmp_path, rows):
    df = pd.DataFrame(rows)
    df["source"] = "abwaerme"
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
    return p


def _row(i, name, host=None, verified=None, relation=None, city="Bremen"):
    return {"id": f"abw_{i}", "name": name, "address_city": city, "latitude": 53.1, "longitude": 8.8,
            "website": f"https://{host}" if host else None, "website_host": host, "website_kind": "own" if host else None,
            "website_source": "extract" if host else None, "website_verified": verified, "website_relation": relation}


def test_brand_token():
    assert siblings.brand_token("Kaufland Vertrieb 46 GmbH & Co. KG", set()) == "kaufland"
    assert siblings.brand_token("Deutsche See GmbH", set()) is None          # 'deutsch…' names no brand
    assert siblings.brand_token("Bremen Recycling GmbH", {"bremen"}) is None  # a place
    assert siblings.brand_token("ABC Werk GmbH", set()) is None               # too short


def test_same_name_and_group_name(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "write_summary", lambda *a, **k: tmp_path / "summary.json")
    rows = [_row(1, "Muster Foodservice Stiftung & Co. KG", "muster-food.de", "name+plz", "own"),
            _row(2, "Muster Foodservice Stiftung & Co. KG"),                 # same name → copied
            _row(3, "Zwei Seiten GmbH", "seite-a.de", "name", "own"),
            _row(4, "Zwei Seiten GmbH", "seite-b.de", "name", "own"),
            _row(5, "Zwei Seiten GmbH"),                                     # donors disagree → nothing
            _row(6, "Tote Seite GmbH", "tot.de", "dead", None),
            _row(7, "Tote Seite GmbH"),                                      # dead donor → nothing
            _row(20, "Kaufmarkt Vertrieb 46 GmbH & Co. KG")]                 # brand word → group site
    rows += [_row(30 + k, f"Kaufmarkt Filiale {k}", "kaufmarkt.de", "name", "own") for k in range(5)]
    rows += [_row(40, "Thomas Meier GmbH")]
    rows += [_row(50 + k, f"Thomas Philipps Markt {k}", "thomas-philipps.de", "name", "own") for k in range(5)]
    _table(tmp_path, rows)
    out = siblings.run(tmp_path, "bremen").set_index("id")
    assert out.at["abw_2", "website_host"] == "muster-food.de"
    assert out.at["abw_2", "website_source"] == "same_name" and out.at["abw_2", "website_relation"] == "own"
    assert out.at["abw_2", "website_verified"] == "name"                    # the donor's postcode is not ours
    assert pd.isna(out.at["abw_5", "website"]) and pd.isna(out.at["abw_7", "website"])
    assert out.at["abw_20", "website_host"] == "kaufmarkt.de"
    assert out.at["abw_20", "website_source"] == "group_name" and out.at["abw_20", "website_relation"] == "group"
    assert pd.isna(out.at["abw_40", "website"])                             # a first name is no brand
    again = siblings.run(tmp_path, "bremen").set_index("id")                 # idempotent
    assert again["website_host"].fillna("").equals(out["website_host"].fillna(""))


def test_plan_prefix_wants_a_site_after_the_company_name():
    by_key = {siblings.normalize_name("Röben Tonbaustoffe GmbH"): "roeben.com", siblings.normalize_name("Green Energy GmbH"): "green.de",
              siblings.normalize_name("Sailer GmbH"): "sailergmbh.de"}
    plz_of = {siblings.normalize_name("Sailer GmbH"): {"86150"}}
    rows = [(1, "Röben Tonbaustoffe GmbH Ziegelei Werk Querenstede", "26160"), (2, "Röben Tonbaustoffe GmbH, Querenstede", "26160"),
            (3, "Green Energy Bauernsand GmbH & Co. KG", "99999"), (4, "Sailer GbR", "80331"), (5, "Sailer GbR", "86150"),
            (6, "Green Energy - Stückenredder", "99999")]
    out = siblings.plan_prefix(rows, by_key, plz_of)
    assert set(out) == {1, 2, 5}          # a site word, a separator, the same postcode; a longer other name and a namesake stay out


def test_plan_parent_takes_the_operating_company_of_an_installation():
    by_key = {siblings.normalize_name("Abfallwirtschaft Süd AöR"): "awsas.de"}
    ops = {"ied_1": "Abfallwirtschaft Süd AöR", "ied_2": "Deponie Nord", "ied_3": "Unbekannt GmbH"}
    rows = [(1, "Deponie Nißma", "ied_1", None), (2, "Deponie Nord", "osm_way/1", "osm_way/1|ied_2"), (3, "Deponie Drei", "ied_3", None)]
    assert siblings.plan_parent(rows, ops, by_key) == {1: siblings.normalize_name("Abfallwirtschaft Süd AöR")}
