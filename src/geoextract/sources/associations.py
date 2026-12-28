"""Member lists of industry associations → one source table (2026-12-28).

Input: ``data/raw/associations/<key>/members.csv``, one file per association, written by
the fetch scripts in ``scripts/fetch_sources/associations/`` (columns: association,
member_name, site_name, street, postcode, town, state, country, website, category,
membership_type, profile_url, source_url, extra). No download happens here.

Output: ``geoextract/src_associations/src_associations_DE_4326.parquet`` — one record per
member row with a stable id ``assoc_<key>_<hash>`` and a WZ hint. A membership says which
SECTOR a company belongs to; the hint (WZ 2025 division or group) is evidence for the
classifier, not a classification. Supporting members get no hint: a supplier or consultant
of the cement association is not a cement maker.

The records are attached to the merged table by ``geoextract attach`` (attach.py).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from .. import paths

SOURCE = "associations"
PREFIX = "assoc_"

# key → (short label, full name, WZ 2025 hint; "" = the membership covers several sectors)
ASSOCIATIONS: dict[str, tuple[str, str, str]] = {
    "vdma": ("VDMA", "Verband Deutscher Maschinen- und Anlagenbau", "28"),
    "vci": ("VCI", "Verband der Chemischen Industrie", "20"),
    "vda": ("VDA", "Verband der Automobilindustrie", "29"),
    "spectaris": ("SPECTARIS", "Verband für Optik, Photonik, Analysen- und Medizintechnik", "26.7|32.5"),
    "bdew": ("BDEW", "Bundesverband der Energie- und Wasserwirtschaft", "35|36"),
    "agfw": ("AGFW", "Energieeffizienzverband für Wärme, Kälte und KWK", "35.3"),
    "bsw": ("BSW Solar", "Bundesverband Solarwirtschaft", ""),
    "bvse": ("bvse", "Bundesverband Sekundärrohstoffe und Entsorgung", "38"),
    "biogas": ("FV Biogas", "Fachverband Biogas (Firmenmitglieder)", ""),
    "ik": ("IK", "Industrievereinigung Kunststoffverpackungen", "22.2"),
    "prok": ("pro-K", "Industrieverband langlebige Kunststoffprodukte", "22.2"),
    "milch": ("MIV", "Milchindustrie-Verband", "10.5"),
    "papier": ("Papier", "Die Papierindustrie", "17.1"),
    "glas": ("BV Glas", "Bundesverband Glasindustrie", "23.1"),
    "kalk": ("BV Kalk", "Bundesverband der Deutschen Kalkindustrie", "23.5"),
    "keramik": ("Keramik", "Verbände der Keramischen Industrie", "23.2|23.3|23.4"),
    "stahl": ("WV Stahl", "Wirtschaftsvereinigung Stahl", "24.1"),
    "zement": ("VDZ", "Verein Deutscher Zementwerke", "23.5"),
    "en2x": ("en2x", "Wirtschaftsverband Fuels und Energie", "19.2"),
    "guss": ("BDG", "Bundesverband der Deutschen Gießerei-Industrie (Gießereisuche)", "24.5"),
}
LABELS = {k: v[0] for k, v in ASSOCIATIONS.items()}

# a membership of this kind says nothing about the member's own sector
_SUPPORTER_RE = re.compile(r"förder|foerder|außerordentlich|ausserordentlich|körperschaftlich|sondermitglied|"
                           r"ohne mitgliedskennzeichen|ruht", re.IGNORECASE)
_VDA_GROUP = (("(1)", "29.1"), ("(2)", "29.2"), ("(3)", "29.3"))
_KERAMIK = (("fliese", "23.3"), ("kachel", "23.3"), ("geschirr", "23.4"), ("sanitär", "23.4"), ("technische", "23.4"))


def source_parquet(data_root: Path) -> Path:
    return paths.source_parquet(data_root, SOURCE, "DE")


def wz_hint(key: str, category: object, membership_type: object) -> str | None:
    """WZ 2025 division / group suggested by the membership, or None."""
    cat = str(category or "").lower()
    if _SUPPORTER_RE.search(str(membership_type or "")) or _SUPPORTER_RE.search(cat):
        return None
    base = ASSOCIATIONS.get(key, ("", "", ""))[2]
    if key == "vda":
        base = next((code for mark, code in _VDA_GROUP if mark in cat), base)
    elif key == "keramik":
        base = next((code for word, code in _KERAMIK if word in cat), base)
    return base or None


def _record_id(key: str, name: str, postcode: str, site: str, street: str) -> str:
    h = hashlib.sha1("|".join((name, postcode, site, street)).lower().encode()).hexdigest()[:10]
    return f"{PREFIX}{key}_{h}"


def _coords(extra: str) -> tuple[float | None, float | None]:
    """Coordinates a list shows itself (the steel association's map)."""
    try:
        d = json.loads(extra) if extra else {}
        return float(d["lat"]), float(d["lon"])
    except (ValueError, KeyError, TypeError):
        return None, None


def load_members(data_root: Path) -> pd.DataFrame:
    """Every member row of every fetched list, with id, label and WZ hint."""
    frames = []
    for key in ASSOCIATIONS:
        f = paths.raw_dir(data_root) / "associations" / key / "members.csv"
        if f.exists():
            df = pd.read_csv(f, dtype=str, keep_default_na=False)
            df["association"] = key
            frames.append(df)
    if not frames:
        return pd.DataFrame()
    m = pd.concat(frames, ignore_index=True)
    m = m[m["member_name"].str.strip() != ""].reset_index(drop=True)
    m["id"] = [_record_id(k, n, p, s, st) for k, n, p, s, st in
               zip(m["association"], m["member_name"], m["postcode"], m["site_name"], m["street"])]
    m = m.drop_duplicates("id").reset_index(drop=True)
    m["association_label"] = m["association"].map(LABELS)
    m["association_name"] = m["association"].map(lambda k: ASSOCIATIONS[k][1])
    m["wz_hint"] = [wz_hint(k, c, t) for k, c, t in zip(m["association"], m["category"], m["membership_type"])]
    xy = [_coords(e) for e in m["extra"]]
    m["latitude"] = [a for a, _ in xy]
    m["longitude"] = [b for _, b in xy]
    for c in m.columns:
        if m[c].dtype == object and c not in ("latitude", "longitude"):
            m[c] = m[c].replace("", pd.NA).astype("string")
    return m


def write_source(data_root: Path) -> Path | None:
    m = load_members(data_root)
    if m.empty:
        return None
    dest = source_parquet(data_root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    lead = ["id", "association", "association_label", "association_name", "member_name", "site_name", "street",
            "postcode", "town", "state", "country", "website", "category", "membership_type", "wz_hint"]
    m[lead + [c for c in m.columns if c not in lead]].rename(columns={"state": "member_state"}).to_parquet(dest, index=False)
    return dest


def records(data_root: Path) -> pd.DataFrame:
    """The records in the shape attach.py matches: id, name, alt_names, street, postcode, town,
    website, latitude, longitude, industrial + the columns summarise() reads."""
    m = load_members(data_root)
    if m.empty:
        return m
    out = pd.DataFrame({
        "id": m["id"], "name": m["member_name"], "alt_names": [[] for _ in range(len(m))],
        "street": m["street"], "postcode": m["postcode"], "town": m["town"], "website": m["website"],
        "country": m["country"], "latitude": m["latitude"], "longitude": m["longitude"],
        "industrial": m["wz_hint"].notna(), "association": m["association"], "category": m["category"],
        "wz_hint": m["wz_hint"],
    })
    return out


SUMMARY_COLUMNS = ("assoc_keys", "assoc_category", "assoc_wz_hint")


def summarise(recs: pd.DataFrame) -> dict[str, object]:
    """Company-row columns from the member records linked to one company."""
    cats = [c for c in pd.unique(recs["category"].dropna()) if c]
    hints = sorted({h for v in recs["wz_hint"].dropna() for h in str(v).split("|") if h})
    return {"assoc_keys": "+".join(sorted(set(recs["association"]))),
            "assoc_category": (" | ".join(cats)[:400] or None),
            "assoc_wz_hint": "|".join(hints) or None}
