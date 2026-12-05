# geoextract — companies at geolocations in Germany

`geoextract` builds one table of **existing companies at exact geolocations in Germany** from
open data, and serves it as an interactive map with a download API. Per company: name,
address and coordinates, website, company grounds surface (`grounds_area_m2`), the raw record
of every source that knows the company, and — Part C, in progress — the economic activity as
a WZ 2025 / NACE Rev. 2.1 code.

Sources merged today (4.14 M companies, 2026-09): OpenStreetMap, Overture Maps places, the
IED installation register (thru.de), the BfEE waste-heat platform (Plattform für Abwärme)
and the Marktstammdatenregister (MaStR). Register data (Handelsregister via OffeneRegister,
GLEIF) is loaded and will be joined next. The authoritative plan is `GEOEXTRACT_SPEC.md`;
working notes in `CLAUDE.md`.

## Quick start — use the served data

If somebody runs the server for you (see *Serving* below), you need nothing but a browser or
a parquet reader.

**Map:** open the site. Switch data layers on with the ⏻ buttons in the bottom toolbar, box-
or lasso-select companies, search by name, click a company for its card (all merged fields
plus the raw record of every source), download the listed rows as csv / parquet.

**Downloads:** ⇩ Downloads lists precomputed parquet extracts per state × sector. `flat` =
one row per company (the contract columns), `full` = the same plus one nested column per
source with that source's raw records. `sha256` per file is in `manifest.json`.

**API** (interactive docs at `/docs`). If the deployment has a password set (see *Login
gate*), a browser logs in once at `/login`; scripts send the password as a bearer token —
note that `pandas.read_parquet(url)` and R's `read_parquet(url)` cannot send headers, so
fetch to a file first (examples below).

```
GET  /v1/companies?state=Bremen&sector=industrial&format=parquet&tier=full
GET  /v1/companies?district=04011&industrial=true&format=geojson&limit=50000
GET  /v1/companies?bbox=8.7,53.0,8.9,53.2&fields=id,name,website&format=csv
POST /v1/companies/query          body: GeoJSON Polygon → same formats
GET  /v1/companies/{id}           every field + nested source records
GET  /v1/search?q=schwarzwaldmilch
GET  /v1/summary   /v1/extracts   /v1/manifest
```

Parameters: `state`, `district` (5-digit AGS or name), `sector` (business type today,
`nace_section` letter once Part C lands), `industrial=true`, `bbox=minx,miny,maxx,maxy`,
`tier=flat|full`, `format=json|geojson|csv|parquet`, `fields=` (column subset), `q=` (name
contains), `limit` / `offset`, `count_only=true`. JSON/GeoJSON answers are capped at 50 000
rows; one csv / parquet download holds at most 500 000 rows (`GEOEXTRACT_API_MAX_EXPORT_ROWS`).
A larger selection is answered with HTTP 413 and a message: take the precomputed state ×
sector files from `/v1/extracts`, or page through it with `limit` / `offset` (the row order
is fixed: state, district, id). The API's database memory is capped
(`GEOEXTRACT_API_MEMORY_LIMIT`, default 3GB; the German version needs about 1.5 GB at rest)
and overflows, like the export files, to `GEOEXTRACT_API_SCRATCH_DIR` — a disk volume in
the container, never its memory-backed `/tmp`.

Python:

```python
import io, os, pandas as pd, requests
url = "https://<host>/v1/companies?state=Bremen&industrial=true&format=parquet&tier=full"
hdr = {"Authorization": f"Bearer {os.environ['GEO_PW']}"}     # omit when no password is set
df = pd.read_parquet(io.BytesIO(requests.get(url, headers=hdr).content))
df["mastr"].dropna().iloc[0][0]["mastr_techs"]                # nested source columns are lists of dicts
```

DuckDB / SQL over a downloaded extract:

```sql
SELECT name, address_full, abwaerme[1].abw_heat_mwh_a AS heat_mwh
FROM 'bremen_is_industrial_full.parquet' WHERE abwaerme IS NOT NULL ORDER BY heat_mwh DESC;
```

R:

