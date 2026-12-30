"""Stage 3k — "the imprint names another entity" on rows of the map sources; no network.

A map row (OpenStreetMap, Overture) carries a site given by the source, and the imprint of
that site names someone else (`website_verified` = `mismatch`, or `plz`: the postcode fits,
the name does not). Hand sample of 100 Bremen rows (2026-12-30): 70 % of the decided ones
are the right site all the same — the operator behind a trade name ("Bistro Julius" run by
a foundation), the chain or the parent — and 25 % are unrelated (portals, wrong data).

Accepted as the site of the group (`website_relation = group`, verdict unchanged) when

* the domain carries a distinctive word of the row's name (`tophit.label_related`), or
* another row on the same host shares a distinctive word of the name (branches of one
  chain: "Hallenbad Tenever" and "Hallenbad Vegesack" on bremer-baeder.de). A portal fails
  this by itself: its rows share no name word ("Fahrschule Mitte" on kind.com, pharmacies
  on apotheken.de — "Apotheke" is a generic word and does not count).

On the sample: 44 right, 4 unrelated, 3 dead accepted; 17 right and 18 unrelated stay
undecided. An ESTIMATE — settled, not imprint-verified. Everything else stays as it is.
Idempotent: a run takes back the claims of its earlier run that no longer pass.
"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from .. import paths
from . import contact, tophit
from .chains import REGISTER_SOURCES

__all__ = ["GIVEN", "VERDICTS", "decide", "name_words", "run"]

VERDICTS = ("mismatch", "plz")
GIVEN = ("extract", "propagated", "wikidata")      # the site came with the source data


def name_words(name: object) -> frozenset[str]:
    """Distinctive words of a name (≥ 3 letters, no generic word such as "Apotheke")."""
    if not isinstance(name, str):
        return frozenset()
    return frozenset(tophit._fold(t) for t in tophit.distinctive(name) if len(t) >= 3 and t not in contact.LABEL_GENERIC)


def decide(name: object, host: str, others: list[frozenset[str]]) -> str | None:
    """`label` | `kin` | None. ``others``: the name words of the OTHER rows on the same host."""
    if tophit.label_related(name, host, set()):
        return "label"
    mine = name_words(name)
    if mine and any(mine & o for o in others):
        return "kin"
    return None


def run(data_root: Path, scope: str, dry_run: bool = False, review: Path | None = None) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export
    from . import impressum
    t0 = time.time()
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    if "website_relation" not in gdf.columns:
        gdf["website_relation"] = pd.array([None] * len(gdf), dtype="string")
    src = gdf["source"].astype("string").fillna("")
    map_only = ~src.str.contains("|".join(REGISTER_SOURCES), regex=True)
    org = (gdf["entity_kind"].astype("string") == "organisation").fillna(False) if "entity_kind" in gdf.columns else True
    rel = gdf["website_relation"].astype("string")
    grouped = (rel == "group").fillna(False).astype(bool)
    pool = (gdf["name"].notna() & gdf["website_host"].notna() & map_only.fillna(False).astype(bool) & org
            & gdf["website_verified"].isin(VERDICTS) & gdf["website_source"].isin(GIVEN))
    target = (pool & (rel.isna() | grouped)).astype(bool)
    hosts = gdf["website_host"].astype("string").str.removeprefix("www.")
    # name words of every named row per host (all sources: a register row on the host is evidence too)
    on = gdf.index[gdf["name"].notna() & hosts.isin(set(hosts[target]))]
    words = {i: name_words(gdf.at[i, "name"]) for i in on}
    per: dict[str, list[int]] = {}
    for i in on:
        per.setdefault(hosts.at[i], []).append(i)
    how: dict[int, str] = {}
    for i in gdf.index[target]:
        h = hosts.at[i]
        res = decide(gdf.at[i, "name"], h, [words[j] for j in per[h] if j != i])
        if res:
            how[i] = res
    stale = [i for i in gdf.index[target & grouped] if i not in how]
    n_label = sum(1 for v in how.values() if v == "label")
    print(f"[kin] {scope}: {int(target.sum())} map rows whose imprint names another entity → group site {len(how)} "
          f"(domain carries the name {n_label}, shared name word on the host {len(how) - n_label}); "
          f"undecided {int(target.sum()) - len(how)}; taken back {len(stale)} ({time.time() - t0:.0f} s)")
    if review is not None:
        rows = [{"id": gdf.at[i, "id"], "name": gdf.at[i, "name"], "host": hosts.at[i], "verdict": gdf.at[i, "website_verified"],
                 "rule": how.get(i, ""), "rows_on_host": len(per[hosts.at[i]])} for i in gdf.index[target]]
        pd.DataFrame(rows).to_csv(review, index=False)
        print(f"[kin] review list → {review}")
    if dry_run:
        return gdf
    gdf.loc[list(how), "website_relation"] = "group"
    if stale:
        gdf.loc[stale, "website_relation"] = pd.NA
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf
