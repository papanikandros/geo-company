"""Stage 3e — websites from the company's own contact data (2026-12-03).

Three routes for a NAMED company without a verified website, none of which guesses from
the name:

* ``email`` — the domain of the contact e-mail the company itself reported (MaStR
  ``Email`` of the operator, OSM ``contact:email``, Overture). On the MaStR rows that carry
  both a website and such an e-mail, the two domains are the same in 74 % of cases. Mail
  providers are excluded twice: a fixed list (``config.WEBSITE_MAIL_PROVIDER_HOSTS``) and a
  rule learned on the table — a domain whose users' websites are spread over many different
  hosts is a provider or an umbrella organisation, not a company domain
  (``learned_providers``).
* ``phone`` — the company's phone number belongs to exactly ONE website host among the
  rows that already have a site.
* ``imprint_name`` — the company's name is the legal name on exactly one imprint that an
  earlier stage already fetched.

Every candidate goes through the imprint stage (shared host cache, one fetch per unknown
host). What the imprint says decides ``website_relation``:

* ``own`` — the imprint names the company (verdict ``name+plz`` / ``name``), or the host
  label carries the company's distinctive name (``windpark-kniphagen.de``);
* ``group`` — the site is alive, its imprint names ANOTHER company, and the company gives
  that domain as its contact: the site of the parent / manager of a project company (141
  solar park companies write from ``anumar.de``). Tax advisers, lawyers and trustees are
  not a group (``ADMIN_WORDS``) and are dropped.

``phone`` and ``imprint_name`` are accepted only as ``own``, with the strict rule of the
other discovery routes (``ccindex.accept``). ``website_verified`` always keeps the real
imprint verdict, so a group site reads ``mismatch`` + ``website_relation = group`` and a
later route may still replace it with a verified own site. The repair pass is the same
loop: a row whose present site is dead, parked, wrong or unconfirmed gets its e-mail domain
tried; an own site replaces it, a group site only replaces a dead one (the old value is
kept in ``website_replaced``).

Write-back: ``website``, ``website_host``, ``website_kind`` (``own`` | ``group``),
``website_source`` (the route), ``website_relation`` (additive column, set for EVERY row
where it can be told: verified sites are ``own``), the imprint columns. Idempotent: an
earlier run of the three routes is undone first (a replaced site comes back).
"""
from __future__ import annotations

import re
import time
from pathlib import Path

import pandas as pd

from .. import config, paths
from ..resolve import normalize_name
from . import ccindex, impcache, impressum
from .discover import _registered, name_tokens
from .hygiene import host_of

ROUTES = ("email", "phone", "imprint_name")
RESIDUAL = ccindex._RESIDUAL_VERDICTS
OWN_VERDICTS = ("name+plz", "name")
DEAD_VERDICTS = ("dead", "parked", "error", "redirect_offdomain")
# a contact address at one of these is the company's adviser, not its group
ADMIN_WORDS = ("steuerberat", "steuerkanzlei", "rechtsanw", "kanzlei", "treuhand", "wirtschaftspr", "notar",
               "buchhalt", "steuerbuero", "stb-", "-stb", "datev", "beratung", "consult", "anwalt", "anwaelt")
SMALL_FORMS = {"GbR", "eGbR", "Einzelunternehmen"}
# name tokens that many project companies share: they prove nothing about a host label
LABEL_GENERIC = {"windpark", "solarpark", "windkraft", "windenergie", "windstrom", "biogas", "bioenergie", "biomasse",
                 "photovoltaik", "solarstrom", "sonnenstrom", "buergerwind", "buergersolar", "buergerenergie",
                 "energiepark", "naturenergie", "naturstrom", "solarkraftwerk", "windkraftanlage", "energiegenossenschaft",
                 "stadtwerke", "gemeinde", "landkreis", "erneuerbare", "energien", "strom", "waerme", "power", "green",
                 "gruen", "sonne", "infrastruktur", "betriebs", "betreiber", "betreibergesellschaft", "gesellschaft",
                 "erste", "zweite", "dritte", "vierte", "fuenfte"}
_DOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z]{2,}$")
_DIGITS_RE = re.compile(r"\D")
# learned provider rule (see learned_providers)
PROVIDER_MIN_SITES = 5
PROVIDER_SPREAD = 0.5
PROVIDER_MAX_SAME = 0.2


def email_domain(email: object) -> str | None:
    """Lower-case domain of an e-mail address; None when it is missing or malformed."""
    if not isinstance(email, str) or "@" not in email:
        return None
    dom = email.rsplit("@", 1)[1].strip().strip(".>;, ").lower()
    return dom if _DOMAIN_RE.match(dom) else None


def _bare(host: object) -> str | None:
    if not isinstance(host, str) or not host:
        return None
    return host[4:] if host.startswith("www.") else host


def learned_providers(domains: pd.Series, hosts: pd.Series) -> set[str]:
    """E-mail domains that are mail providers or umbrella organisations, learned from the
    rows that have BOTH an e-mail and a website: at least ``PROVIDER_MIN_SITES`` such rows,
    their websites spread over many hosts (distinct hosts / rows ≥ ``PROVIDER_SPREAD``) and
    hardly ever the domain itself (share < ``PROVIDER_MAX_SAME``). ``t-online.de``: 66 109
    hosts; ``elkb.de`` (a regional church): 640 hosts for 724 parishes; ``wpd.de``: 3."""
    df = pd.DataFrame({"d": domains, "h": hosts.map(_bare)}).dropna()
    if df.empty:
        return set()
    df["same"] = df.apply(lambda r: _registered(r["h"]) == _registered(r["d"]), axis=1)
    g = df.groupby("d").agg(rows=("h", "size"), sites=("h", "nunique"), same=("same", "mean"))
    bad = g[(g["rows"] >= PROVIDER_MIN_SITES) & (g["sites"] / g["rows"] >= PROVIDER_SPREAD) & (g["same"] < PROVIDER_MAX_SAME)]
    return set(bad.index)


def phone_key(phone: object) -> str | None:
    """National number without country code and trunk zero ("+49 421 5550", "0049 421 5550"
    and "0421/5550" are one key); None below six digits."""
    if not isinstance(phone, str):
        return None
    raw = phone.strip()
    digits = _DIGITS_RE.sub("", raw)
    if raw.startswith("+49"):
        digits = digits[2:]
    elif digits.startswith("0049"):
        digits = digits[4:]
    digits = digits.lstrip("0")
    return digits if len(digits) >= 6 else None


def distinctive_tokens(name: object) -> list[str]:
    return [t for t in name_tokens(name) if t not in impressum._HOST_GENERIC and t not in LABEL_GENERIC]


def label_names_company(host: object, name: object) -> bool:
    """The host label carries a distinctive name token of at least five letters
    (``windpark-kniphagen.de`` for "Windpark Kniphagen GmbH & Co. KG"), or the whole name
    key (``prosolar-gmbh.de`` for "Pro Solar GmbH", whose tokens alone are too generic)."""
    bare = _bare(host)
    if not bare:
        return False
    label = _registered(bare).split(".")[0].replace("-", "")
    toks = name_tokens(name)
    key = "".join(toks)
    return (len(toks) >= 2 and len(key) >= 6 and key in label) or any(len(t) >= 5 and t in label for t in distinctive_tokens(name))


def alive(rec: dict | None) -> bool:
    return bool(rec) and rec.get("status") not in (None, "dead", "parked", "error")


