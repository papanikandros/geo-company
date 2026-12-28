"""Shared fetch helper (cached, 1 request per second per domain)."""
import csv
import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__import__("os").path.join(__import__("os").environ.get("GEOEXTRACT_DATA_DIR", "data"), "raw", "associations"))
UA = "Mozilla/5.0 (compatible; research-fetch/1.0)"
COLS = ["association", "member_name", "site_name", "street", "postcode", "town", "state",
        "country", "website", "category", "membership_type", "profile_url", "source_url",
        "extra"]
_last = {}
_session = requests.Session()
_session.headers["User-Agent"] = UA


def pages_dir(key):
    d = ROOT / key / "pages"
    d.mkdir(parents=True, exist_ok=True)
    return d


def slug(url, data=None):
    p = urlparse(url)
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", (p.netloc + p.path + ("_" + p.query if p.query else "")))[:120]
    h = hashlib.sha1((url + "|" + json.dumps(data, sort_keys=True) if data else url).encode()).hexdigest()[:10]
    return f"{s}__{h}"


def fetch(key, url, data=None, headers=None, ext="html", binary=False, method=None, json_body=None):
    """Return the page text (or bytes); read from the saved copy when present."""
    d = pages_dir(key)
    f = d / (slug(url, data or json_body) + "." + ext)
    if f.exists():
        return f.read_bytes() if binary else f.read_text(encoding="utf-8", errors="replace")
    host = urlparse(url).netloc
    err = None
    for attempt in range(3):
        wait = 1.05 - (time.time() - _last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _last[host] = time.time()
        try:
            if data is not None or json_body is not None or method == "POST":
                r = _session.post(url, data=data, json=json_body, headers=headers, timeout=30)
            else:
                r = _session.get(url, headers=headers, timeout=30)
            with open(d / "_log.tsv", "a", encoding="utf-8") as lg:
                lg.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{r.status_code}\t{len(r.content)}\t{url}\n")
            if r.status_code == 200:
                f.write_bytes(r.content)
                if binary:
                    return r.content
                return f.read_text(encoding="utf-8", errors="replace")
            err = f"HTTP {r.status_code}"
            if r.status_code in (403, 404, 401, 410):
                break
        except requests.RequestException as e:  # noqa: PERF203
            err = repr(e)
            with open(d / "_log.tsv", "a", encoding="utf-8") as lg:
                lg.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\tERR\t0\t{url}\t{err}\n")
        time.sleep(3)
    raise RuntimeError(f"fetch failed {url}: {err}")


def write(key, rows):
    out = ROOT / key / "members.csv"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            row = {c: "" for c in COLS}
            row.update(r)
            row["association"] = key
            ex = row.get("extra")
            if isinstance(ex, dict):
                ex = {k: v for k, v in ex.items() if v not in ("", None, [], {})}
                row["extra"] = json.dumps(ex, ensure_ascii=False) if ex else ""
            for c in COLS:
                if isinstance(row[c], str):
                    row[c] = re.sub(r"\s+", " ", row[c]).strip()
            w.writerow(row)
    n = len(rows)

    def cnt(c):
        return sum(1 for r in rows if (r.get(c) or "").strip())
    print(f"{key}: {n} rows; website {cnt('website')}, street {cnt('street')}, postcode {cnt('postcode')}, "
          f"town {cnt('town')}, category {cnt('category')}, site_name {cnt('site_name')}")
    lg = pages_dir(key) / "_log.tsv"
    if lg.exists():
        lines = lg.read_text(encoding="utf-8").splitlines()
        b = sum(int(x.split("\t")[2]) for x in lines)
        print(f"  requests {len(lines)}, {b / 1e6:.2f} MB")
    return out


def clean(s):
    return re.sub(r"\s+", " ", s or "").strip()


PLZ = re.compile(r"^(?:D[- ]?)?(\d{5})\s+(.+)$")


def split_plz(line):
    m = PLZ.match(clean(line))
    return (m.group(1), m.group(2)) if m else ("", "")
