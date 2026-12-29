"""attach.py: association member lists and emissions-trading installations on the merged table."""
import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from geoextract import attach, schema
from geoextract.sources import associations, ets


def _table():
    rows = [
        ("osm_node/1", "Muster Maschinenbau GmbH", "28195", "Bremen", None, "osm"),
        ("osm_node/2", "Muster Maschinenbau GmbH", "80331", "München", None, "osm"),
        ("mastr_A", "Stadtwerke Beispiel GmbH", "28199", "Bremen", "https://www.sw-beispiel.de", "mastr"),
        ("ied_7", "Zementwerk Nord", "28197", "Bremen", None, "ied"),
        ("osm_node/5", "Müller", "28195", "Bremen", None, "osm"),
    ]
    df = pd.DataFrame(rows, columns=["id", "name", "address_postcode", "address_city", "website", "source"])
    gdf = gpd.GeoDataFrame(df, geometry=[Point(8.8, 53.08)] * len(df), crs="EPSG:4326")
    gdf["latitude"], gdf["longitude"] = 53.08, 8.8
    gdf = schema.conform(gdf)
    gdf["website_absent"] = pd.array([None, None, None, None, "directories_only"], dtype="string")
    return gdf


def _recs(rows):
    cols = ["id", "name", "alt_names", "street", "postcode", "town", "website", "country", "latitude", "longitude", "industrial"]
    df = pd.DataFrame(rows, columns=cols)
    df["association"], df["category"], df["wz_hint"] = "vdma", None, "28"
    return df


def test_match_prefers_the_postcode_and_keeps_bare_names_rare():
    gdf = _table()
    recs = _recs([
        ("assoc_vdma_a", "Muster Maschinenbau GmbH", [], "Weg 1", "28195", "Bremen", "https://muster.de", None, None, None, True),
        ("assoc_vdma_b", "Stadtwerke Beispiel", [], None, None, "Bremen", "https://sw-beispiel.de", None, None, None, True),
        ("assoc_vdma_c", "Zement-Werk Nord GmbH", [], "Hafen 3", "28197", "Bremen", None, None, None, None, True),
        ("assoc_vdma_d", "Müller Verpackungen GmbH", [], "Weg 9", "28195", "Bremen", None, None, None, None, True),
    ])
    links = attach.match(recs, attach.table_view(gdf), site_level=False)
    got = {r: (set(gdf.loc[g["row"], "id"]), int(g["tier"].min())) for r, g in links.groupby("rec")}
    assert got["assoc_vdma_a"] == ({"osm_node/1"}, 1)            # the München namesake is not linked
    assert got["assoc_vdma_b"] == ({"mastr_A"}, 2)               # same name in the same town
    assert got["assoc_vdma_c"] == ({"ied_7"}, 3)                 # close name inside the postcode
    assert "assoc_vdma_d" not in got                             # one shared word is no match


def test_a_site_record_needs_its_own_postcode():
    gdf = _table()
    recs = _recs([("ets_1", "Muster Maschinenbau GmbH", ["Heizwerk Süd"], "Weg 1", "20095", "Hamburg", None, "DE", 53.5, 10.0, True)])
    assert attach.match(recs, attach.table_view(gdf), site_level=True).empty


def test_a_plant_name_inside_a_neighbours_name_is_no_match_and_a_site_gets_one_row():
    gdf = _table()
    gdf.loc[len(gdf)] = gdf.iloc[3]
    gdf.loc[len(gdf) - 1, ["id", "name", "source"]] = ["osm_node/9", "Liebherr-Werk Bremen GmbH", "osm"]
    gdf.loc[len(gdf)] = gdf.iloc[3]
    gdf.loc[len(gdf) - 1, ["id", "name", "source"]] = ["mastr_Z", "Zementwerk Nord GmbH", "mastr"]
    recs = _recs([
        ("ets_1", "Ziegel AG", ["Werk Bremen"], "Hafen 1", "28197", "Bremen", None, "DE", None, None, True),
        ("ets_2", "Zementwerk Nord GmbH", ["Ofen 1"], "Hafen 3", "28197", "Bremen", None, "DE", None, None, True),
    ])
    links = attach.match(recs, attach.table_view(gdf), site_level=True)
    assert set(links["rec"]) == {"ets_2"} and len(links) == 1
    assert gdf.loc[links["row"].iloc[0], "id"] == "ied_7"        # the industrial-emissions row carries the site


def test_match_by_location_finds_the_same_name_under_another_postcode():
    gdf = _table()
    recs = _recs([
        ("ets_5", "Zementwerk Nord GmbH", [], "Hafen 3", "28237", "Bremen", None, "DE", 53.081, 8.801, True),
        ("ets_6", "Ganz Anderes Werk AG", [], "Hafen 4", "28237", "Bremen", None, "DE", 53.081, 8.801, True),
        ("ets_7", "Zementwerk Nord GmbH", [], "Weit weg 1", "20095", "Hamburg", None, "DE", 53.55, 10.0, True),
    ])
    near = attach.match_nearby(recs, gdf, {}, site_level=True)
    assert list(near["rec"]) == ["ets_5"] and gdf.loc[near["row"].iloc[0], "id"] == "ied_7"


