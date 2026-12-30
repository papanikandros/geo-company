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

* ``name_prefix`` (2026-12-28) — the name is the name of a company with an imprint-verified
  site of its own, followed by a plant or site ("… GmbH, Kalkwerk Saal"); see ``plan_prefix``.
* ``ied_parent`` (2026-12-28) — an industrial-emissions installation under a plant name
  ("Deponie Nißma") whose operating company in the register has a verified site.
  Both write the company's site as ``website_relation = group``, not imprint-verified.

All are idempotent: a run first clears what an earlier run of this stage wrote for its datasets.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pandas as pd

from .. import paths
from ..resolve import normalize_name
from . import contact, impressum, operators
from .discover import _registered, name_tokens

ROUTES = ("same_name", "group_name", "name_prefix", "ied_parent")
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


SITE_WORDS = ("werk", "betrieb", "standort", "niederlassung", "anlage", "deponie", "lager", "sparte", "station", "abteilung")
_SEP_RE = re.compile(r"[,;(/]|\s[-–]\s")
_FORM_RE = re.compile(r"\b(?:gmbh|mbh|ag|kg|se|eg|ohg|kgaa|ug|aör|e\.\s?v\.|e\.\s?g\.)(?![\w])", re.IGNORECASE)


def donor_sites(gdf: pd.DataFrame) -> tuple[dict[str, str], dict[str, str], dict[str, set[str]]]:
    """Companies whose OWN site is imprint-verified, by normalised name (legal form and spelling
    stripped): key → the one registered domain (keys with two domains are left out), domain → URL,
    key → postcodes of its rows."""
    v = gdf["website_verified"].astype("string").isin(["name+plz", "name"])
    rel = gdf["website_relation"].astype("string").fillna("own") if "website_relation" in gdf.columns else "own"
    kind = gdf["website_kind"].astype("string").fillna("own") if "website_kind" in gdf.columns else "own"
    d = gdf.loc[v & (rel == "own") & (kind != "chain") & gdf["name"].notna() & gdf["website_host"].notna(),
                ["name", "website", "website_host", "address_postcode"]]
    d = d.assign(key=d["name"].map(lambda n: normalize_name(n, strip_noise=True)),
                 reg=d["website_host"].map(lambda h: _registered(contact._bare(h) or "")))
    d = d[(d["key"].str.len() >= 5) & (d["reg"] != "")]
    one = d.groupby("key")["reg"].agg(lambda s: s.iloc[0] if s.nunique() == 1 else None).dropna()
    url_of = d.drop_duplicates("reg").set_index("reg")["website"].to_dict()
    plz_of = d.groupby("key")["address_postcode"].agg(lambda s: {x for x in s.dropna()}).to_dict()
    return one.to_dict(), url_of, plz_of


def plan_prefix(rows: list[tuple], by_key: dict[str, str], plz_of: dict[str, set[str]]) -> dict:
    """row → donor key. The row's name is a verified company's name (≥ 2 words, ≥ 10 letters)
    followed by a site: "Röben Tonbaustoffe GmbH Ziegelei Werk Querenstede", "Fels-Werke GmbH,
    Kalkwerk Saal". Needed besides the prefix: a separator right after the company's name, or a
    site word (Werk, Standort, Deponie …) in the rest of the name, or a row of the company in the same
    postcode — "Green Energy Bauernsand GmbH & Co. KG" is no site of "Green Energy". The same
    normalised name ("Sailer GbR" / "Sailer GmbH") counts only with the same postcode.
    ``rows``: (row, name, postcode)."""
    long_keys = {k for k in by_key if " " in k and len(k) >= 10}
    out: dict = {}
    for i, name, plz in rows:
        if not isinstance(name, str):
            continue
        key = normalize_name(name, strip_noise=True)
        near = isinstance(plz, str) and plz in plz_of.get(key, ())
        if key in by_key:
            if near:
                out[i] = key
            continue
        parts = key.split(" ")
        for n in range(len(parts) - 1, 1, -1):
            cand = " ".join(parts[:n])
            if cand not in long_keys:
                continue
            head = normalize_name(_SEP_RE.split(name, maxsplit=1)[0], strip_noise=True)
            site_word = any(w in p for p in parts[n:] for w in SITE_WORDS) or parts[n] in ("nl", "zn", "znl")
            # two words without a legal form are often a person ("Jörn Haase - Stückenredder" is not the dentist Dr. Haase)
            firm = n >= 3 or bool(_FORM_RE.search(name))
            if (firm and (head == cand or site_word)) or (isinstance(plz, str) and plz in plz_of.get(cand, ())):
                out[i] = cand
            break
    return out


def ied_operators(raw: Path) -> dict[str, str]:
    """IED installation id → the operating company the register names for it (field
    ``Muttergesellschaft``), latest report year."""
    import pyarrow.parquet as pq
    out: dict[str, tuple[str, str]] = {}
    for rec in pq.read_table(raw, columns=["id", "fields"]).to_pylist():
        f = dict(rec["fields"]) if rec["fields"] else {}
        op, year = f.get("Muttergesellschaft"), f.get("Berichtsjahr") or ""
        if op and (rec["id"] not in out or year >= out[rec["id"]][0]):
            out[rec["id"]] = (year, op.strip())
    return {k: v[1] for k, v in out.items()}


