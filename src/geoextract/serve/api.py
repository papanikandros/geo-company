"""S3 — the served API: FastAPI + DuckDB, read-only over one serve version (serve-plan.md §3).

``geoextract serve api --scope bremen --port 8791`` serves the map page, the version
directory (``/data/…``, Range requests for PMTiles) and:

GET  /v1/manifest, /v1/ui, /v1/summary, /v1/extracts
GET  /v1/companies?state=&district=&sector=&industrial=&bbox=minx,miny,maxx,maxy
                  &tier=flat|full&format=json|geojson|csv|parquet&limit=&offset=&count_only=
POST /v1/companies/query   body = GeoJSON Polygon / MultiPolygon / Feature (+ the same
                           query parameters) — draw-and-download
GET  /v1/companies/{id}    every public field + the nested raw record of every source
GET  /v1/search?q=&limit=  name search (prefix > substring, ≤ 50 hits)

Formats: ``json`` (records, nested sources as objects), ``geojson`` (points, tier-1
properties, ≤ SERVE_API_MAX_GEOJSON rows), ``csv`` (tier 1 flat; with ``tier=full`` the
nested source columns are JSON strings), ``parquet`` (typed, nested for ``tier=full``).
One csv / parquet download holds at most SERVE_API_MAX_EXPORT_ROWS rows (HTTP 413 above
that, with a pointer to the precomputed extracts); DuckDB is capped at
SERVE_API_MEMORY_LIMIT and overflows to SERVE_API_SCRATCH_DIR, where the export files are
written too.
Every response carries ``X-Query-Ms``. Polygon queries prefilter on the polygon's bbox in
SQL and finish with a vectorised point-in-polygon test (shapely) — no DuckDB spatial
extension needed. The DuckDB connection is shared behind a lock (uvicorn workers = 1).
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

import duckdb
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from starlette.middleware.cors import CORSMiddleware

from .. import config
from ..resolve import normalize_name
from . import auth
from .dev import WEB_DIR, _jsonable, latest_version
from .groups import GROUP_PROP, MULTI_GROUP

MAX_JSON = 50_000
DEFAULT_JSON = 1_000
FORMATS = ("json", "geojson", "csv", "parquet")
SOURCE_KEYS = list(config.SERVE_SOURCE_PREFIXES) + ["register", "wikidata"]   # nested columns of tier 2


class Store:
    def __init__(self, version_dir: Path):
        self.dir = version_dir
        self.lock = threading.Lock()
        self.con = duckdb.connect()
        # bounded memory + a writable, disk-backed overflow directory: without them a large
        # selection either got the process killed (DuckDB's default limit is 80 % of the
        # machine) or failed on the default overflow dir ".tmp" in a read-only container
        self.scratch = Path(config.SERVE_API_SCRATCH_DIR or Path(tempfile.gettempdir()) / "geoextract_api")
        self.scratch.mkdir(parents=True, exist_ok=True)
        for stale in self.scratch.glob("geoextract_*"):   # exports left behind by a crash
            stale.unlink(missing_ok=True)
        self.con.execute(f"SET memory_limit = '{config.SERVE_API_MEMORY_LIMIT}'")
        self.con.execute(f"SET temp_directory = '{self.scratch / 'duckdb'}'")
        self.manifest = json.loads((version_dir / "manifest.json").read_text(encoding="utf8"))
        self.ui = json.loads((version_dir / "ui.json").read_text(encoding="utf8"))
        self.sector_col = self.ui.get("sector_column", "business_type")
        # view names are prefixed: "full" is a reserved word in DuckDB (FULL JOIN)
        for name in ("flat", "full", "search"):
            p = version_dir / (f"companies_{name}.parquet" if name != "search" else "search.parquet")
            if p.exists():
                self.con.execute(f"CREATE VIEW t_{name} AS SELECT * FROM read_parquet('{p}')")
        if not (version_dir / "companies_full.parquet").exists():
            self.con.execute("CREATE VIEW t_full AS SELECT * FROM t_flat")
        self.cols = {t: [r[0] for r in self.con.execute(f"DESCRIBE t_{t}").fetchall()] for t in ("flat", "full")}
        self.nested = [c for c in self.cols["full"] if c in SOURCE_KEYS]
        # id → (state, district) in memory with an index: a single-company lookup then hits
        # only the row group(s) of that state/district instead of scanning the nested file
        # (4 M rows DE-wide ≈ 1 s per card without it)
        self.con.execute("CREATE TABLE t_ids AS SELECT id, state, district FROM t_flat")
        self.con.execute("CREATE INDEX t_ids_id ON t_ids(id)")
        props = version_dir / "props.parquet"
        self.has_props = props.exists()
        if self.has_props:   # display properties → toggle-aware selections (see display_sql)
            self.con.execute(f"CREATE TABLE t_props AS SELECT * FROM read_parquet('{props}')")
            self.con.execute("CREATE INDEX t_props_id ON t_props(id)")

    # --- filters -------------------------------------------------------------------------
    def display_sql(self, display: dict | None) -> tuple[str, list] | None:
        """The map's toggle model (identical semantics to the page and the canonical preview:
        OR across datasets, AND within a dataset) as a subquery over t_props.
        display = {"osm": {"on": bool, "cats": [...]}, "reg": {"ied"|"abwaerme"|"overture"|"mastr":
        {"on": bool, "matched": bool, "only": bool, "groups": [...] | null}}}
        groups null = no group restriction; [] = none enabled."""
        if not display or not self.has_props:
            return None
        parts, params = [], []
        osm = display.get("osm") or {}
        if osm.get("on") and osm.get("cats"):
            parts.append("(regexp_matches(src, '(^|\\+)osm(\\+|$)') AND coalesce(bt, '∅') IN "
                         + "(" + ", ".join("?" * len(osm["cats"])) + "))")
            params += list(osm["cats"])
        gprop = GROUP_PROP
        for ds, cfg in (display.get("reg") or {}).items():
            if ds not in gprop or not cfg or not cfg.get("on"):
                continue
            matched, only = cfg.get("matched", True), cfg.get("only", True)
            if not matched and not only:
                continue
            c = [f"regexp_matches(src, '(^|\\+){ds}(\\+|$)')"]
            if not matched:
                c.append("coalesce(sc, 1) <= 1")
            if not only:
                c.append("coalesce(sc, 1) > 1")
            groups = cfg.get("groups")
            if groups is not None:
                if not groups:
                    continue
                if ds in MULTI_GROUP:
                    c.append("(" + " OR ".join(f"contains(coalesce({MULTI_GROUP[ds]}, ''), ?)" for _ in groups) + ")")
                    params += [f"+{g}+" for g in groups]
                else:
                    default = "unmapped" if ds == "overture" else "∅"
                    c.append(f"coalesce({gprop[ds]}, '{default}') IN (" + ", ".join("?" * len(groups)) + ")")
                    params += list(groups)
            parts.append("(" + " AND ".join(c) + ")")
        hr = display.get("hr")           # register-matched companies: a dataset row of its own (OR)
        if isinstance(hr, list) and hr:
            parts.append("coalesce(hr, 'none') IN (" + ", ".join("?" * len(hr)) + ")")
            params += list(hr)
        wd = display.get("wd")           # wikidata-linked companies (any of the kinds): OR as well
        if isinstance(wd, list) and wd:
            parts.append("(" + " OR ".join("contains(coalesce(wd, ''), ?)" for _ in wd) + ")")
            params += [f"+{k}+" for k in wd]
        if not parts:
            return "FALSE", []
        expr = "(" + " OR ".join(parts) + ")"
        return expr, params

    def where(self, state=None, district=None, sector=None, industrial=None, bbox=None,
              ids=None, display=None, q=None) -> tuple[str, list]:
        clauses, params = [], []
        disp = self.display_sql(display)
        if disp is not None:
            clauses.append(f"id IN (SELECT id FROM t_props WHERE {disp[0]})"); params += disp[1]
        if q and q.strip():
            clauses.append("lower(name) LIKE '%' || ? || '%'"); params.append(q.strip().lower())
        if state:
            clauses.append("state = ?"); params.append(state)
        if district:
            col = "district_ags" if district.isdigit() else "district"
            clauses.append(f"{col} = ?"); params.append(district)
        if sector:
            clauses.append(f'"{self.sector_col}" = ?'); params.append(sector)
        if industrial is not None:
            clauses.append("coalesce(is_industrial, false) = ?"); params.append(bool(industrial))
        if bbox:
            clauses.append("longitude BETWEEN ? AND ? AND latitude BETWEEN ? AND ?")
            params += [bbox[0], bbox[2], bbox[1], bbox[3]]
        if ids is not None:
            # a join against the table of selected ids, which rows() / export() fill under
            # the lock (_load_ids). list_contains(?, id) walked the whole list for every row
            # (4 M rows × the selection size), and a list parameter has no known size, so
            # the planner put the wide company rows on the memory-hungry side of the join.
            clauses.append("id IN (SELECT id FROM t_sel)" if len(ids) else "FALSE")
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", params

    def _load_ids(self, ids) -> None:
        """Fill t_sel with a polygon selection's ids. Call with the lock held, right before
        the query whose WHERE refers to it (one selection at a time: the lock)."""
        if ids is not None and len(ids):
            self.con.execute("CREATE OR REPLACE TEMP TABLE t_sel AS SELECT unnest(?::VARCHAR[]) AS id", [list(ids)])

    def _drop_ids(self) -> None:
        """Release the selection table (a whole-country selection is 4 M ids). Lock held."""
        self.con.execute("DROP TABLE IF EXISTS t_sel")

    def count(self, where: str, params: list) -> int:
        with self.lock:
            return self.con.execute(f"SELECT count(*) FROM t_flat{where}", params).fetchone()[0]

    def select_list(self, tier: str, fields: list[str] | None) -> str:
        if not fields:
            return "*"
        bad = [f for f in fields if f not in self.cols[tier]]
        if bad:
            raise HTTPException(400, f"unknown fields {bad}")
        return ", ".join(f'"{f}"' for f in fields)

    def rows(self, tier: str, where: str, params: list, limit: int | None, offset: int,
             fields: list[str] | None = None, ids=None):
        sql = f"SELECT {self.select_list(tier, fields)} FROM t_{tier}{where} ORDER BY state NULLS LAST, district NULLS LAST, id"
        if limit is not None:
            sql += f" LIMIT {int(limit)} OFFSET {int(offset)}"
        with self.lock:
            self._load_ids(ids)
            try:
                cur = self.con.execute(sql, params)
                cols = [d[0] for d in cur.description]
                data = cur.fetchall()
            finally:
                self._drop_ids()
        return cols, data

    def export(self, tier: str, fmt: str, where: str, params: list, limit: int | None,
               offset: int, fields: list[str] | None = None, ids=None) -> Path:
        """COPY the selection to a temp file (csv / parquet); nested columns → JSON in csv."""
        cols = fields or self.cols[tier]
        self.select_list(tier, fields)   # validates
        if fmt == "csv":
            sel = ", ".join(f'to_json("{c}") AS "{c}"' if c in self.nested else f'"{c}"' for c in cols)
        else:
            sel = "*"
        # no ORDER BY: the served files are written in exactly this order (build.py: state,
        # district, id) and DuckDB keeps the file order (preserve_insertion_order), so the
        # rows stream straight to the export. Sorting 400 000 rows with their nested source
        # records needed more memory than the limit allows.
        sql = f"SELECT {sel} FROM t_{tier}{where}"
        if ids is not None:
            # the join against the selected ids does NOT keep the file order (measured:
            # every row out of place) — sort, or limit / offset pages would overlap
            sql += " ORDER BY state NULLS LAST, district NULLS LAST, id"
        if limit is not None:
            sql += f" LIMIT {int(limit)} OFFSET {int(offset)}"
        fd, tmp = tempfile.mkstemp(suffix=f".{fmt}", prefix="geoextract_", dir=self.scratch)
        os.close(fd)
        opts = "FORMAT CSV, HEADER" if fmt == "csv" else "FORMAT PARQUET, COMPRESSION ZSTD"
        try:
            with self.lock:
                self._load_ids(ids)
                try:
                    self.con.execute(f"COPY ({sql}) TO '{tmp}' ({opts})", params)
                finally:
                    self._drop_ids()
        except duckdb.Error as err:
            # out of memory / out of disk: a readable answer instead of a bare HTTP 500
            Path(tmp).unlink(missing_ok=True)
            print(f"[serve] export failed: {err}")
            raise HTTPException(503, "the export could not be produced on the server (out of memory or "
                                     "disk space) — narrow the selection or use the precomputed "
                                     "downloads (/v1/extracts)") from err
        return Path(tmp)

    def company(self, cid: str) -> dict | None:
        with self.lock:
            key = self.con.execute("SELECT state, district FROM t_ids WHERE id = ?", [cid]).fetchone()
            if key is None:
                return None
            st, di = key
            where = ("state = ?" if st is not None else "state IS NULL") + " AND " + \
                    ("district = ?" if di is not None else "district IS NULL") + " AND id = ?"
            params = [v for v in (st, di) if v is not None] + [cid]
            row = self.con.execute(f"SELECT * FROM t_full WHERE {where}", params).fetchone()
        return None if row is None else {c: _jsonable(v) for c, v in zip(self.cols["full"], row)}

    def search(self, q: str, limit: int, display: dict | None = None) -> list[dict]:
        key = normalize_name(q, strip_noise=True)
        raw = q.strip().lower()
        disp = self.display_sql(display)
        extra, extra_params = "", []
        if disp is not None:
            extra, extra_params = f" AND id IN (SELECT id FROM t_props WHERE {disp[0]})", disp[1]
        tbl = [c for c in ("business_type", "nace_section", "address_full", "grounds_area_m2", "source", "website")
               if c in self.cols["flat"]]
        with self.lock:
            rows = self.con.execute(
                "SELECT s.id, s.name, s.latitude, s.longitude, s.state, s.district"
                + "".join(f', f."{c}"' for c in tbl) +
                " FROM t_search s LEFT JOIN t_flat f ON f.id = s.id "
                "WHERE ((? <> '' AND s.name_key LIKE '%' || ? || '%') OR lower(s.name) LIKE '%' || ? || '%')"
                + extra.replace("id IN", "s.id IN") +
                " ORDER BY (lower(s.name) LIKE ? || '%') DESC, length(s.name) LIMIT ?",
                [key, key, raw] + extra_params + [raw, limit]).fetchall()
        keys = ["id", "name", "latitude", "longitude", "state", "district"] + tbl
        return [{k: _jsonable(v) for k, v in zip(keys, r)} for r in rows]

    def summary(self) -> dict:
        with self.lock:
            by_state = self.con.execute(
                "SELECT state, count(*) FROM t_flat WHERE state IS NOT NULL GROUP BY 1 ORDER BY 2 DESC").fetchall()
            by_sector = self.con.execute(
                f'SELECT "{self.sector_col}", count(*) FROM t_flat GROUP BY 1 ORDER BY 2 DESC').fetchall()
            totals = self.con.execute(
                "SELECT count(*), sum(CASE WHEN coalesce(is_industrial,false) THEN 1 ELSE 0 END), "
                "sum(CASE WHEN source_count >= 2 THEN 1 ELSE 0 END), "
                "sum(CASE WHEN website IS NOT NULL THEN 1 ELSE 0 END) FROM t_flat").fetchone()
        return {"version": self.manifest["version"], "companies": totals[0],
                "is_industrial": int(totals[1] or 0), "multi_source": int(totals[2] or 0),
                "with_website": int(totals[3] or 0),
                "by_state": {k: v for k, v in by_state},
                "by_sector": {str(k): v for k, v in by_sector}, "sector_column": self.sector_col}

    def ids_in_polygon(self, geom, where: str, params: list) -> list[str]:
        """bbox prefilter in SQL, then shapely contains_xy on the candidates."""
        import numpy as np
        from shapely import contains_xy

        minx, miny, maxx, maxy = geom.bounds
        w = (where + " AND " if where else " WHERE ") + \
            "longitude BETWEEN ? AND ? AND latitude BETWEEN ? AND ?"
        with self.lock:   # columns as arrays: a list of 4 M row tuples costs about 1 GB
            cand = self.con.execute(
                f"SELECT id, longitude, latitude FROM t_flat{w}", params + [minx, maxx, miny, maxy]).fetchnumpy()
        ids = np.asarray(cand["id"], dtype=object)
        if not len(ids):
            return []
        xs = np.ma.filled(np.ma.asarray(cand["longitude"], dtype=float), np.nan)
        ys = np.ma.filled(np.ma.asarray(cand["latitude"], dtype=float), np.nan)
        inside = contains_xy(geom, xs, ys)
        return ids[inside].tolist()


def _parse_bbox(text: str | None) -> list[float] | None:
    if not text:
        return None
    try:
        parts = [float(x) for x in text.split(",")]
    except ValueError as err:
        raise HTTPException(400, "bbox must be minx,miny,maxx,maxy") from err
    if len(parts) != 4 or parts[0] > parts[2] or parts[1] > parts[3]:
        raise HTTPException(400, "bbox must be minx,miny,maxx,maxy")
    return parts


def _geojson(cols: list[str], data: list[tuple]) -> dict:
    lon, lat = cols.index("longitude"), cols.index("latitude")
    feats = []
    for row in data:
        if row[lon] is None or row[lat] is None:
            continue
        props = {c: _jsonable(v) for c, v in zip(cols, row) if c not in ("longitude", "latitude") and v is not None}
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [row[lon], row[lat]]},
                      "properties": props})
    return {"type": "FeatureCollection", "features": feats}


# Content-Security-Policy of the map page: the browser loads scripts only from this server and the
# one library host, and connects only to this server and the base-map tiles. The table holds text
# from open data; should a value ever slip past the page's escaping, it still cannot load or run
# anything foreign. Styles keep 'unsafe-inline' (the cards use style attributes).
PAGE_CSP = "; ".join((
    "default-src 'self'",
    "script-src 'self' https://cdn.jsdelivr.net",
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net",
    "img-src 'self' data: blob: https://tile.openstreetmap.org",
    "connect-src 'self' https://tile.openstreetmap.org",
    "worker-src 'self' blob:",
    "child-src blob:",
    "font-src 'self' data:",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
))


def create_app(version_dir: Path) -> FastAPI:
    store = Store(version_dir)
    app = FastAPI(title="geoextract", version=store.manifest["version"],
                  description="Companies at geolocations in Germany — merged open data. "
                              + store.manifest["licence"]["note"])
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST"], allow_headers=["*"])
    app.state.store = store

    # --- single-password gate (serve/auth.py) -------------------------------------------
    # OFF when GEOEXTRACT_WEB_PASSWORD is unset (local dev). When set, every route needs a
    # session cookie (browser, via /login) or the password as a bearer token (scripts).
    OPEN_PATHS = ("/login", "/healthz")
    # a refusal must never be cached: the proxy asks /auth before serving the static data
    # and copies our answer to the browser, which would otherwise keep a 401 for a tile
    # as long as the data's own cache lifetime and show an empty map after the next login
    NO_STORE = {"Cache-Control": "no-store"}

    @app.middleware("http")
    async def gate(request: Request, call_next):
        if not auth.enabled() or request.url.path in OPEN_PATHS:
            return await call_next(request)
        if auth.valid_session(request.cookies.get(auth.COOKIE_NAME)):
            return await call_next(request)
        offered = auth.bearer_password(request.headers)
        if offered:
            ip = auth.client_ip(request.headers, request.client.host if request.client else "-")
            left = auth.lock_seconds_left(ip)
            if left:
                return JSONResponse({"detail": f"too many failed attempts, retry in {left}s"},
                                    status_code=429, headers={"Retry-After": str(left), **NO_STORE})
            if auth.check_password(offered, ip):
                return await call_next(request)
            return JSONResponse({"detail": "invalid password"}, status_code=401, headers=NO_STORE)
        # browsers get the form; programmatic clients get 401 with the how-to
        if "text/html" in request.headers.get("accept", ""):
            resp = RedirectResponse("/login", status_code=303)
            resp.headers["cache-control"] = "no-store"   # the class presets no-cache
            return resp
        return JSONResponse(
            {"detail": "authentication required: send 'Authorization: Bearer <password>'"},
            status_code=401, headers=NO_STORE)

    @app.get("/login", include_in_schema=False)
    def login_form():
        if not auth.enabled():
            return RedirectResponse("/", status_code=303)
        return HTMLResponse(auth.login_page())

    @app.post("/login", include_in_schema=False)
    async def login_submit(request: Request):
        if not auth.enabled():
            return RedirectResponse("/", status_code=303)
        ip = auth.client_ip(request.headers, request.client.host if request.client else "-")
        left = auth.lock_seconds_left(ip)
        if left:
            return HTMLResponse(auth.login_page(
                f"Zu viele Fehlversuche. Erneut möglich in {left} Sekunden."), status_code=429)
        # parse the urlencoded body with the stdlib: starlette's request.form() would
        # pull in python-multipart for one field
        fields = urllib.parse.parse_qs((await request.body()).decode("utf-8", "replace"))
        if not auth.check_password((fields.get("password") or [""])[0], ip):
            left = auth.lock_seconds_left(ip)
            msg = (f"Zu viele Fehlversuche. Erneut möglich in {left} Sekunden."
                   if left else "Falsches Passwort.")
            return HTMLResponse(auth.login_page(msg), status_code=401, headers=NO_STORE)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(auth.COOKIE_NAME, auth.make_session(), max_age=auth.SESSION_TTL,
                        httponly=True, samesite="lax",
                        secure=request.url.scheme == "https"
                        or request.headers.get("x-forwarded-proto") == "https")
        return resp

    @app.middleware("http")
    async def timing(request: Request, call_next):
        t0 = time.perf_counter()
        resp = await call_next(request)
        resp.headers["X-Query-Ms"] = f"{1000 * (time.perf_counter() - t0):.1f}"
        path = request.url.path
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        if path == "/":
            resp.headers.setdefault("Content-Security-Policy", PAGE_CSP)
        if resp.headers.get("Cache-Control") == "no-store":
            return resp          # a refusal of the login gate: never stored, whatever the path
        if path == "/" or path.startswith(("/static/", "/v1/")):
            # page, scripts and API answers must never be served stale from the browser cache
            # (a new index.html with a cached old app.js breaks the map silently)
            resp.headers["Cache-Control"] = "no-cache"
        elif path.startswith("/data/"):
            # tiles / extracts: immutable per version; private, so a shared cache never
            # hands a tile to someone without a session
            resp.headers["Cache-Control"] = "private, max-age=86400"
        return resp

    @app.get("/v1/manifest")
    def manifest():
        return store.manifest

    @app.get("/v1/ui")
    def ui():
        return store.ui

    @app.get("/v1/summary")
    def summary():
        return store.summary()

    @app.get("/v1/extracts")
    def extracts(request: Request):
        # behind the proxy the API itself is reached over plain http: take the scheme and
        # host the client used, or the links come out as http:// and answer with a redirect
        h = request.headers
        proto = (h.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
        host = (h.get("x-forwarded-host") or h.get("host") or request.url.netloc).split(",")[0].strip()
        base = f"{proto}://{host}/data/"
        out = []
        for f, meta in store.manifest["files"].items():
            if not f.startswith("extracts/"):
                continue
            _, area, name = f.split("/", 2)
            stem, tier = name.replace(".parquet", "").rsplit("_", 1)
            out.append({"area": area, "sector": stem, "tier": tier, "url": base + f,
                        "bytes": meta["bytes"], "sha256": meta["sha256"]})
        return out

    def _display(text: str | None) -> dict | None:
        if not text:
            return None
        try:
            d = json.loads(text)
        except json.JSONDecodeError as err:
            raise HTTPException(400, "display must be JSON") from err
        if not isinstance(d, dict):
            raise HTTPException(400, "display must be a JSON object")
        return d

    def _fields(text: str | None) -> list[str] | None:
        return [f.strip() for f in text.split(",") if f.strip()] if text else None

    def _selection(request: Request, state, district, sector, industrial, bbox, tier, fmt,
                   limit, offset, count_only, ids=None, display=None, q=None, fields=None):
        if fmt not in FORMATS:
            raise HTTPException(400, f"format must be one of {FORMATS}")
        if tier not in ("flat", "full"):
            raise HTTPException(400, "tier must be flat or full")
        where, params = store.where(state, district, sector, industrial, bbox, ids, display, q)
        if count_only:
            # a polygon selection arrives as the list of its ids, already filtered
            return {"count": len(ids) if ids is not None else store.count(where, params)}
        if fmt in ("json", "geojson"):
            lim = min(limit or DEFAULT_JSON, MAX_JSON)
            if fmt == "geojson":
                cols, data = store.rows("flat", where, params, lim, offset, ids=ids)
                return JSONResponse(_geojson(cols, data), media_type="application/geo+json")
            cols, data = store.rows(tier, where, params, lim, offset, fields, ids=ids)
            return JSONResponse([{c: _jsonable(v) for c, v in zip(cols, row)} for row in data])
        # csv / parquet are produced on the fly: bounded, the big cuts exist precomputed
        total = len(ids) if ids is not None else store.count(where, params)
        wanted = min(max(total - offset, 0), limit) if limit is not None else max(total - offset, 0)
        cap = config.SERVE_API_MAX_EXPORT_ROWS
        if wanted > cap:
            raise HTTPException(413, f"this selection has {wanted:,} companies; a download on the fly is "
                                     f"limited to {cap:,}. Narrow the selection, or take the precomputed "
                                     "files per state and sector (\"Downloads\" on the map, GET /v1/extracts), "
                                     "or page through it with limit= and offset=.")
        tmp = store.export(tier, fmt, where, params, limit, offset, fields, ids=ids)
        stamp = _dt.datetime.now(_dt.UTC).strftime("%Y%m%d-%H%M%S")
        fname = f"geoextract_{store.manifest['scope']}_{tier}_{stamp}.{fmt}"
        media = "text/csv" if fmt == "csv" else "application/vnd.apache.parquet"
        return FileResponse(tmp, media_type=media, filename=fname,
                            background=BackgroundTask(lambda: tmp.unlink(missing_ok=True)))

    @app.get("/v1/companies")
    def companies(request: Request, state: str | None = None, district: str | None = None,
                  sector: str | None = None, industrial: bool | None = None,
                  bbox: str | None = None, tier: str = "flat", format: str = "json",
                  limit: int | None = Query(None, ge=1), offset: int = Query(0, ge=0),
                  count_only: bool = False, display: str | None = None, q: str | None = None,
                  fields: str | None = None):
        return _selection(request, state, district, sector, industrial, _parse_bbox(bbox), tier,
                          format, limit, offset, count_only, display=_display(display), q=q,
                          fields=_fields(fields))

    @app.post("/v1/companies/query")
    async def companies_query(request: Request, state: str | None = None, district: str | None = None,
                              sector: str | None = None, industrial: bool | None = None,
                              tier: str = "flat", format: str = "json",
                              limit: int | None = Query(None, ge=1), offset: int = Query(0, ge=0),
                              count_only: bool = False, display: str | None = None,
                              fields: str | None = None):
        from shapely.geometry import shape

        body = await request.json()
        geom_json = body.get("geometry", body) if isinstance(body, dict) else None
        if not geom_json or geom_json.get("type") not in ("Polygon", "MultiPolygon"):
            raise HTTPException(400, "body must be a GeoJSON Polygon / MultiPolygon or a Feature with one")
        geom = shape(geom_json)
        disp = _display(display) or (body.get("display") if isinstance(body, dict) else None)
        where, params = store.where(state, district, sector, industrial, display=disp)
        ids = store.ids_in_polygon(geom, where, params)
        # the polygon's bounding box again as a plain filter: fewer rows reach the id join
        return _selection(request, state, district, sector, industrial, list(geom.bounds), tier, format, limit,
                          offset, count_only, ids=ids, display=disp, fields=_fields(fields))

    @app.get("/v1/companies/{cid:path}")
    def company(cid: str):
        rec = store.company(cid)
        if rec is None:
            raise HTTPException(404, "not found")
        return rec

    @app.get("/v1/search")
    def search(q: str = "", limit: int = Query(50, ge=1, le=500), display: str | None = None):
        return store.search(q, limit, _display(display)) if len(q.strip()) >= 2 else []

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        return Response("ok", media_type="text/plain")

    @app.get("/auth", include_in_schema=False)
    def auth_check():
        """Caddy asks here (forward_auth) before serving the static data under /data/*.
        The gate middleware has already accepted the cookie or the bearer token by the
        time this runs; without them it answered 401 / 303 itself."""
        return Response(status_code=204)

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    app.mount("/data", StaticFiles(directory=version_dir), name="data")
    return app


def main(data_root: Path, scope: str, version: str | None, port: int, host: str = "127.0.0.1") -> int:
    import uvicorn

    version_dir = (data_root / "serve" / scope / version) if version else latest_version(data_root, scope)
    app = create_app(version_dir)
    print(f"[serve] api on http://{host}:{port}/ (docs at /docs) — {version_dir}")
    uvicorn.run(app, host=host, port=port, log_level="warning")
    return 0
