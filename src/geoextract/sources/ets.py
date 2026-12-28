"""EU emissions trading (EU ETS), German stationary installations → one source table (2026-12-28).

Input (written by ``scripts/fetch_sources/ets/fetch_ets.sh``, no download here):
``data/raw/ets/installations_DE.csv`` + ``emissions_DE.csv`` (Union Registry of the European
Commission, CC BY 4.0, joined with the installation list of the German authority DEHSt) and,
if present, ``source/euets_info/eutl_*.zip`` (euets.info, a research extraction of the same
registry: coordinates from a geocoding service and a NACE Rev. 2 code per installation taken
from the carbon-leakage lists — both are that project's estimates, not registry fields).

Output: ``geoextract/src_ets/src_ets_DE_4326.parquet`` (one record per installation, id
``ets_<registry id>``) and ``src_ets/ets_raw_DE.parquet`` (one verbatim record per
installation and year: verified emissions, allocation, surrendered units).
Aircraft, maritime and fuel-release entries are left out: they are no sites.
"""
from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pandas as pd

from .. import paths, rawrecords

SOURCE = "ets"
PREFIX = "ets_"
APPEND_SINCE = 2021                       # first year of the current trading period

# registry activity → display group (the IED row's group names, so the map colours agree)
_GROUPS = (
    ("combustion", "energy"), ("refin", "energy"), ("coke", "energy"),
    ("pig iron", "metals"), ("steel", "metals"), ("ferrous", "metals"), ("aluminium", "metals"), ("metal ore", "metals"),
    ("cement", "minerals"), ("lime", "minerals"), ("glass", "minerals"), ("ceramic", "minerals"),
    ("mineral wool", "minerals"), ("gypsum", "minerals"),
    ("pulp", "paper"), ("paper", "paper"),
    ("chemical", "chemicals"), ("ammonia", "chemicals"), ("nitric", "chemicals"), ("adipic", "chemicals"),
    ("glyoxal", "chemicals"), ("soda ash", "chemicals"), ("carbon black", "chemicals"), ("hydrogen", "chemicals"),
)


def activity_group(activity: object) -> str | None:
    if activity is None or activity is pd.NA or not str(activity).strip():
        return None
    a = str(activity).lower()
    if "non-ferrous" in a:
        return "metals"
    return next((g for word, g in _GROUPS if word in a), "other")


def raw_folder(data_root: Path) -> Path:
    return paths.raw_dir(data_root) / "ets"


def source_parquet(data_root: Path) -> Path:
    return paths.source_parquet(data_root, SOURCE, "DE")


def _euets(folder: Path) -> pd.DataFrame:
    """id, latitude, longitude, nace per German installation from the newest euets.info file."""
    zips = sorted((folder / "source" / "euets_info").glob("eutl_*.zip"))
    if not zips:
        return pd.DataFrame(columns=["iid", "eu_lat", "eu_lon", "eu_nace"])
    with zipfile.ZipFile(zips[-1]) as z:
        inst = pd.read_csv(io.BytesIO(z.read("installation.csv")), dtype=str, keep_default_na=False,
                           usecols=["id", "registry_id", "latitudeGoogle", "longitudeGoogle", "nace_id"])
    inst = inst[inst["registry_id"] == "DE"]
    return pd.DataFrame({
        "iid": inst["id"].str.replace("DE_", "", regex=False),
        "eu_lat": pd.to_numeric(inst["latitudeGoogle"], errors="coerce"),
        "eu_lon": pd.to_numeric(inst["longitudeGoogle"], errors="coerce"),
        "eu_nace": inst["nace_id"].replace("", pd.NA),
    })


