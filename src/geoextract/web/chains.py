"""Stage 3j — chain copies for the map sources (OpenStreetMap, Overture); no network.

A branch of a chain often has no website of its own in the map data, while other branches
with the SAME name carry the chain's site ("Rossmann" 1 900 times, most with rossmann.de).
A row without a website takes that site when the evidence is a chain and not a coincidence:

* at least `MIN_DONORS` rows with exactly this name carry a living website,
* in at least `MIN_PLACES` different postcodes (one firm with three entries is no chain),
* `MIN_SHARE` of them agree on ONE registered domain,
* and that domain belongs to the name: it carries a distinctive word of the name, or the
  name written together is the domain's label ("dm" → dm.de). This keeps out site builders
  and social networks that many unrelated namesakes use ("Café Central" on facebook.com).

A trade name is not a legal entity: "Pizzeria Roma" exists in a hundred towns, each one a
different business. Their sites differ, so the share test fails and nothing is copied —
this is why the register rule `same_name` of stage 3f (one donor is enough) is NOT used here.

Written: `website` = the chain's home page, `website_kind = chain`, `website_relation =
group`, `website_source = chain_name`, no imprint verdict — an ESTIMATE, settled but not
imprint-verified. Only rows of the map sources that are organisations and have no website;
a hand-checked "no website exists" stays. Idempotent: a run first clears its earlier rows.

`donor_scope`: where the evidence is counted (the Germany table also for a state run —
one state has too few branches of a chain to pass the tests).
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pandas as pd

from .. import paths
from . import contact
from .discover import _registered

__all__ = ["MIN_DONORS", "MIN_PLACES", "MIN_SHARE", "NATIONWIDE", "ROUTE", "name_key", "plan", "reaches", "run"]

ROUTE = "chain_name"
MIN_DONORS = 5
MIN_PLACES = 3
MIN_SHARE = 0.7
NATIONWIDE = 20           # below this number of branches a chain is regional: see `reaches`
REGISTER_SOURCES = ("mastr", "abwaerme", "ied", "assoc", "ets")
_WS = re.compile(r"\s+")
_NON = re.compile(r"[^a-z0-9]+")
_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "á": "a", "à": "a", "ô": "o", "ç": "c"})


def name_key(name: object) -> str | None:
    if not isinstance(name, str):
        return None
    key = _WS.sub(" ", name.strip().lower())
    return key or None


def _fold(text: str) -> str:
    return _NON.sub("", text.lower().translate(_FOLD))


def belongs(key: str, reg: str) -> bool:
    """The registered domain carries the name: a word of ≥ 4 letters, or the whole name written together."""
    label = _fold(reg.rsplit(".", 1)[0]) if "." in reg else _fold(reg)
    whole = _fold(key)
    if not label or not whole:
        return False
    if whole == label or (len(whole) >= 3 and (label.startswith(whole) or whole.startswith(label)) and len(label) >= 2):
        return True
    return any(len(w) >= 4 and w in label for w in (_fold(t) for t in key.split()))


def plan(donors: pd.DataFrame) -> dict[str, dict]:
    """``donors``: columns key, reg (registered domain), host, postcode — rows with a living website.
    Returns key → {reg, host, donors, places, share} for the names that pass the chain tests."""
    out: dict[str, dict] = {}
    d = donors.dropna(subset=["key", "reg"])
    size = d.groupby("key").size()
    big = d[d["key"].isin(size[size >= MIN_DONORS].index)]
    for key, g in big.groupby("key", sort=False):
        res = _judge(key, g)
        if res:
            out[key] = res
    return out


def _judge(key: str, g: pd.DataFrame) -> dict | None:
    counts = g["reg"].value_counts()
    reg, n = counts.index[0], int(counts.iloc[0])
    if n < MIN_DONORS or n / len(g) < MIN_SHARE:
        return None
    on = g[g["reg"] == reg]
    places = on["postcode"].dropna().nunique()
    if places < MIN_PLACES or not belongs(key, reg):
        return None
    hosts = on["host"].value_counts()
    regions = sorted({str(p)[:2] for p in on["postcode"].dropna()})
    return {"reg": reg, "host": hosts.index[0], "donors": n, "places": int(places), "share": round(n / len(g), 3),
            "regions": regions}


def reaches(chain: dict, postcode: object) -> bool:
    """A chain with ≥ NATIONWIDE branches reaches every row of its name. A smaller one is regional (a bakery with
    seven shops): only rows in a postal region (first two digits) where it has a branch — a "Bäckerei Meier" in
    Hamburg is not the one from Karlsruhe."""
    if chain["donors"] >= NATIONWIDE:
        return True
    return isinstance(postcode, str) and postcode[:2] in chain["regions"]


def _donors(gdf: pd.DataFrame) -> pd.DataFrame:
    live = gdf["website_host"].notna() & gdf["name"].notna() & ~gdf["website_verified"].isin(contact.DEAD_VERDICTS)
    live &= gdf["website_kind"].isin(["own", "chain", "group"]) & (gdf["website_source"].astype("string") != ROUTE).fillna(True)
    d = gdf.loc[live, ["name", "website_host", "address_postcode"]]
    return pd.DataFrame({"key": d["name"].map(name_key),
                         "host": d["website_host"].astype(str),
                         "reg": d["website_host"].map(lambda h: _registered(contact._bare(h) or "") or None),
                         "postcode": d["address_postcode"]})


def run(data_root: Path, scope: str, donor_scope: str | None = None, dry_run: bool = False,
        review: Path | None = None) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export
    from . import impressum
    t0 = time.time()
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    for c in ("website_relation", "website_kind", "website_source", "website_absent"):
        if c not in gdf.columns:
            gdf[c] = pd.array([None] * len(gdf), dtype="string")
    prev = (gdf["website_source"].astype("string") == ROUTE).fillna(False)
    if prev.any() and not dry_run:
        for c in ("website", "website_host", "website_kind", "website_source", "website_verified", "website_verified_at",
                  "website_relation"):
            gdf.loc[prev, c] = pd.NA
        print(f"[chains] reset {int(prev.sum())} rows of an earlier run")
    if donor_scope and donor_scope != scope:
        cols = ["name", "website_host", "website_verified", "website_kind", "website_source", "address_postcode"]
        donors = _donors(pd.read_parquet(paths.merged_parquet(data_root, donor_scope, "4326"), columns=cols))
    else:
        donors = _donors(gdf)
    src = gdf["source"].astype("string").fillna("")
    map_only = ~src.str.contains("|".join(REGISTER_SOURCES), regex=True)
    org = (gdf["entity_kind"].astype("string") == "organisation").fillna(False) if "entity_kind" in gdf.columns else True
    hand = (gdf["website_absent"].astype("string") == "hand_checked").fillna(False)
    target = gdf["name"].notna() & gdf["website"].isna() & map_only & org & ~hand
    keys = gdf.loc[target, "name"].map(name_key)
    chains = plan(donors[donors["key"].isin(set(keys.dropna()))])
    hit = keys[keys.isin(set(chains))]
    hit = hit[[reaches(chains[k], gdf.at[i, "address_postcode"]) for i, k in hit.items()]]
    per = hit.value_counts()
    print(f"[chains] {scope}: {int(target.sum())} map rows without a website; donors counted in {donor_scope or scope}: "
          f"{len(chains)} chain names → {len(hit)} rows ({time.time() - t0:.0f} s)")
    print("[chains] largest: " + ", ".join(f"{k} → {chains[k]['reg']} ({n})" for k, n in per.head(40).items()))
    if review is not None:
        pd.DataFrame([{"name": k, "rows": int(n), **{a: b for a, b in chains[k].items() if a != "regions"}}
                      for k, n in per.items()]).to_csv(review, index=False)
        print(f"[chains] review list → {review}")
    if dry_run:
        return gdf
    today = time.strftime("%Y-%m-%d")
    for i, k in hit.items():
        c = chains[k]
        gdf.at[i, "website"] = f"https://{c['host']}"
        gdf.at[i, "website_host"] = c["host"]
        gdf.at[i, "website_kind"] = "chain"
        gdf.at[i, "website_relation"] = "group"
        gdf.at[i, "website_source"] = ROUTE
        gdf.at[i, "website_verified"] = pd.NA
        gdf.at[i, "website_verified_at"] = today
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf
