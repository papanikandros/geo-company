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
import os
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
from . import safefetch
from .discover import _registered, _robots_allows, name_tokens
from .hygiene import host_of

MAX_RANK = 3
MAX_CANDIDATES = 3
MAX_PAGES = 8
DECISIONS_DAYS = 3
THIN_PAGE = 300          # characters of text below which a page counts as not read
JUDGED = "llm_judged"                      # website_verified: a language model read the pages; not imprint-verified
UNCONFIRMED = ("no_impressum", "plz", "blocked", "robots")   # a living site without imprint proof
HAND = "hand_checked"                     # website_verified / website_absent: settled by a hand check
ABSENT_DIRECTORIES = "directories_only"    # website_absent: the search answered, but only with directories and third parties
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

    def __init__(self, deep: bool = False) -> None:
        self.session = safefetch.session("tophit")
        self.archive = requests.Session()          # the Internet Archive: a fixed address of ours, not data
        self.lock = threading.Lock()
        self.text: dict[str, tuple[str, str] | None] = {}
        self.robots: dict[str, bool] = {}
        self.n = 0
        self.deep = deep                       # browser, then archive copy, when the plain fetch reads nothing
        self.browser = threading.Semaphore(3)
        self.routes: dict[str, int] = {}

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
            route = "plain"
            if self.deep and (got is None or len(got[1]) < THIN_PAGE):
                html = None
                try:
                    with self.browser:
                        html = recheck.render(url)          # a page built by scripts, or a site that refuses plain clients
                except RuntimeError:
                    html = None
                if html and len(impressum.page_text(html)) >= THIN_PAGE:
                    got, route = (html, impressum.page_text(html)), "browser"
                else:
                    recheck._archive_pace()
                    a = recheck._get(self.archive, f"https://web.archive.org/web/2id_/{url}", limit=600_000)
                    if a is not None and a[2] == 200 and len(impressum.page_text(a[1])) >= THIN_PAGE:
                        got, route = (a[1], impressum.page_text(a[1])), "archive"
            if got is not None:
                with self.lock:
                    self.routes[route] = self.routes.get(route, 0) + 1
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


def judge(name: object, postcode: object, cand: dict, pages: Pages, city: object = None,
          trace: list | None = None) -> dict | None:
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
        if trace is not None:
            trace.append(url)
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


def label_related(name: object, host: str, places: set[str]) -> bool:
    """The domain carries a distinctive word of the company's name (≥ 4 letters, no generic
    word, no place): ``nw-kartonagen.de`` for "Nord-West Kartonagen", ``kieswerke-weiss.de``
    for "Kaspar Weiß" — but not ``repowermap.org`` for "Windpark Raa-Besenbek",
    ``gemeinde-kolkwitz.de`` for an agricultural cooperative in Kolkwitz or
    ``studis-online.de`` for "Hochschule Darmstadt"."""
    from . import contact
    label = _fold(label_of(host))
    toks = [_fold(t) for t in distinctive(name) if len(t) >= 4 and t not in contact.LABEL_GENERIC and t not in places]
    if any(t in label for t in toks):
        return True
    return _abbreviates(name, host, places)


_FORM_WORDS = {"gmbh", "mbh", "kg", "ag", "ug", "se", "ohg", "gbr", "egbr", "co", "eg", "ev", "ek", "kgaa", "ggmbh"}
_SMALL_WORDS = {"und", "an", "and", "der", "die", "das", "des", "für", "fuer", "von", "zu", "zur", "im", "am", "in", "the", "of"}