def load_installations(data_root: Path) -> pd.DataFrame:
    folder = raw_folder(data_root)
    f = folder / "installations_DE.csv"
    if not f.exists():
        return pd.DataFrame()
    i = pd.read_csv(f, dtype=str, keep_default_na=False)
    i = i[i["entity_kind"] == "stationary_installation"].copy()
    em = pd.read_csv(folder / "emissions_DE.csv", dtype=str, keep_default_na=False,
                     usecols=["installation_id", "year", "verified_emissions_tco2e"])
    em["v"] = pd.to_numeric(em["verified_emissions_tco2e"], errors="coerce")
    em = em.dropna(subset=["v"])
    year = em["year"].max()                       # newest reporting year in the file
    latest = em[em["year"] == year].groupby("installation_id")["v"].sum()
    last_year = em[em["v"] > 0].groupby("installation_id")["year"].max()
    out = pd.DataFrame({
        "id": PREFIX + i["INSTALLATION_IDENTIFIER"],
        "installation_id": i["INSTALLATION_IDENTIFIER"],
        "installation_name": i["INSTALLATION_NAME"],
        "operator": i["ACCOUNT_HOLDER_NAME"],
        "operator_registration": i["ACCOUNT_HOLDER_COMPANY_REGISTRATION_NUMBER"],
        "operator_lei": i["ACCOUNT_HOLDER_LEI"],
        "permit_id": i["PERMIT_IDENTIFIER"],
        "activity": i["ACTIVITY_TYPE"],
        "activity_group": i["ACTIVITY_TYPE"].map(activity_group),
        "street": i["ADDRESS1"], "address_line_2": i["ADDRESS2"], "postcode": i["POSTAL_CODE"], "town": i["CITY"],
        "year_first_emissions": i["YEAR_OF_FIRST_EMISSIONS"], "year_last_emissions": i["YEAR_OF_LAST_EMISSIONS"],
        "account_status": i["ACCOUNT_CLOSURE"],
        "dehst_operator": i["dehst_betreiber"], "dehst_installation": i["dehst_anlagenname"],
        "dehst_activity": i["dehst_haupttaetigkeit_tehg"], "dehst_state": i["dehst_bundesland"],
        "registry_snapshot": i["SNAPSHOT_DATE"],
    }).reset_index(drop=True)
    out["emissions_year"] = year
    out["emissions_t"] = out["installation_id"].map(latest)
    out["last_year_with_emissions"] = out["installation_id"].map(last_year)
    eu = _euets(folder).drop_duplicates("iid").set_index("iid")
    out["latitude"] = out["installation_id"].map(eu["eu_lat"]) if len(eu) else pd.NA
    out["longitude"] = out["installation_id"].map(eu["eu_lon"]) if len(eu) else pd.NA
    out["coordinates_source"] = pd.Series(pd.NA, index=out.index, dtype="string").mask(
        pd.to_numeric(out["latitude"], errors="coerce").notna(), "euets.info (geocoded address)")
    out["nace_rev2"] = out["installation_id"].map(eu["eu_nace"]) if len(eu) else pd.NA
    out["nace_rev2_source"] = pd.Series(pd.NA, index=out.index, dtype="string").mask(
        out["nace_rev2"].notna(), "euets.info (carbon-leakage lists)")
    for c in out.columns:
        if out[c].dtype == object:
            out[c] = out[c].replace({"": pd.NA, "-": pd.NA}).astype("string")
    out["latitude"] = pd.to_numeric(out["latitude"], errors="coerce")
    out["longitude"] = pd.to_numeric(out["longitude"], errors="coerce")
    return out


def write_source(data_root: Path) -> Path | None:
    out = load_installations(data_root)
    if out.empty:
        return None
    dest = source_parquet(data_root)
    dest.parent.mkdir(parents=True, exist_ok=True)
    out.to_parquet(dest, index=False)
    return dest


def write_raw(data_root: Path) -> Path | None:
    """One verbatim record per installation and year (rawrecords layout)."""
    f = raw_folder(data_root) / "emissions_DE.csv"
    if not f.exists():
        return None
    em = pd.read_csv(f, dtype=str, keep_default_na=False)
    em = em[em["entity_kind"] == "stationary_installation"].copy()
    em["id"] = PREFIX + em["installation_id"]
    recs = rawrecords.rows_to_records(em, "id", "emissions", "year",
                                      drop=("installation_id", "REGISTRY_CODE", "INSTALLATION_NAME", "entity_kind", "year"))
    return rawrecords.write_records(recs, rawrecords.raw_parquet(data_root, SOURCE))


def records(data_root: Path) -> pd.DataFrame:
    """The records in the shape attach.py matches."""
    i = load_installations(data_root)
    if i.empty:
        return i
    alt = [[x for x in (a, b) if isinstance(x, str) and x] for a, b in zip(i["installation_name"], i["dehst_operator"])]
    return pd.DataFrame({
        "id": i["id"], "name": i["operator"], "alt_names": alt, "street": i["street"], "postcode": i["postcode"],
        "town": i["town"], "website": pd.Series(pd.NA, index=i.index, dtype="string"),
        "country": "DE", "latitude": i["latitude"], "longitude": i["longitude"], "industrial": True,
        "activity": i["activity"], "activity_group": i["activity_group"], "emissions_t": i["emissions_t"],
        "emissions_year": i["emissions_year"], "nace_rev2": i["nace_rev2"],
        "last_year_with_emissions": i["last_year_with_emissions"],
        # only a plant that reported emissions in the current trading period becomes a NEW map
        # entity; a closed one is linked when the table has it, else it stays in the source table
        "appendable": pd.to_numeric(i["last_year_with_emissions"], errors="coerce").fillna(0) >= APPEND_SINCE,
    })


SUMMARY_COLUMNS = ("ets_ids", "ets_activity", "ets_group", "ets_emissions_t", "ets_emissions_year", "ets_nace_rev2")


def summarise(recs: pd.DataFrame) -> dict[str, object]:
    """Company-row columns from the installations linked to one company: activity of the
    largest emitter, emissions of the newest reporting year summed over the installations."""
    top = recs.sort_values("emissions_t", ascending=False, na_position="last").iloc[0]
    total = recs["emissions_t"].sum(min_count=1)
    nace = sorted({str(v) for v in recs["nace_rev2"].dropna()})
    return {"ets_ids": "|".join(recs["id"].str.replace(PREFIX, "", regex=False)),
            "ets_activity": top["activity"], "ets_group": top["activity_group"],
            "ets_emissions_t": None if pd.isna(total) else float(total),
            "ets_emissions_year": top["emissions_year"] if not pd.isna(total) else None,
            "ets_nace_rev2": "|".join(nace) or None}
