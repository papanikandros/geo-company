"""Stage 3f — websites from the company's siblings in the table (no network).

Two routes for named rows that still have no website (2026-12-03, written for the
waste-heat platform, where one legal entity reports many sites):

* ``same_name`` — another row with the IDENTICAL name has a usable website, and all such
  rows agree on one registered domain: the site is copied, with the donor's relation
  (``own`` or ``group``). "EDEKA Foodservice Stiftung & Co. KG" reports 45 sites; one of
  them carries the website.
* ``group_name`` — the name starts with a brand word ("Kaufland Vertrieb 46 GmbH & Co.
  KG"), and the rows of the whole table whose name starts with that word and whose host
  label is exactly that word agree on one registered domain (``kaufland.de``): that site is
  written as ``website_relation = group``. A surname shared by unrelated firms ("Schmidt")
  fails the agreement test, because their domains differ.

Both are idempotent: a run first clears what an earlier run of this stage wrote.
"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd

from .. import paths
from . import contact, impressum
from .discover import _registered, name_tokens
from .hygiene import host_of

ROUTES = ("same_name", "group_name")
GROUP_MIN_ROWS = 5        # rows that must back a brand's domain …
GROUP_MIN_SHARE = 0.6     # … and their share among the brand's label-matching rows
GROUP_BRAND_SHARE = 0.5   # … and among ALL rows of the brand word that have a usable site
_WRITE = ["website", "website_host", "website_kind", "website_source", "website_verified", "website_verified_at",
          "website_score", "website_relation"]


def _usable(gdf: pd.DataFrame) -> pd.Series:
    """Rows whose website may be handed on: present, not dead, and either confirmed by its
    imprint or carrying a relation from an earlier stage."""
    has = gdf["website_host"].notna() & gdf["website"].notna()
    dead = gdf["website_verified"].isin(contact.DEAD_VERDICTS)
    good = gdf["website_verified"].isin(contact.OWN_VERDICTS) | gdf["website_relation"].isin(["own", "group"])
    return has & ~dead & good & ~gdf["website_source"].isin(ROUTES)


def brand_token(name: object, places: set[str]) -> str | None:
    """The first word of the name when it can stand for a brand: ≥ 5 letters, not generic,
    not a place, not 'deutsch…'."""
    toks = name_tokens(name)
    if not toks:
        return None
    t = toks[0]
    if len(t) < 5 or t.startswith("deutsch") or t in places or t not in contact.distinctive_tokens(name):
        return None
    return t


def run(data_root: Path, scope: str, source: str | None = None, dry_run: bool = False) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export
    from . import search
    t0 = time.time()
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    if "website_relation" not in gdf.columns:
        gdf["website_relation"] = pd.array([None] * len(gdf), dtype="string")
    in_part = pd.Series(True, index=gdf.index)
    if source:                                   # one dataset or several, comma-separated
        src = gdf["source"].astype("string")
        in_part = pd.Series(False, index=gdf.index)
        for s in [x.strip() for x in source.split(",") if x.strip()]:
            in_part |= src.str.contains(s, regex=False).fillna(False).astype(bool)
    # only the rows of THIS run's datasets are reset: a run for one dataset must not take away the
    # copies an earlier run wrote for another (2026-12-27: an ied run cleared 2 306 MaStR / PfA rows)
    prev = gdf["website_source"].isin(ROUTES) & in_part
    # a copy that a later imprint check confirmed with name + postcode is the row's own proof (a copy
    # itself never gets more than "name"): it stays, whatever the donors say today
    prev &= ~gdf["website_verified"].astype("string").eq("name+plz").fillna(False).astype(bool)
    if prev.any():
        for c in _WRITE:
            gdf.loc[prev, c] = pd.NA
        print(f"[siblings] reset {int(prev.sum())} rows of an earlier run")
    part = gdf["name"].notna() & gdf["website"].isna() & in_part
    usable = _usable(gdf)
    key = gdf["name"].astype("string").str.strip().str.lower()
    today = time.strftime("%Y-%m-%d")
    stats: dict[str, int] = {}
    plan: dict = {}     # row index → (donor index | None, host, route)

    # --- same name ---------------------------------------------------------------------
    want = set(key[part].dropna())
    don = gdf[usable & key.isin(want)]
    reg = don["website_host"].map(lambda h: _registered(contact._bare(h) or ""))
    by_key: dict[str, list] = {}
    for i, k, r in zip(don.index, key.loc[don.index], reg):
        by_key.setdefault(k, []).append((i, r))
    rank = {"name+plz": 0, "name": 1}
    for i in gdf.index[part]:
        ds = by_key.get(key.at[i])
        if not ds or len({r for _, r in ds}) != 1:
            continue
        best = min((d for d, _ in ds), key=lambda d: rank.get(gdf.at[d, "website_verified"], 2))
        plan[i] = (best, gdf.at[best, "website_host"], "same_name")

    # --- group name ----------------------------------------------------------------------
    places = search.place_keys(gdf, data_root)
    brand = {i: brand_token(gdf.at[i, "name"], places) for i in gdf.index[part] if i not in plan}
    brands = {b for b in brand.values() if b}
    first = gdf["name"].astype("string").str.lower().str.extract(r"^\W*([^\W\d_]+)", expand=False)
    pool = gdf[usable & first.isin(brands)]
    votes: dict[str, dict[str, int]] = {}
    total: dict[str, int] = {}                   # all rows of the brand word that have a usable site
    for n, h in zip(pool["name"], pool["website_host"]):
        toks = name_tokens(n)
        r = _registered(contact._bare(h) or "")
        if toks and toks[0] in brands:
            total[toks[0]] = total.get(toks[0], 0) + 1
        # the label must BE the brand word: "thomas-philipps.de" is no group site of every "Thomas …"
        if toks and toks[0] in brands and r.split(".")[0] == toks[0]:
            votes.setdefault(toks[0], {})[r] = votes.setdefault(toks[0], {}).get(r, 0) + 1
    site: dict[str, str] = {}
    for b, v in votes.items():
        top, n = max(v.items(), key=lambda kv: kv[1])
        # a surname ("Fischer …" → fischer.de) or a trade word ("Agrargenossenschaft …") fails the
        # second share: most rows that start with it have a site of their own (2026-12-06)
        if n >= GROUP_MIN_ROWS and n / sum(v.values()) >= GROUP_MIN_SHARE and n / total.get(b, n) >= GROUP_BRAND_SHARE:
            site[b] = top
    for i, b in brand.items():
        if b in site:
            plan[i] = (None, site[b], "group_name")

    for i, (donor, host, route) in plan.items():
        stats[route] = stats.get(route, 0) + 1
    groups = sorted(((b, s, sum(1 for i, x in brand.items() if x == b)) for b, s in site.items()), key=lambda x: -x[2])
    print(f"[siblings] {scope}: {int(part.sum())} named rows without a website"
          f"{' in source ' + source if source else ''}; planned {stats} ({time.time() - t0:.0f} s)")
    print("[siblings] group sites: " + ", ".join(f"{b} → {s} ({n})" for b, s, n in groups[:60]))
    if dry_run:
        return gdf
    for i, (donor, host, route) in plan.items():
        if donor is not None:
            gdf.at[i, "website"] = gdf.at[donor, "website"]
            gdf.at[i, "website_host"] = host
            rel = gdf.at[donor, "website_relation"]
            rel = rel if isinstance(rel, str) else "own"
            v = gdf.at[donor, "website_verified"]
            v = v if isinstance(v, str) else pd.NA
            gdf.at[i, "website_verified"] = "name" if v is not pd.NA and v == "name+plz" else v   # the donor's postcode proves nothing here
        else:
            gdf.at[i, "website"] = f"https://{host}"
            gdf.at[i, "website_host"] = host
            rel = "group"
            gdf.at[i, "website_verified"] = pd.NA
        gdf.at[i, "website_kind"] = "group" if rel == "group" else "own"
        gdf.at[i, "website_relation"] = rel
        gdf.at[i, "website_source"] = route
        gdf.at[i, "website_verified_at"] = today
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


__all__ = ["run", "brand_token", "ROUTES"]
