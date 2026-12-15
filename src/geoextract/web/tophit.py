"""Stage 3h: the top search hit as a company's website, without imprint proof.

The search stage only writes a site whose imprint confirms the company. That loses clear
cases a person accepts at a glance (review 2026-12-15): "ABB Stotz-Kontakt GmbH" → the
company page ``new.abb.com/de/ueber-uns/gesellschaften/abb-stotz-kontakt`` (the bare domain
``abb.com`` did not answer, so the hit was dropped), "AC-Ditter GmbH" → ``aluconcept.com``
(the imprint names the parent, the domain is not the company's name).

This stage reads the answers ALREADY in both search caches (no new query) for the rows of
one dataset that have no usable site (none, or dead / parked / forwarding elsewhere) and
takes a hit that is not a directory and stands in the first three places when one of
these holds, strongest first:

* an imprint page reached from the hit names the company → ``website_verified`` =
  ``name`` / ``name+plz`` (a real verification, the page instead of the domain was read);
* the site itself names the company on its home page or a page linked from it (locations,
  company, contact …) → ``site_mention``; a site whose domain is not the company's name
  must name it together with its town or postcode (a web shop names "ABB Stotz-Kontakt"
  as a brand), and never beats a site whose domain is the name;
* the result title or address carries all distinctive words of the name AND the domain is
  the name (``label_is_name``) → ``search_title``.

Third parties are kept out by frequency: a domain that answers more than ``RARE_MAX``
cached queries (directories, register mirrors, news, job portals, chamber lists — the first
trial accepted dozens of them because their pages name the company too) only counts when
the domain is the company's name. A page deep inside another site (the hit itself) never
proves anything; only the home page and the pages linked from it do.

``site_mention`` and ``search_title`` are NOT imprint-verified and are counted apart.
The address of a company page on a group domain is kept with its path.
``website_source = search_hit`` (never reset by ``web search run``).
"""
from __future__ import annotations

import bisect
import concurrent.futures as cf
import json
import re
import threading
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import pandas as pd
import requests

from .. import paths
from ..resolve import normalize_name
from . import impressum, recheck, search
from .discover import _registered, _robots_allows, name_tokens
from .hygiene import host_of

MAX_RANK = 3
MAX_CANDIDATES = 3
MAX_PAGES = 8
RARE_MAX = 20            # cached queries a domain may answer and still count as one company's (or one group's) site
LONG_LABEL = 10          # a name word this long that is the domain needs no further proof at rank 1
_LISTING = re.compile(r"mitglied|member|partner|kunden|referenz|uebersicht|hersteller|aussteller|firmen|anbieter|lieferant|"
                      r"merken|eintrag|verzeichnis", re.IGNORECASE)
_IMPRINT_URL = re.compile(r"impress|imprint|legal|rechtlich|anbieterkennzeichnung", re.IGNORECASE)
USABLE = ("name+plz", "name", "no_impressum", "plz", "blocked", "robots")   # a living site: left alone
THIRD_PARTY_PATH = re.compile(r"news|presse|press|blog|artikel|article|partner|firma|firmen|mitglied|jobs?|karriere|stellen|"
                              r"verzeichnis|branchen|profil|company/|companies|unternehmen/\d|shop|produkt|download|pdf", re.IGNORECASE)
KEY_LINK = re.compile(r"standort|location|unternehmen|company|gruppe|group|kontakt|contact|impressum|imprint|ueber|über|about|"
                      r"werke|niederlassung|gesellschaft", re.IGNORECASE)
_HREF = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.IGNORECASE | re.DOTALL)
_TAG = re.compile(r"<[^>]+>")


def load_answers(data_root: Path) -> dict[str, list[dict]]:
    """query → results over both search caches (free engines and Serper)."""
    out: dict[str, list[dict]] = {}
    for f in ("search_cache.parquet", "search_cache_serper.parquet"):
        p = data_root / "geoextract" / "web" / f
        if not p.exists():
            continue
        df = pd.read_parquet(p)
        for q, r in zip(df["query"], df["results"]):
            hits = json.loads(r) if isinstance(r, str) else []
            if hits:
                out[q] = out.get(q, []) + hits
    return out