def _abbreviates(name: object, host: str, places: set[str] | frozenset = frozenset()) -> bool:
    """The domain abbreviates the name (2026-12-27, sites the first version of the rule lost):
    a capital-letter short word of the name is a part of the domain or its start (``sme-hamlar.de``
    for "SME Kraftwerke GmbH", ``netwind.net`` for "NET Windenergie GmbH", ``tba-ukt.de`` for
    "UKT Energie"), or a part of the domain is the initials of the name's first words
    (``vew-korbach.de`` for "Verbands-Energie-Werk Gesellschaft …"; two initials only next
    to a whole name word: ``fb-logistics.de`` for "Food an Beverage Logistics Paderborn")."""
    if not isinstance(name, str) or not isinstance(host, str):
        return False
    raw = _registered(host[4:] if host.startswith("www.") else host).split(".")[0].lower()
    parts = [p for p in raw.split("-") if p]
    caps = [w.lower() for w in re.findall(r"(?<![A-Za-zÄÖÜäöüß])[A-ZÄÖÜ]{3,5}(?![A-Za-zÄÖÜäöüß])", name) if w.lower() not in _FORM_WORDS and w.lower() not in places]
    if any(c in parts or raw.startswith(c) for c in caps):
        return True
    words = [w.lower() for w in re.split(r"[^A-Za-zÄÖÜäöüß]+", name) if w]
    words = [w for w in words if w not in _FORM_WORDS and w not in _SMALL_WORDS]
    ini = "".join(w[0] for w in words)
    if any(ini[:k] in parts for k in range(len(ini), 2, -1)):
        return True
    whole = {_fold(w) for w in words if len(w) >= 4}
    return len(ini) >= 2 and ini[:2] in parts and any(_fold(p) in whole for p in parts)


def settle(verdict: str | None, reg: str, label: bool, places: set[str], name: object = None,
           imprint: bool = False) -> str | None:
    """Final verdict of an accepted hit (hand check of the energy-register run, 2026-12-20).
    A domain that is a place name (``oberkotzau.de`` for "Haidberg Oberkotzau 3",
    ``schwalmtal.de`` for "Windpark Schwalmtal II") names every local firm and project:
    only an imprint with the company's postcode counts. An imprint WITHOUT the postcode on
    a domain that is not the company's name is no verification (``parkhotel-sonnenhof.de``
    for "Sonnenhof GmbH", a trade magazine for "… Erneuerbare Energien"): it stays a mention.
    A mere mention (no imprint) on a domain that shares no distinctive word with the name is
    refused (2026-12-27: about half of such "group sites" were third parties — a plant map,
    a municipal office, an employer network); ``name`` switches that rule on."""
    if verdict is None:
        return None
    if label_of(reg) in places and verdict != "name+plz":
        return None
    if verdict == "name" and not label:
        return "site_mention"
    if verdict == "site_mention" and not label and not imprint and name is not None \
            and not label_related(name, reg, places):
        return None
    return verdict


def keep_candidate(gdf: pd.DataFrame, i: object) -> None:
    """Before a row's website is taken away: keep it in ``website_candidate`` (user rule
    2026-12-27 — a found site is never deleted, it waits there for a check)."""
    if "website_candidate" not in gdf.columns:
        gdf["website_candidate"] = pd.array([None] * len(gdf), dtype="string")
    site = gdf.at[i, "website"]
    if isinstance(site, str) and not isinstance(gdf.at[i, "website_candidate"], str):
        gdf.at[i, "website_candidate"] = site


def revise(gdf: pd.DataFrame, part: pd.Series, places: set[str]) -> dict[str, int]:
    """Earlier rows of this stage under today's ``settle`` rules: downgraded, or no longer
    accepted. A site the rules no longer accept is NOT deleted (user rule 2026-12-27: never
    drop a site that may be right): it moves to ``website_candidate`` and waits for a check."""
    out: dict[str, int] = {}
    if "website_candidate" not in gdf.columns:
        gdf["website_candidate"] = pd.array([None] * len(gdf), dtype="string")
    mine = part & (gdf["website_source"].astype("string") == "search_hit").fillna(False)
    for i in gdf.index[mine]:
        host, v = gdf.at[i, "website_host"], gdf.at[i, "website_verified"]
        if not isinstance(host, str) or not isinstance(v, str):
            continue
        imp = gdf.at[i, "imp_url"] if "imp_url" in gdf.columns else None
        new = settle(v, _registered(host), label_is_name(gdf.at[i, "name"], host), places, gdf.at[i, "name"],
                     isinstance(imp, str) and bool(imp))
        if new == v:
            continue
        out[f"{v} → {new}"] = out.get(f"{v} → {new}", 0) + 1
        if new is None:
            keep_candidate(gdf, i)
            for c in ("website", "website_host", "website_kind", "website_source", "website_verified", "website_verified_at",
                      "website_relation", "imp_url"):
                if c in gdf.columns:
                    gdf.at[i, c] = pd.NA
        else:
            gdf.at[i, "website_verified"] = new
            if "website_relation" in gdf.columns:
                gdf.at[i, "website_relation"] = "group"
            gdf.at[i, "website_kind"] = "group"
    return out


def targets(gdf: pd.DataFrame, source: str) -> pd.Series:
    part = gdf["source"].astype("string").str.contains(source, regex=False).fillna(False).astype(bool)
    v = gdf["website_verified"].astype("string")
    rel = gdf["website_relation"].astype("string").fillna("") if "website_relation" in gdf.columns else ""
    none = gdf["website"].isna()
    unusable = ~none & v.notna() & ~v.isin(USABLE + ("site_mention", "search_title", JUDGED, HAND, "wikidata_official")) & (rel != "group")
    # what this stage wrote without imprint proof is judged again on a rerun (rules change; nothing else is reset)
    again = (gdf["website_source"].astype("string") == "search_hit") & v.isin(("site_mention", "search_title"))
    # a hand check that found "no website exists" stands: a search hit must not overwrite it
    settled = (gdf["website_absent"].astype("string") == HAND).fillna(False) if "website_absent" in gdf.columns else False
    # an owner community or a community of heirs is no organisation: no search for it
    if "legal_form_class" in gdf.columns:
        settled = settled | (gdf["legal_form_class"].astype("string") == "community").fillna(False)
    return part & gdf["name"].notna() & (none | unusable | again) & ~settled


def unconfirmed_targets(gdf: pd.DataFrame, source: str) -> pd.Series:
    """Rows with a living site the imprint stage could not confirm, or never looked at."""
    part = gdf["source"].astype("string").str.contains(source, regex=False).fillna(False).astype(bool)
    v = gdf["website_verified"].astype("string")
    rel = gdf["website_relation"].astype("string").fillna("")
    return part & gdf["name"].notna() & gdf["website"].notna() & (v.isna() | v.isin(UNCONFIRMED)) & (rel != "group")


def apply_judgement(data_root: Path, scope: str, source: str, cases: Path, verdicts: Path,
                    dry_run: bool = False, review: Path | None = None, unconfirmed: bool = False) -> pd.DataFrame:
    """Write the verdicts a language model (or a person) gave on the case file of ``run``.

    ``verdicts``: JSON list of {case (1-based line of ``cases``), company, verdict own | group |
    none | unclear, website, confidence high | medium | low, reason}. Written only: own / group
    with high or medium confidence whose domain stands in the case's own search results or
    candidates (no address from the model's memory); ``website_verified = llm_judged``,
    ``website_source = llm_judge`` — NOT imprint-verified. A confident "none" removes an
    unverified search hit of this stage. Everything else goes to the review list unchanged."""
    import geopandas as gpd

    from .. import export
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    case_list = [json.loads(line) for line in Path(cases).read_text().split("\n") if line.strip()]
    todo = unconfirmed_targets(gdf, source) if unconfirmed else targets(gdf, source)
    today = time.strftime("%Y-%m-%d")
    tally: dict[str, int] = {}
    log = []
    for v in json.loads(Path(verdicts).read_text()):
        c = case_list[int(v["case"]) - 1]
        name, verdict, url, conf = c["name"], v.get("verdict"), v.get("website"), v.get("confidence")
        known = {_registered(h) for h in (host_of(r["url"]) for r in c["search_results"]) if h} | {x["domain"] for x in c["candidates"]}
        rows = gdf.index[todo & (gdf["name"] == name)]
        if " ".join(str(v.get("company")).split()) != " ".join(name.split()):
            action = "skipped: company does not match the case"
        elif verdict in ("own", "group") and conf in ("high", "medium") and isinstance(url, str) and url.startswith("http"):
            action = "written" if host_of(url) and _registered(host_of(url)) in known else "hand check: address not in the search results"
        elif verdict == "none" and conf in ("high", "medium"):
            action = "search hit removed"
        else:
            action = "hand check"
        n = 0
        for i in rows:
            if dry_run:
                break
            mine = isinstance(gdf.at[i, "website_source"], str) and gdf.at[i, "website_source"] in ("search_hit", "llm_judge")
            if action == "written":
                old = gdf.at[i, "website_host"]  # missing for a row that never had a site
                if not mine and isinstance(old, str) and old != host_of(url):
                    impressum.keep_replaced(gdf, i)
                gdf.at[i, "website"] = url
                gdf.at[i, "website_host"] = host_of(url)
                gdf.at[i, "website_kind"] = "group" if verdict == "group" else "own"
                gdf.at[i, "website_source"] = "llm_judge"
                gdf.at[i, "website_verified"] = JUDGED
                gdf.at[i, "website_verified_at"] = today
                gdf.at[i, "website_relation"] = verdict
                n += 1
            elif action == "search hit removed" and mine:
                keep_candidate(gdf, i)
                for col in ("website", "website_host", "website_kind", "website_source", "website_verified", "website_relation"):
                    gdf.at[i, col] = pd.NA
                gdf.at[i, "website_verified_at"] = today
                n += 1
        key = action if action != "search hit removed" or n or dry_run else "none of the candidates (no site to remove)"
        tally[key] = tally.get(key, 0) + 1
        log.append({"case": v["case"], "name": name, "town": c.get("town"), "verdict": verdict, "confidence": conf,
                    "website": url, "reason": v.get("reason"), "action": key, "rows": n,
                    "rule_website": (c.get("rule_result") or {}).get("website")})
    print(f"[tophit] judgement applied, names by action {tally}")
    if review is not None:
        pd.DataFrame(log).to_csv(review, index=False)
        print(f"[tophit] review list → {review}")
    if not dry_run:
        for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
            print(f"[out] {p}")
    return gdf


def apply_hand(data_root: Path, scope: str, source: str, results: Path, dry_run: bool = False,
               unconfirmed: bool = False) -> pd.DataFrame:
    """Write a hand check: JSON list of {name, verdict own | group | no_website | unclear, website, note}.

    Only rows of ``source`` without a usable site are touched; with ``unconfirmed`` also the rows
    with a living site the imprint stage could not confirm. own / group →
    ``website_verified = hand_checked``, ``website_source = hand_check`` (not imprint-verified);
    no_website → ``website_absent = hand_checked`` and a dead site is cleared."""
    import geopandas as gpd

    from .. import export
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    if "website_absent" not in gdf.columns:
        gdf["website_absent"] = pd.array([None] * len(gdf), dtype="string")
    todo = targets(gdf, source)
    if unconfirmed:
        todo = todo | unconfirmed_targets(gdf, source)
    today = time.strftime("%Y-%m-%d")
    tally: dict[str, int] = {}
    for v in json.loads(Path(results).read_text()):
        rows = gdf.index[todo & (gdf["name"] == v["name"])]
        verdict, url = v.get("verdict"), v.get("website")
        site = verdict in ("own", "group") and isinstance(url, str) and url.startswith("http") and host_of(url)
        key = "no row" if not len(rows) else verdict if site or verdict == "no_website" else "left open"
        tally[key] = tally.get(key, 0) + 1
        if dry_run or key in ("no row", "left open"):
            continue
        for i in rows:
            if site:
                impressum.keep_replaced(gdf, i)
                gdf.at[i, "website"] = url
                gdf.at[i, "website_host"] = host_of(url)
                gdf.at[i, "website_kind"] = "group" if verdict == "group" else "own"
                gdf.at[i, "website_source"] = "hand_check"
                gdf.at[i, "website_verified"] = HAND
                gdf.at[i, "website_relation"] = verdict
                gdf.at[i, "website_absent"] = pd.NA
            else:
                impressum.keep_replaced(gdf, i)
                keep_candidate(gdf, i)
                for col in ("website", "website_host", "website_kind", "website_source", "website_verified", "website_relation"):
                    gdf.at[i, col] = pd.NA
                gdf.at[i, "website_absent"] = HAND
            gdf.at[i, "website_verified_at"] = today
    print(f"[tophit] hand check applied, names by result {tally}")
    if not dry_run:
        for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
            print(f"[out] {p}")
    return gdf


def excerpt(text: str, words: list[str], limit: int = 1800) -> str:
    """The start of a page plus the passages around the given words, at most ``limit`` characters."""
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    out = text[:500]
    low = text.lower()
    for w in words:
        pos = low.find(w.lower(), 500) if len(w) >= 3 else -1
        if pos > 0 and len(out) < limit:
            out += "\n[…]\n" + text[max(500, pos - 250):pos + 350]
    return out[:limit]