def relation(rec: dict, v: str, host: object, name: object, users: int = 1, small_share: float = 0.0,
             declared_site: bool = False) -> str | None:
    """``own`` | ``group`` | None for a site on the domain the company itself gave as contact.

    ``users``: distinct company names in the table that give this domain (e-mail or
    website); ``small_share``: the share of partnerships and sole owners among those whose
    legal form is known; ``declared_site``: the company gives the domain as its website AND
    in its e-mail address."""
    if not alive(rec):
        return None
    if v == "name+plz" or label_names_company(host, name):
        return "own"
    label = _registered(_bare(host) or "").split(".")[0]
    if v == "name" and ccindex.accept(rec, v, name, label):
        return "own"
    status = rec.get("status")
    if status == "no_impressum":       # no imprint page, but the home page names the company
        toks = name_tokens(name)
        have = set(impressum._as_list(rec.get("tokens")))
        hits = [t for t in toks if t in have]
        if hits and len(hits) >= min(2, len(toks)) and distinctive_tokens(name):
            return "own"
    if declared_site:                   # website and e-mail agree: its own site unless many companies share it
        return "own" if users <= 2 else "group"
    if status in impressum.OK_STATUS:
        who = f"{rec.get('imp_legal_name') or ''} {host}".lower()
        if any(w in who for w in ADMIN_WORDS):
            return None
        # one address for many small operators is their installer or adviser, not a group
        return None if users >= 3 and small_share >= 0.5 else "group"
    return None


def _email_hosts(dom: str) -> list[str]:
    reg = _registered(dom)
    return [dom] if reg == dom else [dom, reg]


