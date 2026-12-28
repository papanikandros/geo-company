"""Shared polite page fetch with an on-disk page store (used by bdew/agfw/bsw/bvse/biogas)."""
import csv
import hashlib
import json
import re
import time
from pathlib import Path

import requests

ROOT = Path(__import__("os").path.join(__import__("os").environ.get("GEOEXTRACT_DATA_DIR", "data"), "raw", "associations"))
UA = "Mozilla/5.0 (compatible; research-fetch/1.0)"
COLUMNS = ["association", "member_name", "site_name", "street", "postcode", "town", "state",
           "country", "website", "category", "membership_type", "profile_url", "source_url",
           "extra"]


class Fetcher:
    def __init__(self, key, delay=1.0, max_requests=4000):
        self.key = key
        self.dir = ROOT / key
        self.pages = self.dir / "pages"
        self.pages.mkdir(parents=True, exist_ok=True)
        self.delay = delay
        self.max_requests = max_requests
        self.session = requests.Session()
        self.session.headers["User-Agent"] = UA
        self.session.headers["Accept-Language"] = "de,en;q=0.5"
        self.last = 0.0
        self.requests = 0
        self.bytes = 0
        self.failed = []
        self.logf = self.dir / "fetch_log.jsonl"

    def path_for(self, url, name=None):
        if name is None:
            slug = re.sub(r"[^A-Za-z0-9._-]+", "_", url.split("://", 1)[-1])[:120]
            name = slug + "_" + hashlib.sha1(url.encode()).hexdigest()[:8] + ".html"
        return self.pages / name

    def post(self, url, data, name):
        return self.get(url, name=name, _method="POST", data=data)

    def get(self, url, name=None, _method="GET", **kw):
        """Return page text; reads the saved copy when present. None on failure."""
        p = self.path_for(url, name)
        if p.exists() and p.stat().st_size > 0:
            return p.read_text(encoding="utf-8", errors="replace")
        miss = p.with_suffix(p.suffix + ".fail")
        if miss.exists():
            return None
        for attempt in range(3):
            if self.requests >= self.max_requests:
                raise SystemExit("volume guard: %d requests" % self.requests)
            wait = self.delay - (time.time() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.time()
            self.requests += 1
            status = None
            try:
                r = self.session.request(_method, url, timeout=30, **kw)
                status = r.status_code
                self.bytes += len(r.content)
                if status == 200 and r.content:
                    if r.encoding is None or r.encoding.lower() == "iso-8859-1":
                        r.encoding = r.apparent_encoding or "utf-8"
                    p.write_text(r.text, encoding="utf-8")
                    self._log(url, status, len(r.content))
                    return r.text
            except requests.RequestException as e:
                status = "error: %s" % type(e).__name__
            self._log(url, status, 0)
            if status in (403, 404, 410, 429):
                break
            time.sleep(3)
        self.failed.append((url, status))
        miss.write_text(str(status))
        return None

    def _log(self, url, status, n):
        with self.logf.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"url": url, "status": status, "bytes": n, "t": int(time.time())}) + "\n")

    def summary(self):
        tot_req = 0
        tot_bytes = 0
        if self.logf.exists():
            for line in self.logf.read_text(encoding="utf-8").splitlines():
                d = json.loads(line)
                tot_req += 1
                tot_bytes += d["bytes"]
        print("this run: %d requests, %.2f MB; all runs: %d requests, %.2f MB; failed now: %d"
              % (self.requests, self.bytes / 1e6, tot_req, tot_bytes / 1e6, len(self.failed)))
        for u, s in self.failed[:20]:
            print("  FAILED", s, u)


def clean(s):
    if s is None:
        return ""
    return re.sub(r"\s+", " ", str(s).replace("\xa0", " ")).strip()


def write_members(key, rows):
    out = ROOT / key / "members.csv"
    with out.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        for r in rows:
            row = {c: clean(r.get(c, "")) for c in COLUMNS}
            ex = r.get("extra") or {}
            if isinstance(ex, dict):
                ex = {k: v for k, v in ex.items() if v not in ("", None, [], {})}
                row["extra"] = json.dumps(ex, ensure_ascii=False, sort_keys=True) if ex else ""
            row["association"] = key
            w.writerow(row)
    n = len(rows)
    def cnt(c):
        return sum(1 for r in rows if clean(r.get(c, "")))
    print("%s: %d rows -> %s" % (key, n, out))
    print("  website %d, street %d, postcode %d, town %d, state %d, category %d, membership_type %d"
          % (cnt("website"), cnt("street"), cnt("postcode"), cnt("town"), cnt("state"),
             cnt("category"), cnt("membership_type")))
    import random
    rnd = random.Random(1)
    for r in rnd.sample(rows, min(3, n)):
        print("  SAMPLE", {c: clean(r.get(c, "")) if c != "extra" else r.get("extra") for c in COLUMNS if r.get(c)})
