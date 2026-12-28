"""Shared cached fetch helper for vci / vdma / vda / spectaris."""
import csv
import json
import os
import time

import requests

BASE = __import__("os").path.join(__import__("os").environ.get("GEOEXTRACT_DATA_DIR", "data"), "raw", "associations")
UA = "Mozilla/5.0 (compatible; research-fetch/1.0)"
COLS = ["association", "member_name", "site_name", "street", "postcode", "town", "state",
        "country", "website", "category", "membership_type", "profile_url", "source_url",
        "extra"]

_session = requests.Session()
_session.headers["User-Agent"] = UA
_last = [0.0]


def pages_dir(key):
    d = os.path.join(BASE, key, "pages")
    os.makedirs(d, exist_ok=True)
    return d


def fetch(key, url, name, delay=1.1, method="GET", headers=None, data=None, json_body=None,
          params=None):
    """Return text of the page; read the saved copy when present. None on failure."""
    path = os.path.join(pages_dir(key), name)
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read()
    for attempt in range(3):
        wait = delay - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
        try:
            r = _session.request(method, url, headers=headers, data=data, json=json_body,
                                 params=params, timeout=30)
        except requests.RequestException as e:
            log(key, url, "ERR " + type(e).__name__, 0)
            continue
        log(key, url, r.status_code, len(r.content))
        if r.status_code == 200:
            r.encoding = r.encoding if r.encoding and r.encoding.lower() != "iso-8859-1" else (r.apparent_encoding or "utf-8")
            text = r.text
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return text
        if r.status_code in (403, 404, 401, 429):
            print("refused", r.status_code, url)
            return None
    return None


def log(key, url, status, size):
    with open(os.path.join(BASE, key, "fetch_log.tsv"), "a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%dT%H:%M:%S')}\t{status}\t{size}\t{url}\n")


def write_members(key, rows):
    path = os.path.join(BASE, key, "members.csv")
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        for r in rows:
            out = {c: (r.get(c) or "") for c in COLS}
            out["association"] = key
            if isinstance(out["extra"], dict):
                out["extra"] = json.dumps(out["extra"], ensure_ascii=False) if out["extra"] else ""
            w.writerow(out)
    print("wrote", len(rows), "rows to", path)
