"""Stage 3g — targeted website hunt for one part of the table (2026-12-05).

For the named rows of the given datasets that still have no imprint-verified website
(optionally only energy-register rows with a WZ code), several routes that the general
stages do not cover. The routes run in this order and a row leaves the hunt as soon as its
site is verified:

* ``revive`` — hosts the imprint cache holds as ``dead`` are fetched again, also under
  ``www.`` (or without it). The first pass ran tens of thousands of fetches in parallel and
  marked living sites dead: of 14 "dead" company e-mail domains probed by hand, 8 answered
  (enerparc.com, garbe.de, swsry.de …). Covers the rows' present websites and their e-mail
  domains.
* ``email`` — the row's e-mail domain once more, now that its host may be alive, and with
  two rules the contact stage does not have: a domain the learned-provider rule set aside
  because its users have many different websites (a manager whose project companies each
  run an own site: bbwind.de, aldi-nord.de) is the GROUP site of a row that has none, as
  long as its users are companies (legal form in the name), not private operators; and a
  living site that refuses our fetch or shows no imprint is written as unconfirmed.
* ``imprint_text`` — no network: imprints already in the cache whose text holds the row's
  whole name (``recheck.soft_name``). Accepted when the host label or the imprint's legal
  name is the company, or the postcode stands there too, or — for project companies
  ("Windpark Hohenlochen GmbH & Co. KG") — exactly one domain names it: the manager's site
  that lists its companies (relation ``group``, but verified by the imprint).
* ``guess`` — domain guesses beyond stage 3b (more spellings and endings, register name,
  first distinctive word, name + town) plus the labels of the Common Crawl ``.de`` list,
  DNS, then the imprint check with the strict rule of the discovery routes.

Nothing is reset: the hunt only ever touches rows without a verified site, so a second run
continues where the first one stopped. ``website_source`` names the route.
"""
from __future__ import annotations

import collections
import concurrent.futures as cf
import re
import time
from pathlib import Path

import pandas as pd
import requests  # noqa: F401

from .. import config, paths
from ..resolve import normalize_name
from . import ccindex, contact, impcache, impressum, recheck, safefetch
from .discover import _registered, dns_lookup, name_tokens

ROUTES = ("revive", "email", "imprint_text", "guess")
VERIFIED = ("name+plz", "name")
LIVING = ("blocked", "robots", "no_impressum")
COMPANY_FORM_RE = re.compile(r"\b(gmbh|mbh|ag|se|kg|ohg|ug|eg|e\.g\.|kgaa|aör|adör|stiftung|genossenschaft)\b", re.IGNORECASE)
PROJECT_RE = re.compile(r"solar|photovoltaik|\bpv\b|wind|energie|energy|biogas|bioenergie|kraftwerk|strom|sonnen|bürger|buerger|"
                        r"wasserkraft|power|\bbhkw\b|netz|\bwp\b|\bwea\b", re.IGNORECASE)
_FORM_RE = re.compile(r"\b(gmbh|mbh|ag|se|kg|ohg|ug|eg|kgaa|gbr|ev|inc|ltd|llc|corp|bv|nv|sarl|srl|aps|ab|oy|sa)\b")
GUESS_TLDS =("de", "com", "eu", "net", "org", "info")
GROUP_MIN_USERS = 3
GROUP_COMPANY_SHARE = 0.7
MAX_TEXT_HOSTS = 3000      # a name word on more imprints than this is no handle for the text route


def _target_rows(gdf: pd.DataFrame, sources: list[str], wz_only: bool) -> pd.Series:
    src = gdf["source"].astype("string")
    part = pd.Series(False, index=gdf.index)
    for s in sources:
        m = src.str.contains(s, regex=False).fillna(False)
        if s == "mastr" and wz_only and "mastr_wz_code" in gdf.columns:
            m &= gdf["mastr_wz_code"].notna()
        part |= m
    return part & gdf["name"].notna() & ~gdf["website_verified"].isin(VERIFIED)


def _other(host: str) -> str:
    return host[4:] if host.startswith("www.") else "www." + host