def plan_parent(rows: list[tuple], operator_of: dict[str, str], by_key: dict[str, str]) -> dict:
    """row → donor key: the row is an IED installation under a plant name ("Deponie Nißma",
    "Legehennenanlage Grambow") and the register's operating company — another name than the
    row's — has a verified site. ``rows``: (row, name, id, member_ids)."""
    out: dict = {}
    for i, name, rid, members in rows:
        ids = [rid] if isinstance(rid, str) else []
        ids += members.split("|") if isinstance(members, str) else []
        own = normalize_name(name, strip_noise=True) if isinstance(name, str) else ""
        keys = {normalize_name(operator_of[x], strip_noise=True) for x in ids if x in operator_of} - {own, ""}
        hit = {k for k in keys if k in by_key}
        if len({by_key[k] for k in hit}) == 1:
            out[i] = sorted(hit)[0]
    return out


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
    for c in _WRITE:
        if c not in gdf.columns:
            gdf[c] = pd.array([None] * len(gdf), dtype="Float64" if c == "website_score" else "string")
    before = gdf.loc[prev, _WRITE].copy()        # what the rows carried: later stages may have refined a copy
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

    # --- the name of a company with a verified site, plus a plant or site suffix; IED operator -------
    by_key, url_of, plz_of = donor_sites(gdf)
    rest = [i for i in gdf.index[part] if i not in plan]
    plz = gdf["address_postcode"].astype("string") if "address_postcode" in gdf.columns else pd.Series(pd.NA, index=gdf.index)
    hand = gdf["website_absent"].astype("string").eq("hand_checked").fillna(False) if "website_absent" in gdf.columns else pd.Series(False, index=gdf.index)
    rest = [i for i in rest if not hand.at[i]]
    for i, k in plan_prefix([(i, gdf.at[i, "name"], plz.at[i]) for i in rest], by_key, plz_of).items():
        plan[i] = (None, by_key[k], "name_prefix")
    raw = paths.source_parquet(data_root, "ied", scope).parent / f"ied_raw_{scope}.parquet"
    if raw.exists() and "member_ids" in gdf.columns:
        is_ied = gdf["source"].astype("string").str.contains("ied", regex=False).fillna(False)
        todo = [(i, gdf.at[i, "name"], gdf.at[i, "id"], gdf.at[i, "member_ids"]) for i in rest if i not in plan and is_ied.at[i]]
        # operating companies that are no row with a verified site: the site the operator search accepted
        ops_key, ops_url = operators.accepted(data_root)
        both = {**ops_key, **by_key}
        url_of = {**ops_url, **url_of}
        for i, k in plan_parent(todo, ied_operators(raw), both).items():
            plan[i] = (None, both[k], "ied_parent")

    for i, (donor, host, route) in plan.items():
        stats[route] = stats.get(route, 0) + 1
    groups = sorted(((b, s, sum(1 for i, x in brand.items() if x == b)) for b, s in site.items()), key=lambda x: -x[2])
    print(f"[siblings] {scope}: {int(part.sum())} named rows without a website"
          f"{' in source ' + source if source else ''}; planned {stats} ({time.time() - t0:.0f} s)")
    print("[siblings] group sites: " + ", ".join(f"{b} → {s} ({n})" for b, s, n in groups[:60]))
    if dry_run:
        return gdf
    kept = 0
    for i in before.index:
        # no site gets lost and no later finding is undone (2026-12-28): a row that gets the same
        # domain again keeps the verdict and relation a later imprint check gave it; a row that is
        # not planned any more keeps a site the imprint confirmed, any other goes to the candidates
        old_host = before.at[i, "website_host"]
        same = i in plan and isinstance(old_host, str) and _registered(contact._bare(old_host) or "") == _registered(contact._bare(plan[i][1]) or "")
        proven = before.at[i, "website_verified"] in ("name", "name+plz") if isinstance(before.at[i, "website_verified"], str) else False
        if same or (i not in plan and proven):
            for c in _WRITE:
                gdf.at[i, c] = before.at[i, c]
            plan.pop(i, None)
            kept += 1
        elif isinstance(before.at[i, "website"], str) and "website_candidate" in gdf.columns and pd.isna(gdf.at[i, "website_candidate"]):
            gdf.at[i, "website_candidate"] = before.at[i, "website"]
    if kept:
        print(f"[siblings] {kept} rows keep what they carried (same domain again, or an imprint-confirmed copy)")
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
            gdf.at[i, "website"] = url_of.get(host, f"https://{host}") if route in ("name_prefix", "ied_parent") else f"https://{host}"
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


__all__ = ["ROUTES", "brand_token", "donor_sites", "ied_operators", "plan_parent", "plan_prefix", "run"]
