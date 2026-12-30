"""Carry the website results of an earlier merged table over to a rebuilt one (2026-12-30).

Every source is refreshed at least once a year. A refresh of OpenStreetMap, the energy register
or any other adapter source rebuilds the merged table from scratch — and the website results
live ONLY in that table: imprint verdicts, sites found by search, hunt, contact data, top hits,
language-model and hand-check verdicts, group links, "no website exists", candidates. This
stage moves them from the old table (``--from``) to the new one, entity by entity.

Which old row is which new row (first rule that answers):

1. the same ``id``;
2. a shared member id (``member_ids``; a cluster whose leading record changed keeps its members);
3. the same normalised name + postcode, when that pair is unique in the new table;
4. the same normalised name, when it is unique in both tables.

Rules 1 and 2 also need the names to agree (ratio ≥ 85): an OpenStreetMap object that now
carries another company's name is another company. Several old rows for one new row: the one
with the strongest result wins.

What is written to a matched new row:

* the old row's result is SETTLED (imprint-verified, language model, hand check, official site,
  search hit, group site) → the whole website block of the old row; a different site the new
  extract brought goes to ``website_candidate``;
* the new row has no site, or the same host → the old block (site, source, verdict, imprint fields);
* the new row has another site and the old one was not settled → the new one stays, the old
  site goes to ``website_candidate`` (no site gets lost);
* ``website_absent`` only where the new row has no site; ``website_candidate``, ``legal_name``
  and ``legal_form`` only where the new row has none.

Old rows with a result that find no new row are listed in
``geoextract/eval/carry_unmatched_<scope>.csv`` — nothing disappears silently.

Order after a refresh: ``extract`` → ``attach`` → ``carry --from <old table>`` →
``register match`` → ``register forms`` → ``web siblings`` → ``web settle`` → serve build.
Idempotent: a second run writes the same values. No network.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from . import paths
from .resolve import normalize_name

SETTLED = ("name+plz", "name", "hand_checked", "llm_judged", "wikidata_official", "site_mention", "search_title")
IMP = ["imp_legal_name", "imp_legal_form", "imp_court", "imp_register_type", "imp_register_no", "imp_registration",
       "imp_vat_id", "imp_street", "imp_plz", "imp_city", "imp_score", "imp_url"]
WEB = ["website", "website_host", "website_kind", "website_listing", "website_source", "website_verified",
       "website_verified_at", "website_score", "website_relation", "website_replaced", "website_replaced_source", *IMP]
FILL = ["website_candidate", "legal_name", "legal_form"]          # written only where the new row has none
NAME_RATIO = 85
_RANK = {"name+plz": 0, "name": 1, "hand_checked": 2, "llm_judged": 3, "wikidata_official": 4, "site_mention": 5, "search_title": 6}


def _col(df: pd.DataFrame, c: str) -> pd.Series:
    return df[c].astype("string") if c in df.columns else pd.Series(pd.NA, index=df.index, dtype="string")


def _b(s: pd.Series) -> pd.Series:
    return s.fillna(False).astype(bool)


def has_result(df: pd.DataFrame) -> pd.Series:
    """Rows that carry something a later stage found (not just the site the extract brought)."""
    src = _col(df, "website_source")
    return (_col(df, "website_verified").notna() | _col(df, "website_absent").notna() | _col(df, "website_candidate").notna()
            | _col(df, "website_relation").notna() | (_col(df, "website").notna() & _b(src != "extract")))


def settled(df: pd.DataFrame) -> pd.Series:
    return _col(df, "website").notna() & (_b(_col(df, "website_verified").isin(SETTLED)) | _b(_col(df, "website_relation") == "group"))


def _keys(names: pd.Series) -> pd.Series:
    uniq = {n: normalize_name(n, strip_noise=True) for n in names.dropna().unique()}
    return names.map(uniq).fillna("").astype(str)


def _members(df: pd.DataFrame) -> pd.DataFrame:
    """(row, member id) for every row: its own id and the ids in ``member_ids``."""
    own = pd.DataFrame({"row": df.index, "mid": df["id"].astype(str).to_numpy()})
    if "member_ids" not in df.columns:
        return own
    m = df["member_ids"].dropna().astype(str).str.split("|").explode()
    return pd.concat([own, pd.DataFrame({"row": m.index, "mid": m.to_numpy()})], ignore_index=True).drop_duplicates()


def pairs(old: pd.DataFrame, new: pd.DataFrame) -> pd.DataFrame:
    """One line per new row that receives an old row's results: ``new``, ``old``, ``rule``
    (id | member | name+postcode | name). ``old`` and ``new`` need a unique index."""
    from rapidfuzz import fuzz

    o = old[has_result(old)]
    okey, nkey = _keys(o["name"]), _keys(new["name"])
    found: list[pd.DataFrame] = []

    # 1 — the same id
    by_id = pd.Series(new.index, index=new["id"].astype(str))
    hit = o["id"].astype(str).map(by_id).dropna()
    found.append(pd.DataFrame({"old": hit.index, "new": hit.to_numpy(), "rule": "id"}))
    rest = o.drop(index=hit.index)

    # 2 — a shared member id: the new row that shares the most members
    if len(rest):
        j = _members(rest).merge(_members(new), on="mid", suffixes=("_old", "_new"))
        if len(j):
            n = j.groupby(["row_old", "row_new"]).size().rename("n").reset_index().sort_values("n", ascending=False)
            n = n.drop_duplicates("row_old")
            found.append(pd.DataFrame({"old": n["row_old"].to_numpy(), "new": n["row_new"].to_numpy(), "rule": "member"}))
            rest = rest.drop(index=n["row_old"])

    got = pd.concat(found, ignore_index=True)
    # rules 1 and 2: the names must still agree
    a, b = okey.reindex(got["old"]).to_numpy(), nkey.reindex(got["new"]).to_numpy()
    same = np.array([bool(x) and bool(y) and (x == y or fuzz.token_sort_ratio(x, y) >= NAME_RATIO) for x, y in zip(a, b)], dtype=bool)
    both_unnamed = np.array([not x and not y for x, y in zip(a, b)], dtype=bool)
    renamed = got[~(same | both_unnamed)]
    got = got[same | both_unnamed]
    rest = pd.concat([rest, o.loc[renamed["old"]]])
    taken = set(got["new"])

    # 3 — name + postcode, unique in the new table; 4 — the name alone, unique in both tables
    if len(rest):
        nplz = _col(new, "address_postcode").fillna("")
        nn = pd.DataFrame({"new": new.index, "k": nkey.to_numpy(), "plz": nplz.to_numpy()})
        nn = nn[(nn["k"] != "") & ~nn["new"].isin(taken)]
        ro = pd.DataFrame({"old": rest.index, "k": okey.reindex(rest.index).to_numpy(),
                           "plz": _col(rest, "address_postcode").fillna("").to_numpy()})
        ro = ro[ro["k"] != ""]
        u = nn[nn["plz"] != ""].drop_duplicates(["k", "plz"], keep=False)
        m3 = ro[ro["plz"] != ""].merge(u, on=["k", "plz"])
        found3 = pd.DataFrame({"old": m3["old"].to_numpy(), "new": m3["new"].to_numpy(), "rule": "name+postcode"})
        ro = ro[~ro["old"].isin(set(m3["old"]))]
        u4 = nn[~nn["new"].isin(set(m3["new"]))].drop_duplicates("k", keep=False)
        m4 = ro.drop_duplicates("k", keep=False).merge(u4[["new", "k"]], on="k")
        found4 = pd.DataFrame({"old": m4["old"].to_numpy(), "new": m4["new"].to_numpy(), "rule": "name"})
        got = pd.concat([got, found3, found4], ignore_index=True)

    # several old rows for one new row: the strongest result wins
    v = _col(old, "website_verified").reindex(got["old"]).map(_RANK).fillna(8).to_numpy()
    grp = (_col(old, "website_relation").reindex(got["old"]) == "group").fillna(False).to_numpy()
    got = got.assign(rank=np.where((v == 8) & grp, 7, v)).sort_values("rank", kind="stable").drop_duplicates("new")
    return got[["new", "old", "rule"]].reset_index(drop=True)


def _reg(hosts: pd.Series) -> pd.Series:
    from .web.discover import _registered
    uniq = {h: _registered(h.removeprefix("www.")) for h in hosts.dropna().unique()}
    return hosts.map(uniq)


def apply(new: pd.DataFrame, old: pd.DataFrame, pr: pd.DataFrame) -> dict[str, int]:
    """Write the old rows' results into ``new`` (in place) along ``pr``; returns the counts."""
    for c in [*WEB, *FILL, "website_absent"]:
        if c in old.columns and c not in new.columns:
            new[c] = pd.array([None] * len(new), dtype=old[c].dtype)
    idx = pd.Index(pr["new"])
    O = old.loc[pr["old"]].set_axis(idx)
    N = new.loc[idx]
    o_site, n_site = _col(O, "website"), _col(N, "website")
    same_host = _b(_reg(_col(O, "website_host")) == _reg(_col(N, "website_host"))) & o_site.notna()
    strong = settled(O)
    take = strong | (o_site.notna() & n_site.isna()) | same_host            # the old block is written
    verdict_only = o_site.isna() & n_site.isna() & _col(O, "website_verified").notna()   # e.g. a dead site that was removed
    block = take | verdict_only
    cand_new = take & n_site.notna() & ~same_host                            # the new extract's other site → candidate
    cand_old = ~take & o_site.notna() & n_site.notna()                       # the old unsettled site → candidate
    cand = pd.Series(pd.NA, index=idx, dtype="string")
    cand[cand_new] = n_site[cand_new]
    cand[cand_old] = o_site[cand_old]
    for c in WEB:
        if c in old.columns:
            new.loc[idx[block.to_numpy()], c] = O.loc[block, c].to_numpy()
    n_site = _col(new.loc[idx], "website")
    stats = {"rows_matched": len(pr), "block_written": int(block.sum()), "settled_kept": int(strong.sum()),
             "new_site_to_candidate": int(cand_new.sum()), "old_site_to_candidate": int(cand_old.sum())}
    if "website_absent" in old.columns:
        ab = _col(O, "website_absent").notna() & n_site.isna()
        new.loc[idx[ab.to_numpy()], "website_absent"] = O.loc[ab, "website_absent"].to_numpy()
        stats["absent_written"] = int(ab.sum())
    for c in FILL:
        if c not in old.columns:
            continue
        val = _col(O, c)
        if c == "website_candidate":
            val = val.fillna(cand)
        fill = val.notna() & _col(new.loc[idx], c).isna()
        new.loc[idx[fill.to_numpy()], c] = val[fill].to_numpy()
        stats[f"{c}_filled"] = int(fill.sum())
    return stats


