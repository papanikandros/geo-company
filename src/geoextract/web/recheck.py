"""Stage 1b — second imprint pass for websites the first pass could not confirm (2026-12-03).

The first pass (``impressum.py``) leaves four kinds of unconfirmed rows that are mostly
its own weaknesses, not the websites':

* ``no_impressum`` — the home page was cut at 300 KB before its footer (lidl.de,
  siemens.com), or the link is built by a script. Here: a 2 MB home page, then the usual
  imprint paths, then the page as a real browser renders it.
* ``blocked`` — bot protection answered 401 / 403 / 429 / 503 to the plain fetch. Here: the
  page through the installed Chromium (headless). ``robots`` stays untouched: a site that
  asks not to be fetched is not fetched.
* ``plz`` / ``mismatch`` — the imprint was read, but the word-by-word comparison failed on
  spacing or a typo ("HIHHolzindustrie Hagenow" vs "HIH Holzindustrie Hagenow",
  "Wirtschaftsgesellschft"). Here: the WHOLE name key must appear in the imprint text,
  compared without spaces and with a small typo tolerance.
* ``blocked``, still refused after the browser (2026-12-11) — the Internet Archive's copy
  of the imprint page, not older than three years (``find_archived``; test on 40 such
  hosts: 16 had a copy, 10 named the company).
* ``redirect_offdomain`` — the domain forwards to another one whose imprint was read: the
  whole-name comparison may confirm it (a renamed company), nothing else is concluded.

What still does not name the company after that, on a living site with a readable imprint,
is the site of somebody else the company belongs to or is managed by: ``website_relation =
group`` (a project company on its developer's site, a holding next to the operating firm).
"""
from __future__ import annotations

import concurrent.futures as cf
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

import pandas as pd
import requests
from rapidfuzz import fuzz

from .. import paths
from ..resolve import normalize_name
from . import ccindex, impcache, impressum, safefetch, urlscreen
from .discover import _GENERIC, _registered, name_tokens
from .hygiene import host_of

RETRY_VERDICTS = ("no_impressum", "blocked", "plz", "mismatch")
SOFT_ONLY = ("redirect_offdomain",)   # the domain forwards elsewhere: only the whole-name comparison may confirm it
BIG_PAGE = 2_000_000
IMPRINT_PATHS = ["/impressum", "/impressum/", "/impressum.html", "/de/impressum", "/de/impressum/", "/imprint",
                 "/legal-notice", "/kontakt/impressum", "/service/impressum", "/unternehmen/impressum", "/legal/impressum"]
_IMPRINT_MARK = re.compile(r"angaben gem(?:ä|ae)(?:ß|ss)|handelsregister|registergericht|amtsgericht|vertretungsberechtigt|"
                           r"umsatzsteuer|ust-?id|\bHR[AB]\b|geschäftsführer", re.IGNORECASE)
SOFT_MIN_KEY = 8          # letters the compact name key needs for the whole-name comparison
FUZZY_MIN_KEY = 12        # … and for the typo-tolerant one
FUZZY_RATIO = 92.0
BROWSER = shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome")
BROWSER_TIMEOUT = 35
_NET_DOWN = (b"ERR_ADDRESS_UNREACHABLE", b"ERR_NETWORK_CHANGED", b"ERR_INTERNET_DISCONNECTED", b"ERR_NETWORK_ACCESS_DENIED")


def _words(text: object, digits: bool) -> list[str]:
    key = normalize_name(text, strip_noise=True)
    return [t for t in key.split() if (t.isdigit() and digits) or (len(t) >= 3 and t not in _GENERIC and not t.isdigit())]


def _compact_text(text: object) -> tuple[str, str]:
    """The imprint text as one string of the words a name key is made of (legal forms and
    filler words dropped the same way as in ``name_tokens``) — without and with numbers."""
    if not isinstance(text, str) or not text:
        return "", ""
    plain, numbered = [], []
    for line in text.splitlines():
        plain.extend(_words(line, False))
        numbered.extend(_words(line, True))
    return "".join(plain), "".join(numbered)


