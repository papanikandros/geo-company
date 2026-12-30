"""Websites of the operating companies behind industrial-emissions plants (2026-12-30).

An IED row often carries a plant name ("Deponie Nißma"); the register names the operating
company in the raw field ``Muttergesellschaft``. The sibling stage hands that company's site to
the plant (route ``ied_parent``) — but only when the company is a row of the table with an
imprint-verified site. This module finds a site for the operating companies that are NOT:

``find`` reads the cached search answers for each such company (no query is sent here — the
cache is filled beforehand, one query per company), opens the first hits and judges them with
the rules of the top-hit stage (imprint names the company; site names it; title + domain).
The result is kept in ``web/ied_operator_sites.parquet`` — the table is not written. The
sibling stage reads that file and treats an accepted company like a donor, so a later run of
it plans the same plants again. A plant row gets ``website_relation = group``, unverified.
"""
from __future__ import annotations

import concurrent.futures as cf
import time
from pathlib import Path

import pandas as pd

from .. import paths
from ..resolve import normalize_name

IMPRINT = ("name+plz", "name")
COLUMNS = ["key", "operator", "postcode", "town", "plants", "reg", "url", "verdict", "label", "evidence", "checked_at"]


def sites_parquet(data_root: Path) -> Path:
    return data_root / "geoextract" / "web" / "ied_operator_sites.parquet"


def wanted(rows: list[tuple], operator_of: dict[str, str], by_key: dict[str, str]) -> dict[str, dict]:
    """Operating companies to look up: key → {operator, postcode, town, plants}. ``rows``:
    (name, id, member_ids, postcode, town) of the IED rows. A company that is the row's own
    name, or already a donor with a verified site, is left out. Postcode and town are given
    only when all of the company's plants share them (then it is likely the seat)."""
    out: dict[str, dict] = {}
    for name, rid, members, plz, town in rows:
        ids = [rid] if isinstance(rid, str) else []
        ids += members.split("|") if isinstance(members, str) else []
        own = normalize_name(name, strip_noise=True) if isinstance(name, str) else ""
        for x in ids:
            op = operator_of.get(x)
            k = normalize_name(op, strip_noise=True) if op else ""
            if not k or k == own or k in by_key:
                continue
            d = out.setdefault(k, {"operator": op, "plz": set(), "towns": set(), "plants": set()})
            d["plz"].add(plz if isinstance(plz, str) else None)
            d["towns"].add(town if isinstance(town, str) else None)
            d["plants"].add(name)
    for d in out.values():
        d["postcode"] = next(iter(d["plz"])) if len(d["plz"]) == 1 else None
        d["town"] = next(iter(d["towns"])) if len(d["towns"]) == 1 else None
        d["plants"] = len(d.pop("plants"))
        del d["plz"], d["towns"]
    return out


def accepted(data_root: Path) -> tuple[dict[str, str], dict[str, str]]:
    """key → registered domain and domain → address of the operating companies whose site
    was accepted: an imprint that names the company, or a weaker hit on a domain that is the
    company's name."""
    p = sites_parquet(data_root)
    if not p.exists():
        return {}, {}
    df = pd.read_parquet(p)
    ok = df[df["verdict"].isin(IMPRINT) | (df["verdict"].notna() & df["label"].fillna(False).astype(bool))]
    return dict(zip(ok["key"], ok["reg"])), dict(zip(ok["reg"], ok["url"]))


def find(data_root: Path, scope: str, workers: int = 8, deep: bool = False, dry_run: bool = False) -> pd.DataFrame:
    import geopandas as gpd

    from . import search, siblings, tophit
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    raw = paths.source_parquet(data_root, "ied", scope).parent / f"ied_raw_{scope}.parquet"
    if not raw.exists():
        raise SystemExit(f"[operators] {raw} missing — run: geoextract raw build --sources ied")
    places = {p.replace(" ", "") for p in search.place_keys(gdf, data_root)}
    by_key = siblings.donor_sites(gdf)[0]
    ied = gdf[gdf["source"].astype("string").str.contains("ied", regex=False).fillna(False) & gdf["name"].notna()]
    want = wanted(list(zip(ied["name"], ied["id"], ied["member_ids"], ied["address_postcode"], ied["address_city"])),
                  siblings.ied_operators(raw), by_key)
    answers = tophit.load_answers(data_root)
    sorted_q, freq = sorted(answers), tophit.domain_frequency(answers)
    jobs = []
    for k, d in want.items():
        res = tophit.answers_for([d["operator"]], answers, sorted_q)
        cands = tophit.candidates(d["operator"], res, freq) if res else []
        jobs.append((k, d, len(res), cands))
    print(f"[operators] {scope}: {len(want)} operating companies without a verified site in the table; "
          f"with cached answers {sum(1 for j in jobs if j[2])}, with an own-looking site in the first places {sum(1 for j in jobs if j[3])}")
    if dry_run:
        return pd.DataFrame(columns=COLUMNS)
    pages = tophit.Pages(deep=deep)
    today = time.strftime("%Y-%m-%d")

    def one(job) -> dict:
        k, d, _, cands = job
        best = None
        for c in cands:
            try:
                got = tophit.judge(d["operator"], d["postcode"], c, pages, d["town"])
            except Exception as exc:   # noqa: BLE001 — one unreadable site must not stop the run
                print(f"[operators] {d['operator']}: {type(exc).__name__} on {c['reg']}")
                continue
            if got is None:
                continue
            v = tophit.settle(got["verdict"], c["reg"], c["label"], places, d["operator"], bool(got.get("imp_url")))
            if v is None:
                continue
            rank = {"name+plz": 0, "name": 1}.get(v, 2 if c["label"] else 3)
            if best is None or rank < best[0]:
                best = (rank, {"reg": c["reg"], "url": got["url"], "verdict": v, "label": bool(c["label"]), "evidence": got["evidence"]})
            if rank <= 1:
                break
        rec = {"key": k, "operator": d["operator"], "postcode": d["postcode"], "town": d["town"], "plants": d["plants"],
               "reg": None, "url": None, "verdict": None, "label": False, "evidence": None, "checked_at": today}
        if best:
            rec.update(best[1])
        return rec

    t0, recs = time.time(), []
    todo = [j for j in jobs if j[3]]
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for n, rec in enumerate(ex.map(one, todo), 1):
            recs.append(rec)
            if n % 100 == 0 or n == len(todo):
                print(f"[operators] {n}/{len(todo)} companies judged, {pages.n} pages ({time.time() - t0:.0f} s)")
    df = pd.DataFrame(recs, columns=COLUMNS)
    p = sites_parquet(data_root)
    if p.exists():      # a company judged earlier keeps its accepted site when this run finds nothing
        old = pd.read_parquet(p)
        keep = old[~old["key"].isin(set(df.loc[df["verdict"].notna(), "key"])) & old["verdict"].notna()]
        df = pd.concat([df[~df["key"].isin(set(keep["key"]))], keep], ignore_index=True)
    p.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(p, index=False)
    ok = accepted(data_root)[0]
    print(f"[operators] verdicts {df['verdict'].fillna('(none)').value_counts().to_dict()}; accepted {len(ok)} companies "
          f"with {int(df.loc[df['key'].isin(set(ok)), 'plants'].sum())} plant names → {p}")
    return df


__all__ = ["accepted", "find", "sites_parquet", "wanted"]