```r
library(arrow); library(httr)
r <- GET("https://<host>/v1/companies?state=Bremen&format=parquet",
         add_headers(Authorization = paste("Bearer", Sys.getenv("GEO_PW"))))
df <- read_parquet(rawConnection(content(r, "raw")))
```

## Data contract

`src/geoextract/schema.py` is the single source of truth (spec §3). Contract columns in
order: `id, name, business_type, business_subtype, address_street, address_housenumber,
address_postcode, address_city, address_full, state, district, district_ags, website, phone,
latitude, longitude, grounds_area_m2, grounds_area_source, legal_form, hr_registration,
hr_court, source, source_count, confidence_score, merged_at, nace_codes, nace_primary,
nace_section, nace_confidence, nace_method, nace_reasoning, wz_code, is_industrial`, then
the website-hygiene columns `website_kind, website_host, website_listing, website_source`
and `member_ids`. `website_relation` says whose site `website` is: `own`, or `group` — the
site of the parent or manager whose domain the company itself gives as contact (a wind
park company writing from its developer's address); `website_verified` holds the verdict
of the site's imprint (`name+plz`, `name` = it names the company). `email` is never published. Coordinates are WGS84 (EPSG:4326); areas are
computed in EPSG:25832. `business_type` is an OSM-style category (office | shop | craft |
industrial | amenity | man_made | power); `is_industrial` is the intrinsic industrial
signal (register-backed or industrial tags), not a NACE verdict.

## Running the pipeline yourself

Python ≥ 3.12, [uv](https://docs.astral.sh/uv/). The connection matters: the OSM extracts
alone are ~4 GB, MaStR 3 GB, Overture is read from S3 per state.

```bash
uv sync                                   # core
uv sync --extra serve                     # + FastAPI / uvicorn for the served map
uv run geoextract extract --states bremen # OSM + IED + Abwärme + Overture + MaStR → merged table
uv run geoextract extract --states all    # Germany (~2.5 min merge once the sources are cached)
uv run geoextract export --scope DE       # map parquet (EPSG:3857) + summary JSON
uv run geoextract register build          # bulk register files → data/geoextract/register/
uv run geoextract web hygiene --scope DE  # website normalisation (also runs inside extract)
uv run pytest tests/ -q
```

Outputs: `data/geoextract/companies_merged_{scope}_4326.parquet` (GeoParquet, the exchange
format), `_3857.parquet` (map file with `x`/`y`), `_summary.json`. Preview any parquet as a
static map: `uv run --extra viz python scripts/preview_layer.py <parquet>`.

Environment: `GEOEXTRACT_DATA_DIR` (data root, default `./data`), `LLM_BASE_URL` /
`LLM_MODEL` / `LLM_API_KEY` (Part C), `NOMINATIM_URL`. `data/` is never committed.

## Serving the map + API

The served version of a scope lives in `data/serve/<scope>/<version>/` (flat + full parquet,
`sites.parquet`, extracts, `companies.pmtiles`, `search.parquet`, `props.parquet`, `ui.json`,
`manifest.json`) with `data/serve/<scope>/current` pointing at the version to serve.

Local, no docker (needs [tippecanoe](https://github.com/felt/tippecanoe) for the tiles):

```bash
uv run geoextract serve build --scope bremen          # ~15 s for Bremen, tiles included
uv run geoextract serve api --scope bremen --port 8791
# → http://127.0.0.1:8791/  (map)   http://127.0.0.1:8791/docs  (API)
```

With docker — locally the API serves everything itself:

```bash
docker compose build                                  # serve-only image (≈ 220 MB of pulls)
uv run geoextract serve build --scope bremen          # tiles on the host (tippecanoe installed)
SCOPE=bremen docker compose up -d                     # http://127.0.0.1:8791/
```

### Login gate

One password per deployment, no username (`serve/auth.py`). Set `GEOEXTRACT_WEB_PASSWORD`
in `.env` where the API runs; unset means the gate is off, which is what you want on a
laptop. With it set, every route needs one of:

* the session cookie a browser gets by posting the password to `/login`, or
* the password as a bearer token, so scripts need no browser session:

```bash
curl -H "Authorization: Bearer $PW" "https://<host>/v1/companies?state=Bremen&format=parquet" -o bremen.parquet
```

```python
requests.get(url, headers={"Authorization": f"Bearer {pw}"})
```

Failed attempts are throttled per client address: five failures in five minutes lock that
address out for fifteen minutes, whether they came from the form or from a token. Set
`GEOEXTRACT_WEB_SECRET` (`openssl rand -hex 32`) so sessions survive a restart.

On a server the API runs behind the **shared Caddy stack** (`~/Workspace/server-proxy`,
deployed to `/opt/proxy`), which owns 80/443 for every app on the box, terminates TLS,
and serves `data/serve/<SCOPE>/current/` as static files
(PMTiles need HTTP Range) — but only after asking the API's `/auth` route
(`forward_auth`), so the static data is behind the same login gate as the map and the
interface. This compose file only runs the API; it joins the external docker network
`proxy` as `geo-api`.

```bash
# once, on the server: the builder needs tippecanoe compiled in
IMAGE_TARGET=full docker compose build                # ≈ 450 MB, ~10 min
# the image runs as uid 10001 (Dockerfile); a fresh checkout's data dir is root-owned,
# and the build dies on mkdir without this. serve_push.sh does it for you.
mkdir -p data/serve && sudo chown -R 10001:10001 data
IMAGE_TARGET=full SCOPE=bremen docker compose --profile build run --rm builder
IMAGE_TARGET=full SCOPE=bremen docker compose up -d
```

Ship a new data version to a server without moving tiles (they are built there):

```bash
scripts/serve_push.sh root@badserver1:/opt/geo-company bremen   # rsync inputs + remote build
```

The script uploads only the inputs of `serve build` for that scope, fixes the data-dir
ownership, runs the builder there, and flips the `current` symlink. Sizes: Bremen ≈ 395 MB,
DE ≈ 1.1 GB — dominated by the per-source parquets behind the merged table (OSM per state,
the other four sources DE-wide), which power the nested per-source detail of tier `full`
and `GET /v1/companies/{id}`. `PUSH_SOURCES=0` skips them: the build still succeeds and the
map still works, but that detail is missing. A multi-state scope needs its extra OSM states
named: `PUSH_OSM_STATES="bremen hamburg"`.

### Copy the served data to another machine

A machine with a fresh clone can serve exactly what a running server serves, without
re-running any pipeline stage and without any pipeline input. `geoextract serve pull`
downloads the server's current version (every file listed in its manifest, each checked
against its SHA-256 checksum) into `data/serve/<scope>/<version>/` and sets `current`:

```bash
git clone <repo> && cd geo-company && uv sync --extra serve
export GEO_PW='<the server password>'                  # GEOEXTRACT_WEB_PASSWORD of that server
uv run geoextract serve pull --url https://<host> --scope DE     # ≈ 9.7 GB for Germany
uv run --extra serve geoextract serve api --scope DE --port 8791 # → http://127.0.0.1:8791/
# or with docker:  docker compose build && SCOPE=DE docker compose up -d
```

Only someone who knows the server's password can do this. The command is resumable (run
it again after an interruption), sends the password only as a bearer token to that server,
never prints or stores it, and stops at the first refusal (wrong attempts lock the
address). Run again later, it transfers only the files that changed. The copy is the
public subset the server offers: it can be served and queried, but it does not contain the
working table (with `email`), the caches or the registers, so the pipeline cannot be
continued from it.

## Licences and attribution

The merged table is a **derivative database of OpenStreetMap** (ODbL): attribution is
required and the table is offered under ODbL. Overture Maps: CDLA-Permissive-2.0. thru.de,
BfEE, BNetzA, Destatis: DL-DE-BY-2.0. OffeneRegister.de / OpenCorporates: CC-BY 4.0. GLEIF:
CC0. The full attribution string is `config.ATTRIBUTION` and is embedded in every
`manifest.json`, on the map page and in the API description. Scraping for classification
respects robots.txt, 1 request/s per domain and business contact data only.