def run(data_root: Path, scope: str, source: Path, dry_run: bool = False) -> pd.DataFrame:
    import geopandas as gpd

    from . import export

    new = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    cols = ["id", "name", "address_postcode", "member_ids", "website_absent", *WEB, *FILL]
    import pyarrow.parquet as pq
    have = set(pq.ParquetFile(source).schema_arrow.names)
    old = pd.read_parquet(source, columns=[c for c in cols if c in have])
    res = has_result(old)
    print(f"[carry] {scope}: new table {len(new)} rows; old table {len(old)} rows, {int(res.sum())} with a website result "
          f"({int(settled(old).sum())} settled)")
    pr = pairs(old, new)
    print(f"[carry] matched {len(pr)} new rows — by rule {pr['rule'].value_counts().to_dict()}")
    lost = old[res & ~old.index.isin(set(pr["old"]))]
    out = data_root / "geoextract" / "eval" / f"carry_unmatched_{scope}.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    keep = [c for c in ("id", "name", "address_postcode", "website", "website_source", "website_verified", "website_relation",
                        "website_absent", "website_candidate") if c in lost.columns]
    lost[keep].to_csv(out, index=False)
    print(f"[carry] old rows with a result and no new row: {len(lost)} ({int(settled(lost).sum())} settled) → {out}")
    stats = apply(new, old, pr)
    print(f"[carry] {stats}")
    if dry_run:
        return new
    for p in [*export.write_merged(new, data_root, scope), export.write_summary(new, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return new


__all__ = ["apply", "has_result", "pairs", "run", "settled"]