def revive(data_root: Path, hosts: list[str], workers: int = 8, progress: impcache.Progress | None = None) -> dict[str, int]:
    """Second fetch for cached ``dead`` / ``error`` hosts, also under the other spelling
    (with / without ``www.``); a host that answers replaces its record. Returns counts.
    Saved every 500 hosts; with ``progress`` a restart skips the hosts already tried."""
    cache = impcache.read(data_root, hosts=[h for h in hosts if isinstance(h, str)], columns=["status"])
    status = dict(zip(cache["host"], cache["status"]))
    todo = sorted({h for h in hosts if isinstance(h, str) and status.get(h) in ("dead", "error")})
    if progress is not None and progress.done:
        left = [h for h in todo if h not in progress.done]
        print(f"[hunt:revive] continuing: {len(todo) - len(left)} hosts tried by an earlier start are skipped")
        todo = left
    if not todo:
        return {}
    courts, cities = impressum.known_courts(data_root), impressum.known_cities(data_root)
    session = safefetch.session("hunt")
    session.headers.update({"User-Agent": impressum.USER_AGENT})

    def one(h: str) -> dict:
        rec = impressum.safe_process_host(session, h, courts, cities)
        if rec.get("status") in ("dead", "error"):
            alt = impressum.safe_process_host(session, _other(h), courts, cities)
            if alt.get("status") not in ("dead", "error"):
                alt["host"] = h
                if not alt.get("final_host"):
                    alt["final_host"] = _other(h)
                rec = alt
        rec["checked_at"] = time.strftime("%Y-%m-%d")
        return rec

    t0, new, alive, mark, out = time.time(), [], 0, 0, collections.Counter()
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        for k, rec in enumerate(ex.map(one, todo), 1):
            out[rec.get("status") or "dead"] += 1
            if rec.get("status") not in ("dead", "error"):
                new.append(rec)
                alive += 1
            if k % 500 == 0 or k == len(todo):
                if new:
                    impcache.upsert(data_root, new)          # a crash or a stop loses at most 500 hosts
                    new = []
                if progress is not None:
                    progress.add(todo[mark:k])
                    mark = k
                print(f"[hunt:revive] {k}/{len(todo)} hosts, {alive} alive again ({time.time() - t0:.0f} s)", flush=True)
    return dict(out)


def judge(rec: dict, name: object, plz: object, host: str, given: bool, compact: dict) -> tuple[str, bool]:
    """(verdict, verified) for ``rec`` as the site of the company: the imprint verdict,
    lifted to ``name`` when the whole name stands in the imprint text; verified = postcode
    too, or the strict rule of the discovery routes, or the whole name (``given``: the
    company itself named the host)."""
    v = impressum.verdict(rec, name, plz)
    if rec.get("status") not in impressum.OK_STATUS:
        return v, False
    if host not in compact:
        compact[host] = recheck._compact_text(rec.get("text"))
    whole = recheck.soft_name(rec, name, compact[host])
    if whole and v not in VERIFIED:
        ok = isinstance(plz, str) and (plz == rec.get("imp_plz") or plz in set(impressum._as_list(rec.get("postcodes"))))
        v = "name+plz" if ok else "name"
    label = _registered(contact._bare(host) or "").split(".")[0]
    return v, v == "name+plz" or (v == "name" and (whole or given or ccindex.accept(rec, v, name, label)))


def _squash(s: object) -> str:
    return re.sub(r"[^a-z0-9äöüß]", "", str(s).lower()) if isinstance(s, str) else ""


def legal_is(rec: dict, name: object) -> bool:
    """The imprint's legal name is the company: same name key, and no contradicting legal
    form ("… GmbH & Co. KG" is not "… GbR" or "…, Inc.")."""
    key = normalize_name(name, strip_noise=True)
    legal = rec.get("imp_legal_name")
    if not key or not isinstance(legal, str) or normalize_name(legal, strip_noise=True) != key:
        return False
    mine, theirs = set(_FORM_RE.findall(str(name).lower())), set(_FORM_RE.findall(legal.lower()))
    return not (mine and theirs and not mine & theirs)


def strength(rec: dict, name: object, city: object, host: str) -> int:
    """How well a name-only imprint match on a host WE found (guess, text search) is backed:
    2 = the imprint's legal name is the company, or the company's town stands in the imprint;
    1 = the name stands there WITH its legal form ("Infinite Energy Solutions GmbH", not
    "…, Inc."), and either the imprint names no other entity or the host label is the name;
    0 = neither (hand check 2026-12-06: "Klaus Mayr PV" → a psychologist's klaus-mayr.de,
    "Canon Deutschland GmbH" → canon-giessen.de, "PT Photovoltaik OHG" → photovoltaik.de)."""
    legal = rec.get("imp_legal_name")
    lkey = normalize_name(legal, strip_noise=True) if isinstance(legal, str) and legal.strip() else None
    if legal_is(rec, name):
        return 2
    toks = set(impressum._as_list(rec.get("tokens")))
    own = set(name_tokens(name))
    if isinstance(city, str) and any(len(t) >= 4 and t not in own and t in toks for t in name_tokens(city)):
        return 2
    if not COMPANY_FORM_RE.search(str(name)) or _squash(name) not in _squash(rec.get("text")):
        return 0
    label = _registered(contact._bare(host) or "").split(".")[0].replace("-", "")
    return 1 if lkey is None or label == "".join(name_tokens(name)) else 0


