"""Stage 3h write steps: language-model verdicts, hand check, kept candidates, resumable progress."""
import json

import geopandas as gpd
import pandas as pd
from shapely.geometry import Point

from geoextract import export, paths, schema
from geoextract.web import tophit


def _row(i, name, host=None, verified=None, relation=None, source="extract"):
    return {"id": f"mastr_{i}", "name": name, "latitude": 53.1, "longitude": 8.8,
            "website": f"https://{host}" if host else None, "website_host": host, "website_kind": "own" if host else None,
            "website_source": source if host else None, "website_verified": verified, "website_relation": relation}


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


def _case(name, *domains):
    return {"name": name, "town": "Bremen", "search_results": [{"url": f"https://www.{d}/kontakt"} for d in domains],
            "candidates": [{"domain": d, "best_rank": 1, "pages": []} for d in domains], "rule_result": None}


def _files(tmp_path, cases, verdicts):
    cf, vf = tmp_path / "cases.jsonl", tmp_path / "verdicts.json"
    cf.write_text("\n".join(json.dumps(c) for c in cases) + "\n")
    vf.write_text(json.dumps(verdicts))
    return cf, vf


def test_apply_judgement_writes_only_confident_verdicts_on_known_domains(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "write_summary", lambda *a, **k: tmp_path / "summary.json")
    _table(tmp_path, [_row(1, "Alpha GmbH"), _row(2, "Beta GmbH"), _row(3, "Gamma GmbH"), _row(4, "Delta GmbH"),
                      _row(5, "Epsilon GmbH", "portal.de", "site_mention", "group", source="search_hit"),
                      _row(6, "Zeta GmbH", "zeta.de", "name+plz", "own")])
    cases = [_case("Alpha GmbH", "alpha.de"), _case("Beta GmbH", "konzern.com"), _case("Gamma GmbH", "gamma.de"),
             _case("Delta GmbH", "delta.de"), _case("Epsilon GmbH", "portal.de"), _case("Zeta GmbH", "zeta-neu.de")]
    verdicts = [
        {"case": 1, "company": "Alpha GmbH", "verdict": "own", "website": "https://alpha.de", "confidence": "high"},
        {"case": 2, "company": "Beta  GmbH", "verdict": "group", "website": "https://konzern.com/beta", "confidence": "medium"},
        {"case": 3, "company": "Gamma GmbH", "verdict": "own", "website": "https://erfunden.de", "confidence": "high"},   # not in the case
        {"case": 4, "company": "Delta GmbH", "verdict": "own", "website": "https://delta.de", "confidence": "low"},
        {"case": 5, "company": "Epsilon GmbH", "verdict": "none", "website": None, "confidence": "high"},
        {"case": 6, "company": "Zeta GmbH", "verdict": "own", "website": "https://zeta-neu.de", "confidence": "high"},   # row is verified: no target
    ]
    cf, vf = _files(tmp_path, cases, verdicts)
    review = tmp_path / "review.csv"
    out = tophit.apply_judgement(tmp_path, "bremen", "mastr", cf, vf, review=review).set_index("id")

    assert out.at["mastr_1", "website"] == "https://alpha.de" and out.at["mastr_1", "website_relation"] == "own"
    assert out.at["mastr_1", "website_verified"] == tophit.JUDGED and out.at["mastr_1", "website_source"] == "llm_judge"
    assert out.at["mastr_2", "website_host"] == "konzern.com" and out.at["mastr_2", "website_kind"] == "group"
    assert pd.isna(out.at["mastr_3", "website"]) and pd.isna(out.at["mastr_4", "website"])
    # a confident "none" takes the unverified search hit away, but the site is kept as a candidate
    assert pd.isna(out.at["mastr_5", "website"]) and out.at["mastr_5", "website_candidate"] == "https://portal.de"
    assert out.at["mastr_6", "website"] == "https://zeta.de" and out.at["mastr_6", "website_verified"] == "name+plz"
    actions = pd.read_csv(review).set_index("case")["action"].to_dict()
    assert actions[1] == "written" and actions[3].startswith("hand check: address not in") and actions[4] == "hand check"
    assert actions[5] == "search hit removed"


def test_apply_judgement_dry_run_and_wrong_company(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "write_summary", lambda *a, **k: tmp_path / "summary.json")
    _table(tmp_path, [_row(1, "Alpha GmbH"), _row(2, "Beta GmbH")])
    cf, vf = _files(tmp_path, [_case("Alpha GmbH", "alpha.de"), _case("Beta GmbH", "beta.de")], [
        {"case": 1, "company": "Alpha GmbH", "verdict": "own", "website": "https://alpha.de", "confidence": "high"},
        {"case": 2, "company": "Alpha GmbH", "verdict": "own", "website": "https://beta.de", "confidence": "high"}])   # shifted case number
    dry = tophit.apply_judgement(tmp_path, "bremen", "mastr", cf, vf, dry_run=True)
    assert dry["website"].isna().all()
    out = tophit.apply_judgement(tmp_path, "bremen", "mastr", cf, vf).set_index("id")
    assert out.at["mastr_1", "website"] == "https://alpha.de" and pd.isna(out.at["mastr_2", "website"])


def test_apply_hand_reaches_unconfirmed_rows_only_with_the_switch(tmp_path, monkeypatch):
    monkeypatch.setattr(export, "write_summary", lambda *a, **k: tmp_path / "summary.json")
    rows = [_row(1, "Alpha GmbH"), _row(2, "Beta GmbH", "beta-alt.de", "no_impressum"), _row(3, "Gamma GbR", "gamma-alt.de", "plz"),
            _row(4, "Delta GmbH", "delta.de", "name+plz", "own"), _row(5, "Offen GmbH")]
    hand = tmp_path / "hand.json"
    hand.write_text(json.dumps([
        {"name": "Alpha GmbH", "verdict": "own", "website": "https://alpha.de"},
        {"name": "Beta GmbH", "verdict": "group", "website": "https://konzern.com"},
        {"name": "Gamma GbR", "verdict": "no_website"},
        {"name": "Delta GmbH", "verdict": "own", "website": "https://falsch.de"},
        {"name": "Offen GmbH", "verdict": "unclear"}]))

    _table(tmp_path, rows)
    out = tophit.apply_hand(tmp_path, "bremen", "mastr", hand).set_index("id")
    assert out.at["mastr_1", "website"] == "https://alpha.de" and out.at["mastr_1", "website_verified"] == tophit.HAND
    assert out.at["mastr_2", "website"] == "https://beta-alt.de" and out.at["mastr_3", "website"] == "https://gamma-alt.de"

    _table(tmp_path, rows)
    out = tophit.apply_hand(tmp_path, "bremen", "mastr", hand, unconfirmed=True).set_index("id")
    assert out.at["mastr_2", "website"] == "https://konzern.com" and out.at["mastr_2", "website_relation"] == "group"
    assert out.at["mastr_2", "website_source"] == "hand_check"
    # "no website exists": the unconfirmed site leaves the website field, but is kept as a candidate
    assert pd.isna(out.at["mastr_3", "website"]) and out.at["mastr_3", "website_absent"] == tophit.HAND
    assert out.at["mastr_3", "website_candidate"] == "https://gamma-alt.de"
    assert out.at["mastr_4", "website"] == "https://delta.de"                      # an imprint-verified row is never a target
    assert pd.isna(out.at["mastr_5", "website"]) and pd.isna(out.at["mastr_5", "website_absent"])
    # the hand-checked "no website exists" row is no search target afterwards
    assert not tophit.targets(out.reset_index(), "mastr")[out.index.get_loc("mastr_3")]


def test_revise_keeps_a_refused_site_as_candidate():
    df = pd.DataFrame([_row(1, "Windpark Raa-Besenbek Nord GmbH & Co. KG", "repowermap.org", "site_mention", "group", source="search_hit"),
                       _row(2, "Nord-West Kartonagen GmbH & Co. KG", "nw-kartonagen.de", "site_mention", "group", source="search_hit")])
    df["imp_url"] = None
    out = tophit.revise(df, pd.Series(True, index=df.index), set())
    assert out == {"site_mention → None": 1}
    assert pd.isna(df.at[0, "website"]) and df.at[0, "website_candidate"] == "https://repowermap.org"
    assert df.at[1, "website"] == "https://nw-kartonagen.de" and pd.isna(df.at[1, "website_candidate"])


def test_label_related_accepts_abbreviation_domains():
    places = {"korbach", "paderborn", "hamlar"}
    assert tophit.label_related("SME Kraftwerke GmbH", "sme-hamlar.de", places)                       # capital-letter short word
    assert tophit.label_related("NET Windenergie GmbH", "netwind.net", places)
    assert tophit.label_related("Verbands-Energie-Werk Gesellschaft für Erneuerbare Energien mbH", "vew-korbach.de", places)   # initials
    assert tophit.label_related("Food an Beverage Logistics Paderborn GmbH", "fb-logistics.de", places)   # two initials + a name word
    assert not tophit.label_related("Windpark Raa-Besenbek Nord GmbH & Co. KG", "repowermap.org", places)
    assert not tophit.label_related("Agrar GmbH Korbach", "gemeinde-korbach.de", places)              # only the town is shared
    assert not tophit.label_related("Solar Hof GmbH", "sh-netz.com", places)                          # two initials alone are too little


def test_load_progress_ignores_a_torn_last_line(tmp_path):
    p = tmp_path / "run.progress.jsonl"
    p.write_text(json.dumps({"name": "Alpha GmbH", "best": {"verdict": "name", "url": "https://alpha.de"}, "pages": [{"domain": "alpha.de"}]})
                 + "\n" + json.dumps({"name": "Beta GmbH", "best": None, "pages": None}) + "\n" + '{"name": "Gamma GmbH", "best": {"verd')
    done, pages = tophit.load_progress(p)
    assert set(done) == {"Alpha GmbH", "Beta GmbH"} and done["Beta GmbH"] is None
    assert pages == {"Alpha GmbH": [{"domain": "alpha.de"}]}