def answers_for(names: list[str], answers: dict[str, list[dict]], sorted_q: list[str]) -> dict[str, list[dict]]:
    """Every cached query that is one of ``names`` followed by town / street / "impressum"."""
    got: dict[str, list[dict]] = {}
    for n in names:
        n = search._clean(n)
        if not n:
            continue
        if n in answers:
            got[n] = answers[n]
        lo = bisect.bisect_left(sorted_q, n + " ")
        while lo < len(sorted_q) and sorted_q[lo].startswith(n + " "):
            got[sorted_q[lo]] = answers[sorted_q[lo]]
            lo += 1
    return got


def distinctive(name: object) -> list[str]:
    return [t for t in name_tokens(name) if t not in impressum._HOST_GENERIC]


def title_names(name: object, hit: dict) -> bool:
    """All distinctive words of the name stand in the result title or the address."""
    toks = distinctive(name)
    if not toks or (len(toks) < 2 and len(toks[0]) < 6):
        return False
    u = urlsplit(hit.get("url") or "")
    text = f"{hit.get('title') or ''} {u.netloc} {u.path}"
    have = set(normalize_name(re.sub(r"[-_/.|–:]", " ", text), strip_noise=True).split())
    joined = "".join(sorted(have))
    return all(t in have or any(w.startswith(t) for w in have) for t in toks) and bool(joined)


def _fold(s: str) -> str:
    return s.replace("ae", "a").replace("oe", "o").replace("ue", "u").replace("ss", "s")


def label_of(host: str) -> str:
    return _registered(host[4:] if host.startswith("www.") else host).split(".")[0].replace("-", "")


def label_is_name(name: object, host: str) -> bool:
    """The domain IS the company's name: it starts with one of the first two distinctive
    words and consists of name words plus at most a suffix such as ``-group`` (umlaut
    spellings folded: ``wusthof.de`` for "Wüsthof"). ``ditter-plastic.de`` is not
    "AC-Ditter", ``hultschiner-soldaten.de`` not "Gritt Hultsch", ``biogas.org`` not
    "GM-Biogas"."""
    from . import contact
    label = _fold(label_of(host))
    toks = [_fold(t) for t in distinctive(name)]
    lead = [t for t in toks[:2] if len(t) >= 3 and t not in contact.LABEL_GENERIC and label.startswith(t)]
    if not lead:
        return False
    rest = label[len(lead[0]):]
    for t in sorted(set(toks) | {_fold(t) for t in name_tokens(name)} | search._LABEL_SUFFIXES, key=len, reverse=True):
        rest = rest.replace(t, "")
    return rest == ""


def label_strong(name: object, host: str) -> bool:
    """The domain holds two words of the name (``aegps.com``, ``eugen-decker.de``,
    ``smp-automotive.com``) or is the one-word name itself (``mapei.com``) — not just the
    first of several words (``alpha.de`` for "ALPHA Warenhandel")."""
    if not label_is_name(name, host):
        return False
    label = _fold(label_of(host))
    words = [_fold(w) for w in normalize_name(name, strip_noise=True).split() if len(w) >= 2]
    inside = [w for w in dict.fromkeys(words) if w in label]
    return len("".join(inside)) >= 5 and (len(inside) >= 2 or (len(distinctive(name)) == 1 and len(label) >= 4))


def _plain(text: str) -> str:
    t = text.lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        t = t.replace(a, b)
    return re.sub(r"[^a-z0-9]", "", t)


def mentions(text: str, name: object) -> bool:
    """The page names the company: the tolerant whole-name rule of the second imprint pass,
    or the name without its legal form letter for letter ("AC-Ditter" has one distinctive
    word, which that rule refuses as too short)."""
    if recheck.soft_name({"text": text}, name):
        return True
    key = _plain(normalize_name(name, strip_noise=True)) if isinstance(name, str) else ""
    return len(key) >= 7 and key in _plain(text)


def domain_frequency(answers: dict[str, list[dict]]) -> dict[str, int]:
    """Registered domain → number of cached queries it answers. A company's own site
    answers a handful; a directory, news site or job portal answers hundreds."""
    freq: dict[str, int] = {}
    for hits in answers.values():
        for reg in {_registered(host_of(h.get("url") or "") or "") for h in hits}:
            if reg:
                freq[reg] = freq.get(reg, 0) + 1
    return freq