def guesses(name: object, legal_name: object = None, city: object = None) -> list[str]:
    """Candidate hosts for a company, most specific first. More than stage 3b: both umlaut
    spellings, six endings, the register name, the first distinctive word alone (≥ 7
    letters) and with the town."""
    out: list[str] = []
    for n in (name, legal_name):
        toks = name_tokens(n)
        if not toks or not 5 <= len("".join(toks)) <= 40:
            continue
        forms = ["".join(toks), "-".join(toks)]
        if len(toks) > 2:
            forms += ["".join(toks[:2]), "-".join(toks[:2])]
        distinct = [t for t in toks if t not in impressum._HOST_GENERIC and t not in contact.LABEL_GENERIC]
        if distinct and len(distinct[0]) >= 7:
            forms.append(distinct[0])
            ct = name_tokens(city) if isinstance(city, str) else []
            if ct and ct[0] != distinct[0]:
                forms += [f"{distinct[0]}-{ct[0]}", f"{distinct[0]}{ct[0]}"]
        if COMPANY_FORM_RE.search(str(n)) and "gmbh" in str(n).lower():
            forms += ["".join(toks) + "-gmbh", "-".join(toks) + "-gmbh"]
        for f in list(forms):                    # "mueller" is also written "muller"
            alt = f.replace("ae", "a").replace("oe", "o").replace("ue", "u")
            if alt != f:
                forms.append(alt)
        for k, f in enumerate(dict.fromkeys(forms)):
            if not re.match(r"^[a-z0-9][a-z0-9-]{3,61}[a-z0-9]$", f):
                continue
            for tld in (GUESS_TLDS if k < 2 else GUESS_TLDS[:2]):
                out.append(f"{f}.{tld}")
    return list(dict.fromkeys(out))


def _write(gdf: pd.DataFrame, i, host: str, rec: dict, v: str, route: str, rel: str | None, today: str) -> None:
    impressum.keep_replaced(gdf, i)
    gdf.at[i, "website"], gdf.at[i, "website_host"] = f"https://{host}", host
    gdf.at[i, "website_kind"] = "group" if rel == "group" else "own"
    gdf.at[i, "website_source"] = route
    for c in impressum.EXTRA_COLUMNS:            # never mix the old site's imprint with the new one
        gdf.at[i, c] = pd.NA
    trail = (gdf.at[i, "website_replaced"], gdf.at[i, "website_replaced_source"])
    if v in VERIFIED and rel != "group":
        impressum.write_row(gdf, i, rec, v, today)   # register fields too: the imprint is the company's
    else:                                        # a manager's register number must never land on the managed company
        gdf.at[i, "website_verified"], gdf.at[i, "website_verified_at"] = v, today
    gdf.at[i, "website_replaced"], gdf.at[i, "website_replaced_source"] = trail
    gdf.at[i, "website_relation"] = rel if rel else pd.NA