def _accepted(rec: dict | None) -> bool:
    """A decision that names a website (a record with ``verdict`` None only carries a refused candidate)."""
    return bool(rec) and rec.get("verdict") is not None


def _case_pages(name: object, g: pd.DataFrame, cands: list[dict], traces: dict, pages: "Pages") -> list[dict]:
    """Page excerpts of one name's candidate domains for the case file."""
    first = g.iloc[0]
    words = distinctive(name) + [v for v in (first.get("address_city"), first.get("address_postcode")) if isinstance(v, str)]
    out = []
    for c in cands:
        pl = []
        for u in traces.get(name, {}).get(c["reg"], [])[:4]:
            got = pages.text.get(u)
            if got:
                pl.append({"url": u, "text": excerpt(got[1], words)})
        out.append({"domain": c["reg"], "best_rank": c["best_rank"], "pages": pl})
    return out


def load_progress(path: Path) -> tuple[dict[str, dict | None], dict[str, list]]:
    """Decisions and page excerpts of an interrupted deep / case-file run; a torn last line is ignored."""
    done: dict[str, dict | None] = {}
    case_pages: dict[str, list] = {}
    for line in path.read_text().split("\n"):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        done[rec["name"]] = rec.get("best")
        if rec.get("pages") is not None:
            case_pages[rec["name"]] = rec["pages"]
    return done, case_pages