def soft_name(rec: dict, name: object, compact: tuple[str, str] | None = None) -> bool:
    """The company's whole name key stands in the imprint text — spacing ignored, and for
    longer names one or two wrong letters tolerated. Needs a name of ≥ 2 words or ≥ 12
    letters: one short word proves nothing. A name with a number in it ("Mando
    Solarkraftwerke Nr. 6", one of ninety on the developer's site) must stand there WITH
    its number, exactly — the typo tolerance would confirm every sibling."""
    toks = name_tokens(name)
    key = "".join(toks)
    if len(key) < SOFT_MIN_KEY or (len(toks) < 2 and len(key) < FUZZY_MIN_KEY):
        return False
    plain, numbered = compact if compact is not None else _compact_text(rec.get("text"))
    if not plain:
        return False
    with_no = _words(name, True)
    if any(t.isdigit() for t in with_no):
        return "".join(with_no) in numbered
    if key in plain:
        return True
    return len(key) >= FUZZY_MIN_KEY and fuzz.partial_ratio(key, plain) >= FUZZY_RATIO


# --- better finder ---------------------------------------------------------------------------

def _get(session: requests.Session, url: str, limit: int = BIG_PAGE, verify: bool = True) -> tuple[str, str, int] | None:
    try:
        r = session.get(url, timeout=12, stream=True, allow_redirects=True, headers={"User-Agent": impressum.USER_AGENT},
                        verify=verify)
        raw = safefetch.read_capped(r, limit, chunk=65_536)
        return r.url, impressum.decode(raw, r.encoding), r.status_code
    except requests.RequestException:
        return None


def _parked(host: str, final_url: str) -> dict:
    """Cache record of a host whose home page is a hoster's default page."""
    return {"host": host, "status": "parked", "final_host": host_of(final_url) or host, "imp_url": None, "tokens": [],
            "postcodes": [], "text": None}


def _is_imprint(text: str) -> bool:
    return len(text) > 200 and bool(_IMPRINT_MARK.search(text)) and bool(impressum.text_postcodes(text))


def _record(host: str, final_url: str, imprint_text: str, imprint_url: str, courts, cities) -> dict:
    final_host = host_of(final_url) or host
    redirected = _registered(final_host) != _registered(host)
    rec = {"host": host, "status": "ok_redirected" if redirected else "ok", "final_host": final_host, "imp_url": imprint_url,
           "text": imprint_text[:impressum.TEXT_CAP], "redirected": redirected}
    rec.update(impressum.extract(imprint_text, courts, host, cities))
    rec["tokens"], rec["postcodes"] = impressum.text_tokens(imprint_text), impressum.text_postcodes(imprint_text)
    return rec


def find_static(session: requests.Session, host: str, courts=None, cities=None) -> dict | None:
    """Imprint of ``host`` with the plain fetcher, looking harder: the whole home page (the
    footer of a large page lies beyond the first pass's 300 KB), then the usual paths."""
    home, verify = None, True
    for scheme, check in (("https", True), ("http", True), ("https", False)):   # last: certificate not checked
        got = _get(session, f"{scheme}://{host}/", verify=check)
        if got and got[2] < 400:
            home, verify = got, check
            break
    if home is None:
        return None
    final_url, html, _ = home
    if impressum.placeholder(impressum.page_text(html)):
        return _parked(host, final_url)
    base = f"{urlsplit(final_url).scheme}://{urlsplit(final_url).netloc}"
    urls = impressum.imprint_links(html, final_url)[:3]
    urls += [base + p for p in IMPRINT_PATHS if base + p not in urls]
    for k, url in enumerate(urls[:9]):
        if k:
            time.sleep(0.5)                  # at most two requests a second to one site
        got = _get(session, url, 600_000, verify)
        if not got or got[2] >= 400 or got[1].lstrip().startswith("%PDF"):
            continue
        if _registered(host_of(got[0]) or "") != _registered(host_of(final_url) or ""):
            continue
        text = impressum.page_text(got[1])
        if _is_imprint(text) and (urlsplit(got[0]).path.strip("/") or "impressum" in text.lower()[:3000]):
            return _record(host, final_url, text, got[0], courts, cities)
    return None