def candidates(name: object, res: dict[str, list[dict]], freq: dict[str, int] | None = None) -> list[dict]:
    """Registered domains in the first places of the company's answers, best first."""
    per: dict[str, dict] = {}
    for q, hits in res.items():
        for h in hits:
            url = h.get("url") or ""
            host = host_of(url)
            if not host or re.search(r"\.(pdf|docx?|xlsx?)($|\?)", url, re.IGNORECASE):
                continue
            reg = _registered(host)
            if search._listed(host) or search._listed(reg) or search.foreign(reg):
                continue
            rank = int(h.get("rank") or 99)
            d = per.setdefault(reg, {"reg": reg, "best_rank": 99, "qs": set(), "hits": [], "title": False})
            d["best_rank"] = min(d["best_rank"], rank)
            d["qs"].add(q)
            d["hits"].append((rank, url.split("?")[0], host))
            if title_names(name, h):
                d["title"] = True
    out = []
    for d in per.values():
        if d["best_rank"] > MAX_RANK:
            continue
        d["hits"] = sorted(set(d["hits"]))
        d["label"] = label_is_name(name, d["reg"])
        d["n_queries"] = len(d["qs"])
        d["rare"] = (freq or {}).get(d["reg"], 0) <= RARE_MAX
        if not d["label"] and not d["rare"]:
            continue            # a site that answers for many companies and is not named like this one: third party
        out.append(d)
    out.sort(key=lambda d: (not (d["title"] and d["label"]), not d["label"], -d["n_queries"], d["best_rank"]))
    return out[:MAX_CANDIDATES]


class Pages:
    """Page texts by address, fetched once; robots.txt respected, one request per second per host."""

    def __init__(self) -> None:
        self.session = requests.Session()
        self.lock = threading.Lock()
        self.text: dict[str, tuple[str, str] | None] = {}
        self.robots: dict[str, bool] = {}
        self.n = 0

    def allowed(self, host: str) -> bool:
        with self.lock:
            if host in self.robots:
                return self.robots[host]
        ok = bool(_robots_allows(self.session, host))
        with self.lock:
            self.robots[host] = ok
        return ok

    def get(self, url: str) -> tuple[str, str] | None:
        """(html, text) of ``url`` or None."""
        with self.lock:
            if url in self.text:
                return self.text[url]
        host = host_of(url)
        got = None
        if host and self.allowed(host):
            time.sleep(1.0)
            r = recheck._get(self.session, url, limit=600_000)
            if r is not None and r[2] == 200:
                got = (r[1], impressum.page_text(r[1]))
        with self.lock:
            self.text[url] = got
            self.n += 1
        return got


def key_links(html: str, base: str, reg: str) -> list[str]:
    out = []
    for href, inner in _HREF.findall(html):
        if not KEY_LINK.search(href) and not KEY_LINK.search(_TAG.sub(" ", inner)):
            continue
        url = urljoin(base, href.strip()).split("#")[0]
        if url.startswith("http") and _registered(host_of(url) or "") == reg and url not in out:
            out.append(url)
    out.sort(key=len)
    return out