def run(data_root: Path, scope: str, industrial_only: bool = True, limit: int | None = None,
        workers: int = 8, dry_run: bool = False) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export
    t0 = time.time()
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    for c in ("website_kind", "website_host", "website_source", "website_relation"):
        if c not in gdf.columns:
            gdf[c] = pd.array([None] * len(gdf), dtype="string")
    # only the three columns the planning needs: the imprint texts stay on disk (cache in parts, 2026-12-31)
    cache = impcache.read(data_root, columns=["status", "imp_legal_name"])
    for c in ("host", "status", "imp_legal_name"):
        if c not in cache.columns:
            cache[c] = None

    # --- undo an earlier run of these routes (a replaced site comes back) ----------------
    prev = gdf["website_source"].isin(ROUTES)
    restore: dict = {}
    if prev.any():
        old = gdf.loc[prev & gdf["website_replaced"].notna() & ~gdf["website_replaced_source"].isin(ROUTES),
                      ["website_replaced", "website_replaced_source"]]
        restore = {i: (r["website_replaced"], r["website_replaced_source"]) for i, r in old.iterrows()}
        for c in ["website", "website_host", "website_kind", "website_source", "website_verified", "website_verified_at",
                  "legal_name", "website_replaced", "website_replaced_source"] + impressum.EXTRA_COLUMNS:
            gdf.loc[prev, c] = pd.NA
        by_host = {r["host"]: r for r in impcache.read(data_root, hosts={host_of(u) for u, _ in restore.values()}).to_dict("records")}
        for i, (url, src) in restore.items():
            h = host_of(url)
            gdf.at[i, "website"], gdf.at[i, "website_host"], gdf.at[i, "website_kind"] = url, h, "own"
            gdf.at[i, "website_source"] = src if isinstance(src, str) else "extract"
            if h in by_host:
                impressum.write_row(gdf, i, by_host[h], impressum.verdict(by_host[h], gdf.at[i, "name"], gdf.at[i, "address_postcode"]),
                                    str(by_host[h].get("checked_at") or ""))
        print(f"[contact] reset {int(prev.sum())} rows of an earlier run ({len(restore)} replaced sites restored)")
    gdf["website_relation"] = pd.array([None] * len(gdf), dtype="string")
    gdf.loc[gdf["website_kind"] == "group", "website_kind"] = "own"      # set again below where it still holds

    # --- candidates ----------------------------------------------------------------------
    named = gdf["name"].notna()
    has_site = gdf["website"].notna()
    verified = gdf["website_verified"].isin(OWN_VERDICTS)
    dom = gdf["email"].map(email_domain) if "email" in gdf.columns else pd.Series(None, index=gdf.index, dtype="object")
    providers = set(config.WEBSITE_MAIL_PROVIDER_HOSTS) | learned_providers(dom, gdf["website_host"])
    # how many different companies give a domain, and how many of them are small operators
    use = pd.DataFrame({"d": dom.map(lambda d: _registered(d) if isinstance(d, str) else None),
                        "k": gdf["name"].astype("string").str.lower().str.strip(),
                        # share among the users whose legal form is known
                        "small": gdf["legal_form"].isin(SMALL_FORMS).astype(float).where(gdf["legal_form"].notna())}
                       ).dropna(subset=["d", "k"])
    use = use.groupby("d").agg(users=("k", "nunique"), small=("small", "mean"))
    users, small = use["users"].to_dict(), use["small"].fillna(0.0).to_dict()
    barred = providers | config.WEBSITE_DIRECTORY_HOSTS | config.WEBSITE_SOCIAL_HOSTS | config.WEBSITE_PARCEL_HOSTS
    dom = dom.where(~dom.map(lambda d: isinstance(d, str) and (d in barred or _registered(d) in barred)))
    site_reg = gdf["website_host"].map(lambda h: _registered(_bare(h)) if isinstance(h, str) else None)
    dom_reg = dom.map(lambda d: _registered(d) if isinstance(d, str) else None)
    same = dom.notna() & has_site & (site_reg == dom_reg)       # contact domain IS the present site
    scope_rows = named & (gdf["is_industrial"].fillna(False) if industrial_only else True)
    need = scope_rows & ~verified & (~has_site | gdf["website_verified"].isin(RESIDUAL))
    cand: dict = {}
    for i in gdf.index[need & dom.notna() & ~same]:
        cand[i] = [(h, "email") for h in _email_hosts(dom.at[i])]
    free = need & ~has_site & ~gdf.index.isin(list(cand))
    # phone → the one website host that number has elsewhere in the table
    n_phone = 0
    if "phone" in gdf.columns:
        ph = gdf["phone"].map(phone_key)
        donors = pd.DataFrame({"ph": ph[has_site], "reg": site_reg[has_site], "host": gdf.loc[has_site, "website_host"]}).dropna()
        one = donors.groupby("ph").agg(n=("reg", "nunique"), host=("host", "first"))
        one = one[one["n"] == 1]["host"].to_dict()
        for i in gdf.index[free & ph.isin(set(one))]:
            cand[i] = [(_bare(one[ph.at[i]]), "phone")]
            n_phone += 1
    # the company's name is the legal name of exactly one fetched imprint
    n_name = 0
    ok = cache[cache["status"].isin(impressum.OK_STATUS) & cache["imp_legal_name"].notna()] if len(cache) else cache
    if len(ok):
        keys = ok.assign(k=ok["imp_legal_name"].map(lambda n: normalize_name(n, strip_noise=False)))
        keys = keys[keys["k"].str.len() >= 6].groupby("k").agg(n=("host", "nunique"), host=("host", "first"))
        by_name = keys[keys["n"] == 1]["host"].to_dict()
        for i in gdf.index[free & ~gdf.index.isin(list(cand))]:
            h = by_name.get(normalize_name(gdf.at[i, "name"], strip_noise=False))
            if h:
                cand[i] = [(h, "imprint_name")]
                n_name += 1
    if limit:
        cand = dict(list(cand.items())[:limit])
    hosts = sorted({h for hs in cand.values() for h, _ in hs})
    known = set(cache["host"]) if len(cache) else set()
    n_mail = sum(1 for hs in cand.values() if hs[0][1] == "email")
    print(f"[contact] {scope}: {int(need.sum())} named rows without a verified site; candidates: e-mail domain {n_mail}, "
          f"phone {n_phone}, imprint name {n_name}; {len(providers)} provider domains excluded; "
          f"{len(hosts)} hosts, {sum(1 for h in hosts if h not in known)} to fetch ({time.time() - t0:.0f} s)")
    if dry_run:
        for i, hs in list(cand.items())[:40]:
            print(f"  {str(gdf.at[i, 'name'])[:44]:44} → {hs}")
        return gdf
    impressum.fetch_hosts(data_root, hosts, workers=workers, tag="contact")
    # full records only for the hosts this run can look at: the candidates and the present sites of their rows
    wanted = set(hosts) | {h for h in gdf.loc[list(cand), "website_host"] if isinstance(h, str)}
    wanted |= {b for b in map(_bare, wanted) if isinstance(b, str)}
    recs = {r["host"]: r for r in impcache.read(data_root, hosts=wanted).to_dict("records")}

    def rec_of(host: object) -> dict | None:
        return (recs.get(host) or recs.get(_bare(host))) if isinstance(host, str) else None

    # --- decide per row ------------------------------------------------------------------
    today = time.strftime("%Y-%m-%d")
    stats: dict[str, int] = {}
    for i, hs in cand.items():
        name, plz = gdf.at[i, "name"], gdf.at[i, "address_postcode"]
        best = None
        for h, route in hs:
            rec = rec_of(h)
            if rec is None:
                continue
            v = impressum.verdict(rec, name, plz)
            if route == "email":
                reg = _registered(h)
                rel = relation(rec, v, h, name, users.get(reg, 1), small.get(reg, 0.0))
            elif route == "imprint_name":   # a name alone is shared by too many firms: place or host label must agree
                # … and a one-word name ("Rössle", "Wimmer") needs the imprint's town as well
                # (Germany review 2026-12-03: about a third of the name-only matches were wrong)
                city, icity = gdf.at[i, "address_city"], rec.get("imp_city")
                same_town = (isinstance(city, str) and isinstance(icity, str) and bool(icity.strip())
                             and icity.strip().lower() in city.lower())
                rel = "own" if v == "name+plz" or (v == "name" and label_names_company(h, name) and (
                    len(name_tokens(name)) >= 2 or same_town)) else None
            else:
                rel = "own" if v in OWN_VERDICTS and ccindex.accept(rec, v, name, _registered(h).split(".")[0]) else None
            if rel and (best is None or (rel == "own" and best[3] != "own")):
                best = (h, route, v, rel, rec)
        if best is None:
            stats["no usable site"] = stats.get("no usable site", 0) + 1
            continue
        h, route, v, rel, rec = best
        old_host, old_v = gdf.at[i, "website_host"], gdf.at[i, "website_verified"]
        if isinstance(gdf.at[i, "website"], str) and (
                (alive(rec_of(old_host)) and label_names_company(old_host, name))   # the present site is the company's
                or (rel == "group" and old_v not in DEAD_VERDICTS)):
            stats["kept present site"] = stats.get("kept present site", 0) + 1
            continue
        impressum.keep_replaced(gdf, i)
        gdf.at[i, "website"], gdf.at[i, "website_host"] = f"https://{h}", h
        gdf.at[i, "website_kind"] = "own" if rel == "own" else "group"
        gdf.at[i, "website_source"] = route
        for c in impressum.EXTRA_COLUMNS:           # never mix the old site's imprint with the new one
            gdf.at[i, c] = pd.NA
        trail = (gdf.at[i, "website_replaced"], gdf.at[i, "website_replaced_source"])
        impressum.write_row(gdf, i, rec, v, today)
        # write_row follows a redirect to the landing host and would file OUR candidate as the
        # replaced site: the audit trail keeps what the row had before this route
        gdf.at[i, "website_replaced"], gdf.at[i, "website_replaced_source"] = trail
        gdf.at[i, "website_relation"] = rel
        stats[f"{route}:{rel}"] = stats.get(f"{route}:{rel}", 0) + 1

    # --- relation for every other row where it can be told -------------------------------
    gdf.loc[gdf["website_verified"].isin(OWN_VERDICTS) & gdf["website"].notna() & gdf["website_relation"].isna(),
            "website_relation"] = "own"
    # present sites that no imprint confirmed: own when the host label names the company or
    # website and e-mail agree on a domain few companies use, group when many share it
    open_rows = gdf.index[scope_rows & gdf["website_relation"].isna() & gdf["website"].notna()
                          & (same | gdf["website_verified"].isin(RESIDUAL))]
    n_rel = 0
    for i in open_rows:
        h, name = gdf.at[i, "website_host"], gdf.at[i, "name"]
        rec = rec_of(h)
        if not alive(rec):
            continue
        if bool(same.at[i]):
            reg = _registered(_bare(h))
            rel = relation(rec, impressum.verdict(rec, name, gdf.at[i, "address_postcode"]), h, name,
                           users.get(reg, 1), small.get(reg, 0.0), declared_site=True)
        else:
            rel = "own" if label_names_company(h, name) else None
        if rel:
            gdf.at[i, "website_relation"] = rel
            n_rel += 1
    stats["relation set on present sites"] = n_rel
    print(f"[contact] {dict(sorted(stats.items()))}; website_relation "
          f"{gdf['website_relation'].value_counts().to_dict()} ({time.time() - t0:.0f} s)")
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