def render(url: str) -> str | None:
    """The page as the installed Chromium builds it (scripts run, no images); None on failure."""
    if not BROWSER:
        return None
    verdict = urlscreen.check(url)          # also keeps anything that is not an http(s) address away from the command line
    if not verdict:
        safefetch._refuse(url, verdict, "browser")
        return None
    gate = safefetch.browser_gate()          # every connection of the browser goes through the address guard
    for attempt in range(4):
        with tempfile.TemporaryDirectory(prefix="geoextract-chromium-", ignore_cleanup_errors=True) as prof:
            try:
                out = subprocess.run(
                    [BROWSER, "--headless=new", "--disable-gpu", "--dump-dom", "--virtual-time-budget=7000",
                     "--blink-settings=imagesEnabled=false", "--lang=de-DE", f"--user-data-dir={prof}", *gate.flags(),
                     "--", url],
                    capture_output=True, timeout=BROWSER_TIMEOUT, check=False)
            except subprocess.TimeoutExpired:
                return None                  # a slow page; a browser that cannot start raises (and is counted)
        if out.returncode != 0 and not out.stdout:
            raise RuntimeError(f"chromium exit {out.returncode}")
        html = out.stdout.decode("utf-8", errors="replace")
        if len(html) > 500:
            return html
        # OUR network, not the site: right after a burst of parallel fetches the browser gets
        # "address unreachable" for every site for a while (2026-12-03: 2 % instead of 50 %
        # of the refused sites resolved). Wait and try again; give up loudly, not silently.
        if not any(e in out.stderr for e in _NET_DOWN):
            return None
        time.sleep(10.0 * (attempt + 1))
    raise RuntimeError("browser: network unreachable")


def find_rendered(session: requests.Session, host: str, courts=None, cities=None) -> dict | None:
    """Imprint of ``host`` through the browser: rendered home page → its imprint link (or
    the usual path) → rendered imprint page. Respects robots.txt like the first pass."""
    if not impressum._robots_allows(session, host):
        return None
    base = f"https://{host}"
    html = render(base + "/")
    if not html:
        return None
    home_text = impressum.page_text(html)
    urls = impressum.imprint_links(html, base + "/")[:2] + [base + "/impressum"]
    for url in dict.fromkeys(urls):
        time.sleep(0.5)
        page = render(url)
        if not page:
            continue
        text = impressum.page_text(page)
        if _is_imprint(text):
            return _record(host, base + "/", text, url, courts, cities)
    if _is_imprint(home_text) and "impressum" in home_text.lower():
        return _record(host, base + "/", home_text, base + "/", courts, cities)
    return None


# --- archived copy ---------------------------------------------------------------------------

ARCHIVE_CDX = "https://web.archive.org/cdx/search/cdx"
ARCHIVE_MAX_AGE_DAYS = 1100       # an older imprint may name a former owner
ARCHIVE_UA = "geoextract-research/0.1 (imprint check)"
ARCHIVE_PACE_S = 4.0              # one index query per 4 s over all workers; 2 unpaced workers were refused after ≈ 70 hosts
ARCHIVE_TRIES = 3
ARCHIVE_REFUSED_WAIT = 90.0
_archive_lock = threading.Lock()
_archive_last = [0.0]


def _archive_pace() -> None:
    with _archive_lock:
        wait = _archive_last[0] + ARCHIVE_PACE_S - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _archive_last[0] = time.monotonic()


_ARCHIVE_PATH = re.compile(r"impress|imprint|legal-notice|anbieterkennzeichnung", re.IGNORECASE)


def archive_captures(rows: list[list[str]], today: str | None = None) -> list[tuple[str, str]]:
    """(timestamp, original url) of the imprint-like captures in a CDX answer, newest first,
    one per url, none older than ``ARCHIVE_MAX_AGE_DAYS``."""
    now = pd.Timestamp(today) if today else pd.Timestamp.now()
    best: dict[str, tuple[str, str]] = {}
    for row in rows:
        if len(row) < 2 or not row[0].isdigit():
            continue                              # the header line
        ts, url = row[0], row[1]
        path = urlsplit(url).path
        if not _ARCHIVE_PATH.search(path) or re.search(r"\.(pdf|jpe?g|png|css|js)$", path, re.IGNORECASE):
            continue
        try:
            age = (now - pd.Timestamp(ts[:8])).days
        except ValueError:
            continue
        if age > ARCHIVE_MAX_AGE_DAYS:
            continue
        key = path.rstrip("/").lower()
        if key not in best or ts > best[key][0]:
            best[key] = (ts, url)
    # the shortest path first ("/impressum" before "/en/service/imprint-archive")
    return sorted(best.values(), key=lambda c: len(urlsplit(c[1]).path))[:3]