def test_link_writes_ids_source_summary_and_a_missing_website_only():
    gdf = _table()
    recs = _recs([
        ("assoc_vdma_a", "Muster Maschinenbau GmbH", [], "Weg 1", "28195", "Bremen", "https://muster.de", None, None, None, True),
        ("assoc_vdma_b", "Stadtwerke Beispiel", [], None, None, "Bremen", "https://other.de", None, None, None, True),
    ])
    links = attach.match(recs, attach.table_view(gdf), site_level=False)
    stats = attach.link(gdf, recs, links, "associations")
    a, b = gdf[gdf["id"] == "osm_node/1"].iloc[0], gdf[gdf["id"] == "mastr_A"].iloc[0]
    assert a["member_ids"] == "osm_node/1|assoc_vdma_a" and a["source"] == "associations+osm" and a["source_count"] == 2
    assert a["assoc_keys"] == "vdma" and a["assoc_wz_hint"] == "28" and bool(a["is_industrial"])
    assert a["website"] == "https://muster.de" and a["website_source"] == "associations" and a["website_kind"] == "own"
    assert b["website"] == "https://www.sw-beispiel.de"           # an existing site is never replaced
    assert stats["websites_written"] == 1

    back = attach.reset(gdf, ("associations",))
    a = back[back["id"] == "osm_node/1"].iloc[0]
    assert pd.isna(a["member_ids"]) and a["source"] == "osm" and a["source_count"] == 1
    assert pd.isna(a["website"]) and pd.isna(a["assoc_keys"])


def test_reset_drops_appended_rows_and_keeps_a_verified_site():
    gdf = _table()
    gdf.loc[len(gdf)] = gdf.iloc[0]
    gdf.loc[len(gdf) - 1, ["id", "source"]] = ["assoc_vdma_x", "associations"]
    gdf["website_source"] = pd.array([None] * len(gdf), dtype="string")
    gdf["website_verified"] = pd.array([None] * len(gdf), dtype="string")
    gdf.loc[0, ["website", "website_source", "website_verified"]] = ["https://muster.de", "associations", "name+plz"]
    back = attach.reset(gdf, ("associations", "ets"))
    assert "assoc_vdma_x" not in set(back["id"])
    assert back.iloc[0]["website"] == "https://muster.de"


def test_new_rows_group_one_company_per_name_and_postcode():
    recs = _recs([
        ("assoc_vdma_n1", "Neu & Co. KG", [], "Hauptstr. 12a", "28195", "Bremen", "https://neu.example", "Deutschland", 53.08, 8.8, True),
        ("assoc_vci_n2", "Neu & Co. KG", [], "Hauptstr. 12a", "28195", "Bremen", None, None, 53.08, 8.8, True),
        ("assoc_vdma_f", "Ausland AG", [], "Rue 1", "75001", "Paris", None, "Frankreich", 48.8, 2.3, True),
        ("assoc_vdma_u", "Ohne Ort GmbH", [], None, None, None, None, None, None, None, True),
    ])
    recs["located_by"] = ["source", "source", "source", "none"]
    new = attach.new_rows(recs, "associations", None)
    assert len(new) == 1
    r = new.iloc[0]
    assert r["member_ids"] == "assoc_vdma_n1|assoc_vci_n2" and r["source"] == "associations" and r["source_count"] == 1
    assert (r["address_street"], r["address_housenumber"]) == ("Hauptstr.", "12a")
    assert r["address_full"] == "Hauptstr. 12a, 28195 Bremen" and r["website_source"] == "associations"


def test_split_street_and_hints():
    assert attach.split_street("Am Diecksbarg") == ("Am Diecksbarg", None)
    assert attach.split_street("Kaiser-Wilhelm-Str. 100") == ("Kaiser-Wilhelm-Str.", "100")
    assert associations.wz_hint("vda", "(3) Hersteller von Teilen und Zubehör", "Mitglieder") == "29.3"
    assert associations.wz_hint("zement", None, "Außerordentliches Mitglied") is None
    assert associations.wz_hint("bsw", "type: photovoltaik", None) is None
    assert ets.activity_group("Production or processing of non-ferrous metals") == "metals"
    assert ets.activity_group("Combustion of fuels") == "energy"
    assert ets.activity_group("Production of paper or cardboard") == "paper"


def test_ets_summary_sums_the_newest_year_and_names_the_largest_emitter():
    recs = pd.DataFrame({"id": ["ets_1", "ets_2"], "activity": ["Combustion of fuels", "Production of cement clinker"],
                         "activity_group": ["energy", "minerals"], "emissions_t": [10.0, 90.0],
                         "emissions_year": ["2025", "2025"], "nace_rev2": ["35.11", "23.51"]})
    s = ets.summarise(recs)
    assert s["ets_ids"] == "1|2" and s["ets_emissions_t"] == 100.0 and s["ets_group"] == "minerals"
    assert s["ets_nace_rev2"] == "23.51|35.11"


def test_verify_judges_only_the_sites_the_stage_wrote(tmp_path, monkeypatch):
    from geoextract import export
    from geoextract.web import impressum

    gdf = _table()
    gdf.loc[0, ["website", "website_host", "website_source", "website_kind"]] = ["https://muster.de", "muster.de", "associations", "own"]
    gdf.loc[2, ["website_host", "website_source", "website_verified"]] = ["sw-beispiel.de", "osm", "name+plz"]
    export.write_merged(gdf, tmp_path, "t")
    asked = []

    def fake(root, hosts, workers=8, tag=""):
        asked.extend(hosts)
        return {h: {"host": h, "status": "dead"} for h in hosts}

    monkeypatch.setattr(impressum, "fetch_hosts", fake)
    out = attach.verify(tmp_path, "t").set_index("id")
    assert asked == ["muster.de"]
    assert out.loc["osm_node/1", "website_verified"] == "dead" and out.loc["osm_node/1", "website"] == "https://muster.de"
    assert out.loc["mastr_A", "website_verified"] == "name+plz"      # a site of another stage is not touched