def run(data_root: Path, scope: str, source: str = "abwaerme", workers: int = 8, dry_run: bool = False,
        review: Path | None = None, deep: bool = False, cases: Path | None = None,
        unconfirmed: bool = False) -> pd.DataFrame:
    """``unconfirmed``: treat the rows with a living but unconfirmed (or unchecked) site
    instead; the present site is the first candidate, only an imprint proof is written,
    everything else goes to the case file. ``deep``: pages the plain fetch cannot read go through the browser and the Internet
    Archive, and saved decisions are ignored. ``cases``: one JSON line per name that ends
    without an imprint-verified site — company, search results, page excerpts — as input
    for a judgement by a language model or a person."""
    import geopandas as gpd

    from .. import export
    gdf = gpd.read_parquet(paths.merged_parquet(data_root, scope, "4326"))
    impressum.ensure_columns(gdf)
    places = {p.replace(" ", "") for p in search.place_keys(gdf, data_root)}
    part = gdf["source"].astype("string").str.contains(source, regex=False).fillna(False).astype(bool)
    revised = revise(gdf, part, places)
    if revised:
        print(f"[tophit] earlier rows revised under the current rules: {revised}")
    need = unconfirmed_targets(gdf, source) if unconfirmed else targets(gdf, source)
    rows = gdf[need]
    answers = load_answers(data_root)
    sorted_q = sorted(answers)
    freq = domain_frequency(answers)
    print(f"[tophit] {scope}/{source}: {len(rows)} rows / {rows['name'].nunique()} names without a usable site; "
          f"{len(answers)} cached answers")
    jobs = []
    traces: dict[str, dict[str, list[str]]] = {}
    hits_of: dict[str, list[dict]] = {}
    for name, g in rows.groupby("name"):
        legal = [v for c in ("legal_name", "hr_name") if c in g.columns for v in g[c].dropna().unique()]
        res = answers_for([name, *legal], answers, sorted_q)
        cands = candidates(name, res, freq) if res else []
        if unconfirmed:
            site = g["website"].dropna().iloc[0]
            host = host_of(site)
            if host:
                reg = _registered(host)
                cands = [{"reg": reg, "hits": [(0, site, host)], "label": label_is_name(name, host), "title": False,
                          "best_rank": 0, "n_queries": 0}, *[c for c in cands if c["reg"] != reg][:2]]
        if cases is not None:
            seen_u, top = set(), []
            for q, hits in res.items():
                for h in sorted(hits, key=lambda h: int(h.get("rank") or 99))[:5]:
                    if h.get("url") not in seen_u:
                        seen_u.add(h.get("url"))
                        top.append({"rank": int(h.get("rank") or 99), "url": h.get("url"), "title": h.get("title"),
                                    "snippet": (h.get("content") or "")[:220]})
            hits_of[name] = sorted(top, key=lambda t: t["rank"])[:10]
        jobs.append((name, g, len(res), cands))
    if os.environ.get("GEOEXTRACT_TOPHIT_LIMIT"):          # trial on the first names only
        jobs = jobs[:int(os.environ["GEOEXTRACT_TOPHIT_LIMIT"])]
    print(f"[tophit] names with cached answers {sum(1 for j in jobs if j[2])}, with an own-looking site in the first {MAX_RANK} places "
          f"{sum(1 for j in jobs if j[3])}")
    pages = Pages(deep=deep)

    def one(job):
        name, g, n_res, cands = job
        plz = g["address_postcode"].dropna().iloc[0] if g["address_postcode"].notna().any() else None
        city = g["address_city"].dropna().iloc[0] if g["address_city"].notna().any() else None
        best, weak = None, None
        for c in cands:
            try:
                tr: list[str] = []
                traces.setdefault(name, {})[c["reg"]] = tr
                got = judge(name, plz, c, pages, city, tr)
            except Exception as exc:   # noqa: BLE001
                got = None
                print(f"[tophit] {name}: {type(exc).__name__} on {c['reg']}")
            if got is None:
                continue
            got.update(reg=c["reg"], best_rank=c["best_rank"], n_queries=c["n_queries"], label=c["label"])
            def order(g):
                return {"name+plz": 0, "name": 1}.get(g["verdict"], 2 if g["label"] else 3)
            raw = got["verdict"]
            got["verdict"] = settle(got["verdict"], c["reg"], c["label"], places, name, bool(got.get("imp_url")))
            if got["verdict"] is None:
                if raw == "site_mention" and weak is None:
                    weak = got["url"]          # a mention the rules refuse: kept as a candidate, not as the website
                continue
            if best is None or order(got) < order(best):
                best = got
            if best["verdict"] in ("name+plz", "name"):
                break
        pl = _case_pages(name, g, cands, traces, pages) if cases is not None else None
        return name, (best if best else ({"verdict": None, "candidate": weak} if weak else None)), pl

    # the judging is hours of page fetches: its decisions are kept on disk, a rerun within
    # DECISIONS_DAYS judges only the names not yet decided (a crash in the write step costs nothing)
    keep = data_root / "geoextract" / "web" / f"tophit_decisions_{scope}_{source}{'_unconfirmed' if unconfirmed else ''}.json"
    done: dict[str, dict | None] = {}
    case_pages: dict[str, list] = {}
    if not deep and cases is None and keep.exists() and time.time() - keep.stat().st_mtime < DECISIONS_DAYS * 86400:
        done = json.loads(keep.read_text())
        print(f"[tophit] {len(done)} decisions of an earlier run reused ({keep.name})")
    # a deep or case-file run cannot use those decisions (other page routes, page excerpts needed): it keeps its own
    # progress, one line per judged name with its page excerpts, and continues there after an interruption
    progress = keep.with_name(keep.stem + ("_deep" if deep else "") + ("_cases" if cases is not None else "") + ".progress.jsonl")
    resumable = deep or cases is not None
    if resumable and progress.exists() and time.time() - progress.stat().st_mtime < DECISIONS_DAYS * 86400:
        done, case_pages = load_progress(progress)
        print(f"[tophit] {len(done)} names of an interrupted run continued ({progress.name})")
    elif resumable and progress.exists():
        progress.unlink()
    todo = [j for j in jobs if j[3] and j[0] not in done]
    t0 = time.time()
    fh = open(progress, "a") if resumable else None
    try:
        with cf.ThreadPoolExecutor(workers) as pool:
            for k, (name, best, pl) in enumerate(pool.map(one, todo), start=1):
                done[name] = best
                if pl is not None:
                    case_pages[name] = pl
                if fh is not None:
                    fh.write(json.dumps({"name": name, "best": best, "pages": pl}, ensure_ascii=False) + "\n")
                    fh.flush()
                if k % 50 == 0:
                    print(f"[tophit] {k}/{len(todo)} names judged, {sum(1 for b in done.values() if _accepted(b))} accepted, "
                          f"{pages.n} pages ({time.time() - t0:.0f} s)")
                if k % 500 == 0:
                    keep.write_text(json.dumps(done, ensure_ascii=False))
    finally:
        if fh is not None:
            fh.close()
    if todo:
        keep.write_text(json.dumps(done, ensure_ascii=False))
    if "website_candidate" not in gdf.columns:
        gdf["website_candidate"] = pd.array([None] * len(gdf), dtype="string")
    today = time.strftime("%Y-%m-%d")
    tally: dict[str, int] = {}
    log = []
    for name, g, n_res, cands in jobs:
        best = done.get(name)
        weak = best.get("candidate") if best and not _accepted(best) else None
        best = best if _accepted(best) else None
        if best:
            best = dict(best, verdict=settle(best["verdict"], best["reg"], best["label"], places, name, bool(best.get("imp_url"))))
            if best["verdict"] is None:
                weak, best = best["url"], None
        if weak and not dry_run:          # a refused mention is kept for a check, never written as the website
            for i in g.index:
                if not isinstance(gdf.at[i, "website_candidate"], str):
                    gdf.at[i, "website_candidate"] = weak
        log.append({"name": name, "town": g["address_city"].dropna().iloc[0] if g["address_city"].notna().any() else None,
                    "rows": len(g), "cached_queries": n_res, "candidates": ", ".join(c["reg"] for c in cands),
                    "website": best["url"] if best else None, "verdict": best["verdict"] if best else None,
                    "evidence": best["evidence"] if best else None, "rank": best["best_rank"] if best else None,
                    "relation": ("own" if best["label"] or best["verdict"] in ("name", "name+plz") else "group") if best else None})
        if best is None:
            tally["nothing accepted"] = tally.get("nothing accepted", 0) + 1
            continue
        tally[best["verdict"]] = tally.get(best["verdict"], 0) + 1
        if dry_run or (unconfirmed and best["verdict"] not in ("name", "name+plz")):
            continue
        rel = log[-1]["relation"]
        for i in g.index:
            if not (isinstance(gdf.at[i, "website_source"], str) and gdf.at[i, "website_source"] == "search_hit"):
                # a rerun does not record its own earlier hit as replaced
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
    print(f"[tophit] names by result {tally}; pages fetched {pages.n}, read by route {pages.routes}")
    # option "no own website expected": the search answered for the name, but with directories and third parties only
    if "website_absent" not in gdf.columns:
        gdf["website_absent"] = pd.array([None] * len(gdf), dtype="string")
    n_abs = 0
    for name, g, n_res, cands in jobs:
        if n_res and not cands and not dry_run and not unconfirmed:
            for i in g.index:
                if pd.isna(gdf.at[i, "website"]) and not (isinstance(gdf.at[i, "website_absent"], str)
                                                         and gdf.at[i, "website_absent"] in (HAND, "presumed_private")):
                    gdf.at[i, "website_absent"] = ABSENT_DIRECTORIES
                    n_abs += 1
    gdf.loc[gdf["website"].notna() & gdf["website_absent"].notna(), "website_absent"] = pd.NA
    print(f"[tophit] rows marked website_absent = {ABSENT_DIRECTORIES}: {n_abs}")
    if cases is not None:
        n_case = 0
        with open(cases, "w") as fh:
            for name, g, n_res, cands in jobs:
                best = done.get(name) if _accepted(done.get(name)) else None
                if not cands or (best and best["verdict"] in ("name", "name+plz")):
                    continue
                first = g.iloc[0]
                cl = case_pages.get(name) or [{"domain": c["reg"], "best_rank": c["best_rank"], "pages": []} for c in cands]
                def val(c):
                    v = first.get(c)
                    return v if isinstance(v, str) else None
                fh.write(json.dumps({"name": name, "street": val("address_street"), "postcode": val("address_postcode"),
                                     "town": val("address_city"), "sites": len(g),
                                     "rule_result": {"website": best["url"], "verdict": best["verdict"]} if best else None,
                                     "search_results": hits_of.get(name, []), "candidates": cl}, ensure_ascii=False) + "\n")
                n_case += 1
        print(f"[tophit] {n_case} cases → {cases}")
    if review is not None:
        pd.DataFrame(log).to_csv(review, index=False)
        print(f"[tophit] review list → {review}")
    if not dry_run:
        for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
            print(f"[out] {p}")
    return gdf