def find_archived(session: requests.Session, host: str, courts=None, cities=None) -> dict | None:
    """Imprint of ``host`` from the Internet Archive's copy, for a site that refuses our fetch
    (bot protection) but let the archive in. The record's ``imp_url`` is the archive address,
    so the provenance shows that a copy was read, and of which day."""
    bare = host.removeprefix("www.")
    rows = None
    for attempt in range(ARCHIVE_TRIES):
        _archive_pace()
        try:
            r = session.get(ARCHIVE_CDX, params={"url": bare + "/*", "output": "json", "filter": ["statuscode:200", "mimetype:text/html"],
                                                 "collapse": "urlkey", "fl": "timestamp,original", "limit": "-400"},
                            headers={"User-Agent": ARCHIVE_UA}, timeout=45)
            if r.status_code == 200:
                rows = r.json() if r.text.strip() else []
                break
        except ValueError:
            rows = []
            break
        except requests.RequestException:
            pass
        time.sleep(ARCHIVE_REFUSED_WAIT)      # the archive refuses for about a minute after too many requests
    if rows is None:
        raise RuntimeError("archive refused")   # counted as an error by the pool, not as "no copy"
    for ts, url in archive_captures(rows):
        time.sleep(1.0)
        try:
            page = session.get(f"https://web.archive.org/web/{ts}id_/{url}", headers={"User-Agent": ARCHIVE_UA}, timeout=45)
        except requests.RequestException:
            continue
        if page.status_code != 200:
            continue
        text = impressum.page_text(page.text[:600_000])
        if _is_imprint(text):
            rec = _record(host, f"https://{host}/", text, f"https://web.archive.org/web/{ts}/{url}", courts, cities)
            rec["status"], rec["final_host"], rec["redirected"] = "ok", host, False
            return rec
    return None


# --- run -------------------------------------------------------------------------------------

REGISTER_RE = "mastr|abwaerme|ied|assoc|ets"       # a register dataset among the row's sources


def map_organisations(gdf: pd.DataFrame) -> pd.Series:
    """Rows of the map sources alone (OpenStreetMap, Overture) whose entity kind is organisation."""
    src = gdf["source"].astype("string").fillna("")
    kind = gdf["entity_kind"].astype("string") if "entity_kind" in gdf.columns else pd.Series("organisation", index=gdf.index)
    return (~src.str.contains(REGISTER_RE, regex=True)).astype(bool) & (kind == "organisation").fillna(False).astype(bool)


def _pool(fn, hosts: list[str], workers: int, tag: str, save=None, progress=None) -> dict[str, dict]:
    """``save(records)`` every 100 hosts and ``progress`` (the hosts tried): a restart continues, see `run`."""
    out: dict[str, dict] = {}
    t0, done, errors, fresh, tried = time.time(), 0, {}, [], []
    if progress is not None and progress.done:
        left = [h for h in hosts if f"{tag}:{h}" not in progress.done]
        print(f"[recheck:{tag}] continuing: {len(hosts) - len(left)} hosts tried by an earlier start are skipped")
        hosts = left
    with cf.ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        for host, rec, err in ex.map(fn, hosts):
            done += 1
            tried.append(f"{tag}:{host}")
            if rec is not None:
                out[host] = rec
                fresh.append(rec)
            if err:
                errors[err] = errors.get(err, 0) + 1
            if done % 100 == 0 or done == len(hosts):
                if save is not None and fresh:
                    save(fresh)
                    fresh = []
                if progress is not None:
                    progress.add(tried)
                    tried = []
                print(f"[recheck:{tag}] {done}/{len(hosts)} hosts, {len(out)} imprints found ({time.time() - t0:.0f} s)", flush=True)
    if errors:      # a failure of the tool itself must show — the first browser run failed silently
        print(f"[recheck:{tag}] errors: {dict(sorted(errors.items(), key=lambda kv: -kv[1])[:6])}")
    return out