def judge(name: object, postcode: object, cand: dict, pages: Pages, city: object = None) -> dict | None:
    """Evidence for one candidate domain: ``{"url", "verdict", "evidence", "imp_url"}`` or None."""
    hit_urls = [u for _, u, _ in cand["hits"]][:2]
    host = cand["hits"][0][2]
    home = f"https://{host}/"
    todo = list(dict.fromkeys(hit_urls + [home]))
    seen, mention = 0, None
    plz = str(postcode).strip() if isinstance(postcode, str) else ""
    while todo and seen < MAX_PAGES:
        url = todo.pop(0)
        got = pages.get(url)
        seen += 1
        if got is None:
            continue
        html, text = got
        if _registered(host_of(url) or "") != cand["reg"]:
            continue
        deep_hit = url in hit_urls and url.rstrip("/") != home.rstrip("/") and not cand["label"]
        listing = not cand["label"] and url.rstrip("/") != home.rstrip("/") and (
            bool(THIRD_PARTY_PATH.search(urlsplit(url).path)) or _LISTING.search(urlsplit(url).path) is not None
            or sum(t in _plain(urlsplit(url).path) for t in distinctive(name)) >= 2)   # a profile page of the company on a portal
        if mentions(text, name) and not deep_hit and not listing:
            if recheck._is_imprint(text) and (url.rstrip("/") == home.rstrip("/") or _IMPRINT_URL.search(url)):
                v = "name+plz" if plz and plz in impressum.text_postcodes(text) else "name"
                return {"url": _keep(name, cand, hit_urls, home), "verdict": v, "evidence": "imprint page names the company",
                        "imp_url": url}
            town = _plain(normalize_name(city, strip_noise=True)) if isinstance(city, str) else ""
            located = (bool(plz) and plz in text) or (len(town) >= 4 and town in _plain(text))
            if mention is None and (cand["label"] or located):
                mention = url
        if seen <= len(hit_urls) + 1:      # follow links only from the hit pages and the home page
            more = impressum.imprint_links(html, url) + key_links(html, url, cand["reg"])
            for m in more:
                if m not in todo and m not in pages.text and len(todo) < MAX_PAGES:
                    todo.append(m)
    if mention is not None:
        return {"url": _keep(name, cand, hit_urls, home), "verdict": "site_mention",
                "evidence": f"site names the company ({mention})", "imp_url": None}
    if cand["title"] and cand["label"]:
        return {"url": _keep(name, cand, hit_urls, home), "verdict": "search_title",
                "evidence": "result title carries the name, domain is the name", "imp_url": None}
    if cand["best_rank"] == 1 and label_strong(name, cand["reg"]):
        return {"url": home.rstrip("/"), "verdict": "search_title", "evidence": "first result, domain is the name", "imp_url": None}
    if cand["label"] and cand["best_rank"] == 1 and any(len(_fold(t)) >= LONG_LABEL and _fold(label_of(cand["reg"])).startswith(_fold(t))
                                                         for t in distinctive(name)[:2]):
        return {"url": home.rstrip("/"), "verdict": "search_title",
                "evidence": "first result, domain is the long distinctive name word", "imp_url": None}
    return None


def _keep(name: object, cand: dict, hit_urls: list[str], home: str) -> str:
    """The company page with its path when the hit is a page below a group site's root whose
    address carries a name word BEYOND the one the domain already is
    (``new.abb.com/…/gesellschaften/abb-stotz-kontakt``; not ``rehau.com/…/standort-feuchtwangen``)."""
    label = _fold(label_of(cand["reg"]))
    extra = [t for t in distinctive(name) if len(t) >= 4 and not label.startswith(_fold(t))]
    for u in [h[1] for h in cand["hits"]]:      # every hit of the domain: the first two are often its imprint / contact page
        path = urlsplit(u).path.strip("/").lower()
        if path and cand["label"] and cand["title"] and extra and any(t in re.sub(r"[^a-z0-9]", "", path) for t in extra) \
                and not any(re.match(r"impress|imprint|kontakt|contact|news|presse|karriere|jobs?", seg)
                            for seg in path.split("/")):       # a segment that IS such a page, not "abb-stotz-kontakt"
            return u
    return home.rstrip("/")


def targets(gdf: pd.DataFrame, source: str) -> pd.Series:
    part = gdf["source"].astype("string").str.contains(source, regex=False).fillna(False).astype(bool)
    v = gdf["website_verified"].astype("string")
    rel = gdf["website_relation"].astype("string").fillna("") if "website_relation" in gdf.columns else ""
    none = gdf["website"].isna()
    unusable = ~none & v.notna() & ~v.isin(USABLE + ("site_mention", "search_title")) & (rel != "group")
    return part & gdf["name"].notna() & (none | unusable)


