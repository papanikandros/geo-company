"""Stage 3d — website discovery through a search engine (register-website-pipeline-plan.md).

Source: a LOCAL SearXNG instance (``docker compose --profile search up -d searxng``,
JSON API at ``GEOEXTRACT_SEARX_URL``, default http://127.0.0.1:8888), free engines only,
one query per second, every query cached in ``web/search_cache.parquet``.

Per company the CBS query set (van Delden et al., ``SNStatComp/urlfinding``): the legal name
from the register or the imprint when known, else the map name — each with the
municipality; one variant with "impressum"; one with the street. Every result host of every
query is a candidate. A classifier ranks the candidate hosts of a company so that at most
``topk`` hosts are fetched for imprint verification; it decides nothing final — the imprint
verdict (``web.impressum``) and the discovery acceptance rule (``web.ccindex.accept``) do.

Features per (company, host), following urlfinding: name similarity to the page titles, to
the host label and to the snippets; municipality / postcode / street in title or snippet;
best rank; number of query variants and of results returning the host; host on the
directory / social / parcel / chain lists; how many DIFFERENT companies' searches return
the host (portals score high there); top-level domain; label length; label = name key.

Training needs no hand labels: the companies with an imprint-verified own website are
searched the same way and a host is positive when its registered domain is the known
site's. ``train`` reports a group-wise cross-validation (no company in both folds) and
writes ``web/search_model.joblib``; ``run`` applies it to the residual and writes
``website`` with ``website_source = search`` and ``website_score``.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from rapidfuzz import fuzz

from .. import config, paths
from ..resolve import normalize_name
from . import ccindex, impressum
from .discover import _registered, name_tokens
from .hygiene import host_of

SEARX_URL = os.environ.get("GEOEXTRACT_SEARX_URL", "http://127.0.0.1:8888")
# pace: 1/s survived > 4 000 queries in an hour; 4/s got Yahoo to refuse after ≈ 1 500 queries in
# ten minutes (2026-09-15) — the short ramp blocks (200 queries) had not shown that
QPS = float(os.environ.get("GEOEXTRACT_SEARX_QPS", "0.8"))   # 1/s got blocked after ≈ 3 600 queries in an hour (2026-09-17)
BLOCK_WAIT = int(os.environ.get("GEOEXTRACT_SEARX_BLOCK_WAIT", "900"))   # a Yahoo block lasted ≈ 15 min every time
ENGINE_COOLDOWN = 600.0      # an engine that refused or answered junk is rested for ten minutes
_COOLDOWN: dict = {}         # engine → time until which it rests (engine rotation)
QUERY_SLEEP = 1.0 / QPS
FEATURES = ["sim_title", "sim_host", "sim_snippet", "city_in", "plz_in", "street_in", "best_rank", "n_hits",
            "n_queries", "listed", "host_freq", "tld_de", "label_len", "label_is_key", "legal_form_in_title", "n_engines"]
_BLOCK_TLDS = {"wikipedia.org", "wikidata.org", "openstreetmap.org", "google.com", "google.de", "bing.com"}


# Second search source (2026-12-03): Serper (serper.dev), a paid service that returns Google
# results as JSON — one credit per query, no blocking. The free engines behind SearXNG block
# every address within hours (the laptop, then the server), so a long run needs this.
# GEOEXTRACT_SEARCH_BACKEND=serper switches to it; the key is SERPER_API_KEY (environment or
# the project's .env). Its answers live in their own cache file: a query that the free
# engines answered badly is asked again, and the two sources never mix under one key.
SERPER_URL = "https://google.serper.dev/search"
SERPER_QPS = float(os.environ.get("GEOEXTRACT_SERPER_QPS", "5"))
_SERPER_SPENT = 0            # queries sent in this process (the budget counts these)


def backend() -> str:
    return os.environ.get("GEOEXTRACT_SEARCH_BACKEND", "searx").strip().lower()


def max_queries() -> int:
    """Queries per company: every query costs a credit at Serper, and the first one (name +
    municipality) found the site in 52 of 60 known cases — so one there, all four on SearXNG."""
    return int(os.environ.get("GEOEXTRACT_SEARCH_MAX_QUERIES", "1" if backend() == "serper" else "4"))


def serper_budget() -> int:
    """Upper limit of paid queries per process — a run stops asking when it is reached."""
    return int(os.environ.get("GEOEXTRACT_SERPER_BUDGET", "1000"))


def _serper_key() -> str:
    k = os.environ.get("SERPER_API_KEY")
    env = Path(".env")
    if not k and env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith("SERPER_API_KEY"):
                k = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not k:
        raise RuntimeError("GEOEXTRACT_SEARCH_BACKEND=serper needs SERPER_API_KEY (environment or ./.env)")
    return k


def cache_parquet(data_root: Path) -> Path:
    p = data_root / "geoextract" / "web" / ("search_cache_serper.parquet" if backend() == "serper" else "search_cache.parquet")
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def model_path(data_root: Path) -> Path:
    return data_root / "geoextract" / "web" / "search_model.joblib"


# --- queries ---------------------------------------------------------------------------------

def _clean(s: object) -> str:
    return re.sub(r"\s+", " ", str(s)).strip() if isinstance(s, str) else ""


def queries(name: object, legal_name: object, city: object, district: object, street: object) -> list[str]:
    """The query set of one company, best evidence first; empty without a name."""
    base = _clean(legal_name) or _clean(name)
    if not base:
        return []
    muni = _clean(city) or _clean(district)
    out = []
    # no exact-phrase quotes: 38 % of quoted queries came back empty from Yahoo, 4 % of unquoted
    if muni:
        out.append(f"{base} {muni}")
        out.append(f"{base} {muni} impressum")
    else:
        out.append(base)
        out.append(f"{base} impressum")
    if _clean(name) and _clean(legal_name) and normalize_name(name, strip_noise=True) != normalize_name(legal_name, strip_noise=True):
        out.append(f"{_clean(name)} {muni}".strip())
    if _clean(street):
        out.append(f"{base} {_clean(street)}")
    return out[:min(4, max_queries())]


# --- search with cache -----------------------------------------------------------------------

class SearchCache:
    def __init__(self, data_root: Path):
        self.path = cache_parquet(data_root)
        self.df = pd.read_parquet(self.path) if self.path.exists() else pd.DataFrame(columns=["query", "results", "fetched_at"])
        self.known: dict[str, list[dict]] = {q: json.loads(r) for q, r in zip(self.df["query"], self.df["results"])}
        self.new: list[dict] = []

    def get(self, q: str):
        return self.known.get(q)

    def put(self, q: str, results: list[dict]) -> None:
        self.known[q] = results
        self.new.append({"query": q, "results": json.dumps(results, ensure_ascii=False), "fetched_at": time.strftime("%Y-%m-%d")})

    def save(self) -> None:
        if not self.new:
            return
        self.df = pd.concat([self.df, pd.DataFrame(self.new)], ignore_index=True).drop_duplicates("query", keep="last")
        for c in self.df.columns:
            self.df[c] = self.df[c].astype("string")
        self.df.to_parquet(self.path, index=False)
        self.new = []


_BLOCK_WORDS = ("suspended", "too many", "captcha", "access denied", "blocked")
_GENERIC_Q = {"gmbh", "impressum", "und", "der", "die", "das", "co", "kg", "ag", "ug", "ohg", "gbr", "ev", "e.v.", "str", "strasse",
              "stadt", "haus", "shop", "service", "group", "gruppe", "germany", "deutschland", "international", "industrie"}


_CITY_TOKENS: set[str] | None = None


def _city_tokens() -> set[str]:
    """Words of all German municipality names (register tables): a result that only shares
    the town with the query ("Traunstein" on a Wikipedia page) is not about the company."""
    global _CITY_TOKENS
    if _CITY_TOKENS is None:
        try:
            from .. import paths as _paths
            cities = impressum.known_cities(_paths.data_root(None))
        except Exception:   # noqa: BLE001 — without the tables the check falls back to plain tokens
            cities = set()
        _CITY_TOKENS = {w for c in cities for w in re.findall(r"[a-zäöüß]{4,}", c.lower())}
    return _CITY_TOKENS


def relevant(q: str, results: list[dict]) -> bool:
    """A soft-blocked engine answers 200 with unrelated pages (Yahoo, 2026-09-17: 85 % of a
    German run came back as 'currenttime.now', 'wikipedia.org', 'amazon.es' for company
    queries). An answer counts as relevant when at least one result shares a distinctive
    query token (≥ 4 characters, not generic) with its host, title or snippet; an empty
    answer is relevant (an honest 'nothing found')."""
    if not results:
        return True
    toks = {t for t in re.findall(r"[a-zäöüß0-9]{4,}", q.lower()) if t not in _GENERIC_Q}
    toks -= _city_tokens()                  # the town name alone proves nothing
    if not toks:
        return True
    for r in results:
        text = (r.get("url", "") + " " + r.get("title", "") + " " + r.get("content", "")).lower()
        if any(t in text for t in toks):
            return True
    return False


class SearchStop(RuntimeError):
    """The paid source cannot answer any more (budget reached, key refused, credits gone)."""


def serper_one(session: requests.Session, q: str) -> list[dict] | None:
    """Google results of one query through Serper, in the shape of the SearXNG results
    (url, title, content, engines, rank). None on a network error (not cached); SearchStop
    when the budget of this run is used up or the service refuses the key."""
    global _SERPER_SPENT
    if _SERPER_SPENT >= serper_budget():
        raise SearchStop(f"Serper budget of {serper_budget()} queries reached (GEOEXTRACT_SERPER_BUDGET)")
    _SERPER_SPENT += 1
    try:
        r = session.post(SERPER_URL, headers={"X-API-KEY": _serper_key(), "Content-Type": "application/json"},
                         json={"q": q, "gl": "de", "hl": "de", "num": 10}, timeout=30)
    except requests.RequestException:
        return None
    if r.status_code in (400, 401, 402, 403):
        raise SearchStop(f"Serper refused the request (HTTP {r.status_code}): {r.text[:120]}")
    if r.status_code != 200:
        return None
    try:
        data = r.json()
    except ValueError:
        return None
    out = []
    for i, res in enumerate(data.get("organic") or [], 1):
        url = res.get("link")
        if isinstance(url, str) and url.startswith("http"):
            out.append({"url": url, "title": res.get("title") or "", "content": res.get("snippet") or "",
                        "engines": ["google"], "rank": int(res.get("position") or i)})
    return out


def search_one(session: requests.Session, q: str, engines: str | None = None) -> list[dict] | None:
    """SearXNG JSON results of one query: url, title, content, engines, rank (1-based).
    None when the request failed or no engine delivered because of blocking / timeouts —
    such an answer is NOT cached (it says nothing about the query)."""
    if backend() == "serper":
        return serper_one(session, q)
    params = {"q": q, "format": "json", "language": "de-DE"}
    if engines:
        params["engines"] = engines
    try:
        r = session.get(f"{SEARX_URL}/search", params=params, timeout=40)
        r.raise_for_status()
        data = r.json()
    except (requests.RequestException, ValueError):
        return None
    unresp = data.get("unresponsive_engines") or []
    if not data.get("results") and unresp:
        return None                          # every engine that answered was blocked / timed out
    if not data.get("results") and any(any(w in str(u).lower() for w in _BLOCK_WORDS) for u in unresp):
        return None
    out = []
    for i, res in enumerate(data.get("results", []), 1):
        url = res.get("url")
        if not isinstance(url, str) or not url.startswith("http"):
            continue
        out.append({"url": url, "title": res.get("title") or "", "content": res.get("content") or "",
                    "engines": res.get("engines") or [], "rank": min(res.get("positions") or [i])})
    if not relevant(q, out):
        return None                          # soft block: unrelated results — not cached, counts as failed
    return out


class Pacer:
    """Query pacing with back-off: after every failed answer (blocked / timed out) the wait
    doubles up to 5 minutes; MAX_FAILS consecutive failures abort the run (the engines are
    gone for now — rerun later, the cache keeps everything answered so far)."""
    MAX_FAILS = 25

    def __init__(self, sleep_s: float = QUERY_SLEEP):   # sequential fallback (run_queries)
        self.sleep_s, self.fails, self.n_fail_total = sleep_s, 0, 0

    def ok(self) -> None:
        self.fails = 0
        time.sleep(self.sleep_s)

    def failed(self) -> None:
        self.fails += 1
        self.n_fail_total += 1
        if self.fails >= self.MAX_FAILS:
            raise RuntimeError(f"search engines unresponsive for {self.fails} queries in a row — stopping; "
                               f"rerun later (cache kept)")
        time.sleep(min(300.0, self.sleep_s * 2 ** min(self.fails, 8)))


def run_queries(session: requests.Session, cache: SearchCache, qs: list[str], pacer: Pacer | None = None,
                engines: str | None = None) -> dict[str, list[dict]]:
    pacer = pacer or Pacer()
    out = {}
    for q in qs:
        hit = cache.get(q)
        if hit is None:
            hit = search_one(session, q, engines)
            if hit is None:
                pacer.failed()
                continue                     # not cached, not part of this company's results
            cache.put(q, hit)
            pacer.ok()
        out[q] = hit
    return out


# --- features ---------------------------------------------------------------------------------

def _listed(host: str) -> int:
    reg = _registered(host)
    for lst in (config.WEBSITE_DIRECTORY_HOSTS, config.WEBSITE_SOCIAL_HOSTS, config.WEBSITE_PARCEL_HOSTS, config.WEBSITE_CHAIN_HOSTS):
        if host in lst or reg in lst:
            return 1
    return 1 if reg in _BLOCK_TLDS else 0


def host_features(name: object, city: object, postcode: object, street: object, legal_form: object,
                  results: dict[str, list[dict]], host_freq: dict[str, int]) -> pd.DataFrame:
    """One row per registered domain across all queries of the company."""
    key = normalize_name(name, strip_noise=True)
    key_j, key_h = "".join(name_tokens(name)), "-".join(name_tokens(name))
    muni = normalize_name(city, strip_noise=True) if isinstance(city, str) else ""
    plz = str(postcode).strip() if isinstance(postcode, str) else ""
    st = normalize_name(street, strip_noise=True) if isinstance(street, str) else ""
    lf = str(legal_form).lower() if isinstance(legal_form, str) else ""
    per: dict[str, dict] = {}
    for qi, (q, hits) in enumerate(results.items()):
        for h in hits:
            host = host_of(h["url"])
            if not host:
                continue
            reg = _registered(host)
            d = per.setdefault(reg, {"host": reg, "sim_title": 0.0, "sim_snippet": 0.0, "best_rank": 99, "n_hits": 0,
                                     "qs": set(), "city_in": 0, "plz_in": 0, "street_in": 0, "legal_form_in_title": 0,
                                     "engines": set()})
            title = normalize_name(h["title"], strip_noise=True)
            snip = normalize_name(h["content"], strip_noise=True)
            d["sim_title"] = max(d["sim_title"], fuzz.token_set_ratio(key, title) / 100 if key and title else 0.0)
            d["sim_snippet"] = max(d["sim_snippet"], fuzz.partial_ratio(key, snip) / 100 if key and snip else 0.0)
            d["best_rank"] = min(d["best_rank"], int(h["rank"]))
            d["n_hits"] += 1
            d["qs"].add(qi)
            d["engines"].update(h.get("engines") or [])
            text = f"{title} {snip} {h['url'].lower()}"
            if muni and muni in text:
                d["city_in"] = 1
            if plz and plz in f"{h['title']} {h['content']}":
                d["plz_in"] = 1
            if st and st in text:
                d["street_in"] = 1
            if lf and lf in (h["title"] or "").lower():
                d["legal_form_in_title"] = 1
    rows = []
    for reg, d in per.items():
        label = reg.split(".")[0]
        rows.append({"host": reg, "sim_title": d["sim_title"], "sim_snippet": d["sim_snippet"],
                     "sim_host": fuzz.ratio(key_j, label.replace("-", "")) / 100 if key_j else 0.0,
                     "city_in": d["city_in"], "plz_in": d["plz_in"], "street_in": d["street_in"],
                     "best_rank": d["best_rank"], "n_hits": d["n_hits"], "n_queries": len(d["qs"]),
                     "listed": _listed(reg), "host_freq": host_freq.get(reg, 0), "tld_de": int(reg.endswith(".de")),
                     "label_len": len(label), "label_is_key": int(label in (key_j, key_h)),
                     "legal_form_in_title": d["legal_form_in_title"], "n_engines": len(d["engines"])})
    return pd.DataFrame(rows, columns=["host"] + FEATURES)


def skip_reason(name: object, places: set[str]) -> str | None:
    """Why a company is not worth a search: no name, no distinctive token (only generic or
    infrastructure words: "TX Logistik", "Umspannwerk Nord"), or a name that IS a place
    (district, locality, city — "Farge", "Bremen/Nord", "Gröpelingen")."""
    if not isinstance(name, str) or not name.strip():
        return "no name"
    toks = name_tokens(name)
    distinct = [t for t in toks if t not in impressum._HOST_GENERIC]
    if not distinct:
        return "generic name"
    key = normalize_name(name, strip_noise=True)
    if key in places or " ".join(distinct) in places or (len(distinct) == 1 and distinct[0] in places):
        return "place name"
    return None


def place_keys(gdf: pd.DataFrame, data_root: Path | None = None) -> set[str]:
    """Normalised names of the places the table knows: districts, address cities, and the
    cities of the register tables (all German municipalities)."""
    out: set[str] = set()
    for c in ("district", "address_city", "state"):
        if c in gdf.columns:
            out |= {normalize_name(v, strip_noise=True) for v in gdf[c].dropna().unique() if isinstance(v, str)}
    if data_root is not None:
        out |= {normalize_name(v, strip_noise=True) for v in impressum.known_cities(data_root)}
    out.discard("")
    return out


def _company_rows(gdf: pd.DataFrame, verified: bool, industrial_only: bool) -> pd.DataFrame:
    ok = gdf["website_verified"].isin(["name+plz", "name"]) if "website_verified" in gdf.columns else pd.Series(False, index=gdf.index)
    if verified:
        need = ok & gdf["name"].notna() & gdf["website_host"].notna()
    else:
        need = gdf["name"].notna() & ~ok & (gdf["website"].isna() | gdf["website_verified"].isin(ccindex._RESIDUAL_VERDICTS))
    if industrial_only:
        need &= gdf["is_industrial"].fillna(False)
    return gdf[need]


LABEL_P = 0.5            # ranker probability a label-confirmed site needs
LABEL_P_BLOCKED = 0.8    # … and when the site refused our fetch, so nothing else is known


def brand_label(host: object, name: object, places: set[str]) -> bool:
    """The registered host label STARTS with one of the first two words of the company's
    name — a distinctive word of ≥ 5 letters that is not a place: ``adient.com`` for
    "Adient Ltd. & Co. KG", but not ``eisenach.life`` for "AAM Eisenach Driveline GmbH",
    ``fleischwirtschaft.de`` for "Danish Crown Teterower Fleisch GmbH" (a late, generic
    word) or ``jobs-oberlausitz.de`` for "Ziegelwerk Oberlausitz GmbH" (review 2026-12-03)."""
    if not isinstance(host, str) or not host:
        return False
    label = _registered(host[4:] if host.startswith("www.") else host).split(".")[0].replace("-", "")
    toks = [t for t in name_tokens(name)[:2] if len(t) >= 5 and t not in impressum._HOST_GENERIC and t not in places
            and not t.startswith("deutsch")]
    return any(label.startswith(t) for t in toks)


# country domains of the neighbours: a namesake abroad ("Wilhelm Rühl Metallbau" → ruehl-metallbau.at,
# "SOPREMA GmbH" → sopremagroup.cz) is only accepted when its imprint carries the German postcode
FOREIGN_TLDS = {"at", "ch", "cz", "nl", "be", "lu", "fr", "dk", "pl", "it", "es", "se", "no", "fi", "uk", "ie", "pt",
                "hu", "sk", "si", "hr", "ro", "bg", "gr", "tr", "li", "us", "ca", "ru", "cn", "jp", "in", "au"}
_LABEL_SUFFIXES = {"gmbh", "ag", "kg", "ug", "group", "gruppe", "holding", "online", "web", "de", "germany", "deutschland",
                   "info", "gbr", "ohg", "eg", "ev", "shop", "24", "gmbhcokg", "international"}


def foreign(host: object) -> bool:
    return isinstance(host, str) and host.rsplit(".", 1)[-1] in FOREIGN_TLDS


def group_label(host: object, name: object, places: set[str]) -> bool:
    """Stricter than ``brand_label``, for a site whose imprint names ANOTHER entity: the host
    label must consist of the company's name words (starting with one of the first two,
    distinctive, no project-company filler) plus at most a suffix such as ``-gruppe`` —
    ``oellrich-gruppe.de`` for "Oellrich & Ditko GbR", but not ``forstbetrieb-lober.de``
    for "Forstbetrieb Alois Probst" or ``naturstrom.de`` for "Naturstrom Reichart"
    (hand check 2026-12-05: 4 of 11 such group sites were wrong)."""
    from . import contact
    if not brand_label(host, name, places):
        return False
    label = _registered(host[4:] if host.startswith("www.") else host).split(".")[0].replace("-", "")
    toks = name_tokens(name)
    lead = [t for t in toks[:2] if len(t) >= 5 and t not in impressum._HOST_GENERIC and t not in places
            and t not in contact.LABEL_GENERIC and label.startswith(t)]
    if not lead:
        return False
    rest = label[len(lead[0]):]
    for t in sorted(set(toks) | _LABEL_SUFFIXES, key=len, reverse=True):
        rest = rest.replace(t, "")
    return rest == ""


def _legal(r) -> object:
    for c in ("legal_name", "hr_name"):
        v = r.get(c)
        if isinstance(v, str) and v.strip():
            return v
    return None


def run_batch(session: requests.Session, cache: SearchCache, todo: list[str], qps: float = QPS,
              engines: str | None = None) -> int:
    """Uncached queries of one batch, started ``qps`` per second on ``ceil(qps)`` parallel
    workers; answered queries go into the cache. Returns the number of failed answers."""
    import concurrent.futures as cf
    import math
    if not todo:
        return 0
    t0 = time.time()
    fails = 0

    pool = [e.strip() for e in (engines or "").split(",") if e.strip()] or [None]

    def healthy(k: int):
        """Round-robin over the engines NOT in cooldown; all in cooldown → plain round-robin."""
        now = time.time()
        live = [e for e in pool if _COOLDOWN.get(e, 0) <= now]
        return (live or pool)[k % len(live or pool)]

    def one(k_q):
        k, q = k_q
        d = t0 + k / qps - time.time()
        if d > 0:
            time.sleep(d)
        eng = healthy(k)
        res = search_one(session, q, eng)
        if res is None:
            _COOLDOWN[eng] = time.time() + ENGINE_COOLDOWN     # blocked, captcha or junk: rest it
            if len(pool) > 1:
                res = search_one(session, q, healthy(k + 1))
        return q, res

    with cf.ThreadPoolExecutor(max_workers=max(1, math.ceil(qps))) as ex:
        for q, res in ex.map(one, enumerate(todo)):
            if res is None:
                fails += 1
            else:
                cache.put(q, res)
    return fails


def _collect(data_root: Path, rows: pd.DataFrame, tag: str, batch: int = 100) -> tuple[dict, dict[str, int]]:
    """Run (or read from cache) the query set of every row in batches of companies, the
    uncached queries of a batch in parallel at QPS; a batch with more than half of its
    answers failed is retried once after a minute, three such batches in a row abort the
    run (the cache keeps everything answered). Returns per-row results + host frequency."""
    cache = SearchCache(data_root)
    session = requests.Session()
    paid = backend() == "serper"
    engines = None if paid else os.environ.get("GEOEXTRACT_SEARX_ENGINES")
    qps = SERPER_QPS if paid else QPS
    per_row, t0, n_q, n_fail, bad_batches = {}, time.time(), 0, 0, 0
    idx = list(rows.index)
    try:
        for b in range(0, len(idx), batch):
            chunk = idx[b:b + batch]
            qmap = {i: queries(rows.at[i, "name"], _legal(rows.loc[i]), rows.at[i, "address_city"],
                               rows.at[i, "district"], rows.at[i, "address_street"]) for i in chunk}
            todo = sorted({q for qs in qmap.values() for q in qs if cache.get(q) is None})
            if os.environ.get("GEOEXTRACT_SEARCH_CACHED_ONLY") == "1":
                todo = []                        # apply what another run has cached; ask nothing, save nothing
            try:
                fails = run_batch(session, cache, todo, qps, engines)
            except SearchStop as stop:     # budget or key: keep what is answered, go on with the cache
                print(f"[search:{tag}] {stop} — continuing with the cached answers only")
                for i, qs in qmap.items():
                    per_row[i] = {q: cache.get(q) for q in qs if cache.get(q) is not None}
                for i in idx[b + batch:]:
                    qs = queries(rows.at[i, "name"], _legal(rows.loc[i]), rows.at[i, "address_city"],
                                 rows.at[i, "district"], rows.at[i, "address_street"])
                    per_row[i] = {q: cache.get(q) for q in qs if cache.get(q) is not None}
                break
            while not paid and len(todo) >= 20 and fails > len(todo) / 2:   # a block, not the noise of a tiny batch
                # the engine refuses: wait a block out (a long run must survive it), retry the
                # batch; give up only after six blocked waits in a row (≈ 1.5 h without answers)
                bad_batches += 1
                if bad_batches > 6:
                    raise RuntimeError("search engine unresponsive for six waits in a row — stopping (cache kept)")
                print(f"[search:{tag}] {fails}/{len(todo)} answers failed — waiting {BLOCK_WAIT} s for the block to lift "
                      f"(wait {bad_batches} of 6)")
                time.sleep(BLOCK_WAIT)
                todo = [q for q in todo if cache.get(q) is None]
                fails = run_batch(session, cache, todo, qps, engines)
            bad_batches = 0
            n_q += len(todo) - fails
            n_fail += fails
            for i, qs in qmap.items():
                per_row[i] = {q: cache.get(q) for q in qs if cache.get(q) is not None}
            cache.save()
            print(f"[search:{tag}] {min(b + batch, len(idx))}/{len(idx)} companies, {n_q} new queries, {n_fail} failed "
                  f"({time.time() - t0:.0f} s)")
    finally:
        cache.save()
    per_row = {i: res for i, res in per_row.items() if res}
    freq: dict[str, int] = {}
    for res in per_row.values():
        hosts = {_registered(host_of(h["url"]) or "") for hits in res.values() for h in hits}
        for h in hosts:
            if h:
                freq[h] = freq.get(h, 0) + 1
    return per_row, freq


# --- train / run ------------------------------------------------------------------------------

def train(data_root: Path, scope: str, industrial_only: bool = False, limit: int | None = None,
          cached_only: bool = False) -> Path:
    import geopandas as gpd
    import joblib
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.model_selection import GroupKFold

    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    rows = _company_rows(gdf, verified=True, industrial_only=industrial_only)
    if limit and len(rows) > limit:
        rows = rows.sample(limit, random_state=0)      # a random sample, not the first rows (one region)
    print(f"[search:train] {scope}: {len(rows)} companies with a verified own site")
    if cached_only:                          # no network: only companies whose answers are cached
        cache = SearchCache(data_root)
        per_row = {}
        for i, r in rows.iterrows():
            qs = queries(r["name"], _legal(r), r.get("address_city"), r.get("district"), r.get("address_street"))
            res = {q: cache.get(q) for q in qs if cache.get(q)}
            if res:
                per_row[i] = res
        freq = {}
        for res in per_row.values():
            for h in {_registered(host_of(x["url"]) or "") for hits in res.values() for x in hits}:
                if h:
                    freq[h] = freq.get(h, 0) + 1
        print(f"[search:train] cached answers for {len(per_row)} companies")
    else:
        per_row, freq = _collect(data_root, rows, "train")
    frames = []
    for i, res in per_row.items():
        r = rows.loc[i]
        f = host_features(r["name"], r.get("address_city"), r.get("address_postcode"), r.get("address_street"),
                          r.get("legal_form"), res, freq)
        if f.empty:
            continue
        f["company"] = r["id"]
        f["label"] = (f["host"] == _registered(str(r["website_host"]))).astype(int)
        frames.append(f)
    X = pd.concat(frames, ignore_index=True)
    found = X.groupby("company")["label"].max()
    print(f"[search:train] {len(X)} candidate hosts, {int(X['label'].sum())} positives; known site among the "
          f"results for {int(found.sum())} of {len(found)} companies ({found.mean():.2f} = recall ceiling)")
    model = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, max_depth=4, random_state=0)
    groups = X["company"].values
    top1 = precision_hits = precision_n = 0
    probs = np.zeros(len(X))
    for tr, te in GroupKFold(n_splits=5).split(X, X["label"], groups):
        model.fit(X.iloc[tr][FEATURES], X.iloc[tr]["label"])
        probs[te] = model.predict_proba(X.iloc[te][FEATURES])[:, 1]
    X["p"] = probs
    for cid, g in X.groupby("company"):
        best = g.sort_values("p", ascending=False).iloc[0]
        if best["label"] == 1:
            top1 += 1
        if best["p"] >= 0.5:
            precision_n += 1
            precision_hits += int(best["label"] == 1)
    print(f"[search:train] cross-validation: top-1 right for {top1}/{len(found)} companies ({top1 / len(found):.2f}); "
          f"at p ≥ 0.5 the top host is right {precision_hits}/{precision_n} times ({precision_hits / max(precision_n, 1):.2f})")
    model.fit(X[FEATURES], X["label"])
    imp = pd.Series(model.feature_importances_ if hasattr(model, "feature_importances_") else np.zeros(len(FEATURES)), index=FEATURES)
    _ = imp
    out = model_path(data_root)
    joblib.dump({"model": model, "features": FEATURES, "trained_at": time.strftime("%Y-%m-%d"), "n_companies": len(found),
                 "cv_top1": top1 / len(found), "cv_precision_05": precision_hits / max(precision_n, 1)}, out)
    X.to_parquet(data_root / "geoextract" / "web" / "search_train_features.parquet", index=False)
    print(f"[search:train] model → {out}")
    return out


def run(data_root: Path, scope: str, industrial_only: bool = True, limit: int | None = None, topk: int = 3,
        threshold: float = 0.3, workers: int = 8, dry_run: bool = False, register_backed: bool = False,
        source: str | None = None, ids: set[str] | None = None) -> pd.DataFrame:
    """``source`` (rows whose ``source`` names that dataset, e.g. ``mastr``) and ``ids``
    narrow the run to a part of the table; rows outside it keep what an earlier run found."""
    import geopandas as gpd
    import joblib

    from .. import export
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    if "website_score" not in gdf.columns:
        gdf["website_score"] = pd.array([None] * len(gdf), dtype="Float64")
    part = pd.Series(True, index=gdf.index)
    if source:
        part &= gdf["source"].astype("string").str.contains(source, regex=False).fillna(False)
    if ids is not None:
        part &= gdf["id"].isin(ids)
    prev = (gdf["website_source"] == "search") & part
    if prev.any() and not dry_run:
        for c in ["website", "website_host", "website_kind", "website_source", "website_verified", "website_verified_at",
                  "website_score", "legal_name", "website_replaced", "website_replaced_source"] + impressum.EXTRA_COLUMNS:
            gdf.loc[prev, c] = pd.NA
        if "website_relation" in gdf.columns:
            gdf.loc[prev, "website_relation"] = pd.NA
        print(f"[search] reset {int(prev.sum())} rows of an earlier run")
    rows = _company_rows(gdf, verified=False, industrial_only=industrial_only)
    rows = rows[part.loc[rows.index]]
    if register_backed:   # the confirmed firms first: rows joined to a register company (exact or by name)
        rows = rows[rows["hr_id"].notna()] if "hr_id" in rows.columns else rows.iloc[0:0]
        print(f"[search] register-backed residual: {len(rows)} companies")
    places = place_keys(gdf, data_root)
    reasons = rows["name"].map(lambda n: skip_reason(n, places))
    print(f"[search] skipped before any query: {reasons.dropna().value_counts().to_dict()} of {len(rows)}")
    rows = rows[reasons.isna()]
    if limit:
        rows = rows.head(limit)
    bundle = joblib.load(model_path(data_root))
    model = bundle["model"]
    print(f"[search] {scope}: {len(rows)} companies without a verified site; model of {bundle['trained_at']} "
          f"({bundle['n_companies']} training companies, cv top-1 {bundle['cv_top1']:.2f})")
    per_row, freq = _collect(data_root, rows, "run")
    cand: dict = {}
    for i, res in per_row.items():
        r = rows.loc[i]
        f = host_features(r["name"], r.get("address_city"), r.get("address_postcode"), r.get("address_street"),
                          r.get("legal_form"), res, freq)
        if f.empty:
            continue
        f["p"] = model.predict_proba(f[FEATURES])[:, 1]
        f = f[(f["p"] >= threshold) & (f["listed"] == 0)].sort_values("p", ascending=False).head(topk)
        if len(f):
            cand[i] = list(zip(f["host"], f["p"]))
    hosts = sorted({h for hs in cand.values() for h, _ in hs})
    print(f"[search] {len(cand)} companies with candidates above p ≥ {threshold}, {len(hosts)} hosts to verify")
    if dry_run:
        for i, hs in list(cand.items())[:40]:
            print(f"  {str(rows.at[i, 'name'])[:40]:40} → {[(h, round(p, 2)) for h, p in hs]}")
        return rows
    recs = impressum.fetch_hosts(data_root, hosts, workers=workers, tag="search")
    today = time.strftime("%Y-%m-%d")
    rank = {"name+plz": 0, "name": 1}
    n_fill, verdicts, tiers = 0, {}, {}
    from . import contact
    for i, hs in cand.items():
        best = None
        for host, p in hs:
            rec = recs.get(host)
            if rec is None:
                continue
            v = impressum.verdict(rec, rows.at[i, "name"], rows.at[i, "address_postcode"])
            verdicts[v] = verdicts.get(v, 0) + 1
            if v in rank and ccindex.accept(rec, v, rows.at[i, "name"], host.split(".")[0]) \
                    and not (foreign(host) and v != "name+plz") \
                    and (best is None or rank[v] < rank[best[1]]):
                best = (host, v, rec, p)
        rel = "own"
        strict = best is not None
        if best is None:
            # second tier (2026-12-03): the imprint of a corporate site names the parent
            # ("Aptiv Services Deutschland GmbH" → aptiv.com, imprint "Aptiv PLC"), so the
            # strict rule above rejects it. Accepted when the ranker is confident AND the
            # host label carries a distinctive word of the company's name that is not a
            # place; the relation says whose site it is.
            for host, p in hs:
                rec = recs.get(host)
                if rec is None or not contact.alive(rec) or foreign(host) \
                        or not brand_label(host, rows.at[i, "name"], places):
                    continue
                v = impressum.verdict(rec, rows.at[i, "name"], rows.at[i, "address_postcode"])
                if v in ("mismatch", "redirect_offdomain", "name") and not group_label(host, rows.at[i, "name"], places):
                    continue
                if p >= (LABEL_P_BLOCKED if v in ("blocked", "robots") else LABEL_P):
                    best = (host, v, rec, p)
                    rel = "own" if v in ("name+plz", "name", "plz", "no_impressum") else (
                        "group" if v in ("mismatch", "redirect_offdomain") else None)
                    break
        if best is None:
            continue
        host, v, rec, p = best
        # a row that already carries a site (re-search of dead / unconfirmed ones): the same
        # host again changes nothing, and a living site that merely could not be confirmed
        # is only given up for a site whose imprint names the company
        old_host, old_v = gdf.at[i, "website_host"], gdf.at[i, "website_verified"]
        if isinstance(old_host, str) and (host == old_host or (
                not strict and isinstance(old_v, str) and old_v in ("blocked", "robots", "no_impressum", "plz"))):
            tiers["kept existing"] = tiers.get("kept existing", 0) + 1
            continue
        tiers[rel or "unknown"] = tiers.get(rel or "unknown", 0) + 1
        n_fill += 1
        impressum.keep_replaced(gdf, i)
        gdf.at[i, "website"] = f"https://{host}"
        gdf.at[i, "website_host"] = host
        gdf.at[i, "website_kind"] = "group" if rel == "group" else "own"
        gdf.at[i, "website_source"] = "search"
        gdf.at[i, "website_score"] = round(float(p), 3)
        impressum.write_row(gdf, i, rec, v, today)
        if "website_relation" in gdf.columns:
            gdf.at[i, "website_relation"] = rel if rel else pd.NA
    print(f"[search] candidate verdicts {verdicts}; sites written: {n_fill} of {len(rows)} rows, by relation {tiers}")
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    return gdf


__all__ = ["FEATURES", "host_features", "queries", "run", "search_one", "train"]