def check_shared(data_root: Path, scope: str, source: str | None = None, workers: int = 8,
                 dry_run: bool = False) -> pd.DataFrame:
    """Imprint check for the rows on a SHARED host (``website_kind = chain``), which the
    imprint stage skips: one host for many rows is either the company's own site used at
    every location ("EWE VERTRIEB GmbH" → ewe.de) or its manager's ("Windpark Bornhausen" →
    windmanager.de). Per row: the imprint names the company (strict rule) → verified,
    ``own``; a living site whose imprint names someone else → ``group``; else the verdict
    alone. The imprint's register fields are written only for verified rows — a manager's
    register number must never land on the managed company."""
    import geopandas as gpd

    from .. import export
    t0 = time.time()
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    if "website_relation" not in gdf.columns:
        gdf["website_relation"] = pd.array([None] * len(gdf), dtype="string")
    need = (gdf["website_kind"] == "chain") & gdf["website_host"].notna() & gdf["name"].notna() & gdf["website_verified"].isna()
    if source:
        need &= gdf["source"].astype("string").str.contains(source, regex=False).fillna(False)
    rows = gdf.index[need]
    hosts = sorted(set(gdf.loc[rows, "website_host"].astype(str)))
    known = impcache.hosts(data_root)
    print(f"[contact:shared] {scope}: {len(rows)} unchecked rows on shared hosts"
          f"{' in source ' + source if source else ''}, {len(hosts)} hosts, {sum(1 for h in hosts if h not in known)} to fetch")
    if dry_run:
        return gdf
    recs = impressum.fetch_hosts(data_root, hosts, workers=workers, tag="contact:shared")
    today = time.strftime("%Y-%m-%d")
    stats: dict[str, int] = {}
    for i in rows:
        host = gdf.at[i, "website_host"]
        rec = recs.get(host) or recs.get(_bare(host))
        if rec is None:
            continue
        name = gdf.at[i, "name"]
        v = impressum.verdict(rec, name, gdf.at[i, "address_postcode"])
        label = _registered(_bare(host) or "").split(".")[0]
        if v == "name+plz" or (v == "name" and ccindex.accept(rec, v, name, label)):
            impressum.write_row(gdf, i, rec, v, today)
            what = "verified own"
        else:
            if v == "name":               # shares words with the imprint's owner, but is not it
                v = "mismatch"
            gdf.at[i, "website_verified"] = v
            gdf.at[i, "website_verified_at"] = today
            if v == "mismatch" and alive(rec) and not isinstance(gdf.at[i, "website_relation"], str):
                gdf.at[i, "website_relation"] = "group"
                what = "group"
            else:
                what = v
        stats[what] = stats.get(what, 0) + 1
    print(f"[contact:shared] {dict(sorted(stats.items(), key=lambda kv: -kv[1]))} ({time.time() - t0:.0f} s)")
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


__all__ = ["ROUTES", "check_shared", "email_domain", "label_names_company", "learned_providers", "phone_key", "relation", "run"]
