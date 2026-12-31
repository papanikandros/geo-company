"""Kind of a table row: an organisation, an object, or unclear (2026-12-30).

The map sources (OpenStreetMap, Overture) hold places of every sort. The website work and the
industry classification want the rows behind which an ORGANISATION stands — anything that
employs people and uses energy: a company, a shop, a practice, a school, a church, an
authority. A substation, a storage tank, a monument or a parcel locker is an ``object``.

``entity_kind``:

* ``organisation`` — a register dataset is among the row's sources, or the row has an
  organisation's legal form (``legal_form_class``) or a commercial-register match, or its
  category is none of the lists below
* ``object``       — the category names a thing or a place without staff of its own
  (``OBJECT_SUBTYPES``); an unnamed recycling point is a container
* ``unclear``      — holiday flats, apartments, castles, a named recycling point

Two rules from the hand sample of 2026-12-31 (200 rows): a named row WITHOUT any category
(Overture delivers insurance agents, lawyers, craftsmen, clubs that way) is an organisation
— 94 of 100; only a holiday-flat name ("Ferienwohnung …", "Whg 29") keeps it unclear. A
power plant that comes from OpenStreetMap alone (``power=plant``: "Solarpark Gefell",
"Biogasanlage Penkun") is an object — 56 of 58 have no staff of their own; a legal form in
the name, a register match or an Overture entry keeps it an organisation.

``entity_kind_source`` says which rule decided: ``dataset`` | ``legal_form`` | ``register`` |
``category``. The kind does not depend on the row having a name; the website stages take
named ``organisation`` rows. No network, no table besides the merged one.
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

from .formclass import ORGANISATION

KINDS = ("organisation", "object", "unclear")
REGISTER_DATASETS = ("mastr", "abwaerme", "ied", "associations", "ets")

# categories (``business_subtype``: OSM tag value or Overture category) that are things or places, not employers
OBJECT_SUBTYPES = frozenset({
    # energy and utility structures
    "generator", "substation", "transformer", "cable", "line", "pole", "storage_tank", "silo", "pipeline", "street_cabinet",
    "chimney", "pumping_station", "mineshaft", "gasometer", "petroleum_well", "reservoir_covered", "solar_panel", "kiln",
    "tower", "mast", "watermill", "water_tower", "monitoring_station",
    # unattended service points
    "ev_charging_station", "charging_station", "atms", "atm", "package_locker", "parcel_locker", "vending_machine", "post_box",
    "telephone", "toilets", "bench", "shelter", "bicycle_parking", "parking", "parking_entrance", "rest_stop",
    # stations and stops (the operator is an organisation elsewhere)
    "train_station", "bus_station", "metro_station", "light_rail_and_subway_stations", "bus_stop",
    # sights and open spaces
    "landmark_and_historical_building", "monument", "memorial", "fountain", "sculpture", "statue", "public_plaza", "park",
    "national_park", "playground", "dog_park", "skate_park", "hiking_trail", "soccer_field", "baseball_field", "tennis_court",
    "structure_and_geography", "bridge", "lake", "beach", "mountain", "river", "forest", "viewpoint",
})
UNCLEAR_SUBTYPES = frozenset({"holiday_rental_home", "service_apartments", "condominium", "apartments", "castle",
                              "vacation_rental_agents", "rv_park"})

HOLIDAY_NAME_RE = re.compile(r"(?i)\b(?:ferienwohnung|ferienhaus|ferienhäuser|ferienwohnungen|fewo|whg\.?|wohnung)\b")


def classify(frame: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """(kind, source) per row of ``frame`` (needs ``source``, ``name``, ``business_type``,
    ``business_subtype``; ``legal_form_class`` and ``hr_id`` when present)."""
    n = len(frame)
    kind = pd.Series("organisation", index=frame.index, dtype="string")
    why = pd.Series("category", index=frame.index, dtype="string")
    sub = frame["business_subtype"].astype("string").fillna("")
    typ = frame["business_type"].astype("string").fillna("")
    named = frame["name"].notna()
    src = frame["source"].astype("string").fillna("")
    osm_plant = (typ == "power") & (sub == "plant") & ~src.str.contains("overture", regex=False)
    obj = sub.isin(OBJECT_SUBTYPES) | ((sub == "recycling") & ~named) | osm_plant
    flat = (sub == "") & (typ == "") & frame["name"].astype("string").str.contains(HOLIDAY_NAME_RE).fillna(False)
    unclear = sub.isin(UNCLEAR_SUBTYPES) | ((sub == "recycling") & named) | flat
    kind[unclear] = "unclear"
    kind[obj] = "object"
    if "hr_id" in frame.columns:
        reg = frame["hr_id"].notna()
        kind[reg], why[reg] = "organisation", "register"
    if "legal_form_class" in frame.columns:
        form = frame["legal_form_class"].astype("string").isin(ORGANISATION).fillna(False)
        kind[form], why[form] = "organisation", "legal_form"
    data = pd.Series(False, index=frame.index)
    for s in REGISTER_DATASETS:
        data |= src.str.contains(s, regex=False)
    kind[data], why[data] = "organisation", "dataset"
    assert len(kind) == n
    return kind, why


def apply(gdf: pd.DataFrame) -> dict[str, int]:
    kind, why = classify(gdf)
    gdf["entity_kind"] = pd.array(kind, dtype="string")
    gdf["entity_kind_source"] = pd.array(why, dtype="string")
    return kind.value_counts().to_dict()


def run(data_root: Path, scope: str, dry_run: bool = False) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export, paths
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    stats = apply(gdf)
    named = gdf["name"].notna()
    print(f"[entitykind] {scope}: {len(gdf)} rows → {stats}; named rows → {gdf.loc[named, 'entity_kind'].value_counts().to_dict()}")
    print(f"[entitykind] decided by: {gdf['entity_kind_source'].value_counts().to_dict()}")
    if dry_run:
        return gdf
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


__all__ = ["HOLIDAY_NAME_RE", "KINDS", "OBJECT_SUBTYPES", "REGISTER_DATASETS", "UNCLEAR_SUBTYPES", "apply", "classify", "run"]