def run(data_root: Path, scope: str, source: str = "abwaerme", workers: int = 8, dry_run: bool = False,
        review: Path | None = None) -> pd.DataFrame:
    import geopandas as gpd

    from .. import export
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    need = targets(gdf, source)
    rows = gdf[need]
    answers = load_answers(data_root)
    sorted_q = sorted(answers)
    freq = domain_frequency(answers)
    places = {p.replace(" ", "") for p in search.place_keys(gdf, data_root)}
    print(f"[tophit] {scope}/{source}: {len(rows)} rows / {rows['name'].nunique()} names without a usable site; "
          f"{len(answers)} cached answers")
    jobs = []
    for name, g in rows.groupby("name"):
        legal = [v for c in ("legal_name", "hr_name") if c in g.columns for v in g[c].dropna().unique()]
        res = answers_for([name, *legal], answers, sorted_q)
        cands = candidates(name, res, freq) if res else []
        jobs.append((name, g, len(res), cands))
    print(f"[tophit] names with cached answers {sum(1 for j in jobs if j[2])}, with an own-looking site in the first {MAX_RANK} places "
          f"{sum(1 for j in jobs if j[3])}")
    pages = Pages()

    def one(job):
        name, g, n_res, cands = job
        plz = g["address_postcode"].dropna().iloc[0] if g["address_postcode"].notna().any() else None
        city = g["address_city"].dropna().iloc[0] if g["address_city"].notna().any() else None
        best = None
        for c in cands:
            try:
                got = judge(name, plz, c, pages, city)
            except Exception as exc:   # noqa: BLE001
                got = None
                print(f"[tophit] {name}: {type(exc).__name__} on {c['reg']}")
            if got is None:
                continue
            # a town's own site (eislingen.de, mering.de) names every local firm: only its imprint with the
            # company's postcode counts (wvs.sollstedt.de for "Wärmeversorgung Sollstedt GmbH")
            if label_of(c["reg"]) in places and not c["label"] and got["verdict"] != "name+plz":
                continue
            got.update(reg=c["reg"], best_rank=c["best_rank"], n_queries=c["n_queries"], label=c["label"])
            def order(g):
                return {"name+plz": 0, "name": 1}.get(g["verdict"], 2 if g["label"] else 3)
            if best is None or order(got) < order(best):
                best = got
            if best["verdict"] in ("name+plz", "name"):
                break
        return name, best

    done: dict[str, dict | None] = {}
    t0 = time.time()
    with cf.ThreadPoolExecutor(workers) as pool:
        for k, (name, best) in enumerate(pool.map(one, [j for j in jobs if j[3]]), start=1):
            done[name] = best
            if k % 50 == 0:
                print(f"[tophit] {k} names judged, {sum(1 for b in done.values() if b)} accepted, {pages.n} pages ({time.time() - t0:.0f} s)")
    today = time.strftime("%Y-%m-%d")
    tally: dict[str, int] = {}
    log = []
    for name, g, n_res, cands in jobs:
        best = done.get(name)
        log.append({"name": name, "town": g["address_city"].dropna().iloc[0] if g["address_city"].notna().any() else None,
                    "rows": len(g), "cached_queries": n_res, "candidates": ", ".join(c["reg"] for c in cands),
                    "website": best["url"] if best else None, "verdict": best["verdict"] if best else None,
                    "evidence": best["evidence"] if best else None, "rank": best["best_rank"] if best else None,
                    "relation": ("own" if best["label"] or best["verdict"] in ("name", "name+plz") else "group") if best else None})
        if best is None:
            tally["nothing accepted"] = tally.get("nothing accepted", 0) + 1
            continue
        tally[best["verdict"]] = tally.get(best["verdict"], 0) + 1
        if dry_run:
            continue
        rel = log[-1]["relation"]
        for i in g.index:
            impressum.keep_replaced(gdf, i)
            gdf.at[i, "website"] = best["url"]
            gdf.at[i, "website_host"] = host_of(best["url"])
            gdf.at[i, "website_kind"] = "group" if rel == "group" else "own"
            gdf.at[i, "website_source"] = "search_hit"
            gdf.at[i, "website_verified"] = best["verdict"]
            gdf.at[i, "website_verified_at"] = today
            if "website_relation" in gdf.columns:
                gdf.at[i, "website_relation"] = rel
            if best["imp_url"] and "imp_url" in gdf.columns:
                gdf.at[i, "imp_url"] = best["imp_url"]
    print(f"[tophit] names by result {tally}; pages fetched {pages.n}")
    if review is not None:
        pd.DataFrame(log).to_csv(review, index=False)
        print(f"[tophit] review list → {review}")
    if not dry_run:
        for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
            print(f"[out] {p}")
    return gdf