def run(data_root: Path, scope: str, source: str | None = None, workers: int = 16, browser: bool = True,
        browser_workers: int = 6, fetch: bool = True, dry_run: bool = False, archive: bool = True, static: bool = True,
        group: bool = True, map_orgs: bool = False) -> pd.DataFrame:
    """``map_orgs``: only organisation rows of the map sources (see `map_organisations`).
    A long run can be stopped and started again: imprints found are saved to the cache every 100 hosts and
    the hosts tried are remembered in `web/progress_recheck_<scope>.txt` until the table is written.
    ``group=False``: a readable imprint that names another entity does NOT become a group site — the row keeps
    the verdict ``mismatch`` / ``plz``. For the map sources (OpenStreetMap, Overture), where the entity behind a
    trade name is often simply the operator and no group rule is decided yet."""
    import duckdb
    import geopandas as gpd

    from .. import export
    t0 = time.time()
    merged = paths.merged_parquet(data_root, scope, "4326")
    # The fetching comes BEFORE the table is loaded: a browser started from a process that
    # holds the 4 M-row table died at once (first run, 2026-12-03: 31 imprints on 2 157 hosts).
    verdicts = ", ".join(f"'{v}'" for v in RETRY_VERDICTS)
    like = f" AND source LIKE '%{source}%'" if source else ""
    if map_orgs:
        like += f" AND NOT regexp_matches(coalesce(source, ''), '{REGISTER_RE}') AND entity_kind = 'organisation'"
    pre = duckdb.connect().execute(
        f"""SELECT website_host, website_verified FROM read_parquet('{merged}') WHERE website IS NOT NULL
            AND website_host IS NOT NULL AND name IS NOT NULL AND website_verified IN ({verdicts}){like}""").fetchall()
    cache = impcache.read(data_root, hosts={h for h, _ in pre})      # only the records of this run's hosts
    courts, cities = impressum.known_courts(data_root), impressum.known_cities(data_root)
    if not dry_run:
        cache, fixed = impressum.repair_cache(cache, courts, cities)
        if fixed:
            impcache.upsert(data_root, cache[cache["host"].isin(fixed)])
            print(f"[recheck] {len(fixed)} cached imprint texts decoded again (UTF-8 read as Latin-1)")
    recs = {r["host"]: r for r in cache.to_dict("records")}
    hosts = sorted({h for h, _ in pre})
    status = {h: (recs.get(h) or {}).get("status") for h in hosts}
    no_page = [h for h in hosts if status[h] == "no_impressum"]
    blocked = [h for h in hosts if status[h] == "blocked"]
    counts: dict[str, int] = {}
    for _, v in pre:
        counts[v] = counts.get(v, 0) + 1
    print(f"[recheck] {scope}: {len(pre)} unconfirmed rows{' in source ' + source if source else ''} on {len(hosts)} hosts — "
          f"verdicts {counts}; to refetch: {len(no_page)} without an imprint page, {len(blocked)} that refused the "
          f"fetch; browser: {BROWSER if browser else 'off'}")
    if dry_run:
        return pd.DataFrame()
    new: dict[str, dict] = {}
    progress = impcache.Progress(data_root, f"recheck_{scope}")

    def save(found: list[dict]) -> None:
        today_ = time.strftime("%Y-%m-%d")
        for r in found:
            r["checked_at"] = today_
        impcache.upsert(data_root, found)

    if fetch:
        session = safefetch.session("recheck")

        def one_static(h):
            try:
                return h, find_static(session, h, courts, cities), None
            except Exception as exc:   # noqa: BLE001 — one bad host must not stop the pass
                return h, None, type(exc).__name__

        def one_browser(h):
            try:
                return h, find_rendered(session, h, courts, cities), None
            except Exception as exc:   # noqa: BLE001
                return h, None, type(exc).__name__

        if static:
            new.update(_pool(one_static, no_page, workers, "static", save, progress))
        if browser and BROWSER:
            todo = [h for h in no_page if h not in new] + blocked
            if static and no_page:
                time.sleep(60)               # let the network settle after the parallel plain fetches
            new.update(_pool(one_browser, todo, browser_workers, "browser", save, progress))
            if safefetch.GATE_ERRORS:        # the gate could not connect: our line, or the sites
                print(f"[recheck:browser] gate: {dict(sorted(safefetch.GATE_ERRORS.items(), key=lambda kv: -kv[1]))}")
        if archive:
            def one_archive(h):
                try:
                    return h, find_archived(session, h, courts, cities), None
                except Exception as exc:   # noqa: BLE001
                    return h, None, type(exc).__name__

            # only sites that answered us with a refusal: a site without an imprint today is
            # not confirmed by an old copy, and "robots" stays untouched
            new.update(_pool(one_archive, [h for h in blocked if h not in new], 2, "archive", save, progress))
        if new:
            today = time.strftime("%Y-%m-%d")
            for r in new.values():
                r["checked_at"] = today
            impcache.upsert(data_root, list(new.values()))
            recs.update(new)
    gdf = gpd.read_parquet(merged)
    impressum.ensure_columns(gdf)
    if "website_relation" not in gdf.columns:
        gdf["website_relation"] = pd.array([None] * len(gdf), dtype="string")
    need = (gdf["website"].notna() & gdf["website_host"].notna() & gdf["name"].notna()
            & gdf["website_verified"].isin(RETRY_VERDICTS + SOFT_ONLY))
    if source:
        need &= gdf["source"].astype("string").str.contains(source, regex=False).fillna(False)
    if map_orgs:
        need &= map_organisations(gdf)
    rows = gdf.index[need]
    today = time.strftime("%Y-%m-%d")
    compact: dict[str, str] = {}
    stats: dict[str, int] = {}
    for i in rows:
        host = gdf.at[i, "website_host"]
        rec = recs.get(host)
        if rec is not None and rec.get("status") == "parked" and gdf.at[i, "website_verified"] == "no_impressum":
            gdf.at[i, "website_verified"] = "parked"     # a hoster's default page: registered domain, no website
            gdf.at[i, "website_verified_at"] = today
            stats["no_impressum → parked"] = stats.get("no_impressum → parked", 0) + 1
            continue
        if rec is None or rec.get("status") not in impressum.OK_STATUS:
            continue
        name, old = gdf.at[i, "name"], gdf.at[i, "website_verified"]
        v = impressum.verdict(rec, name, gdf.at[i, "address_postcode"])
        if host not in compact:
            compact[host] = _compact_text(rec.get("text"))
        whole = soft_name(rec, name, compact[host])
        if whole and v not in ("name+plz", "name"):
            plz = gdf.at[i, "address_postcode"]
            plz_ok = isinstance(plz, str) and (plz == rec.get("imp_plz") or plz in set(impressum._as_list(rec.get("postcodes"))))
            v = "name+plz" if plz_ok else "name"
        given = gdf.at[i, "website_source"] in ("extract", "propagated", "wikidata") and gdf.at[i, "website_kind"] == "own"
        label = _registered(host.removeprefix("www.")).split(".")[0]
        if v == "name+plz" or (v == "name" and (whole or given or ccindex.accept(rec, v, name, label))):
            impressum.write_row(gdf, i, rec, v, today)
            stats[f"{old} → verified"] = stats.get(f"{old} → verified", 0) + 1
            continue
        if old in SOFT_ONLY:
            continue                         # a forward to somebody else's site: no group claim from that alone
        if v == "name":
            v = "mismatch"                   # shares words with the imprint's owner, but is not it
        gdf.at[i, "website_verified"] = v
        gdf.at[i, "website_verified_at"] = today
        if v in ("mismatch", "plz") and group:
            gdf.at[i, "website_relation"] = "group"
            stats[f"{old} → group"] = stats.get(f"{old} → group", 0) + 1
        else:
            stats[f"{old} → {v}"] = stats.get(f"{old} → {v}", 0) + 1
    print(f"[recheck] {dict(sorted(stats.items(), key=lambda kv: -kv[1]))} ({time.time() - t0:.0f} s)")
    for p in [*export.write_merged(gdf, data_root, scope), export.write_summary(gdf, data_root, scope, None, {})]:
        print(f"[out] {p}")
    progress.clear()                          # the results are in the table: the next run starts fresh
    return gdf


__all__ = ["find_rendered", "find_static", "map_organisations", "render", "run", "soft_name"]