def run(data_root: Path, scope: str, sources: list[str], wz_only: bool = True, routes: tuple[str, ...] = ROUTES,
        workers: int = 8, dry_run: bool = False, group: bool = True, map_orgs: bool = False) -> pd.DataFrame:
    """``map_orgs``: only rows of the map sources (no register dataset among the sources) whose entity kind is
    organisation — the rule for OpenStreetMap / Overture: no imprint work on objects, places or unclear rows."""
    import geopandas as gpd

    from .. import export
    from . import search
    t0 = time.time()
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    for c in ("website_kind", "website_host", "website_source", "website_relation"):
        if c not in gdf.columns:
            gdf[c] = pd.array([None] * len(gdf), dtype="string")
    today = time.strftime("%Y-%m-%d")
    stats: collections.Counter = collections.Counter()
    compact: dict = {}
    only_rows = recheck.map_organisations(gdf) if map_orgs else None

    def _target(g: pd.DataFrame, srcs: list[str], wz: bool) -> pd.Series:      # the module's rule, narrowed
        m = _target_rows(g, srcs, wz)
        return m & only_rows if only_rows is not None else m

    need = _target(gdf, sources, wz_only)
    print(f"[hunt] {scope}: {int(need.sum())} rows / {gdf.loc[need, 'name'].nunique()} names without a verified site in "
          f"{'+'.join(sources)}{' (energy register: WZ code only)' if wz_only else ''}")
    dom = gdf.loc[need, "email"].map(contact.email_domain)
    static = set(config.WEBSITE_MAIL_PROVIDER_HOSTS) | config.WEBSITE_DIRECTORY_HOSTS | config.WEBSITE_SOCIAL_HOSTS
    dom = dom[dom.notna() & ~dom.map(lambda d: isinstance(d, str) and (d in static or _registered(d) in static))]

    # a run of the revive route alone (the map sources, 1.5 million hosts in the cache) reads only the
    # records of its own hosts; the other routes search the whole cache
    only: set[str] | None = None
    if set(routes) <= {"revive"}:
        only = {h for h in gdf.loc[need & gdf["website_host"].notna() & gdf["website_verified"].isin(["dead", "error"]), "website_host"]
                if isinstance(h, str)}
        only |= {b for b in map(contact._bare, only) if isinstance(b, str)}

    def load() -> dict[str, dict]:
        return {r["host"]: r for r in impcache.read(data_root, hosts=only).to_dict("records")}

    # --- revive ----------------------------------------------------------------------------
    if "revive" in routes and not dry_run:
        present = gdf.loc[need & gdf["website_host"].notna() & gdf["website_verified"].isin(["dead", "error"]), "website_host"]
        hosts = set(present) | {h for d in dom for h in contact._email_hosts(d)}
        progress = impcache.Progress(data_root, f"revive_{scope}")
        print(f"[hunt:revive] refetch counts {revive(data_root, sorted(hosts), workers, progress)} ({time.time() - t0:.0f} s)")
    recs = load()

    def rec_of(h: object) -> dict | None:
        return (recs.get(h) or recs.get(contact._bare(h))) if isinstance(h, str) else None

    if "revive" in routes:                       # rows whose own, formerly dead, site answers now
        for i in gdf.index[need & gdf["website_host"].notna() & gdf["website_verified"].isin(["dead", "error"])]:
            h = gdf.at[i, "website_host"]
            rec = rec_of(h)
            if rec is None or not contact.alive(rec):
                continue
            v, ok = judge(rec, gdf.at[i, "name"], gdf.at[i, "address_postcode"], h, True, compact)
            if ok:
                impressum.write_row(gdf, i, rec, v, today)
                stats["revive: verified"] += 1
            else:
                gdf.at[i, "website_verified"], gdf.at[i, "website_verified_at"] = ("mismatch" if v == "name" else v), today
                if group and v in ("mismatch", "name", "plz") and not isinstance(gdf.at[i, "website_relation"], str):
                    gdf.at[i, "website_relation"] = "group"
                stats[f"revive: {('group' if group else 'other entity') if v in ('mismatch', 'name', 'plz') else v}"] += 1

    # --- e-mail domain ---------------------------------------------------------------------
    if "email" in routes:
        if not dry_run:
            impressum.fetch_hosts(data_root, sorted({h for d in dom for h in contact._email_hosts(d)}), workers=workers, tag="hunt:email")
            recs = load()
        all_dom = gdf["email"].map(contact.email_domain)
        use = pd.DataFrame({"d": all_dom.map(lambda d: _registered(d) if isinstance(d, str) else None),
                            "k": gdf["name"].astype("string").str.lower().str.strip()}).dropna().drop_duplicates()
        use["company"] = use["k"].map(lambda k: bool(COMPANY_FORM_RE.search(k)))
        use = use.groupby("d").agg(users=("k", "size"), company=("company", "mean"))
        users, company = use["users"].to_dict(), use["company"].to_dict()
        need = _target(gdf, sources, wz_only)
        for i in dom.index[need.loc[dom.index]]:
            name, plz = gdf.at[i, "name"], gdf.at[i, "address_postcode"]
            old_v = gdf.at[i, "website_verified"]
            has = isinstance(gdf.at[i, "website"], str)
            for h in contact._email_hosts(dom.at[i]):
                rec = rec_of(h)
                if rec is None or not contact.alive(rec):
                    continue
                if has and _registered(contact._bare(gdf.at[i, "website_host"]) or "") == _registered(h):
                    break                        # the present site IS this domain
                v, ok = judge(rec, name, plz, h, False, compact)
                reg = _registered(h)
                who = f"{rec.get('imp_legal_name') or ''} {h}".lower()
                if ok:
                    rel = "own"
                elif has and not (isinstance(old_v, str) and old_v in contact.DEAD_VERDICTS):
                    break                        # a living present site is only given up for a verified one
                elif any(w in who for w in contact.ADMIN_WORDS):
                    break                        # tax adviser, lawyer, trustee: not the company's group
                elif contact.label_names_company(h, name):
                    rel = "own"
                elif users.get(reg, 1) >= GROUP_MIN_USERS:
                    if company.get(reg, 0.0) < GROUP_COMPANY_SHARE:
                        break                    # one address for many private operators: installer or regional provider
                    rel = "group"
                elif rec.get("status") in impressum.OK_STATUS:
                    rel = "group"                # a company's imprint, but not this company
                else:
                    rel = None                   # alive, unreadable, used by one or two companies: unconfirmed
                if v == "name" and not ok:
                    v = "mismatch"
                _write(gdf, i, h, rec, v, "email", rel, today)
                stats[f"email: {'verified' if ok else rel or 'unconfirmed'}"] += 1
                break

    # --- imprint text ----------------------------------------------------------------------
    if "imprint_text" in routes:
        ok_recs = [r for r in recs.values() if r.get("status") in impressum.OK_STATUS and isinstance(r.get("text"), str)]
        inv: dict[str, list[int]] = collections.defaultdict(list)
        tokset: list[set] = []
        for k, r in enumerate(ok_recs):
            ts = set(impressum._as_list(r.get("tokens")))
            tokset.append(ts)
            for t in ts:
                inv[t].append(k)
        need = _target(gdf, sources, wz_only)
        memo: dict = {}
        for i in gdf.index[need]:
            name, plz, city = gdf.at[i, "name"], gdf.at[i, "address_postcode"], gdf.at[i, "address_city"]
            key = (name, plz, city)
            if key not in memo:
                memo[key] = None
                toks = name_tokens(name)
                if len("".join(toks)) >= recheck.SOFT_MIN_KEY and all(t in inv for t in toks):
                    rare = min(toks, key=lambda t: len(inv[t]))
                    if len(inv[rare]) <= MAX_TEXT_HOSTS:
                        hits = []
                        for k in inv[rare]:
                            if not all(t in tokset[k] for t in toks):
                                continue
                            r = ok_recs[k]
                            v, ok = judge(r, name, plz, r["host"], False, compact)
                            if v in VERIFIED and recheck.soft_name(r, name, compact[r["host"]]) \
                                    and (v == "name+plz" or strength(r, name, city, r["host"])):
                                hits.append((r["host"], v, r))
                        memo[key] = _pick_text(hits, name)
            pick = memo[key]
            if pick is None:
                continue
            h, v, r, rel = pick
            old = gdf.at[i, "website_host"]
            if isinstance(old, str) and _registered(contact._bare(old) or "") == _registered(contact._bare(h) or ""):
                if rel == "own":
                    impressum.write_row(gdf, i, r, v, today)
                else:
                    gdf.at[i, "website_verified"], gdf.at[i, "website_verified_at"] = v, today
                    gdf.at[i, "website_relation"] = "group"
                stats[f"imprint_text: present site confirmed ({rel})"] += 1
                continue
            old_v = gdf.at[i, "website_verified"]
            if isinstance(old, str) and not (isinstance(old_v, str) and old_v in contact.DEAD_VERDICTS) \
                    and not (rel == "own" and v == "name+plz" and legal_is(r, name)):
                stats["imprint_text: living present site kept"] += 1
                continue                         # canon.de (refuses our fetch) is not given up for canon-giessen.de
            _write(gdf, i, h, r, v, "imprint_text", rel, today)
            stats[f"imprint_text: {rel}"] += 1

    # --- guesses + Common Crawl labels -----------------------------------------------------
    if "guess" in routes:
        need = _target(gdf, sources, wz_only) & (gdf["website"].isna() | gdf["website_verified"].isin(contact.DEAD_VERDICTS))
        places = search.place_keys(gdf, data_root)
        index = ccindex.DomainIndex.load(data_root) if ccindex.index_parquet(data_root).exists() else None
        cand: dict = {}
        memo = {}
        for i in gdf.index[need]:
            name, city = gdf.at[i, "name"], gdf.at[i, "address_city"]
            if search.skip_reason(name, places):
                continue
            key = (name, city)
            if key not in memo:
                legal = gdf.at[i, "hr_name"] if "hr_name" in gdf.columns else None
                hs = guesses(name, legal, city)
                if index is not None:
                    hs += [lbl + ".de" for lbl in ccindex.candidates(name, gdf.at[i, "legal_form"], index, city)]
                memo[key] = list(dict.fromkeys(hs))
            if memo[key]:
                cand[i] = memo[key]
        hosts = sorted({h for hs in cand.values() for h in hs})
        known = {h for h in hosts if h in recs}
        gcache_p = data_root / "geoextract" / "web" / "guess_cache.parquet"
        gcache = pd.read_parquet(gcache_p) if gcache_p.exists() else pd.DataFrame(columns=["host", "resolves", "verified", "final_host", "checked_at"])
        res = dict(zip(gcache["host"], gcache["resolves"].fillna(False).astype(bool)))
        todo = [h for h in hosts if h not in known and h not in res]
        print(f"[hunt:guess] {len(cand)} rows, {len(hosts)} candidate hosts, {len(known)} already fetched, {len(todo)} DNS lookups")
        if not dry_run:
            dns = dns_lookup(todo) if todo else {}
            res.update(dns)
            if dns:
                add = pd.DataFrame([{"host": h, "resolves": bool(ok), "verified": None, "final_host": None, "checked_at": today}
                                    for h, ok in dns.items()])
                pd.concat([gcache, add], ignore_index=True).drop_duplicates("host", keep="last").to_parquet(gcache_p, index=False)
            live = sorted({h for h in hosts if h in known or res.get(h)})
            print(f"[hunt:guess] {sum(dns.values())} of {len(todo)} new names resolve; {len(live)} hosts through the imprint stage "
                  f"({time.time() - t0:.0f} s)")
            impressum.fetch_hosts(data_root, live, workers=workers, tag="hunt:guess")
            recs = load()
        for i, hs in cand.items():
            name, plz, city = gdf.at[i, "name"], gdf.at[i, "address_postcode"], gdf.at[i, "address_city"]
            best = None
            for h in hs:
                rec = recs.get(h)
                if rec is None or rec.get("status") not in impressum.OK_STATUS:
                    continue
                v, ok = judge(rec, name, plz, h, False, compact)
                if ok and v == "name" and not strength(rec, name, city, h):
                    continue
                if ok and not (search.foreign(h) and v != "name+plz") and (best is None or (v == "name+plz" and best[1] != "name+plz")):
                    best = (h, v, rec)
            if best is not None and not dry_run:
                _write(gdf, i, best[0], best[2], best[1], "guess", "own", today)
                stats["guess: verified"] += 1

    print(f"[hunt] {dict(sorted(stats.items()))} ({time.time() - t0:.0f} s)")
    if dry_run:
        return gdf
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    impcache.Progress(data_root, f"revive_{scope}").clear()      # the results are in the table: the next run starts fresh
    return gdf


def _pick_text(hits: list[tuple[str, str, dict]], name: object) -> tuple[str, str, dict, str] | None:
    """One (host, verdict, record, relation) among the imprints that hold the whole name, or
    None when it cannot be told whose site it is."""
    if not hits:
        return None
    key = normalize_name(name, strip_noise=True)

    def domains(hs):
        return {_registered(contact._bare(h) or "") for h, _, _ in hs}

    def first(hs):
        return min(hs, key=lambda x: (x[1] != "name+plz", len(x[0])))

    own = [x for x in hits if contact.label_names_company(x[0], name) or legal_is(x[2], name)]
    if own:
        return (*first(own), "own") if len(domains(own)) == 1 else None
    # name + postcode on a site that is neither named after the company nor run by it proves
    # only that the site mentions it: a customer list, a tenant, the district's bus company
    # (hand check 2026-12-06: "Landschaftliche Brandkasse Hannover" → a joiner's reference page)
    if len(domains(hits)) == 1 and PROJECT_RE.search(str(name)) and COMPANY_FORM_RE.search(str(name)):
        return (*first(hits), "group")           # the manager's site lists its project companies
    return None


__all__ = ["ROUTES", "guesses", "judge", "revive", "run"]
