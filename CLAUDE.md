# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this repo is

One installable Python package, **`geoextract`**, being built to spec from
**`GEOEXTRACT_SPEC.md` (v1.1, 2026-08-25)** — the single authoritative plan. Read it before
implementing anything; it contains the phase order (A0–A5, B1–B6, C1–C6, E1), the data
contract, source catalogue, gotchas, and a status block that must be updated on every phase
completion. The older `geo-company-extractor-plan.md` and
`company-classification-pipeline-plan.md` are **superseded** by the spec — consult them only
for background, never as instructions.

**The one and only goal (bottom-up):** gather as much information as possible about existing
companies at specific geolocations in Germany. Core fields: company name, address + exact
geolocation, website, company grounds surface (`grounds_area_m2`), NACE Rev. 2
classification. Anything further (legal form, HR number, financials) is an opportunistic
plus. **Out of scope:** size/financial enrichment, top-down allocation of regional
statistics, and the EnProGen export — that is the separate EnProGen project (top-down); the
two are independent for now and will be combined later. Do not re-add Part-D-style stages.

Pipeline: `geoextract extract` (OSM + register/POI adapters → canonical Company table via
entity resolution) → `geoextract classify` (websites/tags/registers → NACE codes written
back) → `geoextract export` (map parquet EPSG:3857 + summary JSON). Primary consumer: the
ensynergies Bokeh map, which reads `data/geoextract/companies_merged_*_3857.parquet`.

## Current code state (important — partially stale vs. spec)

The repo is **not** greenfield. It contains an earlier **OSM-only MVP** plus ensynergies
consumer files that predate the spec:

- `src/geoextract/` — pyrosm-based MVP (`models.py`, `config.py` + `config/default.yaml`,
  `download.py`, `extract_osm.py`, `area.py`, `export.py`, `cli.py`). It works but diverges
  from the spec; refactor it phase by phase rather than trusting it as the pattern:
  - **pyrosm → QuackOSM** everywhere (spec §4/A1; never Overpass for bulk). Modules must
    accept GeoDataFrames, not a live `pyrosm.OSM` object.
  - **`models.py` (per-row Pydantic) → `schema.py`** with `COMPANY_COLUMNS` +
    `conform()`/`validate_frame()` — frame-level validation (spec §3.4 forbids per-row).
  - **YAML config → plain-Python `config.py` constants** (no YAML).
  - **Metric CRS is EPSG:25832**, not the MVP's 32632. Export naming/layout follows spec §1
    (`data/geoextract/companies_merged_{scope}_{4326|3857}.parquet`), not
    `output/{scope}_companies_{date}.*`. OSM ids are `osm_way/123`, not `osm_w123`.
  - Best-preserved pieces: `area.py` logic (own polygon → smallest containing landuse zone,
    `representative_point()`), the `_3857` + `x`/`y` export pattern, tag-mapping heuristics.
- `scripts/` — ensynergies data-cache builders (map-consumer side, not part of the package).
  `build_ied_cache.py` / `build_abwarme_cache.py` are good seeds for the B1/B2 adapters.
  `build_companies_cache.py` is Overpass-based and broken here (imports a missing
  `src.overpass`) — retired, replaced by the geoextract pipeline.
- `app_bokeh_companies.py` — the map consumer (reference only; lives in ensynergies).
- `main.py` — leftover uv stub, delete when convenient.

## Environment & commands

Uses `uv` with Python 3.13 (pinned in `.python-version`); spec requires ≥ 3.12.

```bash
uv sync                      # install dependencies from pyproject.toml
uv add <package>             # add a dependency (updates pyproject.toml + lockfile)
uv run geoextract --help     # the CLI (entry point geoextract = geoextract.cli:main)
uv run <cmd>                 # run any command inside the project venv

uv run pytest tests/ -v                        # run tests (once tests exist)
uv run pytest tests/test_x.py::test_name -v    # run a single test
```

Env vars (never commit values; see spec §9): `GEOEXTRACT_DATA_DIR`, `LLM_BASE_URL` /
`LLM_MODEL` / `LLM_API_KEY` (OpenAI-compatible; Blablador first), `NOMINATIM_URL`.

## Recreate the served data on another machine (no pipeline re-run)

The served version on badserver1 is self-contained: `data/serve/DE/<version>/` (≈ 9.7 GB:
public flat + full tables, per-state extracts, map tiles, search index, manifest with a
SHA-256 checksum per file) is everything the map and the API (application programming
interface) need. `geoextract serve pull` (`serve/pull.py`, 2026-12-05) copies it over
HTTPS from the running server; nothing of extract / web / register / serve build is run.

```bash
git clone <repo> && cd geo-company
uv sync --extra serve
export GEO_PW='…'            # the server's GEOEXTRACT_WEB_PASSWORD — the user types it, never Claude
uv run geoextract serve pull --url https://companies.bestdomaininthesolarsystem.com --scope DE
uv run --extra serve geoextract serve api --scope DE --port 8791      # http://127.0.0.1:8791/
# or: docker compose build && SCOPE=DE docker compose up -d
```

- Access: only with the server password, sent as a bearer token; without it the server
  answers 401. The command stops at the first refusal — five wrong attempts lock the
  address for 15 minutes. The password is never printed, logged or written to disk; do not
  put it on the command line (shell history) — `export` it or use a script file.
- Resumable and verified: run the same command again after an interruption; a file counts
  only when its size and checksum match the manifest, and the version becomes `current`
  only when all files are there. A later run moves only the files that changed (unchanged
  ones are hard-linked from the local version; the previous one is kept as `<version>.old`).
- To serve the copy behind a password on the new machine, set `GEOEXTRACT_WEB_PASSWORD`
  and `GEOEXTRACT_WEB_SECRET` in its `.env` (see README "Login gate"); unset = open.
- Limits: the copy is the PUBLIC subset (no `email`, no internal working columns). The
  working table `data/geoextract/companies_merged_DE_*.parquet`, the imprint / search
  caches and the registers exist only on the build machine — the pipeline cannot be
  continued from a pulled copy. Backing those up is a separate, still undefined step.
- The other direction (build machine → server) stays `scripts/serve_push.sh` with
  `PUSH_BUILT=1`, then `docker compose restart api` on the server.

## Non-negotiable working rules (from the spec)

- The **data contract (spec §3) is the interface** — additive changes only, never rename
  contract columns. Extra debug columns go after the contract columns.
- Every stage is **idempotent, cached, resumable**; every derived value carries provenance
  (`*_source` / `*_method`); estimates are labeled as estimates.
- **Validate on Bremen first**, then scale to all 16 states.
- **Verify visually after every stage**: `scripts/preview_layer.py <parquet>` renders a
  static HTML map into `data/previews/` (build it early; no Bokeh app needed).
- CRS regime (spec §2): store/exchange in EPSG:4326, compute areas/distances in EPSG:25832,
  export the map file in EPSG:3857 with scalar `x`/`y`. Sanity bounds: lat 45–56, lon 4–17;
  grounds area in (0, 5·10⁷ m²] — fail loudly outside.
- One git commit per completed phase (`phase(A1): osm extraction (bremen validated)`) and
  update the spec's status block in the same commit.
- Read spec **§10 Gotchas** before touching OSM/pandas/geocoding code (QuackOSM returns
  OGC:CRS84; pandas ≥ 3 string dtype; `representative_point()` not centroid; …).
- `data/` and `output/` are gitignored — never commit data.

## Data licensing

Outputs carry attribution obligations: OpenStreetMap is ODbL (**attribution required; the
merged table is an ODbL derivative database**), Overture CDLA-P-2.0, Foursquare OS Places
Apache-2.0, German agency data (BfEE/BNetzA/Destatis/thru.de) DL-DE-BY-2.0.
Handelsregister ≤ 60 req/h; public Nominatim 1 req/s with User-Agent + caching. Scraping for
classification: respect robots.txt, 1 req/s per domain, max home + 5 internal pages,
business emails only (GDPR).

## Golden working rules (user-imposed — NEVER violate)

1. **Never run `git commit`** — the user makes every commit; Claude may stage and prepare
   messages (`.commit-messages/`) only.
2. **Never implement anything without the user's explicit go** — plan/propose first.
3. **Never start any download on your own initiative** — retries/resumes/recovery included.
   The connection is METERED (~25 GB/month); state the expected volume and ask first.
   Beware library auto-downloads: open-mastr re-downloads AND DELETES its cache dir
   (`~/.open-MaStR/data/xml_download/`) when its date-derived zip name is missing — always
   pin `date=` and keep a `.bak` of the export outside that dir.
4. Spell out every abbreviation on first use.

## Status snapshot (2026-09-04 — details in Claude's project memory)

- **Website push 2026-12-03 (stages 3e + 3f + Serper; DE table, served on badserver1):**
  new contract column `website_relation` (`own` | `group` = site of the parent / manager;
  NULL = unknown) and `website_kind = group`.
  - Stage 3e `geoextract web contact` (`web/contact.py`): website from the company's own
    contact data — e-mail domain (learned + static mail-provider exclusion, installer /
    adviser filter), phone → unique host, exact name = legal name of exactly one cached
    imprint (one-word names need the imprint's town). DE `--all`: 62 389 hosts fetched in
    1.8 h; written e-mail own 20 892 / group 12 145, phone 5 335, imprint name 3 356.
    Hand check (100 per route): e-mail ≈ 96–97 % right site, phone ≈ 99 %.
  - Stage 3f `geoextract web siblings --source abwaerme` (`web/siblings.py`, no network):
    `same_name` (identical name, donors agree on one domain) 357 rows; `group_name` (name
    starts with a brand word whose rows agree on the domain that IS that word: Kaufland
    528 sites, Handelshof, Edeka, Iqony, Xella …) 604 rows. Only run for PfA so far.
  - Search: the free engines behind SearXNG now block badserver1 as well (half of the
    answers failed within an hour; container `geo-searxng` there, tunnel on port 8889).
    **Serper** (serper.dev, paid Google results, key `SERPER_API_KEY` in `.env`) is wired
    into `web/search.py`: `GEOEXTRACT_SEARCH_BACKEND=serper`, own cache
    `web/search_cache_serper.parquet`, one query per company
    (`GEOEXTRACT_SEARCH_MAX_QUERIES`), per-run limit `GEOEXTRACT_SERPER_BUDGET` (1 000).
    Trial on 60 known sites: right site first 52 (SearXNG 52), 1.5 s per query, no
    failures; the September ranker works unchanged on its results. Second acceptance tier
    in `search.run`: confident ranker + host label starting with one of the first two name
    words → `own`, or `group` when the imprint names another entity. 877 of the 2 500 free
    queries used; the 50-dollar pack (50 000 queries) would cover the ≈ 15 000 MaStR
    operators still without a site (expected hit rate about a third).
  - Numbers: MaStR rows with website 40 937 → **54 865 of 89 234** (61.5 %); with WZ code
    and website 34 108 → **45 453 of 72 234** (own confirmed 31 689, group 9 021);
    operators with WZ + website 21 171 → 28 422 of 46 752. Whole table 2 518 040 →
    2 559 849 websites; industrial rows 129 063 → 145 211. PfA: see item 6d.
  - **"Website" means imprint-VERIFIED (user, 2026-12-03):** `website_verified` in
    (`name+plz`, `name`). By that measure, after `geoextract web contact --shared --source
    mastr` (imprint check for the rows on shared hosts, `website_kind = chain`, which the
    imprint stage skips: 9 783 rows / 895 hosts → 2 125 verified, 1 689 group) and a second
    Serper query for PfA (419 queries, 56 sites): MaStR rows with WZ code 72 234 →
    **verified 23 565 (32.6 %)**, was 18 964 in the morning; group site 9 764; fetched but
    not confirmed 5 893; dead / other company 6 233; no website 26 778. Operators with WZ
    code 46 752 → verified 15 728 (33.6 %). PfA companies 3 745 → verified 2 145 (57.3 %),
    group 290, none 376. Always headline the verified number; list the rest separately.
  - **Stage 1b `geoextract web recheck` (`web/recheck.py`, second imprint pass,
    2026-12-03/04):** for rows whose site was fetched but not confirmed (`no_impressum`,
    `blocked`, `plz`, `mismatch`). (1) plain re-fetch with a 2 MB page limit and the usual
    imprint paths; (2) headless Chromium (`/usr/bin/chromium --dump-dom`) for sites that
    refused the plain fetch or build their page with JavaScript, robots.txt still
    respected; (3) tolerant name rule `soft_name`: the whole name must stand in the imprint
    text, spacing ignored, small typos allowed for long names, numbered project companies
    must match with their number. A readable imprint that names another entity →
    `website_relation = group`. Trap: right after a parallel plain-fetch burst Chromium
    gets `ERR_ADDRESS_UNREACHABLE` for minutes — `render()` retries with waits, 60 s pause
    between the stages, 8 plain workers (the browser stage found 40 imprints before the
    fix, 666 after, on ≈ 2 100 hosts; 2.3 h for MaStR, 13 min for PfA). Then `web contact
    --shared --source abwaerme` (292 rows → 94 verified).
    **Numbers 2026-12-04 (verified = imprint names the company):** MaStR 89 234 rows /
    58 477 distinct names → verified 32 129 rows / 21 143 names; with WZ code 72 234 rows
    / 46 816 names → **verified 26 435 rows (36.6 %) / 17 162 names**; rows with WZ: group
    site 13 372, not confirmed 2 479, dead / other company 3 169, no website 26 778.
    PfA 5 928 sites / 3 766 names → **verified 3 282 sites / 2 383 names (63.3 %)**, group
    528 names, not confirmed 226, dead / other 245, no website 377. PfA has no industry
    code of its own: only the 1 030 sites / 904 names merged with a MaStR entry carry
    `mastr_wz_code` (verified + WZ: 723 sites / 645 names). Hand sample of 40 newly
    verified rows: ≈ 38 right.
  - **Search round 2026-12-05.** Guard in `search.run`: a search result equal to the
    existing host changes nothing, and a living but unconfirmed site (`blocked`, `robots`,
    `no_impressum`, `plz`) is only replaced by a strictly imprint-verified one.
    (1) PfA re-search with Serper for the names with a dead / unconfirmed / no site:
    501 queries, 64 sites written (50 own, 14 group); ≈ 1 797 of the 2 500 free queries
    used. (2) The server's SearXNG answers again after switching on google (plus the
    engines that are off by default) in `/opt/geo-searxng/settings.yml` (backup
    `settings.yml.bak-2026-12-05`; the repository's `searxng/settings.yml` still has the
    old engine list — the folder belongs to the container user and needs `sudo chown`): use
    `GEOEXTRACT_SEARX_ENGINES=google,yandex,seznam`, tunnel on port 8889. Trial on 300
    MaStR companies: 17 % of the queries failed, 42 sites, ≈ 37 right. Full run on the
    11 720 MaStR names without any website that are not energy project companies (name
    pattern: energy word + legal form): 5.6 h, 10 956 new queries of which **5 017 failed
    (46 %)** — failed queries are not cached, a second run retries exactly those;
    1 247 sites written: 846 verified own, 180 own unconfirmed, 170 group, 51 unknown.
    Hand sample of 60: ≈ 48 right; verified ones ≈ 87 % (misses: short or generic names
    such as "Refa GmbH" → refa.de, "Biogasanlage Aerzen" → aerzen.com, foreign `.at` /
    `.cz` namesakes), `group` by imprint mismatch is weak (4 of 11 wrong).
    **Numbers 2026-12-05:** MaStR 58 477 names → **verified 22 031 (37.7 %)**, group
    10 204, not confirmed 1 980, dead / other 1 848, no website 22 412; rows verified
    33 017; with WZ code: verified 27 081 rows / 17 809 names. PfA 3 766 names →
    **verified 2 416 (64.2 %)**, group 542, not confirmed 231, dead / other 193, no
    website 377; verified + WZ 730 sites / 652 names. Not yet pushed to badserver1.
    Backup before the round: `companies_merged_DE_*.pre_research.parquet`.
  - **Stage 3g `geoextract web hunt` (`web/hunt.py`, 2026-12-05/06):** targeted hunt for
    the rows of `--sources` (default `mastr,abwaerme`; MaStR only with a WZ code unless
    `--all-mastr`) that have no imprint-verified site. Nothing is reset, a rerun continues.
    Routes: `revive` (hosts cached as `dead` fetched again, also with / without `www.`:
    1 515 of 2 593 answered — the big parallel imprint run had marked living sites dead;
    1 022 rows verified at once), `email` (the e-mail domain again; a manager's domain used
    by ≥ 3 companies → group), `imprint_text` (cached imprints whose text holds the whole
    name), `guess` (wider domain guessing: both umlaut spellings, six endings, register
    name, first word + town; 259 000 DNS lookups → 9 548 new hosts). Hand checks (16 per
    route) forced three tightenings: a name-only match on a host WE found needs
    `strength()` (imprint legal name = company with a compatible legal form, or the town
    in the imprint, or the name with its legal form and no other entity); name + postcode
    on a foreign site is only a mention, not the company's site (`_pick_text`); a living
    present site is kept unless the new one is the company by legal name + postcode.
    After that: revived ≈ 16/16 right, e-mail ≈ 15/16, guess ≈ 14/16.
    Also: `web siblings --source mastr,abwaerme` (comma list; new `GROUP_BRAND_SHARE` 0.5
    keeps surnames like "Fischer …" → fischer.de out): 1 300 same-name copies, 1 041 group
    sites. `GEOEXTRACT_SEARCH_CACHED_ONLY=1` lets `web search run` apply the cache without
    asking anything (the long cache fill runs as `--dry-run` beside it; two writing stages
    at once overwrite each other). Search acceptance: foreign endings (`.at`, `.ch` …) only
    with name + postcode; `group` by imprint mismatch only when the host label is the
    name's lead word (`search.group_label`). Google blocks badserver1 again since the
    night of 2026-12-06 (CAPTCHA); Yandex + Seznam answer there and from this machine, at
    ≈ 200 queries/h. `web recheck` for both datasets afterwards: 285 + 42 rows verified.
    **Numbers 2026-12-06:** MaStR 58 477 names → **verified 23 109 (39.5 %)**, group
    11 972, not confirmed 2 472, dead / other 1 328, no website 19 582; rows verified
    36 188; with WZ code 46 816 names → **verified 18 855 (40.3 %)** / 30 025 of 72 234
    rows (41.6 %), group 10 164, not confirmed 2 152, dead / other 1 003, none 14 634.
    PfA 3 766 names → **verified 2 533 (67.3 %)**, group 565, not confirmed 201, dead /
    other 121, no website 340; verified + WZ 782 sites / 684 names. Not yet pushed to
    badserver1. Backup before the round: `companies_merged_DE_*.pre_iter.parquet`.
    **Later the same day** (Google answered on the server again; cache fill of 19 106
    names finished, ≈ a third of the queries failed; cached-only apply wrote 669 sites:
    560 own, 79 group; then `web recheck`): MaStR with WZ code → **verified 19 096 names
    (40.8 %)** / 30 267 rows, group 10 250, not confirmed 2 124, dead / other 950, none
    14 388; MaStR all names verified 23 351. PfA → **verified 2 540 names (67.4 %)**,
    group 565, not confirmed 202, dead / other 120, no website 333.
    That state (2026-12-06) was rebuilt and pushed to badserver1 on 2026-12-11.
  - **Round 2026-12-11/12 (small gains; NOT on badserver1).** (1) Serper for 614 PfA
    names (third query: name + street), 680 queries → 51 sites (28 own, 6 group, 17
    unknown); the 2 500 free Serper queries are used up. (2) Profile of the unconfirmed
    sites (5 352 rows / 2 793 hosts): 2 372 hosts have NO imprint text in the cache, so a
    language-model re-read has nothing to read; sample of 40 `no_impressum` sites: half are
    certificate errors, placeholders or error pages. `web recheck` now also takes
    `redirect_offdomain` rows, whole-name rule only, never a group claim (18 rows
    verified), and has `--no-static` / `--no-archive`. (3) Internet Archive route in
    `recheck.py` (`find_archived`: newest imprint-like capture ≤ 3 years of a host that
    refuses our fetch; test on 40 blocked hosts: 16 copies, 10 naming the company) is
    BUILT BUT NEVER RUN on the table — the permission system refused it; run only on the
    user's word (`web recheck --no-static --no-browser`), every normal run uses
    `--no-archive`. (4) Retry of the failed free queries (lists A/B/C, 8.5 h, ≈ 3 300 new
    answers, still ≈ 60 % failures), cached-only apply WITHOUT the PfA rows (an apply
    resets `website_source = search` rows of its part, and the Serper answers live in the
    other cache): 683 sites written, mostly the same as before; then `web recheck`.
    **Numbers 2026-12-12:** MaStR 58 477 names → verified 23 408, group 12 074, not
    confirmed 2 433, dead / other 1 258, none 19 290; with WZ code 46 816 names →
    **verified 19 151 (40.9 %)** / 30 331 of 72 234 rows, group 10 265, not confirmed
    2 113, dead / other 934, none 14 345. PfA 3 766 names → **verified 2 549 (67.7 %)**,
    group 574, not confirmed 227, dead / other 117, no website 293; verified + WZ 784
    sites / 686 names. The free routes are exhausted: the rest is ≈ 10 000 energy-project
    / person names without a site of their own, plus ≈ 4 300 ordinary names that need
    paid search or a hand check. Backup: `companies_merged_DE_*.pre_apply.parquet`.
  - **Round 2026-12-15 (NOT on badserver1).** (1) Internet Archive route run on the
    user's word. Unpaced, the archive refused after ≈ 70 hosts and the code counted that
    as "no copy" — now one index query per 4 s over all workers, retry after a refusal,
    refusals reported as errors. MaStR: 686 blocked hosts → 153 imprint copies, 311 rows
    verified, 223 → group; PfA: 88 hosts → 15 copies, 31 rows verified.
    (2) **Stage 3h `geoextract web tophit --source abwaerme` (`web/tophit.py`)** after the
    user typed two "missing" PfA companies into a browser and got the right site first
    ("ABB Stotz-Kontakt GmbH" → a company page below `new.abb.com`; "AC-Ditter GmbH" →
    `aluconcept.com`, the parent). The search HAD returned both; `search.run` threw them
    away (bare domain `abb.com` did not answer; a parent's imprint is only accepted when
    the domain is the company's name). The new stage reads both search caches (no new
    query) for rows without a usable site (none / dead / parked / forwarding elsewhere),
    opens the hits in the first three places and accepts: an imprint page reached from the
    hit that names the company (`name`, `name+plz`); the site naming the company on its
    home page or a page linked from it (`website_verified = site_mention`); result title
    with the name + domain that IS the name (`search_title`). `website_source =
    search_hit`. Three trials + hand checks shaped the guards: a domain answering > 20
    cached queries is a third party unless it is the company's name (directories, register
    mirrors, job portals); a page deep inside another site proves nothing; portal profile
    and member-list pages are out; a town's own site only with name + postcode; a foreign
    domain must name the company with its town or postcode (a web shop names the brand)
    and never beats the name domain. Hand check of the last trial (85 decisions): imprint
    ≈ 33/37, title 22/22, site mention ≈ 16/22 before the town-site and web-shop guards.
    PfA: 430 names tried → 164 accepted (35 imprint-verified, 42 title, 87 site mention).
    `site_mention` / `search_title` are NOT imprint-verified: report them on their own
    line. Known gap: the path of a company page on a group domain was lost in this run
    (fixed in `_keep` afterwards; ABB carries `https://new.abb.com`). Not yet run for
    MaStR. Excel for the user: `data/exports/pfa_rows_without_website_<date>.xlsx` =
    ONE table, the platform's own rows (one per potential) of the sites with no or a dead
    website.
    **Numbers 2026-12-15:** MaStR with WZ code 46 816 names → **verified 19 271
    (41.2 %)**, search hit 13, group 10 300, not confirmed 1 960, dead / other 926, none
    14 338; MaStR all names verified 23 550. PfA 3 766 names → **verified 2 598
    (69.0 %)**, search hit (site names the company, no imprint proof) 125, group 572,
    not confirmed 209, unchecked 6, dead / other 65, no website 191.
    Backups: `companies_merged_DE_*.pre_archive.parquet`, `*.pre_tophit.parquet`.
  - **Stage 3h for MaStR too, 2026-12-18/20; pushed to badserver1 2026-12-20.**
    `web tophit --source mastr --workers 16`: 20 683 names without a usable site, 17 353
    with cached answers, 8 672 with an own-looking site in the first three places; 65 800
    pages, 3.5 h. The decisions are kept in `web/tophit_decisions_<scope>_<source>.json`
    and reused for 3 days (the first run crashed in the write step and lost them). Hand
    check of 80 decisions: imprint + postcode ≈ 18/20, imprint without postcode only
    ≈ 13/20 (a hotel "Sonnenhof" for "Sonnenhof GmbH"), title ≈ 15/20 (town sites:
    `schwalmtal.de` for "Windpark Schwalmtal II"), site mention ≈ 14/20. Hence
    `tophit.settle`: a domain that is a place name counts only with name + postcode; an
    imprint without the postcode on a domain that is not the company's name is a
    `site_mention`, not a verification. `revise` applies the current rules to the rows of
    earlier runs. After that the samples are ≈ 16/20 (title) and ≈ 15/20 (site mention);
    remaining misses: generic-word domains (`agrar-energie.com`, `solargemeinschaft.de`),
    advisers / contractors whose site names the client. These rows are NOT verified.
    A rerun re-judges its own unverified rows and keeps the path of a company page on a
    group domain (ABB → `new.abb.com/de/ueber-uns/gesellschaften/abb-stotz-kontakt`).
    **Numbers 2026-12-20:** MaStR 58 477 names → verified 23 699, search hit 956, group
    12 099, not confirmed 2 247, dead / other 985, none 18 477; with WZ code 46 816 →
    **verified 19 372 (41.4 %)**, search hit (not imprint-verified) 764, group 10 285,
    not confirmed 1 953, dead / other 720, none 13 714. PfA 3 766 names → **verified
    2 590 (68.8 %)**, search hit 125, group 573, not confirmed 209, unchecked 6, dead /
    other 65, no website 198. Backups: `*.pre_tophit2.parquet`, `*.pre_tophit3.parquet`.
  - **PfA round 2026-12-20/21: deep reading, language-model judgement, hand check (on
    badserver1 since 2026-12-22).** New contract column `website_absent` (`directories_only` = the search
    answered with directories only; `hand_checked` = a hand check found that no website
    exists). `web tophit` switches: `--deep` (pages the plain fetch cannot read go through
    headless Chromium, then the Internet Archive; PfA: 499 + 160 pages, 21 names newly
    imprint-verified), `--cases FILE` (one JSON line per name without imprint proof: search
    results + page excerpts, ≈ 14 000 characters each), `--judgement FILE` (applies
    verdicts on that case file: `website_verified = llm_judged`, `website_source =
    llm_judge`; only own / group with high or medium confidence whose domain stands in the
    case's own search results; a confident "none" removes an unverified search hit),
    `--hand FILE` (`website_verified = hand_checked`, `website_source = hand_check`, or
    `website_absent = hand_checked`). Trial switch `GEOEXTRACT_TOPHIT_LIMIT`.
    Judgement: 333 PfA cases in 23 batches of 15, one Opus subagent each (Agent tool, no
    API key, ≈ 200 000 tokens per batch incl. re-reads, ≈ 4.5 million in total; more than
    ≈ 12 at once drop connections): 145 own, 115 group, 52 none, 21 low / unclear → 256
    names written. Where the rules had a site, Opus kept the same domain in 96 of 116 and
    was right in the 19 differences read by hand (e.g. `ditter-plastic.de`, whose imprint
    names AC-Ditter GmbH, instead of the parent `aluconcept.com`).
    Hand check of the 124 names then left (six subagents with live web search; the search
    tool allows 200 queries per session, which ran out — 56 verdicts rest on a search
    result, not on a page read): 22 own, 65 group (renamed / bought: Glatfelter → Magnera,
    Federal-Mogul → Tenneco, Tekfor → AAM, Heubach → Sudarshan …), 3 no website exists,
    31 names still open (private persons, tiny cooperatives, holdings).
    `llm_judged` and `hand_checked` are NOT imprint-verified: own line in every report.
    **Numbers 2026-12-21:** PfA 3 766 names → **verified 2 611 (69.3 %)**, own site by
    language model 141, own site by hand check 22, search hit 2, group 572 + 108 (language
    model) + 65 (hand check), not confirmed 206, unchecked 5, dead 1, no website 30, no
    website exists 3. Excel `data/exports/pfa_rows_without_website_2026-12-21.xlsx`:
    157 rows / 40 sites / 33 names (was 1 510 / 376 / 281).
    **Second pass the same day, `web tophit --unconfirmed`:** the rows with a living site
    the imprint stage could not confirm (`no_impressum`, `plz`, `blocked`, `robots`) or
    never checked had been left out of the case files; the switch takes exactly those,
    with the present site as first candidate, and writes only an imprint proof itself.
    PfA: 227 names, 16 imprint-verified by the deep read, 211 cases to Opus (15 batches,
    ≈ 2.4 million tokens) → 193 written (135 own, 58 group; 29 are Helios hospitals whose
    clinic page on `helios-gesundheit.de` replaced the dead `helios-kliniken.de`).
    **Numbers after it:** PfA 3 766 names → **verified 2 627 (69.8 %)**, own by language
    model 269, own by hand check 22, search hit 2, group 571 + 161 + 64, not confirmed 14,
    unchecked 2, dead 1, no website 30, no website exists 3. MaStR deep run
    (`--source mastr --deep --cases`) started 2026-12-21; Opus for MaStR not yet run.
    Backups: `*.pre_deep.parquet`, `*.pre_judge.parquet`, `*.pre_hand.parquet`.
  - **MaStR round 2026-12-21/22: deep reading + language-model judgement; pushed to
    badserver1 2026-12-22** (served version rebuilt with `--no-tiles --force`, 9.7 GB in
    29 min, API restarted, live rows checked; includes the PfA round of 2026-12-20/21).
    `web tophit --source mastr --workers 16 --deep --cases`: 20 491 names without a usable
    site, 8 484 with an own-looking site in the first three places; 68 161 pages (plain
    58 328, browser 6 240, Internet Archive 925); ≈ 4.5 h of work. A deep / cases run keeps
    everything in memory and cannot resume: the first start was lost to a restart, the
    second survived a night of standby. Accepted: imprint 57 names (43 with postcode),
    site mention 659, title 355; 11 225 rows marked `website_absent = directories_only`.
    Gain in imprint proof is small: with WZ code 19 372 → 19 422 names.
    Case file: 8 427 names without imprint proof (≈ 9 400 characters each); with a WZ code
    6 965; with a WZ code and not an energy project company (`hunt.PROJECT_RE` + legal
    form) 4 866 — of those 2 564 still carry WZ division 35 (private plant operators), 740
    division 01 (farms), 344 division 68 (real estate); **1 218 outside those three**.
    Trial (user go): 300 of the 1 218 drawn at random (seed 20261222), 20 batches of 15,
    one Opus subagent each (≤ 11 at once), **3.5 million tokens (≈ 11 700 per case)**:
    125 own + 44 group with high / medium confidence, 110 none, 21 unclear / low →
    **158 names written (53 %)**, 11 held back (address not in the case's search results),
    4 unverified search hits removed. 30 written verdicts read: 28 rest on an imprint or a
    location page naming company + address (evidence read, sites not opened).
    Fix in `apply_judgement`: a row that never had a site (missing `website_host`) crashed
    the comparison.
    **Numbers 2026-12-22:** MaStR 58 477 names → verified 23 761, own by language model
    176, own by hand check 1, search hit 927, group 12 098 + 60 + 8, not confirmed 2 181,
    unchecked 13, dead / other 927, none 18 325; with WZ code 46 816 → **verified 19 422
    (41.5 %)**, own by language model 166, own by hand check 1, search hit (not
    imprint-verified) 727, group 10 284 + 58 + 6, not confirmed 1 898, unchecked 8, dead /
    other 668, none 13 578. PfA unchanged (verified 2 627 of 3 766, 69.8 %).
    **The other 918 cases, same day (user go):** 62 batches, ≈ 11.2 million tokens. Verdicts:
    own 331 (190 high, 135 medium, 6 low), group 163 (56 / 90 / 17), none 379, unclear 45 →
    **439 names written (48 %; 302 own, 137 group)**, 32 held back (address not in the
    case's search results), 68 unclear / low, 15 unverified search hits removed. 30 written
    verdicts read: most rest on an imprint or a location page; a few on a search snippet
    or on background knowledge of the group (Premier Inn, Sonac → Darling).
    **Numbers after it:** MaStR 58 477 names → verified 23 761, own by language model 472,
    own by hand check 1, search hit 737, group 12 097 + 191 + 8, not confirmed 2 181,
    unchecked 13, dead / other 862, none 18 154; with WZ code 46 816 → **verified 19 422
    (41.5 %)**, own by language model 462, own by hand check 1, search hit (not
    imprint-verified) 537, group 10 283 + 189 + 6, not confirmed 1 898, unchecked 8,
    dead / other 603, none 13 407. Files: `mastr_rest_verdicts.json`,
    `mastr_rest_review.csv`, `judge_r/`; backup `*.pre_mastr_judge2.parquet`.
    **Second hand check + trial on divisions 35 / 01 / 68, 2026-12-22 evening (user go;
    NOT on badserver1).** Hand check of the 132 held-back / unclear MaStR names and the 45
    open PfA names (30 without a site, 14 unconfirmed, 1 dead): 11 Opus subagents with
    live web search and page fetch, ≈ 1.4 million tokens, the search budget held (the
    earlier guess is fetched first, one search per name). Subagent verdicts MaStR: 24 own,
    40 group, 19 no website, 49 unclear; PfA: 2 own, 13 group, 9 no website, 21 unclear.
    Written after a review (town sites, links by register address only, background
    knowledge, private persons on PfA left open — `hand2_filter.py` names each):
    MaStR 24 own, 31 group, 15 "no website exists" (small private partnerships, private
    persons), 62 open; PfA 2 own, 9 group, 2 "no website exists", 32 open. `web tophit
    --hand` now takes `--unconfirmed` (also rows with a living unconfirmed site; 10 of the
    11 PfA sites sat there). Trial: 150 of the 3 648 cases drawn at random (seed 20261223;
    109 / 27 / 14 in divisions 35 / 01 / 68), 10 batches, ≈ 1.65 million tokens: 128 none,
    7 own, 10 group, 5 unclear → **16 names written (10.7 %)**: division 35 9 of 109,
    01 3 of 27, 68 4 of 14. The remaining 3 498 would cost ≈ 38 million tokens for ≈ 370
    names (≈ 100 000 tokens per name, four times the earlier rounds) — not recommended.
    **Numbers after it:** MaStR 58 477 names → verified 23 761, own by language model 479,
    own by hand check 25, search hit 725, group 12 098 + 200 + 41, not confirmed 2 179,
    unchecked 13, dead / other 836, none 18 106, no website exists 14; with WZ code 46 816
    → **verified 19 422 (41.5 %)**, own by language model 469, own by hand check 25,
    search hit 525, group 10 284 + 198 + 39, not confirmed 1 896, unchecked 8, dead /
    other 577, none 13 359, no website exists 14. PfA 3 766 names → **verified 2 627
    (69.8 %)**, own by language model 269, own by hand check 24, search hit 2, group
    571 + 161 + 73, not confirmed 4, unchecked 2, no website 28, no website exists 5.
    Files: `hand2/`, `hand2_mastr_apply.json`, `hand2_pfa_apply.json`, `judge_t/`,
    `mastr_t35_cases.jsonl`, `mastr_t35_rest_cases.jsonl`, `mastr_t35_review.csv`; backup
    `*.pre_hand2.parquet`.
    Open, each needs a go: push of this state to badserver1; the 3 498 remaining cases of
    divisions 35 / 01 / 68; the 62 MaStR and 32 PfA names the hand check left open. Files in `~/.claude/jobs/14a91bc8/tmp/`: `mastr_cases.jsonl` (all),
    `mastr_cases_wz.jsonl` (4 866), `mastr_trial_cases.jsonl` + `mastr_trial_verdicts.json`
    + `mastr_trial_review.csv`, `mastr_rest_cases.jsonl` (918), `judge_m/` (batches,
    instructions, results). Backups: `*.pre_mastr_deep.parquet`, `*.pre_mastr_judge.parquet`.
  - **Goal "100 % settled answers" + stage 3i `geoextract web settle` (`web/settle.py`),
    2026-12-23 (user decision; pushed to badserver1 the same day together with the second
    hand check: server code pulled to `63bcd6f`, served version rebuilt with `--no-tiles
    --force`, 9.7 GB in 36 min, API image rebuilt, live rows checked).** 100 % own websites is not reachable
    (most open MaStR names have none); the target is that every PfA / MaStR name ends with
    an own site, a group site or an explicit "no website exists". Stage 3i reads the
    register's operator table (`mastr.db`, `market_actors`: SEAT address, legal form,
    e-mail — the merged table only has the PLANT address; a first try on the plant address
    linked solar roofs to the building's owner, e.g. Aldi, Rewe) and has three routes,
    no search: `seat` (same seat street + number + postcode as operators whose settled
    sites lie on ONE domain, and that site's cached imprint shows this street + postcode →
    `website_relation = group`, `website_source = seat_link`), `public` (towns, districts,
    municipal associations and enterprises: official site from Wikidata, 12.7 MB once with
    `--fetch` into `web/public_sites.parquet`; a town only with a postcode hit, because
    town names repeat; `website_verified = wikidata_official`, the body itself `own`, its
    enterprise `group`), `absent` (`website_absent = presumed_private`: GbR / eGbR / sole
    trader / e.K. whose only e-mail is a private mailbox, or GbR / eGbR without e-mail,
    and no row of the name has a site — an ESTIMATE). Idempotent (a run resets its rows).
    Hand samples (11 Opus subagents with live search, ≈ 1.2 million tokens): 50 seat links
    → with the imprint proof 19 related / 0 unrelated / 4 undecided, without it 11 of 22
    unrelated (namesakes on generic domains such as `photovoltaik-gmbh.de`, office
    buildings); 100 "does a site exist" names → small forms with a private mailbox 56 of
    60 none (1 group, 2 undecided, 1 not in the rule), partnerships without e-mail 12 of
    15, project companies with a private mailbox only 9 of 25 (16 undecided) → NOT in the
    rule. Written: 1 108 names by seat, 90 public bodies (46 own), 4 797 names presumed
    without a website (5 576 rows).
    **Numbers 2026-12-23 (settled = verified + weaker own + group + no website):** MaStR
    58 477 names → **settled 43 231 (73.9 %, was 63.9 %)**: verified 23 761, search hit
    725, own by language model 479, own by hand check 25, official site 22, group
    12 098 + 200 + 41 + 1 040 (seat) + 29 (town site), no website exists 14, presumed no
    website 4 797; open 15 246 (no site 12 299, not confirmed 2 174, dead / other 760,
    unchecked 13). With WZ code 46 816 → settled 35 121 (75.0 %), verified 19 422
    (41.5 %), open 11 695. PfA 3 766 names → settled 3 732 (99.1 %), verified 2 627
    (69.8 %), open 34 (28 no site, 4 not confirmed, 2 unchecked); all 34 are in
    `data/exports/pfa_rows_without_website_2026-12-23.xlsx` (146 platform rows, 42 sites;
    script `pfa_excel2.py`). Still open in MaStR by kind: ≈ 7 400 energy project
    companies, ≈ 4 700 GbR outside the rule, ≈ 3 700 names without a legal form,
    ≈ 4 300 ordinary companies. Backup `*.pre_settle.parquet`; working files `hand3/`,
    `settle_*.py`, `status2.py` in `~/.claude/jobs/14a91bc8/tmp/`.
    **Future todos (user 2026-12-23, each needs a go):** (4) paid Google search (Serper
    50-dollar pack, 50 000 queries) for the names the free engines never answered — real
    gain expected only among the ≈ 4 300 ordinary companies; (5) Google Places text search
    (website field, ≈ 35 dollars per 1 000 requests, 1 000 free): free trial on 1 000
    ordinary companies, hit rate unverified; (6) commercial company databases (North Data,
    Implisense, Creditreform or Orbis through the institute), coverage and price
    unverified, combine with the licence request for company size; (7) language-model
    judgement of the remaining 3 498 cases of divisions 35 / 01 / 68 (≈ 38 million tokens
    for ≈ 370 names). The Unternehmensregister has no website field as far as known; it
    would help only indirectly (status, general partner, seat).
  - **Serper round 2026-12-23/24 (user go after topping up the account; on
    badserver1).** One paid Google query per open name (name + the operator's SEAT town
    from `market_actors`, else the plant town): 14 851 queries (14 844 MaStR, 7 PfA; 352
    names of generic words only and the 45 names already asked were left out), all
    answered, 13 empty, 23 min at ≈ 10 queries/s, **14 851 credits (≈ 15 dollars); 35 163
    credits left**. Scripts `serper_plan.py`, `serper_fill.py` (fills
    `web/search_cache_serper.parquet` directly — `web search run` was NOT used, its reset
    of earlier `search` rows would have cost free-engine results), `serper_prune.py`
    (drops the saved top-hit decisions of the asked names, otherwise the 3-day reuse
    ignores the new answers), `serper_apply.sh`: `web tophit --source mastr` (2 h, 42 545
    pages), `--source abwaerme`, `--source mastr --unconfirmed` (first time for MaStR:
    58 names got an imprint proof), then `web settle` again.
    Result is small: 383 names got a new or better site — imprint-verified 123, title
    73, site mention 187 (of these 131 as `group`). Read of 60 of them by name and domain
    only (pages not opened): imprint and title rows look right; **about half of the
    `site_mention` rows with relation `group` look wrong** (a municipal office, an
    employer network, `repowermap.org`, a club shop) — weaker than the earlier samples.
    Fix in `tophit.targets`: a row with `website_absent = hand_checked` is no longer a
    target (four hand-checked "no website exists" names had received a weak search hit;
    put back from the backup with `serper_restore_hand.py`).
    On the user's word the `site_mention` + `group` rows written in THIS round (129
    names) were taken back to their state before it (`serper_drop_weak.py`; the 396 such
    rows of earlier rounds stay). A later `web tophit` run would write them again — the
    rule itself is unchanged.
    **Numbers 2026-12-24 (after the take-back; pushed to badserver1 the same day, served
    version rebuilt, API restarted, two live rows checked):** MaStR 58 477 names →
    **settled 43 474 (74.3 %, was 73.9 %)**, verified 23 878 (was 23 761), search hit 853
    (was 725), no website exists 14, presumed no website 4 794; open 15 003 (no site
    12 163, not confirmed 2 122, dead / other 706, unchecked 12). With WZ code 46 816 →
    settled 35 278 (75.4 %), **verified 19 498 (41.6 %)**, search hit 608, open 11 538.
    PfA 3 766 names → settled 3 732 (99.1 %), verified 2 627, search hit 2, open 34
    (28 no site, 4 not confirmed, 2 unchecked).
    Conclusion: paid Google search finds little the free engines had missed (≈ 4 cents per
    settled name, but only 2.5 % of the asked names); the open names mostly have no site.
    Backup `*.pre_serper2.parquet`; files `serper_*` in `~/.claude/jobs/14a91bc8/tmp/`
    (`serper_new_sites.csv` = the 383 names, before / after).
  - **Rule against weak group sites, 2026-12-27 (user go; NOT on badserver1).**
    `tophit.settle(..., name, imprint)` + `tophit.label_related`: a mere mention (no
    imprint) on a domain that is not the company's name is accepted only when the domain
    carries a distinctive word of the name (≥ 4 letters, not generic, not a place):
    `nw-kartonagen.de` yes, `repowermap.org` / `gemeinde-kolkwitz.de` no. A mention found
    on an imprint page (row has `imp_url`) stays. `revise` applies it to the rows of
    earlier runs, so a later run cannot write them again. Applied without network
    (`weak_revise.py apply`): of the 396 earlier `site_mention` + `group` rows (298
    names) 129 rows / 85 names kept, **267 rows / 213 names cleared**. Read of 40 + 40 by
    name and domain: kept ≈ 35 plausible (doubtful: a shared first name or generic word,
    `georg-rosenbaum.de` for "Georg Reinke GbR"); cleared ≈ 32 third parties, ≈ 8 real
    sites lost whose domain is an abbreviation (`bwp-emho.de`, `netwind.net`,
    `fb-logistics.de`). Then `web settle` again. Test in `tests/test_web_tophit.py`.
    **Numbers 2026-12-27:** MaStR 58 477 names → **settled 43 342 (74.1 %)**, verified
    23 878, search hit 647, presumed no website 4 824, no website exists 14; open 15 135
    (no site 12 295, not confirmed 2 122, dead / other 706, unchecked 12). With WZ code
    46 816 → settled 35 199 (75.2 %), verified 19 498 (41.6 %), open 11 617. PfA 3 766
    names → settled 3 730 (99.0 %), verified 2 627, open 36 (30 no site, 4 not confirmed,
    2 unchecked). Backup `*.pre_weakrule.parquet`.
  - **Are the searched names organisations? (user question 2026-12-27; scripts
    `legal_forms.py`, `legal_forms2.py`.)** MaStR publishes operator names only for
    organisations: all 54 535 names found in `market_actors` have `Personenart` =
    Organisation; natural persons are not in the table. Legal form by the register field
    `Rechtsform`, else by the name ending — MaStR 58 477 names: in the user's list (GmbH,
    UG, AG, KGaA, OHG, KG, GbR, PartG, GmbH & Co. KG, e.V., e.K., Einzelunternehmen,
    gGmbH, Stiftung, SE) 51 610 (88.3 %); public bodies (Körperschaft / Anstalt des
    öffentlichen Rechts, Eigenbetrieb) 2 736; cooperatives (eG) 1 068; "Sonstige" 462;
    foreign or rare forms (ApS, SARL, I/S, k.s.) 178; unknown 2 423 (name from another
    source — OSM, PfA — not in the operator table and without a form in the name: "Edeka
    Kollmann", "Großkraftwerk Mannheim"). Only 45 219 names (77.3 %) carry the form IN the
    name. 1 631 are sole proprietorships, often a person's name. PfA 3 766 names: in the
    list 3 166 (84.1 %), unknown 504 (plant and clinic names: "Helios Klinikum Erfurt",
    "EJOT"), public 58, eG 28. No filter by legal form is applied to the search.
    CORRECTION the same day: that count joined the operator table by name and missed the
    rows whose display name comes from OpenStreetMap — the contract column `legal_form`
    already carries the register's form on EVERY MaStR row ("Solarpark Spremberg" is the
    display name of a GmbH & Co. KG). The numbers of the next block are the valid ones.
  - **Legal-form class, 2026-12-27 (user go; NOT on badserver1).** New contract columns
    `legal_form_class` + `legal_form_class_source` (`register/formclass.py`, `geoextract
    register forms --scope DE --sources mastr,abwaerme`, no network): `private` (the
    user's list: GmbH, UG, AG, KGaA, SE, OHG, KG, GbR / eGbR, PartG, hybrids, e.V., e.K.,
    Einzelunternehmen, gGmbH, Stiftung) | `cooperative` (eG) | `public` | `foreign`
    (ApS, I/S, K/S, S.à r.l., B.V., LLP) | `community` (WEG = owner community of an
    apartment building, Erbengemeinschaft = community of heirs) | `other` (register says
    "Sonstige", name tells nothing) | `unknown`. **Organisations (user decision) =
    private + cooperative + public + foreign.** Source order: the row's `legal_form`,
    else the ending of the legal name (imprint / commercial register), else the name;
    a register "Sonstige" is resolved by the name. `web settle` marks open `community`
    names `presumed_private` (20 names); `tophit.targets` skips them. The planned
    "plant name, not an entity" label was NOT needed (no MaStR name is `unknown`).
    Names: MaStR 58 477 → private 54 002, public 2 957, cooperative 1 113, foreign 212,
    other 144 (persons, state agencies, clinics, "Stille Gesellschaft"), community 49;
    PfA 3 766 → private 3 548, unknown 110 (clinic / plant / brand / personal names
    without a form: "Helios Kliniken Schwerin", "EJOT", "Bernd Meier"), public 65,
    cooperative 29, foreign 11, other 3.
    **Numbers 2026-12-27, organisations only (`status3.py`):** MaStR 58 284 names →
    **settled 43 210 (74.1 %)**, verified 23 809, search hit 644, presumed no website
    4 824; open 15 074 = private 14 365, public 303, cooperative 279, foreign 127. With WZ
    code 46 680 → settled 35 093 (75.2 %), verified 19 440 (41.6 %). PfA 3 653 names →
    **settled 3 628 (99.3 %)**, verified 2 583, open 25; the 110 `unknown` PfA names
    (11 open, 6 of them personal names) are left for the hand check. Backup
    `*.pre_formclass.parquet`.
  - **Round 2026-12-27 evening: no site gets lost, wider seat link, IED (industrial
    emissions dataset) run (user go; NOT on badserver1).**
    RULE (user): a site found for an entity is never dropped again. New contract column
    `website_candidate` = a site a route found that today's rules do not accept; never
    shown or counted as the website. `tophit.keep_candidate` is called by `revise`,
    `apply_judgement` and `apply_hand` before they clear a site; a refused `site_mention`
    of a run is kept the same way. After EVERY writing run: `guard_lost.py <backup suffix>
    apply` (compares with the backup, moves lost sites to the candidate column, lists
    verified sites that were lost or replaced — those are restored by hand from the
    backup). ≈ 1 000 rows carry a candidate today.
    - Abbreviation domains (`tophit._abbreviates`): a capital-letter word of 3–5 letters
      of the name, or the initials of its first words, in the domain → related. Of the
      342 names the weak-group rule had cleared, 48 names / 61 rows got the site back, the
      other 294 names are candidates.
    - `web settle --routes seat_wide` (energy project companies → the manager's site):
      the operator's seat street + number + postcode is searched in ALL cached imprints;
      accepted only when exactly one registered domain shows it, the address is that
      imprint's OWN address and the site is no tax adviser / law firm / auditor / notary;
      otherwise the domain becomes a candidate. Hand sample of 94 (7 Opus subagents,
      ≈ 0.8 million tokens): under the guard 28 related / 2 unrelated / 11 undecided,
      without the own-address condition 15 / 11 / 21. The sample was drawn with a search
      pattern that missed "number directly before the postcode"; the real run accepted
      **1 011 names** (dry plan: 143), 490 more as candidates only. Second sample
      2026-12-28, 50 names drawn at random from the 1 011 (4 Opus subagents, ≈ 0.44
      million tokens; `hand5/merged.csv`): **32 related / 5 unrelated / 13 undecided**
      (86 % of the decided; several undecided lean unrelated). All 5 unrelated are
      tenants of a business park, office centre or founders' centre; none shares a name
      word with the site, while 15 of the 32 related do. A tightening (no name link →
      candidate unless the site is an energy firm) is proposed, NOT built. `website_source = seat_link`, relation
      `group`; an ESTIMATE like the `seat` route.
    - `web siblings` reset every row it had ever written but re-planned only the datasets
      of the run: the IED run cleared 2 306 MaStR / PfA copies (repaired by a run over
      `mastr,abwaerme,ied`). Now the reset is limited to the run's datasets and skips a
      copy a later imprint check confirmed with name + postcode. Never run it for one
      dataset on the old code.
    - `register forms --sources all` classifies every named row (3 450 378: unknown
      2 684 462, private 722 636, public 23 960, cooperative 13 940, foreign 4 985).
    - `web tophit --deep / --cases` writes one line per judged name to
      `web/tophit_decisions_<…>.progress.jsonl` and continues from it after a restart
      (unit-tested, no live run yet). Tests: `tests/test_web_tophit_apply.py`.
    - Map page: the right-hand "Companies" panel can be hidden / shown (`#pv-panel-toggle`,
      remembered in the browser); the "no dataset selected" hint is gone.
    - **IED run** (first time; 9 992 rows / 8 558 names, 7 719 rows IED-only): siblings,
      hunt (66 285 DNS lookups), Serper (5 348 queries name + town, ≈ 5 348 credits,
      ≈ 29 800 left), `web tophit` (4 743 names, 24 000 pages: imprint 87, title 227,
      site mention 244), `--unconfirmed` (imprint 49), `contact --shared`, `recheck`
      (100 rows verified, 573 → group). **Names: verified 2 613 → 3 094 (36.2 %)**,
      search hit 470, language model / hand check own 44, group 215 → 692, presumed no
      website 10; **open 5 679 → 4 248** (no website 4 016, not confirmed 123, dead /
      other 102, unchecked 7). Open by class: private 2 194, unknown 1 983 (farmers'
      personal names, plant names: "Hähnchenmastanlage Lange", "Holterhus, Bernhard"),
      public 39, cooperative 31. `web settle` has no route for IED (no operator table).
      Idea, NOT built, needs a sample + go: person / farm names with IED activity
      "intensive livestock" → presumed no website.
    - **Numbers 2026-12-27 evening:** MaStR 58 477 names → **settled 44 332 (75.8 %, was
      74.1 %)**, verified 23 879, group by shared seat 2 017 (was 1 040), presumed no
      website 4 677; open 14 145 (no website 11 366, not confirmed 2 120, dead / other
      646, unchecked 13). Organisations 58 284 → settled 44 179 (75.8 %), open 14 105;
      with WZ code 46 680 → settled 35 850 (76.8 %), verified 19 441 (41.6 %). PfA 3 766
      names → settled 3 730 (99.0 %), verified 2 627, open 36.
    - Excel lists of the entities without a settled answer (one line per table row),
      script `open_excel.py <parquet> <source> <label>`:
      `data/exports/{mastr,ied,pfa}_entities_without_website_2026-12-27.xlsx` (20 170
      rows / 14 145 names; 4 614 / 4 248; 44 / 36), plus the platform-row format
      `pfa_rows_without_website_2026-12-27.xlsx` (148 rows).
    - Class "other" (user question): MaStR 150 names, 45 open — clinics, state agencies,
      universities, utilities together have 6 open names; not worth a stage, hand-check.
    - **Round 2026-12-28 (user go; NOT on badserver1).** (1) Seat link tightened
      (`settle._tied`): besides the address, the domain or the site's legal name must carry
      a distinctive word of the operator's name, or the site is an energy firm by name or
      imprint text. On both hand samples: kept 44 related / 0 unrelated / 5 undecided,
      to the candidates 7 / 5 / 16. Accepted names 1 011 → **594**, candidates 907.
      (2) `web siblings` routes `name_prefix` (name = a company with a verified own site +
      plant / site suffix: "Fels-Werke GmbH Kalkwerk Gillersheim" → fels.de; needs a
      separator, a site word or the same postcode; two words without a legal form only
      with the same postcode — "Jörn Haase - Stückenredder" is not the dentist) 228 rows,
      and `ied_parent` (IED plant name → the operating company of the raw field
      `Muttergesellschaft`, joined through `member_ids`: "Deponie Nißma" → awsas.de) 269
      rows; both `website_relation = group`, not verified; samples of 45 names each read by
      name and domain, ≈ 2 doubtful. (3) `web siblings` keeps what a row carried when the
      same domain is planned again (later stages had turned a copy into `group` or
      verified it; the re-copy had undone that: Novelis, REMONDIS) and sends a copy that
      is no longer planned to the candidates. (4) Register number / VAT ID match: checked,
      not built (see the saved todos).
      **Numbers 2026-12-28:** IED 8 558 names → verified 3 094, group 1 144 (was 692),
      **open 3 794 (was 4 248)**: no website 3 560. MaStR 58 477 names → settled 44 054
      (75.3 %; 75.8 % before the tightening), verified 23 879, group by shared seat 1 646,
      presumed no website 4 761, open 14 423. PfA unchanged (settled 3 730, open 36).
      Excel lists rewritten with date 2026-12-28. Backup `*.pre_kin.parquet`; scripts
      `restore_verified.py`, `relation_restore.py`, `kin_apply*.sh`, `hand5/`.
    Backup before the IED stages: `*.pre_ied.parquet`. Scripts in
    `~/.claude/jobs/14a91bc8/tmp/`: `guard_lost.py`, `candidate_clean.py`, `ied_stage1.sh`,
    `ied_stage2.sh`, `serper_fill_ied.sh`, `seat_wide_*.py`, `hand4/`, `open_excel.py`,
    `ied_tophit.csv` (review list).
  - **WZ hand-check workbook `handcheck_sample.xlsx` (repository root, untracked),
    2026-12-21:** all 170 companies coded (division, group where clear, information source,
    verdict, corrected division, comment) from the workbook texts plus each company's
    website. MaStR division correct 120 of 170 (71 %), wrong 37, ambiguous 11, cannot
    decide 2 (random training 67 / 100, random PfA test 40 / 50, targeted at divisions
    24 / 25 13 / 20). Typical error: metal processors (turned parts, heat treatment,
    electroplating) labelled division 24 instead of 25; unrelated firms labelled 35.1 or
    96.9. The user checks the rows by hand; `handcheck_second_coder.xlsx` does not exist.
    **Extended to 500 companies 2026-12-22** (validation set for a colleague's NACE
    classifier; no classification on our side): 330 new rows, part `spread`, drawn with
    seed 2026 from the 15 684 MaStR names with one WZ group and an imprint-verified own
    website — one company per WZ group of the pool (250 groups, 85 divisions), the rest
    by the square root of the group size (not a random sample).
    All 500 coded to the 4-digit WZ 2025 class (`my_class`; 4 rows undecided): 248 classes,
    174 groups, 74 divisions. The columns `sampling_weight`, `class_confidence` and
    `my_class_name` were removed again on the user's word. MaStR only goes down to the 3-digit group, so the verdict
    stays a division comparison. New columns also `website_proof`; new sheet
    `wz2025_classes` (651 classes); 11 old rows got today's website. Verdicts: all 500
    correct 323 / wrong 118 / ambiguous 54 / cannot decide 5; part `spread` 203 / 81 /
    43 / 3 (same group as MaStR in 145 of 330). Working files, texts and results:
    `~/.claude/jobs/14a91bc8/tmp/hc/` (`handcheck_sample.before_extension.xlsx` = the
    170-row state).
  - Run commands with variables through a script file (`export …` lines), never as a
    `VAR=… cmd` prefix. Backups: `companies_merged_DE_*.pre_contact.parquet`,
    `*.pre_serper.parquet`, `web/impressum_cache.pre_contact.parquet`.

- **Item 6 (register + website) DONE for DE 2026-09-20; served DE map live on badserver1**
  (`companies.bestdomaininthesolarsystem.com`, single-password login gate incl. the static
  data via Caddy `forward_auth` → `/auth`, 2026-09-28; `GEO_SCOPE=DE`): 9 GB version, tiles
  2 906 MB complete from z12 (2026-09-22), 4 139 625 points + 1 355 820 register companies +
  601 034 site polygons; PfA potentials nested in the full tier. Push: `PUSH_BUILT=1
  scripts/serve_push.sh badserver1:/opt/geo-company DE` then restart the api container.
- **Download crash fixed 2026-11-11 (live on badserver1):** a large area selection got the API
  killed for memory 8 times (DuckDB default limit = 80 % of the machine; exports written to
  the memory-backed `/tmp`) and then returned HTTP 500 (overflow dir `.tmp` on a read-only
  root). Now: `SERVE_API_MEMORY_LIMIT` 3GB (2GB was too little — the id/display tables take
  ~1.5 GB at rest), overflow + export files on the disk volume `api-scratch:/scratch`,
  on-the-fly csv/parquet capped at `SERVE_API_MAX_EXPORT_ROWS` 500 000 (HTTP 413 + pointer to
  `/v1/extracts`), filtered exports unsorted (files are already in state/district/id order),
  polygon selections via temp table `t_sel` + explicit sort, page shows the error instead of
  saving it as a file, `/v1/extracts` links follow `X-Forwarded-Proto`. Peak 3.7 GB under
  load. Code deploy without a commit: rsync the changed files, `docker compose build api`,
  `docker compose up -d api` (the server checkout then shows them as modified until the
  commit is pulled: `git checkout -- . && git pull` there).
- A0–A5 + B1 (IED) + B2 (Abwärme/PfA) + B3 (Overture) + B5 (MaStR, B5.1 refactor) done:
  DE table **4 139 625 companies** (2026-09-04, after items 4 + 5), 5 sources, `is_industrial`
  ≈ 370 k. B4 (Foursquare) deferred as redundant.
- **B5 MaStR:** data present since 2026-08-31 (`data/raw/mastr/mastr.db`, 11 GB, zip + .bak
  kept); kW floors ≥ 50 kW (PV/storage ≥ 100 kW); B5.1 (2026-09-04): per-unit
  `mastr_tech_detail`, no kW sums; `business_subtype` NULL; WZ 2025 in `mastr_wz_*` +
  `mastr_wz_code` (Destatis file `data/raw/wz2025/`). Storage kWh: the plant-level table
  (AnlagenStromSpeicher → open-mastr `storage_units`) was re-parsed 2026-09-07 from the kept
  zip (`data/raw/mastr/reparse_storage_units.py`, date-pinned, no download); the adapter
  fills `NutzbareSpeicherkapazitaet` from the plant via `SpeMastrNummer` (2 964 of 2 964
  units ≥ 100 kW). Zip backup: `data/raw/mastr/Gesamtdatenexport_20260827.zip.bak`.
- **Resolve engine vectorised 2026-09-04:** DE merge 44.6 h → ~2.5 min end to end, output
  identical (see queue item 2). Reference copies of earlier merges were deleted 2026-09-07;
  validate matcher changes by keeping a copy of the current merge before the change.
- Git: user makes every commit; Claude stages code + CLAUDE.md only (never spec/plan .md).
  Untracked-by-decision: old consumer scripts (`scripts/build_*`, `app_bokeh_companies.py`),
  plan .md files, `.commit-messages/`, `.playwright-mcp/`.
- Canonical preview: `data/previews/companies_merged_DE_industrial.html` — regenerate with
  `uv run --extra viz python scripts/preview_layer.py data/geoextract/companies_merged_DE_4326.parquet
  --states hamburg,schleswig-holstein --out data/previews/companies_merged_DE_industrial.html`
  (full data, never sampled; per-dataset toggle rows, MaStR per-technology toggles, name
  search, pinned cards, website links). ~16–40 MB: too big for SendUserFile, share via
  `python3 -m http.server` + ngrok from `data/previews/` (keep only that file there).

## Next steps saved for later sessions (user 2026-12-23 — each needs its own go)

Websites, goal "100 % settled answers" (state and numbers: stage 3i block above):

1. **Hand check of the open PfA (waste-heat platform) names** listed in
   `data/exports/pfa_rows_without_website_<date>.xlsx`: record the site, or "no website
   exists" (`web tophit --hand FILE --unconfirmed`). Thirteen are private persons or names
   without a legal form — a person has to decide them. Closes PfA.
2. **Google Places text search, free trial** on 1 000 open ordinary companies (returns a
   website field; ≈ 35 dollars per 1 000 requests after the 1 000 free ones; hit rate and
   the price for the website field are unverified). Needs an API (application programming
   interface) key from the user; nothing is wired into the code yet.
3. **Paid Google search (Serper)** — run on 2026-12-23, see the block "Serper round" above.
4. **Settle the ≈ 7 400 energy project companies** (wind / solar / biogas companies of a
   manager; most have no site of their own). Options: a wider seat link (today it needs the
   seat street + postcode in the cached imprint of the shared domain), or a label
   "project company, no own website" like `presumed_private`. Either needs a hand sample
   first — in the sample of 2026-12-23 only 9 of 25 project companies with a private
   mailbox could be decided, so a rule on the mailbox alone does NOT work.
5. **Commercial company databases** through the institute (North Data, Implisense,
   Creditreform, Orbis), together with the licence request for company size
   (`company-size-plan.md`); coverage and price unverified.
6. NOT recommended: language-model judgement of the remaining 3 498 cases of WZ (German
   industry classification) divisions 35 / 01 / 68 (≈ 38 million tokens for ≈ 370 names).

More websites and more entities (user 2026-12-28 — saved, each needs its own go):

- **Language-model judgement of the "not confirmed" MaStR names** (≈ 2 100 names with a
  living site whose imprint could not be read; `web tophit --source mastr --unconfirmed
  --deep --cases`, then Opus batches). For PfA the same step settled 193 of 211 names.
  Estimate ≈ 25 million tokens.
- **Search for the IED operating companies without a site**: ≈ 1 400 open IED plant names
  have an operating company (raw field `Muttergesellschaft`) that has no verified site in
  the table; one search per distinct company (≈ 900), then `web siblings` again.
- **Presumed-no-website rule for IED persons / farms** (≈ 1 980 open names without a legal
  form; activity "intensive livestock") — needs a hand sample first.
- **Common Crawl imprint mining**: read the imprints of the 5.02 million `.de` domains of
  the index (`web/ccindex.py`) in bulk → legal name, address, register number, VAT ID
  (value-added-tax number) and website in one step. Largest potential for new entities
  WITH a website; millions of fetches, a project of its own.
- **Wikidata query**: all German organisations with an official-website entry (P856), not
  only the items our table already links. Small download, free licence, larger firms.
- **Foursquare Open Places** (website field; deferred as B4, redundant with Overture).
- **Member lists of chambers and associations** (VDMA machinery, VCI chemicals, ZVEI
  electrical, BDEW energy / water, VKU municipal utilities, WV Stahl steel, BV Glas, VDP
  paper, BVE food, BDE / bvse waste, VDZ cement, GKV plastics, BDG foundries, WSM metal
  processing …): firm name + website, often town; terms of use differ per list and must be
  read first. Value: a SECTOR label by membership and a website; no addresses of plants.
- **Emissions-trading installation list** (DEHSt, ≈ 1 700 installations: operator,
  activity, verified CO₂ per year) and **GLEIF** (legal-entity identifiers with direct and
  ultimate parent — already downloaded): no website field; value = emissions per site and
  the parent of a project company (parent → group site).
- Checked 2026-12-28 and NOT worth a route: matching the operators' register number and
  VAT ID against the cached imprints. The imprint stage had found those sites already
  (≈ 7 000 names each, 96 % the same domain); for open names it leaves 92 (VAT) + 137
  (register number) hits, the latter mostly number collisions.

**Association member lists + emissions trading FETCHED 2026-12-28 (user go; raw files
only, NOTHING written to the merged table yet — the integration needs its own go).**
- `data/raw/associations/<key>/members.csv` (+ `pages/`, request log), 20 lists, 12 764
  rows, ≈ 330 MB fetched, columns `association, member_name, site_name, street, postcode,
  town, state, country, website, category, membership_type, profile_url, source_url,
  extra` (no personal contacts): vdma 3 577 (full address), bdew 2 145 (town + state), vci
  1 703 (postcode + town), bsw 995, bvse 908 (30 material labels), agfw 742, vda 615 (three
  maker / supplier groups, no address), biogas 437 (65 activity labels), spectaris 376, ik
  296, milch 174 (per plant, products), guss 162 (materials, processes), papier 113,
  prok 113, stahl 95 (51 plants with plant type + coordinates), glas 82 (glass type),
  keramik 78, kalk 77, zement 39, en2x 37. VCI and BDEW exclude their letter pages in
  robots.txt; read on the user's word that this is cleared. Not usable, as researched:
  VKU, BDE (no public list), ZVEI, DVGW (names only), umbrella bodies, chambers (IHK: no
  public nationwide database, paid data without website field; crafts: opt-in only).
- `data/raw/ets/`: `installations_DE.csv` (Union Registry of the European Commission,
  snapshot 2026-12-23, CC BY 4.0: 2 774 stationary installations with operator, street,
  postcode, permit number = DEHSt file number, activity; + 824 maritime, 712 fuel, 222
  aircraft entries), `emissions_DE.csv` (verified emissions 2005–2025, allocation,
  surrendered units, 50 950 rows), `dehst_2025.csv` (the DEHSt PDF list, 1 817 rows;
  parsed with the system's `pdftotext`; no reuse licence stated), `source/SOURCES.md`.
  NOT in the official files: coordinates, parent company, NACE code; the E-PRTR number
  is filled on 247 rows only, so it is no join key. euets.info has coordinates + NACE
  (59 MB, state October 2024) but states no data licence — not downloaded.
- Match counts (scripts `match_members.py`, `match_ets.py` in the session scratchpad;
  exact normalised name + postcode / town / same domain, a bare name only when rare):
  members matched 7 818 of 12 764 rows (4 496 with postcode); where both sides have a
  site, 6 096 of 7 426 are the same registered domain (82 %); 2 876 member rows would give
  a site to a table entity without a settled one — but only 91 MaStR, 46 IED and 2 PfA
  names; 4 946 rows not found by name (2 524 with street + postcode). Emissions trading:
  of 1 774 installations with emissions in 2023–2025, 1 626 match by postcode + name
  (IED 1 381 of all matched), 124 only by operator name elsewhere, 24 new.

**Stage `geoextract attach` (`attach.py`, `sources/associations.py`, `sources/ets.py`),
2026-12-28 evening (user go; DE table written, NOT on badserver1, no served DE build yet).**
- RULE (user 2026-12-28): every source must be re-downloadable and is refreshed at least
  once a year. Fetch scripts live in `scripts/fetch_sources/` (`associations/<key>.py`,
  `associations/refresh.sh <key>`, `ets/fetch_ets.sh`); the catalogue of ALL sources with
  address, licence, size, date and refresh command is `scripts/fetch_sources/README.md`.
- `geoextract attach --scope DE [--sources associations,ets] [--dry-run]`: no entity
  resolution. Match order: name + postcode; name + town or same domain; close name (ratio
  ≥ 90, or one name contained word by word in the other) or same domain + shared word
  inside the postcode; a rare bare name (≤ 3 rows) only when one side has no postcode;
  last, for located records, a close name within 500 m (1 500 m for installations).
  A record id joins `member_ids`, the source joins `source` — the serve build nests the
  record automatically (`SERVE_SOURCE_PREFIXES`: `assoc_`, `ets_`). An installation goes to
  ONE row (industrial-emissions row first), so emissions are never counted twice; a
  membership goes to every row of the company (≤ 50). Unmatched records with a location
  (own coordinates, else the offline address index) become new rows with `source` =
  `associations` / `ets`; a closed installation (no emissions since 2021) is not appended.
  A member-list website is written only where the row has none (`website_source =
  associations`, `website_kind = own`, unverified). Idempotent: a run removes what its
  earlier run wrote (not the `is_industrial` flag it raised). Run both sources together.
- New public columns (extras, `SERVE_EXTRA_PUBLIC`): `assoc_keys` ("vci+vdma"),
  `assoc_category`, `assoc_wz_hint` (WZ 2025 division / group suggested by the membership;
  none for supporting members and for mixed associations — a hint, not a classification),
  `ets_ids`, `ets_activity`, `ets_group`, `ets_emissions_t` + `ets_emissions_year` (newest
  reporting year, summed over the row's installations), `ets_nace_rev2` (euets.info, from
  the carbon-leakage lists — NACE Rev. 2, not WZ 2025). Yearly emissions 2005–2025 per
  installation: `src_ets/ets_raw_DE.parquet`, shown on the card as verbatim records.
- euets.info (59 MB, state October 2024, no data licence stated; downloaded on the user's
  word that the author agrees): gives coordinates for 2 682 and a NACE code for 2 484 of the
  2 774 installations. Its parent-company and E-PRTR columns hold years, not names — unused.
- Map page / served build: dataset rows "Associations" (one button per association) and
  "ETS" (activity groups energy / metals / minerals / chemicals / paper), tile properties
  `asn` and `ets`, card lines for memberships and emissions. Validated on Bremen (served
  build without tiles: 236 rows with a membership, 19 with an installation).
- **DE result:** 4 139 625 → **4 141 262 rows**. Associations: 8 551 of 12 743 records
  linked to 17 324 rows (by postcode 4 489, town / domain 2 814, close name 977, bare name
  271, location 16), 1 502 rows appended, 302 websites written on rows that had none
  (+ 1 378 on the new rows). Emissions trading: 2 240 of 2 774 installations linked to
  1 611 rows, 135 rows appended; all 264.3 Mt of 2025 sit on rows (energy 178.5, metals
  42.7, minerals 26.4, chemicals 12.8, paper 3.9). Names with a membership: MaStR 2 900,
  IED 860, PfA 744; with an installation: IED 680, MaStR 559, PfA 293. 4 301 existing rows
  became `is_industrial`. Check against the backup: no existing website lost or changed,
  no imprint verdict changed. Backup `*.pre_attach.parquet` (also for Bremen).
- **Imprint check of the member-list sites, 2026-12-29:** `geoextract attach --scope DE
  --verify` (`attach.verify`) judges ONLY the rows with `website_source = associations`
  through the shared imprint cache — never run plain `web impressum` for this, it
  re-judges every own-website row. 1 661 rows / 1 565 hosts (1 217 fetched, 11 min):
  **verified 1 070** (name + postcode 830, name 240), mismatch 107, no imprint 133, wrong
  postcode 61, forwards elsewhere 73, blocked / robots 110, dead / parked / error 107.
  Unconfirmed sites stay with their verdict.
- Fetch scripts of the older sources moved into the repository the same day:
  `scripts/fetch_sources/mastr/` (segmented export fetch, parse, storage re-parse, README),
  `registers/fetch_handelsregister_2022.sh`, `fetch_static_files.sh` (register dump 2019,
  GLEIF, Common Crawl, WZ key, sEEnergies, VG5000 — three addresses were not written down
  at download time and are marked "check first"). None of them was run again.
  Missing for a yearly refresh of OSM / MaStR: a carry-over step that moves the website
  results (verdicts, hand checks, group links, candidates) to the rebuilt table.
- Open: the member lists are not yet in the canonical preview
  (`scripts/preview_layer.py`); hand sample of the links not done (two samples read by
  name only).

**Round 2026-12-30 (user go for five steps; DE table written, NOT on badserver1).**
- Second imprint pass for the rows with a membership (`web recheck --scope DE --source
  associations --no-archive`, 26 min; 278 hosts plain, 407 through the headless browser):
  271 rows newly verified, 1 154 → group (the imprint names another entity; 956 of them
  had the verdict `mismatch`). No verified site lost.
- **Stage `geoextract carry --scope DE --from <old …_4326.parquet> [--dry-run]`
  (`carry.py`)** — the carry-over step for a yearly refresh of OpenStreetMap / MaStR.
  Pairs old and new rows: same id → shared member id → name key + postcode (unique in the
  new table) → name key unique in both; the first two need name agreement (ratio ≥ 85).
  A settled old result brings its whole website block (a different site of the new
  extract becomes `website_candidate`); an unsettled old site never replaces a new one;
  `website_absent`, candidates, `legal_name`, `legal_form` only where empty. Old rows
  with a result and no new row → `geoextract/eval/carry_unmatched_<scope>.csv`.
  Order after a refresh: `extract` → `attach` → `carry` → `register match` → `register
  forms` → `web siblings` → `web settle` → serve build. Check on the real table (20 % of
  the result rows given a new id, nothing written): 155 930 of 159 518 settled sites
  reproduced; 89 % among the rows that lost their id. Never run on a real refresh yet.
  Known gap: when several old rows map to one new row, the losers appear in the
  unmatched list.
- The download addresses that were not written down (register dump 2019, GLEIF, VG5000,
  Common Crawl) were confirmed by a header request, no download; sizes equal the files in
  use. GLEIF's `latest.csv` forwards to the day's zip, so the script takes that address.
- **Stage `geoextract web operators --scope DE` (`web/operators.py`)**: website of the
  IED operating companies (raw field `Muttergesellschaft`) that have no verified site in
  the table, from cached search answers only; result in `web/ied_operator_sites.parquet`
  (no table write). `web siblings` route `ied_parent` uses these sites like donors.
  961 Serper queries (961 credits, ≈ 28 800 left) → 897 companies with an own-looking
  hit → **194 accepted** (37 by imprint, 97 by title, 60 by a mention on a domain that is
  the company's name). `ied_parent` rows 269 → 439. Sample read by name and domain only.
- **Language-model judgement of the unconfirmed MaStR names** (`web tophit --source
  mastr --unconfirmed --deep --cases`, 5 h, 15 757 pages: 66 names imprint-verified by
  the deep read itself; 2 121 cases → 142 batches of 15, one Opus subagent each through
  three coordinator agents in waves of ten, ≈ 24 million tokens, ≈ 165 000 per batch):
  own 716, group 335, none 190, unclear 880 → **989 names written**, 946 left for a hand
  check (most: no page of the site could be read), 184 "none" without a change.
  30 written verdicts read: plausible; several rest on a search snippet, an e-mail
  domain or background knowledge of the group, not on a page read.
  Files in `~/.claude/jobs/14a91bc8/tmp/`: `judge_u/`, `r1230/` (cases, verdicts, review
  lists, run scripts), `make_batches3.py` (three-digit batch names).
- **Numbers 2026-12-30:** MaStR 58 477 names → **settled 45 085 (77.1 %, was 75.3 %)**,
  verified 23 951, own by language model 1 149 (was 479), group by language model 491,
  search hit 693; open 13 392 (no website 11 623, **not confirmed 1 117, was ≈ 2 100**,
  dead / other 650). With WZ code 46 816 → settled 36 636 (78.3 %), verified 19 560
  (41.8 %). IED 8 558 names → settled 4 955 (57.9 %), verified 3 106, group 1 250 (was
  1 144), open 3 603 (was 3 794). PfA 3 766 names → settled 3 731, verified 2 627, open 35.
  Backups: `*.pre_recheck_assoc`, `*.pre_mastr_unconf`, `*.pre_ops`, `*.pre_unconf_judge`.
- **Hand checks and hand samples the same day (user go; Opus subagents that open the
  pages; folders `h6m`, `h6p`, `h6v`, `h6i`, `h6l`, `h6r` in the job folder; served
  version rebuilt BEFORE these, upload to badserver1 failed on name resolution).**
  - Sample of 50 judged MaStR names: 28 right, 2 right with the other relation, 3 wrong,
    17 undecided (site refused the fetch) → 91 % of the decided. Sample of 50 operator
    sites: 26 right, 12 are the parent's site (fine for a group link), 3 wrong, 9
    undecided; the 3 wrong ones (`sontheimer.org`, `gefluegelhof-schubert.com`,
    `bdsav.de`) were taken out of `ied_operator_sites.parquet`.
  - Sample of 100 association / emissions-trading links: 95 same, 2 same group,
    0 different, 3 undecided (installation at another address of the same operator).
  - Sample of 100 open IED names without a legal form: persons 42 of 43 no website,
    plant names 24 of 40 run by a company / district with a site (17 by search result
    only), 16 undecided. → **`web settle` route `ied_person`** (`settle.plan_ied_person`,
    `person_name`): activity 6.6 (intensive livestock), a private person's name
    ("Surname, First name" or 2–3 name words with a first name learned from the comma
    forms), no legal form and no site on any row → `presumed_private`. 793 names. It runs
    inside every `web settle` run whatever `--source` (the run resets all presumed rows).
  - Hand check of the 946 MaStR names the judgement left open: stopped after 153 names
    (88 % undecided: the sites cannot be read by the agents either). Test instead: plain
    `http://` and https without certificate check (the imprint stage gives up on a
    certificate error and never tries http) → 105 of 946 hosts readable, 805 not, 36
    robots; of the 100 read by Opus, 66 are hoster placeholders / parked pages, 9 a site.
    Written: 5 own, 15 group, 72 "no website exists" (the placeholder site kept as
    candidate). 35 PfA names: 6 written (1 own, 5 group), 25 undecided, 4 held back;
    the seven private persons stay open (no web trace).
  - **Numbers after it:** MaStR 58 477 names → settled 45 181 (77.3 %), verified 23 951,
    open 13 296 (not confirmed 1 025). IED 8 558 → **settled 5 749 (67.2 %, was
    57.9 %)**, verified 3 106, presumed no website 803, open 2 809. PfA 3 766 → settled
    3 738, verified 2 627, open 28. Backup `*.pre_hand6`.
  - Proposed, NOT built: http / broken-certificate fallback inside the imprint stage for
    all datasets; hand check of the ≈ 300 open IED plant names (landfills, heating
    plants → operator's site); grounds surface from OSM buildings and site polygons
    (Bremen measurement: rows with a surface 50.7 % → ≈ 83 %; `r1230/surface_bremen.py`).
- **Imprint fetcher fixes + IED plant hand check, 2026-12-30 afternoon (user go; ON
  badserver1: served version rebuilt, pushed, API restarted, four live rows checked).**
  - CORRECTION of the note above: the imprint stage DID try plain http after a
    certificate error. The 105 "newly readable" hosts had the cache status
    `no_impressum` — their home page was a hoster's default page. Three real faults were
    found and fixed in `web/impressum.py` (shared by every stage and dataset):
    (1) `decode`: UTF-8 first — a server that sends no charset made `requests` assume
    Latin-1, so every umlaut became two wrong letters and the name could not match
    (7.8 % of the cached imprint texts); `repair_cache` puts the cached texts right
    without network (5 176 repaired; `web recheck` calls it on every run).
    (2) `placeholder`: default pages of hosters / web servers (IONOS "Diese Domain ist
    bereits registriert", Plesk, nginx, one.com, webgo, Alfahosting …) → status `parked`;
    a company's own "under construction" page with its address is not one. `web recheck`
    writes `no_impressum → parked`.
    (3) last fetch try without the certificate check when https and http both fail
    (3 % of 400 hosts cached as dead answered only that way; 32 % answered normally —
    "dead" is often transient). Tests: `tests/test_web_impressum_fetch.py`.
  - Applied to MaStR, PfA, IED and association rows (`web hunt --routes revive` on 1 691
    dead hosts, 63 min: 525 alive again, 131 rows verified; `web recheck --no-browser
    --no-archive` per dataset: ≈ 53 rows verified, 112 → parked). NOT applied to the
    OSM / Overture rows: `web recheck` turns every `mismatch` / `plz` row into a group
    site, which was never decided for those datasets.
  - Hand check of the open IED plant names without a legal form (357 names outside
    livestock; 24 Opus subagents, each row with its six cached Google hits, so no search
    budget was needed): own 33, group 271, no website 8, unclear 44. Written only when a
    page was read (234 of 331; 98 by search result only stay open) and an independent
    fetch of that page found the town, postcode or a name word (224 of 234 pages
    answered, 216 carried one): **276 names written** together with the decided rows of
    the morning sample (194 group, 28 own, 54 no website). Files `h7i/`, `r1231/`.
  - **Numbers:** MaStR 58 477 names → settled 45 274 (77.4 %), verified 24 012 (was
    23 951), open 13 203 (not confirmed 996). IED 8 558 → **settled 5 988 (70.0 %, was
    67.2 %)**, verified 3 109, hand check own 35 / group 208, no website exists 53,
    presumed 764, open 2 570 (no website 2 356). Backups `*.pre_fetchfix`, `*.pre_hand7`,
    `web/impressum_cache.pre_fetchfix.parquet`.
  - **OSM / Overture rows (no register dataset): website state, counted 2026-12-30.**
    3.34 million named rows; a website given by the source on 2.46 million, of which
    2.34 million (≈ 1.52 million hosts) were NEVER imprint-checked — the imprint stage
    ran on industrial rows only. Named industrial rows 122 836: imprint-verified 41 588
    (33.9 %), checked but not confirmed 22 134, dead / parked / forwards 10 560, never
    checked 4 832, group 730, no website 42 992 (36 299 OSM-only, mostly names without
    a legal form). Stages run on them: imprint (industrial), contact data (`--all`),
    domain guessing, Common Crawl, free search for the register-backed subset. Never
    run: second imprint pass, revive, top-hit stage, siblings, settle, judgement, hand
    checks, paid search.
  - **Map sources (OSM / Overture): goal and first steps, 2026-12-30 evening (user
    decisions + go; DE and Bremen tables written, NOT on badserver1).** Goal: every named
    LOCATION of an organisation (anything that employs people and uses energy; no
    industrial filter — the NACE step decides that later) ends with a settled website
    answer, by the same tiers as the register datasets. Free search only; companies of
    the commercial register without a map entry come later. Plan of six steps:
    `~/.claude/plans/6a4b98c9-80b5-4ca8-8ddc-e43d95d49344-drafts/plan-for-review.md`.
    - Step 1 DONE: `geoextract register kinds --scope DE` (`register/entitykind.py`),
      contract columns `entity_kind` (organisation | object | unclear) +
      `entity_kind_source` (dataset | legal_form | register | category). A register
      dataset among the sources, an organisation's legal form or a register match →
      organisation; category in `OBJECT_SUBTYPES` (substation, generator, tank, silo,
      charging point, ATM, parcel locker, station, monument, park …) → object; holiday
      flats, castles, rows without a category → unclear. DE: organisation 3 313 658 rows
      (named 3 232 084), object 708 241 (named 100 568), unclear 119 363. Run it after
      `register forms`. Map-only named rows 3.34 million: legal form known 0.66 million,
      trade names 2.67 million; site given by the source and never checked 1.83 million
      organisation rows; no website 798 134.
    - Step 2 DONE (hand sample, 200 given sites opened by Opus agents, `h8g/`): of 161
      decided — own 67 %, chain / parent 14 %, dead 12 %, wrong 4 %, social-media or
      portal page 3 %; 39 undecided (site refused the fetch). Right: OSM 85 %, both
      96 %, Overture 72 %. A given site is NOT settled by itself. One given address
      carried a query string asking for `/proc/self/environ` (an attack string someone
      put into the source data) — given addresses are data, never to be trusted.
    - Step 3 trial DONE on Bremen (`web impressum --scope bremen --all --workers 16`):
      12 479 hosts in 66 min (3.2 hosts per second). Map-only organisation rows with an
      own site (18 079): **imprint-verified 50.5 %** (name + postcode 31.9, name 18.6),
      dead 17.5 % (partly transient — the revive route follows), no imprint page 9.7,
      imprint names another entity 6.2 (+ 3.6 postcode only), forwards elsewhere 5.0,
      refused 6.2, parked 1.2. Rows with a legal name 4 217 → 10 297, register number on
      5 471. Germany by the same rate: ≈ 1.5 million hosts → ≈ 5.5 days of fetching, and
      the imprint cache (one parquet file read and written whole, + 36 MB for Bremen)
      would grow by ≈ 4.4 GB — it must be split into parts before the Germany run.
    - Paid-search SAMPLE (1 997 Serper credits, ≈ 26 800 left; `serper_targets_map.csv`,
      judged by a dry run of `web tophit` on a small side table `mapsample`): of 1 927
      names without a website 297 accepted (15.4 %) — imprint 67 (3.5 %), title 97,
      site mention 133; with a legal form 23 %, trade names 14.5 %; 1 311 names had an
      own-looking hit in the first three places.
    - **TODO, security (user 2026-12-30, very important; BEFORE any bulk fetch of given
      addresses, i.e. before the Germany imprint run):** a URL screen that tests every
      address before it is requested. It picks out addresses that carry an attack string
      (path traversal such as `../` or `/proc/self/environ` also in encoded form, script
      or SQL fragments, shell characters, embedded credentials, IP-literal or internal
      hosts, odd ports, control characters …), does NOT call them, and saves them with
      row id, source and the reason in a file for later analysis. Purpose: no hostile
      address is ever requested without our knowledge. Applies to every stage that
      fetches (imprint, recheck, hunt, top-hit, contact, operators) and to addresses
      found on fetched pages (imprint links, redirects).
      **BUILT the same evening (user go):** `web/urlscreen.py` (`check(url)`, pure: scheme,
      user info, IP-literal / internal host, port 80 / 443 only, control characters,
      then 10 payload rules on every percent-decoding layer; `record()` appends each
      refusal to `data/geoextract/web/url_screen_log.jsonl` with stage, rule, severity
      `attack` | `malformed`, matched text) and `web/safefetch.py` (`session(stage)`:
      screen on the first request AND every redirect hop; connection guard — the socket
      connects only to a tested, globally routable address, so a public name that
      resolves to 127.0.0.1 / the router / a metadata service is refused; no proxy or
      stored credentials from the environment; at most 5 forwards; `read_capped`: byte
      limit on decompressed bytes + 45 s for the whole answer; `BrowserGate`: local
      forward proxy the headless Chromium must use for every connection, plus hardening
      switches; the address goes to Chromium only after the screen, behind `--`).
      Wired into imprint, recheck, hunt, top-hit, operators (all through these). Plain
      sessions remain only for fixed addresses of ours (search service, Internet
      Archive, Wikidata). A refused address counts as a failed request — never fetch
      it "to check". Tests: `tests/test_web_urlscreen.py`, `tests/test_web_safefetch.py`.
      Audit of all 4.9 million addresses held (table, search caches, imprint cache;
      `eval/url_screen_audit_2026-12-30.csv`): ≈ 1 600 refused, almost all malformed
      (IP-literal hosts, broken host names, double encoding, line breaks); real planted
      attack strings: 4 in the table (two `?T=/proc/self/environ` on schwarzenfeld.de,
      one on drk-eu.de, one script fragment on awo-nr.de; all OSM / Overture, never
      requested in full by us) and ≈ 10 among search results (SQL probe on
      creed-ev.com, `?L=/.env` on egn-ueckermuende.de, script fragments). The top-hit
      stage requests the first hits of a candidate in full and kept no request log, so
      2–3 of those (rank 1: egn-ueckermuende.de, novatechgmbh.com) were probably
      requested by earlier runs — typical scanner leftovers a search engine indexed,
      answered like a normal page. One earlier redirect led our fetcher to 127.0.0.1
      (annette-lampen.de). Research report: `reports/Safe URL fetching for crawlers.md`.
      Done the same evening (user go): `urllib3` 2.7.0 → 2.8.1 (`pyproject.toml` floor
      `urllib3>=2.8.1`; the research counted ten advisories in 2026, mostly
      decompression); map page: `integrity` (sha384) + `crossorigin` on the three files
      from cdn.jsdelivr.net — a new library version needs new values — and the API
      sends `Content-Security-Policy` for `/` (`api.PAGE_CSP`: scripts only from this
      server and the library host, connections only to this server and the base-map
      tiles) plus `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` on
      every answer. Checked in Chrome on the local Bremen map: libraries load, no
      policy violation. A new outside address in the page (other base map, another
      library host) must be added to `PAGE_CSP` or the browser blocks it. Not on
      badserver1 until the commit is pulled and the image rebuilt.
      Still open (each needs a go): never run the browser stage as root on badserver1; blocklist of known
      malware hosts (licences depend on non-commercial use); formula-safe Excel
      exports; language-model agents that read pages get no shell and no secrets.
    - Not built, each needs a go: split imprint cache + Germany imprint run; the rule
      for "imprint names another entity" on map rows; revive + second imprint pass for
      map rows; chain copies (`web siblings` for osm / overture); free-search plan for
      the rows without a site.
    - **Bremen round 2026-12-30 night (user go for four points; Bremen table written,
      DE table untouched, nothing on badserver1; the Germany imprint run waits for the
      user's word).**
      - Imprint cache split: `web/impcache.py` keeps it as 256 parquet parts under
        `web/impressum_cache/part_NNN.parquet` (part = checksum of the host modulo 256);
        `read(data_root, hosts=…, columns=…)`, `upsert` (rewrites only the parts
        concerned), `hosts`, `split` (automatic on first access; old file kept as
        `impressum_cache.pre_split.parquet`). 231 254 hosts, 540 MB. Imprint, recheck,
        hunt, contact, settle use it. Known limit for Germany scale: contact, settle and
        the imprint-text route of hunt still read the whole cache. Old scratch scripts
        that open the single file must switch to `impcache.read`.
      - `web recheck --no-group` and `web hunt --no-group`: an imprint that names
        another entity stays undecided (no `website_relation = group`). ALWAYS use the
        switch for OSM / Overture rows — the rule for them is not decided (the revive
        route had written 134 group claims on Bremen map rows; taken back).
      - Browser step repaired. Since the forward proxy (`safefetch.BrowserGate`) exists,
        Chromium reports `ERR_TUNNEL_CONNECTION_FAILED` instead of
        `ERR_ADDRESS_UNREACHABLE`, so the wait-and-retry of `render()` never fired: after
        ≈ 150 browser calls this machine's line refuses new connections (errno 113 / 101)
        and the step found 46 imprints on 2 080 hosts. Now the gate itself paces new
        connections (`GATE_PACE_S` 0.03 s) and, on errno 101 / 113, holds all
        connections 12 s and retries up to 3 times (`_gate_connect`; counters in
        `safefetch.GATE_ERRORS`, printed by recheck when not empty). Same hosts after
        the fix: **397 imprints on 1 965 hosts** in 75 min (≈ 2.3 s per host).
      - Bremen numbers, map-only organisation rows with an own site (18 079), after
        revive (2 920 dead hosts → 523 alive, 46 min) + second pass (plain 156 imprints
        on 1 506 hosts) + repaired browser step: **imprint-verified 9 139 → 10 338
        (57.2 %, was 50.5 %)**: name + postcode 6 426 (35.5 %), name 3 912 (21.6 %);
        dead 2 454 (13.6), imprint names another entity 1 266 (7.0), no imprint page
        1 221 (6.8), forwards elsewhere 961 (5.3), postcode only 682 (3.8), refused 648
        (3.6), robots 283, parked 225. Verified by source: both 1 466 of 2 267, OSM
        1 459 of 2 266, Overture 7 413 of 13 546. No site lost, no verified row lost.
      - Hand sample of 100 "imprint names another entity" Bremen map rows (10 Opus
        agents, `h9e/`): operator's own site 32, chain / parent 25, host body 4,
        unrelated 22, dead 4, undecided 13 → of 87 decided 70 % right site, 25 %
        unrelated. Rule candidates (right / unrelated / dead accepted): domain carries a
        name word (`tophit.label_related`) 34 / 4 / 3; host used by ≥ 3 rows 27 / 5 / 0;
        either of the two 50 / 9 / 3. The wrong ones under "shared host" are portals
        (`apotheken.de`, `beautinda.de`, `denkmalpflege.bremen.de`). PROPOSED, not
        built: accept as group when the domain carries a name word or the host serves
        ≥ 3 rows, with a portal filter; the rest stays undecided.
      - **Stage 3j `geoextract web chains --scope X [--donors DE] [--dry-run]`
        (`web/chains.py`)**: chain copies for map rows without a website (named map-only
        organisation rows, no hand-checked "no website"). A name with ≥ 5 donor rows in
        ≥ 3 places whose sites agree to ≥ 70 % on one domain that belongs to the name
        gives that domain to its rows without a site (`website_kind = chain`,
        `website_relation = group`, `website_source = chain_name`, no imprint verdict);
        a chain with < 20 donor rows only reaches postal regions (first two digits)
        where it has a branch. Idempotent. Bremen written: 6 620 rows without a site →
        **251 rows** (192 chain names, evidence counted in the DE table). Germany dry
        run only: 798 134 rows → 26 433 rows (dm 950, Edeka 911, Vodafone 640, KiK
        571 …); sample read by name and domain only.
      - **Stage 3k `geoextract web kin --scope X [--review FILE] [--dry-run]`
        (`web/kin.py`, user go 2026-12-30 night)** — the rule for "imprint names another
        entity" on map rows (given site, verdict `mismatch` / `plz`, organisation):
        `website_relation = group` when the domain carries a distinctive word of the
        name (`tophit.label_related`) or another row on the same host shares a
        distinctive name word (branches of one chain; a portal fails this by itself,
        "Apotheke" is generic). On the hand sample: 44 right / 4 unrelated / 3 dead
        accepted, 17 right / 18 unrelated left undecided. Verdict unchanged, an
        ESTIMATE; idempotent (takes back its claims that no longer pass). Bremen: 1 896
        rows → 1 092 group, 804 undecided. DE (only the industrial map rows were ever
        checked): 1 951 rows → 705 group, 1 246 undecided; 79 older group claims on such
        rows did not pass and were taken back (site kept, relation empty).
      - Chain copies written to the DE table 2026-12-31: 26 433 rows (2 500 chain names).
        Backup `companies_merged_DE_*.pre_chains.parquet` (also before the kin rule).
      - Counted 2026-12-31 (`r1231/overview_kinds.py`): named rows 3 452 015 =
        organisation 3 232 084, object 100 568, unclear 119 363 (96 981 without any
        category, 14 238 holiday flats). Named rows with an own site never
        imprint-checked: organisation 1 839 064 rows / 1 460 610 hosts, unclear 72 447 /
        68 403, object 12 266 / 10 201. `web impressum --all` has NO `entity_kind`
        filter yet — a switch for "organisations only" is proposed, not built; it would
        skip 62 527 hosts.
      - **Before the Germany run, 2026-12-31 (user go):** `web impressum --organisations`
        (`impressum.run(kinds=("organisation",))`): only rows of entity kind
        organisation — user rule: NO imprint check on objects, places or unclear rows.
        ALWAYS pass it for the map sources (Bremen: 921 of 19 367 own-website rows left
        out). The imprint run no longer holds the imprint texts in memory (verdicts
        need the extracted fields only; checked: 0 of 2 903 verdicts differ). Narrowed
        cache reads: contact (three columns for planning, full records only for its
        candidate hosts), hunt (a run of the revive route alone reads only its hosts),
        settle `seat` (texts of the wanted domains only), `seat_wide` (five columns —
        still every text). Not narrowed: hunt routes `email`, `imprint_text`, `guess`.
      - Hand sample of 200 (10 Opus agents, ≈ 1.1 million tokens, `h10/`): the 96 981
        named Overture rows WITHOUT any category (kind `unclear`, 84 453 with a site) —
        94 of 100 are organisations (insurance agents, lawyers, craftsmen, clubs), 4
        places, 2 undecided; their sites: own 52, operator / insurer 6, unrelated 6,
        dead 12, not opened 17, none 7. The 4 986 map-only `power` rows of kind
        organisation — 72 of 100 are plants without staff (OSM `power=plant` 56 of 58,
        substations 6 of 6, Allego charging points), 27 organisations (Overture
        utilities and energy companies 22 of 32). The 53 353 "power" rows without a
        subtype are all MaStR rows, not map rows.
      - **Kind rule changed 2026-12-31 (user go; `register/entitykind.py`, applied to
        Bremen and DE):** a row without any category is an organisation, unless its
        name is a holiday flat (`HOLIDAY_NAME_RE`: Ferienwohnung, Ferienhaus, FeWo,
        Whg) → unclear; a `power=plant` row from OpenStreetMap alone is an object (a
        legal form, a register match or an Overture entry keeps it an organisation —
        known loss: a few large staffed power stations). DE named rows: organisation
        3 232 084 → 3 325 533, object 100 568 → 103 130, unclear 119 363 → 23 352.
        Imprint run with `--organisations`: 1 895 476 never-checked rows on
        **1 503 731 hosts**; 19 406 hosts sit only on object / unclear rows and are
        skipped. Backup `companies_merged_DE_*.pre_kinds2.parquet`.
      - **GERMANY IMPRINT RUN STARTED 2026-12-31 01:03 (user go):** `web impressum
        --scope DE --all --organisations --unchecked --workers 16`, detached
        (`r1231/de_imprint.sh`, log `de_imprint.log`, process id in `de_imprint.pid`).
        `--unchecked` (new, `unchecked_only`): only rows WITHOUT a verdict — a plain
        `--all` run re-judges every own-website row and would overwrite the second
        pass, the judgements and the hand checks on the register rows (143 058 judged
        rows left alone). 1 503 731 hosts, 1 425 142 to fetch, ≈ 3.3 hosts per second
        → ≈ 5 days. The cache is saved every 500 hosts; after a stop run the same
        script again. The table is written only at the END: NO other writing stage on
        the DE table until then. Backup `companies_merged_DE_*.pre_imprint_map.parquet`.
        Afterwards: lost-site check, `web hunt --routes revive --no-group`, `web recheck
        --no-archive --no-group`, `web kin`, `web chains`.
      - **Follow-up prepared 2026-12-31 (user go; NOT started — needs the end of the
        imprint run and the user's go):** `r1231/de_followup.sh` runs, in order: check
        of the imprint pass, retry of dead sites, second pass (plain + browser), `web
        kin` + `web chains`, final counts; a backup before each step, the site check
        after each; a finished step is skipped on a restart (`followup_done/`);
        `de_followup.sh check` only counts. New for it: `--map-orgs` on `web hunt` and
        `web recheck` (`recheck.map_organisations`: no register dataset among the
        sources AND entity kind organisation — use it for every map-row run);
        both stages are now restartable: imprints found are saved to the cache every
        100 / 500 hosts (before, the retry and the second pass saved only at the very
        end) and the hosts tried are kept in `web/progress_{revive,recheck}_<scope>.txt`
        (`impcache.Progress`) until the table is written. `guard_sites.py <scope>
        <backup suffix> [apply]` (job folder) = the lost-site check for ANY table,
        replaces `guard_lost.py` (DE only) and `bremen_after.py`. Tests:
        `tests/test_web_resume.py`.
      - Backups (Bremen): `*.pre_pass2`, `*.pre_chains`, `*.pre_browser`, `*.pre_kin2`. Scripts in
        `~/.claude/jobs/14a91bc8/tmp/r1231/` (`bremen_pass2.sh`, `bremen_browser.sh`,
        `bremen_after.py` = lost-site check for Bremen; `guard_lost.py` is hard-wired
        to the DE table). Germany by the Bremen rates (estimates): first imprint pass
        ≈ 5.5 days, revive ≈ 4 days, browser step ≈ 6 days on this line.
  - **Surface plan** (user goal 2026-12-30: one surface per company, floor area of all
    storeys plus site area, no square metre used twice, later related to energy use;
    ALKIS as later donor): `surface-plan.md` + research report `reports/Company surface
    allocation Germany.md`. Bremen measurement: zone surfaces summed over rows 3 030 km²
    against 52 km² real; only 38 % of rows in a building are alone in it. Nothing built;
    seven open questions for the user are in the plan.

Other core fields:

7. **Grounds surface coverage** — todo-queue item 9, "Surface coverage as a core field":
   second donor (buildings, `man_made=works`, plant polygons) before the land-use zone,
   `grounds_area_source` names the donor kind. Offline, ≈ 1 h for DE, no download. The
   largest gap in a core field that costs nothing.
8. **Industry classification (Part C)** waits for the colleague's classifier; our side is
   the validation workbook `handcheck_sample.xlsx` (500 companies, 4-digit WZ 2025 class),
   which the user still checks by hand.

Smaller code items:

9. Tests for `tophit.apply_judgement` and for `web tophit --hand --unconfirmed` (none yet).
10. Make the deep / cases run of `web tophit` resumable (it keeps everything in memory and
    loses the work on a restart).
11. The live check of a `wikidata_official` row on badserver1 was inconclusive on
    2026-12-23 ("Stadt Sarstedt": the rows shown already carried `sarstedt.de` from the
    extract); pick a row written by stage 3i and look at it on the served map.

## Todo queue (ordered — user decisions 2026-09-03; this order is authoritative)

The "Research todos" section below holds the evidence and detail for each item; this queue
fixes the ORDER. Nothing starts without an explicit go (golden rule 2); every download
needs its own go with the volume stated first (golden rule 3).

1. **B5.1 MaStR refactor** — `mastr-refactor-plan.md` (per-unit kW one-to-one, no sums;
   `business_type` keeps its vocabulary + WZ 2025 section suffix
   `industrial (C – Verarbeitendes Gewerbe)`; `business_subtype` = WZ group code + label
   `35.1 Elektrizitätsversorgung` via `data/raw/wz2025/gliederung-wz2025.xlsx`; preview:
   singular tech toggles, per-tech hover, name search, click-to-zoom). Adapter + tests +
   Bremen check first; the DE re-run waits for item 2.
2. **Resolve-stage speedups — DONE 2026-09-04** (`resolve.py`: STRtree rectangle join for
   candidate pairs, rapidfuzz cpdist on all cores, shapely contains_xy, array union-find,
   one sorted groupby for cluster assembly). Cluster-for-cluster identical to the former
   loops: Bremen 37 349 rows and DE 4 164 518 rows, all member sets + geometries equal.
   Resolve time DE 160 560 s (44.6 h) → 88 s; Bremen 61 s → 0.7 s. A full DE re-run is now
   ~2.5 min (resolve 88 s + geography 23 s + I/O).
3. **DE re-run + canonical preview — DONE 2026-09-04** (4 164 518 companies, MaStR B5.1
   columns in, preview for Hamburg + Schleswig-Holstein regenerated). Left for the user:
   the resolve commit (`.commit-messages/resolve-speedups.txt`).
4. **Industrial-signal 3-parter — DONE 2026-09-04** (spec §6.5 + §B3 amended):
   a. `power=generator/substation` count only for NAMED rows (`INDUSTRIAL_TAGS_NAMED_ONLY`),
      `power=plant` unconditional → OSM-only power rows flagged 419 932 → 32 521.
   b. Overture slug override `OVERTURE_SUBTYPE_TYPES` (~65 → industrial, 5 → power; 74 001 DE
      rows re-typed) + debug `ovt_category` feeding the §6.5 signal; mapping re-applied on
      every cache load. `business_type=industrial` 30 418 → 94 050.
   c. Root `geographic_entities` dropped in the adapter (19 307 rows).
   DE table 4 164 518 → **4 145 466** companies; `is_industrial` 700 932 → **370 050**
   (105 627 register-backed). **2026-09-16 (user decision):** the structure tags
   (storage_tank, silo, pipeline, chimney, gasometer, mineshaft, petroleum_well,
   pumping_station) moved to `INDUSTRIAL_TAGS_NAMED_ONLY` — an anonymous tank is an object,
   a named one stays; works / plant / utility plants / crafts / `industrial=` unchanged.
   DE `is_industrial` 366 592 → **256 879** (228 615 named), Bremen 2 050 → 1 627; flag
   re-applied on the existing merged tables (offline), no re-extract.
5. **Entity-resolution normalization pass — DONE 2026-09-04** (spec §A3 amended):
   token-based legal-form stripping incl. dotted spellings (46 961 `G.m.b.H.`-style names were
   missed before), title/connector noise, full+light key ensemble scoring (max), and
   `normalize_street` for B6. DE: multi-source clusters 351 823 → 355 133 (+4 058 new merges,
   336 borderline losses), table 4 141 720 companies; resolve 187 s (two scoring passes).
   Still open under item 5:
   - [x] **Splink benchmark on Bremen — DONE 2026-09-04** (`scripts/splink_benchmark.py`,
         report `data/geoextract/eval/splink_vs_heuristic_bremen.md`; splink 4.0.17 added).
         Same 40 419 rows, same 100 m blocking; EM-trained Fellegi–Sunter on Jaro–Winkler
         (full + light name key), metric distance bands, postcode. Result at p ≥ 0.9:
         4 192 pairs vs heuristic 3 818; both 3 112, Splink-only 1 080, heuristic-only 706
         (precision 0.74 / recall 0.82 vs the heuristic — the disagreements are mixed in BOTH
         directions, so neither is ground truth). Learned weights are sensible: exact name
         +12, ≤ 25 m +10.4, ≤ 100 m +8.6, postcode +4.2.
         Findings: (1) Splink catches identical-name pairs 50–100 m apart that the 50 m rule
         misses (Rossmann 81 m, Lidl 88 m, Homebox 63 m, "Gondel"/"Gondel Bremen" 6 m) —
         name-similar pairs grow 3 339 → 3 708 from 50 to 100 m; (2) Splink rejects dubious
         heuristic merges — short names at ratio 80 ("NK Beauty"/"Beauty Line",
         "GEW Bremen"/"NGG Bremen", "Budget"/"Avis Autovermietung") and polygon-containment
         merges at ratio 60–78 (Airbus/ArianeGroup 301 m, Klinikum/its pharmacy,
         Metropol/Musical Theater); (3) Splink's Jaro–Winkler is NOT token-order robust
         ("Dr. Volker Martin"/"Martin Volker Dr." missed) and it chains branch-like names
         (cambio station Kepler/Römer 134 m, Terminal 1/2). 6.6 s incl. training.
         **Three rule changes — DONE 2026-09-04 (user go):** (1) ratio ≥ 95 matches up to
         100 m; (2) containment path needs both names ≥ 2 tokens + ratio ≥ 70
         (`DEDUP_CONTAIN_RULE="ratio70"`; alternative `"token_subset"` measured: near-identical
         effect on Bremen, rejects same-suffix pairs like Metropol/Musical Theater, loses
         "KiGa girotondo" — switchable in config); (3) ratio 80–89 within 50 m needs ≥ 2
         shared tokens or ≥ 8 shared characters, ratio ≥ 90 stands alone. Bremen validated by
         hand: 246 gained pairs (all identical names 50–110 m: Rossmann, Lidl, Aral, Deutsche
         Bank …), 308 lost pairs (nearly all false: shopping-centre tenants sharing the
         centre's name, hospital ↔ its pharmacy/church, "Paros"/"Torros Döner"; known true
         losses: single-token "Homebox" inside "Homebox Germany", "Kraftwerk Hastedt").
         DE: 4 139 625 companies, 331 504 multi-source clusters; resolve 207 s.
         Splink stays an evaluation tool (`scripts/splink_benchmark.py`).
   - [ ] **One-to-one matching cluster-wide — recommend NOT enforcing** (measured 2026-09-04):
         5 956 DE clusters hold several rows of one register, almost all one operator's
         several MaStR Lokationen inside one plant polygon (AUMA Riester, Abwasserzweckverband
         Breisgauer Bucht, Schwarzwaldmilch) — legitimate under the 2026-09-01 "no
         consolidation of same-operator Lokationen, resolution may link them" decision.
         Revisit only if Splink shows chaining errors.
6. **Register + website pipeline — merged items 6 + 7 (user decision 2026-09-07), BEFORE
   sharing (item 7) and Part C.** Plan: `register-website-pipeline-plan.md` (authoritative
   for this item). Stages: 0 register build from `data/raw/handelsregister/handelsregister.db`
   (2.19 M HRB companies 2001 – 2022-08, downloaded 2026-09-07, CC-BY 4.0) + website hygiene
   (`website_kind`, directories → `website_listing`) → 1 Impressum extraction on own websites
   (legal name, form, HRB + court, VAT-ID; `website_verified`) → 2 register join (exact on
   HRB number, else name-key + PLZ + street; `register_match`, `hr_status` incl. dissolved,
   `hr_snapshot_date`, `hr_source`, `hr_objective`) → 3 URL discovery for named rows without
   a site (cluster propagation → domain guessing + DNS → Common Crawl host list → self-hosted
   SearXNG with the CBS/`SNStatComp/urlfinding` features, classifier retrained on Bremen) →
   4 two-way diff map ↔ register (register addresses geocoded OFFLINE against local OSM
   `addr:*`; `register_only_industrial` gap layer) → 5 outputs, eval, spec amendments.
   Facts behind it: DE table 63.4 % with `website` but only 30.8 % of 366 592 industrial rows;
   104 903 gelbeseiten listings; 689 247 unnamed rows; HRA-style names (GmbH & Co. KG, KG,
   e.K.) = 40 k industrial rows → the 2019 dump (260 MB) is needed for HRA/GnR/PR/VR, GLEIF
   (479 MB, CC0, 255 k DE) for fresh large-firm data; both downloads need a go. Research:
   `research/website-discovery/report.md` (F1 ceiling ≈ 0.82; municipality not PLZ in
   queries; Impressum = exact linkage; Kriesch 2024 Common-Crawl route). Network-heavy stages
   run on an unmetered machine. Bremen first at every stage; nothing starts without a go.
   **Stage 0 DONE 2026-09-07 (user go):** downloads 2019 dump (260 MB) + GLEIF (479 MB)
   single-pass via `scripts/fetch_resumable.sh`; `geoextract register build` → hr2022
   2 191 815 / hr2019 5 305 727 / gleif 255 303 companies in `data/geoextract/register/`
   (+ hr_names tables with previous names); `geoextract web hygiene` on Bremen + DE: DE
   `website` 2 475 587 own/chain sites, 152 823 listings → `website_listing`, 14 145
   propagated; hygiene also runs inside `extract` before confidence. Details + calibration
   notes in the plan's Status section. Next: stage 1 (Impressum) on Bremen — needs a go and
   an unmetered machine for anything beyond a Bremen-sized fetch.
   **Stages 2b + 4 + 6c + 3b + 5 DONE on Bremen 2026-09-09 (user go):** `geoextract register
   match` (5 249 of 35 359 named rows matched, 654 of 2 050 industrial, 35 ambiguous; idf
   rarity rule for 80–89), `register reconcile` (54 124 register firms in Bremen postcodes,
   32 036 active register-only, 877 industrial-active gap; offline OSM address geocode),
   `wikidata enrich` (537 items, 0.4 MB, 51 websites filled), `web discover` (385 industrial
   rows → 25 verified sites, 6.5 %); map (2026-09-10): "Register" and "Wikidata" data-layer rows,
   same OR logic as the source rows (2026-09-15): ⏻ + "matched" (adds the register-matched /
   Wikidata-linked map companies) + "-only" (register companies / Wikidata items with no map
   entity, own tile layers); card: "register — raw
   record" + "wikidata — raw record" (nested in tier 2), hr_*/wd_* stay in the merged record; spec
   §3.3 + §B6 amended; report `data/geoextract/eval/register_website_bremen.md`.
   **Stage 1 Impressum DONE on Bremen industrial 2026-09-15 (unmetered line):** `geoextract
   web impressum` (`web/impressum.py`, own Python extractor, cache with imprint text,
   `--reextract` without network): 923 hosts / 4.4 min, imprint on 565 (87 % of reachable),
   register number 70 %, legal name 94 %, verdicts name+plz 378 / name 196 / mismatch 111,
   `legal_name` (new contract column) filled 538, `legal_form` 398. **Stage 2a exact join DONE
   2026-09-15:** `exact_frame`/`merge_exact` in `register/match.py` (number + court, name-agreement
   guard against general-partner / parent numbers, strong name join kept over a differing
   imprint owner): 294 rows `exact_hrb` (110 new), industrial matched 654 → 764 of 2 050,
   `legal_name` 5 489 (imprint first, else register). **Stage 3c DONE 2026-09-15:** Common
   Crawl domain vertices (893 MB, `data/raw/commoncrawl/`) → 5.02 M `.de` domains index
   (`web/ccindex.py`, `geoextract web ccindex build|match`), strict acceptance for discovered
   sites; Bremen industrial residual 908 → 27 verified sites (3.0 %); industrial register-matched 770 of 2 050.
   **Stage 3d DONE on Bremen 2026-09-15:** SearXNG (compose profile `search`, Yahoo is the only
   free engine that answers; `GEOEXTRACT_SEARX_ENGINES=yahoo`), `geoextract web search
   train|run` (`web/search.py`, scikit-learn ranker trained on the verified companies, cv
   top-1 0.94): residual 881 → 104 verified sites (12.3 %, ≈ 0.90 precision by hand; unquoted
   queries, 1 query/s — 4/s got the address blocked by Yahoo after ≈ 1 500 queries);
   industrial verified own site 705, register-matched 791 of 2 050 (`exact_hrb` 356). Open:
   100-firm no-site sample.
   **ITEM 6 COMPLETE FOR GERMANY 2026-09-17…20** (pipeline order 1 → 2 → 6c → 4 → 3b → 3c → 3d
   → 1 again → 2 again). Imprint: 76 086 hosts, 57 278 with an imprint, register number on
   38 288, legal name on 55 858. Register join: 4 139 625 rows → 468 994 matched (31 292 by
   imprint number); Wikidata 12 220 items / 7.7 MB → 33 246 websites filled; reconciliation
   2 412 153 register-only companies (1 530 839 active, 1 355 820 placeable, 43 238
   industrial-active gap); guessing 247 346 DNS → 5 963 sites; Common Crawl 42 272 candidates
   → 2 856 sites; search (register-backed subset 30 913 companies, ~80 000 queries) → 2 448
   sites. **Industrial rows (256 879): website 129 063, imprint-verified 70 247, register-
   matched 81 558, legal name 100 344, confirmed by ≥ 2 data layers 96 945.** Whole table:
   468 994 register matches, 487 780 legal names.
   Engine reality: all six free engines block one address within a day (Yahoo also SOFT-blocks
   — status 200 with unrelated pages → `relevant()` check); rotation + cooldown + 15-min block
   waits are in `web/search.py`. The remaining ~70 000 non-register-backed industrial rows
   need a fresh address (the VPS).
   **6c Wikidata enrichment (user decision 2026-09-08, after the register join, plan §"item
   6c"):** the table already carries Q-ids (OSM wikidata 10 631 / operator:wikidata 37 809 /
   brand:wikidata 136 037 rows, Overture brands 33 438); fetch the ~45 k items (CC0, tens of
   MB, needs a go) for website, industry, LEI → GLEIF join, legal form, parent; write back
   with `wd_*` provenance; optional coordinate layer via SPARQL for validation.
   **6d PfA websites to 100 % (user goal 2026-12-03; todo, steps need a go):** PfA
   (Plattform für Abwärme, the waste-heat platform) = 5 928 sites / 3 745 distinct company
   names; website on 3 534 sites (60 %) / 2 702 names (72 %) before the contact-data run of
   2026-12-03. Missing: 2 394 sites, of which 430 belong to a name that has a site at
   another location and 1 964 to the 1 043 names with none (61 "Kaufland Vertrieb …"
   companies = 528 sites; 236 names with an e-mail domain; 553 names with neither e-mail
   nor phone; 474 names searched in September without result, 569 never searched).
   **State 2026-12-03 after steps 1–4: 5 278 of 5 928 sites (89 %), 3 313 of 3 745 names
   (88.5 %); 432 names / 650 sites still without a website.**
   - [x] 1. Copy within a company — DONE 2026-12-03 (`web siblings`, `same_name`: 357 rows;
         64 sites left where the donors disagree or the donor site is dead / unconfirmed).
   - [x] 2. Contact-data step results — DONE 2026-12-03 (names 2 702 → 2 890).
   - [x] 3. Group rule — DONE 2026-12-03 (`web siblings`, `group_name`: 604 rows, Kaufland
         528). Elis, Saint-Gobain, Helios, BASF, Linde did not pass (too few rows whose
         domain is exactly the brand word) — left for step 5.
   - [x] 4. Serper search — DONE 2026-12-03: 757 queries (one per name), 309 sites written
         (209 own, 77 group, 23 unconfirmed because the site refused our fetch); names
         2 890 → 3 199.
   - [ ] 5. Leftover names: second Serper query DONE 2026-12-03 (419 queries, 56 sites;
         1 296 of the 2 500 free queries used). Still open: hand-check the 377 names
         without any website: record the site, or "no website exists" as an explicit
         result — 100 % means every PfA company has an own site, a group site or that
         verdict.
   - [ ] 6. Re-check of the unconfirmed PfA websites: second imprint pass DONE 2026-12-04
         (`web recheck --source abwaerme`: 169 rows newly verified, 583 → group). Still
         open: 226 names with a site the imprint could not confirm and 245 with a dead
         site or one that names another company — these need a new search or a hand check.
7. **Serve the merged table: public map + API (user decisions 2026-09-07) — replaces the
   "share the data state" item.** Plan: `serve-plan.md` (authoritative). Decisions: public
   access; deploy on BOTH a small VPS (Hetzner-class, also the future unmetered worker) and
   the institute server, plus locally; colleague browses + downloads, calls the API from
   Python/R, returns NACE labels; manual data update after milestones (0.7 GB upload each).
   Design: `geoextract serve build` → public parquet subset (sorted by state/district) +
   PMTiles (tippecanoe on the server, three layers: points / site polygons / landuse) +
   precomputed state × sector extracts (PARQUET only, no polygons — 373 MB DE-wide vs CSV 2.1 GB /
   GeoJSON 5 GB; polygons in a separate sites.parquet + the tiles; CSV/GeoJSON only on demand
   via the API) — two tiers per extract: `_flat` (contract minus email + hygiene) and `_full`
   (+ one NESTED `LIST<STRUCT>` column per source with the raw adapter records; flattened
   `abw_*`/`ovt_*`/`mastr_*` debug columns stay internal, never in downloads) + search index
   + manifest;
   MapLibre GL frontend with feature parity to `scripts/preview_layer.py` + state/district/
   sector filters + draw-and-download; FastAPI + DuckDB API (`/v1/companies` with
   state/district/sector/bbox + formats, polygon query, `/v1/companies/{id}`, search,
   summary, token-protected `/v1/labels` upload = the nace_* contract keyed by id); one
   docker compose (caddy + api + builder), Cloudflare free tier in front. Public data =
   contract minus `email`. Sector filter = business_type / is_industrial now,
   `nace_section` when Part C lands. Stages S1–S7 in the plan; nothing starts without a go.
   **S1 DONE 2026-09-07 (except tiles):** `geoextract serve build --scope bremen` → 30 MB in
   `data/serve/bremen/2026-09-04/` (flat + nested full parquet, sites, 36 extracts, search,
   manifest). **Tiles + S2 DONE 2026-09-08:** tippecanoe installed → `companies.pmtiles`
   17 MB (points/sites/landuse, z4–14, display-group props from the merged table) + `ui.json`;
   MapLibre page `serve/web/` + stdlib dev server `geoextract serve dev --scope bremen
   --port 8791` (Range requests, card + search endpoints). Verified in Chrome: toggles,
   counts, search → card with nested raw source records, downloads. **S3 DONE 2026-09-08:**
   `serve/api.py` (FastAPI + DuckDB, extra `serve`): `geoextract serve api --scope bremen
   --port 8791` — filters (state/district/sector/industrial/bbox), tiers flat|full, formats
   json|geojson|csv|parquet, polygon POST, card via in-memory id index, search, summary,
   extracts, `/docs`; map page gained "select area" + "this view" downloads. Bremen: filters
   < 70 ms, polygon → nested parquet 0.8 s. Frontend refactored to preview parity 2026-09-08
   (right Companies panel, Box/Lasso/Clear/Reset/Image, preview point styling, server-side
   selections via `display=` over props.parquet, Esc closes everything, layers start off,
   collapsible toolbar, in-view counter). **S4 files DONE 2026-09-08** (labels contract
   left out by user decision): Dockerfile, docker-compose.yml (api + caddy + builder
   profile), Caddyfile, scripts/serve_push.sh, README rewrite, `current` symlink.
   **Built + verified 2026-09-09:** `geoextract:runtime` (2.5 min, ≈ 200 MB pulls; legacy
   builder → runtime stage first in the Dockerfile), stack up on :80 with Caddy serving
   /data (Range, cache) and proxying the API; the only local service now
   (`SCOPE=bremen docker compose up -d`). Next: S5 VPS (account + domain + 0.7 GB upload go).
8. **Part C NACE classification — refactored against the 2026-08-30 research** before
   any classify code is written: read INSEE GRAAL / codif-ape-train (adapt vs
   reimplement), Kühnemann 2020 + Beuter 2025; crawl4ai + ARGUS practices for fetching;
   tags/register hints as a first-class evidence path (54 % of firms have no findable
   website). Order inside C: C1 reference data → C5 intrinsic/register (free: MaStR WZ,
   IED activity, OSM tag rules, HR data from item 6) → C2 scraper → C3 baseline → C4 AI
   → C6 writeback.
   - **Target revision: always the LATEST — WZ 2025 / NACE Rev. 2.1** (user decision
     2026-09-03; the spec's "NACE Rev. 2 / WZ 2008" wording is superseded — amend spec §0/§3
     descriptions additively, no column renames). Older sources map forward via the
     Destatis 2008 → 2025 Umsteigeschlüssel — **DOWNLOADED 2026-09-08 (user go, 76 KB):**
     `data/raw/wz2025/umsteigeschluessel-wz2008-wz2025.xlsx` (+ .sha256, .meta.json; sheet
     "WZ-2008 - WZ-2025": 2008 code/title → 2025 code/title with "ex" partial markers).
   - **Research DONE 2026-09-07** (`research/nace-classification/report.md`, 32 papers + 31 repos
     + 12 datasets): Destatis benchmark on 1.6 M German texts = acc 0.78 at WZ-2 / 0.64 at WZ-5
     (TF-IDF + logreg; top-10 0.98); evidence beats algorithm (name + description strongest,
     imagery/OSM worse than text; LLM re-ranking of fine shortlists LOST to logreg); hierarchy
     worth 1–2 pp; ship top-k + confidence, section letter reliable, 4-digit = ranked
     suggestion. NO open German company→WZ dataset exists → labels = MaStR WZ (crosswalk
     first), IED, Destatis 34 528-entry keyword list; transfer corpora Belgian KBO (NACE 2.1),
     Swiss Zefix/NOGA (German names), Sirene (dual-coded). WZ 2008→2025 (839→983) destroys
     training labels: >70 % N:M links, evaluate on real Unternehmensgegenstand text only
     (synthetic 93 % → real 33 %). Bases: InseeFrLab/torchTextClassifiers (MIT, text +
     categorical tags), ONS classifAI + two-tier lookup-then-RAG, AIML4OS WP10 Cluster 5
     vector store (MIT), codif-ape-nace-revision blueprint; C4 = constrained-candidate RAG
     only on the residual. Evaluation on a hand-labelled real-text sample before writeback.
9. **E1** tests / README / CI; then validation layers (sEEnergies/Hotmaps, Overture
   overlap stats, density QA) as time allows.
   - [x] **PfA surface coverage (user todo 2026-09-17) — ANSWERED 2026-09-20:** DE 5 928 PfA
         companies, 4 231 (71 %) with a surface, of which only 595 from their own polygon and
         3 636 from the containing landuse zone; Bremen 47 / 29 (62 %). PfA rows merged with
         another source have one in 88 % of cases, PfA-only rows in 60 %. The workbook's
         ~24 000 rows are waste-heat POTENTIALS (23 936), aggregated to 6 178 sites — not a bug.
   - [ ] **Surface coverage as a core field (user decision 2026-09-20):** raise it beyond the
         71 % above. (a) buildings / `man_made=works` / plant polygons from the state extracts
         as a SECOND donor after the own polygon and before the landuse zone (a zone area is
         an estate, i.e. an upper bound); (b) the address index of the reconciliation for
         points whose street + number hit a building; (c) `grounds_area_source` must name the
         donor kind and keep its id so a reader can tell a plant from an industrial park.
         Offline, ≈ 1 h for DE (geography stage re-run on the existing tables).
   - [ ] **Ranker training properly (user decision 2026-09-20 — deferred):** the active model
         (`web/search_model.joblib`, 2026-09-20) was trained on the only 2 649 verified
         companies whose queries are cached, and 1 452 of those got their site from the search
         itself — it learns from its own successes. Unbiased comparison on Bremen (never
         trained on): German model top-1 0.944 / p≥0.5 0.950; on German companies outside
         Bremen it beats the Bremen model 0.914 vs 0.882 and fires above the threshold for
         92 % vs 58 % of companies. Proper training needs ~3 000 of the 67 000 verified
         companies that were NEVER searched (their sites come from tags/Overture): ≈ 10 000
         queries, 3–4 h, from an address the engines still answer (not this machine — all six
         free engines block it). Go deeper then: feature set, threshold, per-region models.
         `web/search_model_bremen.joblib` is kept as the fallback.
   - [x] **All dots at high zoom — DONE 2026-09-22:** three tippecanoe passes joined with
         tile-join (`build_tiles`): overview z4–11 under `SERVE_TILE_MAX_BYTES` 500 KB, company
         layers z12–15 with no limit (`SERVE_TILE_COMPLETE_FROM` 12), register seats in their
         own pass under 250 KB; every pass has a FIXED zoom range (no
         `--extend-zooms-if-still-dropping` — with three passes it diverged and left z15 with
         register dots only). Checked by id in Berlin/Hamburg/Ruhr: 0 missing at z12–15.
         Archive 1 233 → 2 906 MB; largest city tile 4.8 MB (z12). Live on badserver1.
   - [x] **PfA per-potential fields on the map — DONE 2026-09-22 (user decision: nested only,
         German keys, texts as reported):** `abwaerme.write_potentials` → 
         `src_abwaerme/abwaerme_potentials_DE.parquet` (23 936 rows, every sheet column incl.
         the 12 `leistungsprofil_<monat>_kw`), nested as `potentials` inside each abwaerme
         raw record in the full tier (DE: 5 928 companies / 23 487 potentials; 449 belong to
         un-geocoded sites); card shows each potential + a 12-bar profile; e-mail dropped.
         Data caveat: the sheet says kW, but ~3 265 reporters entered monthly kWh (12 values
         sum to the yearly figure) — passed through unchanged.
   - [x] **Verbatim source rows in the raw record — DONE 2026-09-24 (user decision: every
         field of every merged datapoint visible on the card and in the parquet + sources
         download):** audit found the nested raw records were the ADAPTER rows (contract +
         debug columns), not the source rows — IED kept 17 of 52 columns, MaStR units only
         their capacity fields, the register only current values. `rawrecords.py` +
         `geoextract raw build --sources ied,mastr,register` write `src_<source>/<source>_raw_DE.parquet`
         / `register/register_raw.parquet` (`id, record, key, fields MAP<text,text>`, values
         verbatim as text, empty cells dropped) from the LOCAL raw files; the serve build nests
         them as `raw` in each source / register record; the card renders them grouped by
         record kind. DE: IED 112 282 rows (all report years, 14 700 installations); MaStR
         569 999 records for 102 382 sites (units + EEG/KWK/permit/storage plant + operator +
         location + grid connections); register 1 695 625 records for the referenced hr_ids
         (hr2022 with full name/address/objective/capital histories, hr2019 records + previous
         names, GLEIF full rows). Officers stay out (spec rule, GDPR). Still selective, need
         network + a go: Overture (re-pull with all columns: alternate names/categories,
         socials, all websites/e-mails/phones, sources, version) and Wikidata (wider property
         list). OSM (`osm_tags`) and PfA (potentials) were already complete.
10. **Later: deployment of the merged table to Cloudflare KV** (user idea 2026-09-04) — serve
   the company data from an edge key-value store so the map/API reads are ultra fast.
   Think through first: key design (per company id vs. per grid cell / district tiles),
   the 25 MB per-value limit (the DE table is ~700 MB → must be sharded), update flow after
   each re-run, and whether the Bokeh consumer needs a different reader.

## Research todos (moved from research-todos.md, 2026-08-31)

Source: research run in `research/geo-company-extraction/` (report.md has the full evidence; DOIs in
bibliography.bib). Each todo is a proposal — nothing here is implemented without explicit go
(golden rule 2). Ordered by expected value.

### Entity resolution (A-phase upgrade)

- [ ] **Evaluate Splink against the current heuristic clustering on Bremen.**
      `moj-analytical-services/splink` (MIT, native DuckDB backend — fits the QuackOSM stack).
      Fellegi–Sunter model with EM-learned match weights instead of hand-tuned distance/name
      thresholds. Benchmark: agreement with the existing 320 726 multi-source clusters, plus manual
      spot-check of disagreements. Reference for German-register practice: Destatis method test
      (Kramer 2026, 10.23889/ijpds.v11i5.3814). Full-text notes: notes/linacre2022.md, kramer2026.md.
      - [ ] Prerequisite (from Destatis): normalization pass BEFORE linkage — umlauts/ß, legal-form
            suffixes (GmbH, GmbH & Co. KG, e.K., …), Straße/Str. address variants.
      - [ ] Conservative validation baseline (Zhang & Pfoser recipe): stop-word-stripped name
            similarity ≥ 0.9 within ≤ 50 m; expect matched-pair coordinate agreement ~30–40 m.
      - [ ] Name metric: tuned Jaro–Winkler + token-order-robust ensemble suffices for German
            Latin-script names (Santos et al. — neural gain is mostly cross-alphabet); no NN matcher.
      - [ ] Blocking radius is a free parameter in the field (50–1000 m, Sun et al. review) — sweep it
            on Bremen rather than assuming.
- [ ] **Enforce one-to-one matching cluster-wide** (assignment/graph formulation à la Novack et al.
      2018, 10.3390/ijgi7030117) instead of greedy nearest-match — cheap even without Splink.
- [ ] Optional, if address noise becomes a matching problem: trial `openvenues/libpostal` (MIT) for
      address normalization before blocking.

### B5 MaStR (fetch + parse DONE 2026-08-31; mastr.db 11 GB, .bak kept)

- [ ] **B5.1 refactor (PLANNED, awaiting go — see `mastr-refactor-plan.md`):** per-unit
      kW fields one-to-one (NO sums, `mastr_tech_detail` JSON), drop `mastr_kw`,
      business_subtype without technology; preview: singular tech toggles (any-match),
      per-tech kW/kWh hover, name search + click-to-zoom in sidebar.

- [ ] Future re-parse of a newer export: trial open-mastr's parallel mode
      (`os.environ['NUMBER_OF_PROCESSES']`) — the single-process parse took 56 min for 63 GB XML.

- [x] **Adopt Tepe et al. 2023 as acceptance checks** — DONE 2026-08-31 (`scripts/mastr_acceptance_checks.py`, report in `data/raw/mastr/acceptance/`; paper replicated: 3.07 % wind outside district, coords 96.8/4.1/0.2 %): 90 SQL data tests, open code at
      github.com/FlorianK13/verify-marktstammdaten (notes/tepe2023.md). Run the location tests on our
      parsed export before merging into the DE table. Known failure modes to check for:
      >3% of wind units with coordinates outside their declared district (errors 40–300 km);
      coordinate completeness by technology 97% (wind) → 5% (solar) → 0% (storage) — plan geocoding
      fallback for coordinate-less units; implausible MW/ha densities (21.3% of ground-mounted PV).
      - [x] (measured 1.36× unit→Lokation inflation; adapter aggregates per (operator, Lokation)) Expect MaStR to OVERSHOOT real sites ~35% via per-unit registration (Plinke et al. biogas
            study) → cluster units to sites before counting companies; ~10% of real sites may be
            missing. Their aerial-validated Lower Saxony biogas register (doi:10.25835/in90p55t) is
            free ground truth for our site-clustering logic.

### C phase — NACE classification (before writing any classify code)

- [ ] **Read `InseeFrLab/GRAAL` (MIT)** — LLM + embeddings + RAG NACE classification module from the
      French statistical office; architecturally our planned classify stage. Decide: adapt vs
      reimplement. Also skim `InseeFrLab/codif-ape-train` for hierarchical NACE rev 2.1 handling.
- [ ] **Read the two key papers**: Kühnemann/van Delden/Windmeijer 2020 (NACE from web page texts,
      10.3233/sji-200675) and Beuter et al. 2025 (German business-activity descriptions,
      10.1007/978-3-032-10004-7_10). Expect: hierarchy + class imbalance are the hard parts; thin/no
      website text is the residual — same as our consumer-only-site open question.
- [ ] **Evaluate `crawl4ai` (Apache-2.0, already starred) for C-phase website fetching** — must respect
      robots.txt, 1 req/s per domain, home + max 5 internal pages (spec licensing rules).
      Do NOT vendor AGPL code (firecrawl, open-MaStR) into the package.
      Proven German-firm crawl practices to copy from ARGUS/ZEW (notes/kinne2020.md,
      github.com/datawizard1337/ARGUS): prefer short URLs when picking internal pages, per-page
      language detection with German preference, drop cross-domain redirects, Wayback Machine as
      fallback for dead URLs (Gök et al.).
- [ ] **Plan for the ~54% website gap**: only 46% of German firms have a findable URL, biased against
      small/young/rural firms (Kinne & Axenbeck, 2.52M-firm MUP population). NACE classification MUST
      keep tags/register hints as a first-class evidence path, not just a fallback — aligns with the
      B5 consumer-only-site open question.

### New source / validation opportunities

- [x] **sEEnergies industrial-sites check — DONE 2026-12-10** (Manz et al. 2021,
      10.3390/su13031439; deliverable D5.1, Zenodo 4785411, **CC BY 4.0**). File:
      `data/raw/seenergies/D5_1_Industry_Dataset_With_Demand_Data.csv` (0.6 MB, from
      `opendata.arcgis.com/datasets/5e36c0af918040ed936b4e4c101f611d_0.csv`): 1 842 sites
      in 27 countries, **343 in Germany** (293 names): paper 159, non-metallic minerals 77,
      iron + steel 58, chemicals 25, refineries 20, non-ferrous 4. Columns: company name,
      street, coordinates, NUTS ids, sector, electricity + fuel demand (TJ/a; DE sums
      252 PJ + 1 380 PJ), excess heat at three temperature levels (310 DE sites) — NO
      production, capacity or CO₂ columns in this file.
      Overlap with the DE table (name ratio ≥ 85 on the normalized key): 342 of 343 have a
      table row within 500 m, 340 an industrial row within 1 km; same name within 3 km:
      270 in the whole table (IED 190, MaStR 150, PfA 118); 80 name matches exist in the
      table but not in IED. The 72 without a name match are mostly renamed owners (SCA →
      Essity, Lafarge → Holcim, HeidelbergCement → Heidelberg Materials, Outokumpu VDM).
      **Verdict: no new companies; value = modelled energy demand + excess heat per site
      for ≈ 340 heavy-industry sites, joined by location + sector as `see_*` debug columns,
      and a validation set.** Not built (needs a go). Not checked: the older Hotmaps
      industrial database (Zenodo 4687147, CC BY 4.0, zip), said to hold emissions and
      production.
- **Company size (employees, revenue, balance-sheet total):** analysed 2026-09-22 in
      `company-size-plan.md` (user moved it INTO scope that day; the "out of scope" wording
      at the top of this file is older). Nothing built. No lawful bulk route to the
      Bundesanzeiger / Unternehmensregister accounts exists yet; first steps are Wikidata
      figures, a freedom-of-information request on EU regulation 2023/138, and asking the
      institute for an Orbis / Dafne / Creditreform licence.
- [ ] **German Overture validation as a by-product**: Ballantyne & Berragan 2024 validated Overture
      places for the UK only (10.1177/23998083241263124; notes/ballantyne2024.md — <5% count deficit,
      6–8 m positional accuracy vs Geolytix). Our B3-vs-B1/B2 cluster-overlap stats are a publishable
      gap — write them down when we next regenerate the merged table.
      - [ ] Concrete rule for B3 QA now: stratify by `sources_dataset` — Microsoft-sourced places can
            be up to 100% brand/category-missing — and never filter on a single attribute.
- [ ] **Cheap completeness QA layer**: per-grid-cell expected-density proxy à la Herfort et al.
      (notes/herfort2023.md; W-European urban OSM near saturation, rural unproven) to flag cells where
      our company density is implausibly low.
- [ ] **EU State Aid Transparency (TAM) as a NACE reference/eval set — ANALYSE FIRST, do not build**
      (raised 2026-09-28 from the zz-scraper ontology research). `webgate.ec.europa.eu/competition/
      transparency/public` publishes every individual state aid award **above EUR 100 000** since
      2014-07-01; Germany publishes there rather than nationally. Mandated fields per award
      (GBER Reg. 651/2014 Annex III): beneficiary name + national identifier, SME/large, region as
      **NUTS 2**, sector as **NACE group (3-digit)**, aid element as an EUR range, aid instrument,
      date of granting, objective, granting authority, and the SA number of the scheme.
      Why it is tempting: an officially assigned sector code per named German company, i.e. free
      labels for the C-phase classifier.
      Why it probably does not fit — verify each before spending time:
      - granularity is **3-digit NACE group**, we need the **4-digit class**; the record cannot be
        refined to 4 digits;
      - coverage is only large state aid recipients (>100k, no de-minimis — that moves to the separate
        eAidRegister from 2026-01-01), so it is a small, non-random slice skewed to manufacturing,
        energy and regional-aid recipients;
      - **no website/domain field**, so the only join to our layer is fuzzy legal-name matching,
        with one row per award and per-authority spellings;
      - bulk access unconfirmed: the public search is a POST form, the result page did not render in
        an earlier probe, and no dataset licence is stated (only the generic EC legal notice).
      Realistic verdict to test: useful as a **small evaluation set** for 3-digit accuracy where truth
      exists, not as a data layer or a classification source. Decide with numbers: how many German
      beneficiaries are extractable, how many name-match our companies, and what the 3-digit
      agreement is on that overlap.
- [ ] Opportunistic enrichment: `bundesAPI/handelsregister` CLI for HR numbers (≤60 req/h limit);
      check `okfde/offeneregister.de` dump freshness first.

### Research housekeeping

- [x] **Deep-reading pass** — DONE 2026-08-30 (29 MB): 12 papers read in full, page-referenced notes
      in research/geo-company-extraction/notes/, report.md updated (§1b). 6 papers remain
      abstract-only (MDPI/IOS Press/PMC bot-gating): Manz 2021, Novack 2018, Deng 2019, Kühnemann
      2020, food-outlet matcher 2024, LLM-POI 2026.
- [ ] Optional: retry the 6 bot-gated PDFs via browser (claude-in-chrome) or manual download if their
      full texts become load-bearing (Kühnemann 2020 is the most valuable — the CBS NACE-from-web
      methodology).
