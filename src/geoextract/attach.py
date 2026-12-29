"""Attach list-like sources to the merged company table without a new entity resolution
(`geoextract attach`, 2026-12-28).

Sources: ``associations`` (member lists, sources/associations.py) and ``ets`` (emissions-trading
installations, sources/ets.py). Each delivers records with a name, an address and its own data.
The stage

1. matches every record to the companies of the table: same normalised name + same postcode;
   else the same name in the same town or on the same website domain; else a close name
   (or the same domain) inside the postcode; for company-level lists also a bare name that
   is rare in the table (≤ 3 rows);
2. links it: the record id joins the company's ``member_ids``, the source name joins
   ``source`` — the serve build then nests the record in the company's card and download —
   and a few summary columns are written (``assoc_*`` / ``ets_*``);
3. appends a new company for records nobody matched that can be located (own coordinates,
   else the offline OpenStreetMap address index: house, else street centre);
4. writes a member list's website where the company has none: ``website_source`` =
   the source name, unverified until the imprint stage confirms it. No site is replaced.

Idempotent: a run first removes what earlier runs of the same sources attached and appended.
Run both sources in one call (an appended member may carry an installation).
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from . import config, schema
from .resolve import normalize_name, normalize_street
from .sources import associations, ets

SOURCES = {"associations": associations, "ets": ets}
SITE_LEVEL = {"ets"}                      # one record = one site: a name elsewhere is no match
RARE_ROWS = 3                             # a bare name counts only when at most this many rows carry it
FUZZY = 90                                # close-name threshold inside one postcode
MAX_LINKS = 50                            # rows one company-level record may be linked to
NEAR_M = {True: 1500.0, False: 500.0}     # search radius of the match by location (site-level / company-level)
VERIFIED = ("name", "name+plz")
_PLZ_RE = re.compile(r"\b(\d{5})\b")
_NUM_RE = re.compile(r"^(.*?\D)\s*(\d+\s?[a-zA-Z]?(?:\s?[-–/]\s?\d+\s?[a-zA-Z]?)?)\s*$")
_GERMANY_RE = re.compile(r"^\s*(de|deu|deutsch|german)", re.IGNORECASE)


def _blank(v: object) -> bool:
    return v is None or v is pd.NA or (isinstance(v, float) and np.isnan(v)) or not str(v).strip()


def domain(url: object) -> str:
    """Registered domain of a URL or host, "" when there is none."""
    from .web.discover import _registered
    from .web.hygiene import host_of

    if _blank(url):
        return ""
    h = host_of(str(url)) or host_of("https://" + str(url))
    return _registered(h) if h else ""


def plz_of(v: object) -> str:
    m = _PLZ_RE.search("" if _blank(v) else str(v))
    return m.group(1) if m else ""


def split_street(v: object) -> tuple[str | None, str | None]:
    """"Musterstr. 12a" → ("Musterstr.", "12a"); no number → (street, None)."""
    if _blank(v):
        return None, None
    s = str(v).strip()
    m = _NUM_RE.match(s)
    return (m.group(1).strip(" ,"), m.group(2).strip()) if m else (s, None)


def _priority(t: pd.DataFrame) -> pd.Series:
    """Rank of a row as carrier of a site record: industrial-emissions row first, then a row of
    another register (energy plants, waste heat), then the number of sources."""
    src = t["source"].astype(str)
    return (t["source_count"].fillna(1).astype(int)
            + 10 * src.str.contains(r"(?:^|\+)ied(?:\+|$)", regex=True)
            + 5 * src.str.contains(r"(?:^|\+)(?:mastr|abwaerme)(?:\+|$)", regex=True))


def table_view(gdf: pd.DataFrame, keymap: dict[str, str] | None = None) -> pd.DataFrame:
    """One line per (row, name key) of the named rows: row, k, plz, town, dom."""
    keymap = {} if keymap is None else keymap
    t = gdf[gdf["name"].notna()]
    legal = t["legal_name"] if "legal_name" in t.columns else pd.Series(pd.NA, index=t.index)
    for n in pd.unique(pd.concat([t["name"], legal.dropna()])):
        if n not in keymap:
            keymap[n] = normalize_name(n)
    hosts = t["website_host"] if "website_host" in t.columns else t["website"]
    dmap = {h: domain(h) for h in pd.unique(hosts.dropna())}
    base = pd.DataFrame({
        "row": t.index, "k": t["name"].map(keymap).to_numpy(), "lk": legal.map(keymap).to_numpy(),
        "plz": t["address_postcode"].map(plz_of).to_numpy(),
        "town": t["address_city"].fillna("").astype(str).str.lower().str.strip().to_numpy(),
        "dom": hosts.map(dmap).fillna("").to_numpy(),
        # a site record goes to ONE row: prefer the industrial-emissions row, then the best-sourced one
        "pri": _priority(t).to_numpy(),
    })
    second = base[base["lk"].notna() & (base["lk"] != base["k"])].assign(k=lambda d: d["lk"])
    out = pd.concat([base, second], ignore_index=True).drop(columns="lk")
    return out[out["k"].fillna("").str.len() >= 3].reset_index(drop=True)


def record_view(recs: pd.DataFrame) -> pd.DataFrame:
    """One line per (record, name key): rec, k, plz, town, dom."""
    rows = []
    for r in recs.itertuples():
        names = [r.name, *(r.alt_names or [])]
        seen = set()
        for pos, n in enumerate(names):
            k = "" if _blank(n) else normalize_name(n)
            if len(k) >= 3 and k not in seen:
                seen.add(k)
                rows.append((r.id, k, pos == 0))
    v = pd.DataFrame(rows, columns=["rec", "k", "main"])
    info = recs.set_index("id")
    v["plz"] = v["rec"].map(info["postcode"].map(plz_of))
    v["town"] = v["rec"].map(info["town"].fillna("").astype(str).str.lower().str.strip())
    v["dom"] = v["rec"].map(info["website"].map(domain))
    return v


def _substantial(a: str, b: str) -> bool:
    """The shorter name is contained word by word in the longer one and is no single word."""
    ta, tb = set(a.split()), set(b.split())
    short = ta if len(ta) <= len(tb) else tb
    return len(short) >= 2 and len(" ".join(short)) >= 8 and short <= (tb if short is ta else ta)


def match(recs: pd.DataFrame, table: pd.DataFrame, site_level: bool) -> pd.DataFrame:
    """rec, row, tier (1 name + postcode, 2 name + town / domain, 3 close name in the postcode,
    4 rare bare name) — the best tier per record, at most MAX_LINKS rows."""
    from rapidfuzz import fuzz, process

    rv = record_view(recs)
    j = rv.merge(table, on="k", suffixes=("", "_t"))
    j["tier"] = 4
    same_town = (j["town"] != "") & (j["town"] == j["town_t"])
    same_dom = (j["dom"] != "") & (j["dom"] == j["dom_t"])
    j.loc[same_town | same_dom, "tier"] = 2
    j.loc[(j["plz"] != "") & (j["plz"] == j["plz_t"]), "tier"] = 1
    n_rows = j.groupby("rec")["row"].transform("nunique")
    keep = (j["tier"] == 1) | ((j["tier"] == 2) & (not site_level)) | (
        # a bare name: only when one side has no postcode — a namesake in another postcode is another firm or site
        (j["tier"] == 4) & (not site_level) & (n_rows <= RARE_ROWS) & (j["k"].str.len() >= 6)
        & ((j["plz"] == "") | (j["plz_t"] == "")))
    exact = j.loc[keep, ["rec", "row", "tier", "pri"]]

    done = set(exact.loc[exact["tier"] == 1, "rec"])
    rest = rv[(rv["plz"] != "") & ~rv["rec"].isin(done)]
    fuzzy = []
    by_plz = {p: g for p, g in table[table["plz"].isin(set(rest["plz"]))].groupby("plz")}
    for plz, g in rest.groupby("plz"):
        cand = by_plz.get(plz)
        if cand is None:
            continue
        ck, rk = cand["k"].tolist(), g["k"].tolist()
        s = np.maximum(process.cdist(rk, ck, scorer=fuzz.ratio, workers=-1),
                       process.cdist(rk, ck, scorer=fuzz.token_sort_ratio, workers=-1))
        sub = process.cdist(rk, ck, scorer=fuzz.token_set_ratio, workers=-1) >= 100
        crow, cdom, cpri = cand["row"].to_numpy(), cand["dom"].to_numpy(), cand["pri"].to_numpy()
        for i, (rec, k, dom, main) in enumerate(zip(g["rec"], rk, g["dom"], g["main"])):
            hit = s[i] >= FUZZY
            if main:      # "contained word by word" holds for a company name, not for a plant name ("Werk Ehingen")
                for c in np.flatnonzero(sub[i] & ~hit):
                    hit[c] = _substantial(k, ck[c])
            if dom:           # the same website in the same postcode — and a shared word, else it is a sister firm
                words = set(k.split())
                for c in np.flatnonzero((cdom == dom) & ~hit):
                    hit[c] = bool(words & set(ck[c].split()))
            fuzzy += [(rec, crow[c], 3, cpri[c]) for c in np.flatnonzero(hit)]
    out = pd.concat([exact, pd.DataFrame(fuzzy, columns=["rec", "row", "tier", "pri"])], ignore_index=True)
    return _best(out, site_level)


def _best(out: pd.DataFrame, site_level: bool) -> pd.DataFrame:
    """The best tier per record; a site record keeps one row, a company record up to MAX_LINKS."""
    if out.empty:
        return pd.DataFrame(columns=["rec", "row", "tier"])
    out = out.sort_values(["tier", "pri"], ascending=[True, False]).drop_duplicates(["rec", "row"])
    out = out[out["tier"] == out.groupby("rec")["tier"].transform("min")]
    return out.groupby("rec").head(1 if site_level else MAX_LINKS)[["rec", "row", "tier"]].reset_index(drop=True)


def match_nearby(recs: pd.DataFrame, gdf: pd.DataFrame, keymap: dict[str, str], site_level: bool) -> pd.DataFrame:
    """Located records nobody matched by postcode: a company with a close name within NEAR_M
    of the record's point (tier 3). Catches the plant whose postcode differs from our row's."""
    import shapely
    from rapidfuzz import fuzz

    r = recs[recs["latitude"].notna() & recs["longitude"].notna()]
    named = gdf[gdf["name"].notna() & gdf["latitude"].notna() & gdf["longitude"].notna()]
    if r.empty or named.empty:
        return pd.DataFrame(columns=["rec", "row", "tier"])
    tree = shapely.STRtree(shapely.points(named["longitude"].to_numpy(float), named["latitude"].to_numpy(float)))
    idx, names = named.index.to_numpy(), named["name"].to_numpy()
    legal = named["legal_name"].to_numpy() if "legal_name" in named.columns else [None] * len(named)
    pri = _priority(named).to_numpy()
    d_lat = NEAR_M[site_level] / 111_320.0
    out = []
    for rec in r.itertuples():
        k = normalize_name(rec.name)
        if len(k) < 3:
            continue
        lat, lon = float(rec.latitude), float(rec.longitude)
        d_lon = d_lat / max(np.cos(np.radians(lat)), 0.2)
        for h in tree.query(shapely.box(lon - d_lon, lat - d_lat, lon + d_lon, lat + d_lat)):
            for n in (names[h], legal[h]):
                if _blank(n):
                    continue
                ck = keymap.get(n) or normalize_name(n)
                if max(fuzz.ratio(k, ck), fuzz.token_sort_ratio(k, ck)) >= FUZZY or (
                        fuzz.token_set_ratio(k, ck) >= 100 and _substantial(k, ck)):
                    out.append((rec.id, idx[h], 3, pri[h]))
                    break
    return _best(pd.DataFrame(out, columns=["rec", "row", "tier", "pri"]), site_level)


def _strip_ids(ids: object, own: str, prefixes: tuple[str, ...]) -> object:
    if _blank(ids):
        return pd.NA
    left = [x for x in str(ids).split("|") if x and not x.startswith(prefixes)]
    return pd.NA if not left or left == [own] else "|".join(left)


def reset(gdf: pd.DataFrame, sources: tuple[str, ...]) -> pd.DataFrame:
    """Remove what earlier runs of these sources attached: links, summary columns, appended
    rows and unverified websites they wrote."""
    toks, prefixes = set(sources), tuple(SOURCES[s].PREFIX for s in sources)
    src = gdf["source"].astype("string")
    has = src.str.contains("|".join(rf"(?:^|\+){s}(?:\+|$)" for s in sources), regex=True).fillna(False)
    if has.any():
        new_src = src[has].map(lambda s: "+".join(x for x in s.split("+") if x not in toks))
        gdf.loc[has, "source"] = new_src
        gdf.loc[has, "source_count"] = new_src.str.count(r"\+") + 1
        gdf = gdf[~(has & (gdf["source"] == ""))].copy()
    if "member_ids" in gdf.columns:
        m = gdf["member_ids"].astype("string")
        ours = m.str.contains("|".join(re.escape(p) for p in prefixes), regex=True).fillna(False)
        if ours.any():
            gdf.loc[ours, "member_ids"] = [_strip_ids(v, i, prefixes) for v, i in zip(m[ours], gdf.loc[ours, "id"])]
    for s in sources:
        for c in SOURCES[s].SUMMARY_COLUMNS:
            if c in gdf.columns:
                gdf[c] = pd.array([pd.NA] * len(gdf), dtype=gdf[c].dtype)
    if "website_source" in gdf.columns:
        verified = (gdf["website_verified"].isin(VERIFIED) if "website_verified" in gdf.columns
                    else pd.Series(False, index=gdf.index))
        wrote = gdf["website_source"].isin(list(sources)) & ~verified
        for c in ("website", "website_host", "website_kind", "website_source"):
            if c in gdf.columns:
                gdf.loc[wrote, c] = pd.NA
    return gdf


def _ensure(gdf: pd.DataFrame, mod) -> None:
    for c in mod.SUMMARY_COLUMNS:
        if c not in gdf.columns:
            gdf[c] = pd.array([pd.NA] * len(gdf), dtype="Float64" if c.endswith("_t") else "string")
    for c in ("member_ids", "website_source", "website_host", "website_kind"):
        if c not in gdf.columns:
            gdf[c] = pd.array([pd.NA] * len(gdf), dtype="string")


def link(gdf: pd.DataFrame, recs: pd.DataFrame, links: pd.DataFrame, source: str) -> dict[str, int]:
    """Write the links of one source onto the matched rows (in place)."""
    from .web.hygiene import host_of

    mod = SOURCES[source]
    _ensure(gdf, mod)
    stats = {"records_linked": int(links["rec"].nunique()) if len(links) else 0, "rows_linked": 0, "websites_written": 0}
    if links.empty:
        return stats
    info = recs.set_index("id")
    for row, g in links.groupby("row"):
        ids = list(g["rec"])
        own = gdf.at[row, "id"]
        have = gdf.at[row, "member_ids"]
        base = [own] if _blank(have) else str(have).split("|")
        gdf.at[row, "member_ids"] = "|".join(base + [i for i in ids if i not in base])
        parts = sorted(set(str(gdf.at[row, "source"]).split("+")) | {source})
        gdf.at[row, "source"] = "+".join(parts)
        gdf.at[row, "source_count"] = len(parts)
        sub = info.loc[ids]
        for c, v in mod.summarise(sub.reset_index()).items():
            gdf.at[row, c] = pd.NA if v is None else v
        if g["tier"].min() <= 3 and bool(sub["industrial"].any()):
            gdf.at[row, "is_industrial"] = True
        site = next((w for w in sub["website"] if not _blank(w)), None)
        absent = gdf.at[row, "website_absent"] if "website_absent" in gdf.columns else None
        checked = not _blank(absent) and absent == "hand_checked"     # a person found that no website exists
        if site and _blank(gdf.at[row, "website"]) and not checked and host_of(site):
            gdf.at[row, "website"] = site
            gdf.at[row, "website_host"] = host_of(site)
            gdf.at[row, "website_kind"] = "own"
            gdf.at[row, "website_source"] = source
            if "website_absent" in gdf.columns:
                gdf.at[row, "website_absent"] = pd.NA
            stats["websites_written"] += 1
    stats["rows_linked"] = int(links["row"].nunique())
    return stats


def locate(recs: pd.DataFrame, data_root: Path, slugs: list[str]) -> pd.DataFrame:
    """latitude / longitude / located_by for records: own coordinates, else the offline
    OpenStreetMap address index (house number, else the street's centre in the postcode)."""
    from .register.reconcile import addr_parquet, geocode_register

    out = recs.copy()
    out["located_by"] = np.where(out["latitude"].notna() & out["longitude"].notna(), "source", "none")
    need = (out["located_by"] == "none") & out["street"].notna() & (out["postcode"].map(plz_of) != "")
    files = [addr_parquet(data_root, s) for s in slugs if addr_parquet(data_root, s).exists()]
    if need.any() and files:
        addr = pd.concat([pd.read_parquet(f, columns=["postcode", "street_key", "addr_key", "longitude", "latitude"])
                          for f in files], ignore_index=True)
        q = pd.DataFrame({
            "postcode": out.loc[need, "postcode"].map(plz_of),
            "street": out.loc[need, "street"].map(lambda s: split_street(s)[0]),
            "street_key": out.loc[need, "street"].map(normalize_street),
        })
        g = geocode_register(q, addr)
        ok = g["hr_geocode_method"] != "none"
        out.loc[g.index[ok], "latitude"] = g.loc[ok, "latitude"].astype(float)
        out.loc[g.index[ok], "longitude"] = g.loc[ok, "longitude"].astype(float)
        out.loc[g.index[ok], "located_by"] = "address_" + g.loc[ok, "hr_geocode_method"]
    return out


def new_rows(recs: pd.DataFrame, source: str, bounds) -> pd.DataFrame:
    """Companies for located, unmatched records: one per (name, postcode[, street for sites])."""
    import geopandas as gpd
    from shapely.geometry import Point

    from . import boundaries, resolve

    mod = SOURCES[source]
    r = recs[(recs["located_by"] != "none") & recs["name"].notna()].copy()
    if "appendable" in r.columns:
        r = r[r["appendable"].astype(bool)]
    r = r[r["country"].map(lambda c: _blank(c) or bool(_GERMANY_RE.match(str(c))))]
    if r.empty:
        return gpd.GeoDataFrame()
    r["plz"] = r["postcode"].map(plz_of)
    r["k"] = r["name"].map(normalize_name)
    by = ["k", "plz"] + (["street"] if source in SITE_LEVEL else [])
    rows = []
    for _, g in r.groupby(by, dropna=False, sort=False):
        f = g.iloc[0]
        street, number = split_street(f["street"])
        town = None if _blank(f["town"]) else str(f["town"]).strip()
        site = next((w for w in g["website"] if not _blank(w)), None)
        row = {
            "id": f["id"], "name": str(f["name"]).strip(), "address_street": street, "address_housenumber": number,
            "address_postcode": f["plz"] or None, "address_city": town,
            "address_full": ", ".join(x for x in (" ".join(y for y in (street, number) if y),
                                                  " ".join(y for y in (f["plz"], town) if y)) if x) or None,
            "website": site, "latitude": float(f["latitude"]), "longitude": float(f["longitude"]),
            "source": source, "source_count": 1, "is_industrial": bool(g["industrial"].any()),
            "merged_at": date.today().isoformat(),
            "member_ids": "|".join(g["id"]) if len(g) > 1 else None,
            "geocode_precision": {"source": "house", "address_exact": "house", "address_street": "street"}[f["located_by"]],
            "website_source": source if site else None, "website_kind": "own" if site else None,
        }
        row.update(mod.summarise(g))
        rows.append(row)
    df = pd.DataFrame(rows)
    gdf = gpd.GeoDataFrame(df, geometry=[Point(x, y) for x, y in zip(df["longitude"], df["latitude"])],
                           crs=config.CRS_STORAGE)
    gdf = schema.conform(gdf)
    if bounds is not None:
        gdf = boundaries.assign_admin(gdf, bounds)
        gdf = gdf[gdf["state"].notna()].copy()         # outside Germany, or a wrong geocode
    from .web.hygiene import host_of
    gdf["website_host"] = gdf["website"].map(lambda u: host_of(u) if not _blank(u) else None).astype("string")
    return resolve.compute_confidence(gdf)


def append(gdf, new):
    """Concatenate, keeping the table's column order and dtypes."""
    import geopandas as gpd

    if new is None or len(new) == 0:
        return gdf
    for c in new.columns:
        if c not in gdf.columns:
            gdf[c] = pd.array([pd.NA] * len(gdf), dtype=new[c].dtype if str(new[c].dtype) != "object" else "string")
    new = new.reindex(columns=gdf.columns)
    for c in gdf.columns:
        if c != "geometry" and new[c].dtype != gdf[c].dtype:
            try:
                new[c] = new[c].astype(gdf[c].dtype)
            except (TypeError, ValueError):
                pass
    return gpd.GeoDataFrame(pd.concat([gdf, new], ignore_index=True), geometry="geometry", crs=gdf.crs)


def attach_source(gdf, source: str, recs: pd.DataFrame, data_root: Path, slugs: list[str], bounds,
                  keymap: dict[str, str]):
    """Match, link and append one source. Returns (table, stats, links)."""
    from . import resolve

    site_level = source in SITE_LEVEL
    links = match(recs, table_view(gdf, keymap), site_level)
    located = locate(recs[~recs["id"].isin(set(links["rec"]))], data_root, slugs)
    near = match_nearby(located, gdf, keymap, site_level)
    links = pd.concat([links, near], ignore_index=True)
    stats = {"records": len(recs), "matched_by_location": int(near["rec"].nunique()), **link(gdf, recs, links, source)}
    touched = pd.unique(links["row"]) if len(links) else []
    if len(touched):
        gdf.loc[touched, "confidence_score"] = resolve.compute_confidence(gdf.loc[touched])["confidence_score"]
    located = located[~located["id"].isin(set(near["rec"]))]
    new = new_rows(located, source, bounds)
    stats["records_unmatched"] = len(located)
    stats["unmatched_located"] = int((located["located_by"] != "none").sum())
    stats["rows_appended"] = len(new)
    stats["tiers"] = {int(k): int(v) for k, v in links.drop_duplicates("rec")["tier"].value_counts().items()} if len(links) else {}
    return append(gdf, new), stats, links


def run(data_root: Path, scope: str, sources: tuple[str, ...] = ("associations", "ets"), dry_run: bool = False):
    import geopandas as gpd

    from . import export, paths

    unknown = [s for s in sources if s not in SOURCES]
    if unknown:
        raise SystemExit(f"unknown source(s): {', '.join(unknown)} — known: {', '.join(SOURCES)}")
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    n0 = len(gdf)
    gdf = reset(gdf, sources).reset_index(drop=True)
    print(f"[attach] {n0} rows, {n0 - len(gdf)} rows of earlier runs removed")
    slugs = config.resolve_states("all" if scope == "DE" else scope)
    b_files = [paths.boundaries_parquet(data_root, s) for s in slugs if paths.boundaries_parquet(data_root, s).exists()]
    bounds = pd.concat([gpd.read_parquet(f) for f in b_files], ignore_index=True) if b_files else None
    if bounds is not None:
        bounds = gpd.GeoDataFrame(bounds, geometry="geometry", crs=config.CRS_STORAGE)
    keymap: dict[str, str] = {}
    for s in sources:
        mod = SOURCES[s]
        recs = mod.records(data_root)
        if recs.empty:
            print(f"[attach] {s}: no raw files — run the fetch script first")
            continue
        if not dry_run:
            print(f"[attach] {s}: source table {mod.write_source(data_root)}")
            if hasattr(mod, "write_raw"):
                print(f"[attach] {s}: yearly records {mod.write_raw(data_root)}")
        gdf, stats, _ = attach_source(gdf, s, recs, data_root, slugs, bounds, keymap)
        print(f"[attach] {s}: " + ", ".join(f"{k} {v}" for k, v in stats.items()))
    if dry_run:
        return gdf
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


def verify(data_root: Path, scope: str, sources: tuple[str, ...] = ("associations",), workers: int = 8):
    """Imprint check for the websites this stage wrote (network: one imprint fetch per new
    host, through the shared imprint cache). Only those rows get a verdict — the general
    imprint stage would re-judge every row and undo what later stages found. A site that is
    not confirmed stays, with its verdict (``mismatch``, ``no_impressum`` …)."""
    import time

    import geopandas as gpd

    from . import export, paths
    from .web import impressum

    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    part = gdf["website_source"].isin(list(sources)) & gdf["website_host"].notna() & gdf["name"].notna()
    hosts = sorted(set(gdf.loc[part, "website_host"].astype(str)))
    print(f"[attach] imprint check: {int(part.sum())} rows, {len(hosts)} hosts")
    recs = impressum.fetch_hosts(data_root, hosts, workers, tag="attach")
    impressum.ensure_columns(gdf)
    today, counts = time.strftime("%Y-%m-%d"), {}
    for i in gdf.index[part]:
        rec = recs.get(str(gdf.at[i, "website_host"]))
        if rec is None:
            continue
        v = impressum.verdict(rec, gdf.at[i, "name"], gdf.at[i, "address_postcode"])
        counts[v] = counts.get(v, 0) + 1
        impressum.write_row(gdf, i, rec, v, today)
    print(f"[attach] imprint verdicts {counts}")
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf
