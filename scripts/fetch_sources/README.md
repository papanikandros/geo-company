# Source catalogue — where every dataset comes from and how to fetch it again

Rule (owner, 2026-12-28): every source is saved so that it can be downloaded again, and
every source is refreshed **at least once a year** so the map stays current. A download is
never started without the owner's go (CLAUDE.md, golden rule 3); state the size first.

Raw files live in `data/raw/` (not in git). "Fetched" is the date of the copy in use.

| Source | What | Address / command | Licence | Size | Fetched | Refresh |
|---|---|---|---|---|---|---|
| OpenStreetMap (OSM) | 16 state extracts `data/raw/<state>-latest.osm.pbf` | Geofabrik, `geoextract extract` (`download.py`, `.meta.json` beside each file) | ODbL, attribution | ≈ 4 GB | 2026-08-25 | yearly; then full `geoextract run` + all later stages |
| Overture Places | `geoextract/src_overture/` | release pinned in `config.OVERTURE_RELEASE` (`2026-08-19.0`) | CDLA-Permissive 2.0 | ≈ 1 GB | 2026-08 | bump the release constant |
| IED (industrial emissions installations, thru.de) | `data/raw/ied/*.xlsx` | `config.IED_URL` | DL-DE-BY 2.0 | 27 MB | 2026-08-25 | new edition each spring: bump the address |
| PfA (Plattform für Abwärme, BfEE) | `data/raw/abwaerme/pfa_datentabelle.xlsx` | `config.ABWAERME_URL` | DL-DE-BY 2.0 | 5 MB | 2026-08-25 | published twice a year |
| MaStR (Marktstammdatenregister, BNetzA) | `data/raw/mastr/mastr.db` from the full export zip | open-mastr, **always pin `date=`** and keep the zip `.bak` (it deletes its cache) | DL-DE-BY 2.0 | 3.2 GB zip → 11 GB | 2026-08-27 | yearly; parse ≈ 1 h |
| Handelsregister 2022 (offeneregister.de) | `data/raw/handelsregister/handelsregister.db` | `data/raw/handelsregister/download_resume.sh`, `.meta.json` | CC BY 4.0 | 3.7 GB | 2026-09-07 | a static dump of 2022: no newer edition known |
| Handelsregister 2019 (OpenCorporates dump) | `de_companies_ocdata.jsonl.bz2` | `scripts/fetch_resumable.sh` | CC BY 4.0 | 260 MB | 2026-09-07 | static |
| GLEIF (legal-entity identifiers) | `data/raw/gleif/` | `scripts/fetch_resumable.sh`, golden copy file | CC0 | 479 MB | 2026-09-07 | published daily: refresh yearly |
| Wikidata items | `geoextract/src_wikidata/` | `geoextract wikidata enrich` (SPARQL, cached) | CC0 | ≈ 8 MB | 2026-09 | re-run with fetch |
| Wikidata official sites of public bodies | `geoextract/web/public_sites.parquet` | `geoextract web settle --fetch` | CC0 | 13 MB | 2026-12-23 | re-run with `--fetch` |
| Common Crawl domain list | `data/raw/commoncrawl/*domain-vertices.txt.gz` | `scripts/fetch_resumable.sh`, `.log` beside it | Common Crawl terms | 893 MB | 2026-09-15 | newest web-graph release |
| WZ 2025 classification + 2008 → 2025 key (Destatis) | `data/raw/wz2025/` | `.meta.json` beside the files | DL-DE-BY 2.0 | 0.2 MB | 2026-09 | only on a new classification |
| sEEnergies industry dataset | `data/raw/seenergies/` | `opendata.arcgis.com/datasets/5e36c0af918040ed936b4e4c101f611d_0.csv` | CC BY 4.0 | 0.6 MB | 2026-12-10 | static (2021) |
| Administrative areas VG5000 (BKG) | `data/raw/vg5000/` | see the folder | DL-DE-BY 2.0 | small | 2026-08 | yearly edition |
| **Association member lists** (20 lists) | `data/raw/associations/<key>/members.csv` + saved pages | `associations/<key>.py` (below) | each site's own terms; names and sites of member firms, read from the public member pages | ≈ 300 MB pages | 2026-12-28 | `sh scripts/fetch_sources/associations/refresh.sh <key>` |
| **Emissions trading, Union Registry** (European Commission) | `data/raw/ets/source/*.csv.gz`, `*.xlsx` | `ets/fetch_ets.sh` | CC BY 4.0 (Commission legal notice) | 39 MB | 2026-12-28 (snapshot 2026-12-23) | yearly, after the April compliance date |
| **DEHSt installation list** (German emissions trading authority) | `data/raw/ets/source/dehst_anlagenliste_2025.pdf` | `ets/fetch_ets.sh` | no reuse licence stated | 7.5 MB | 2026-12-28 | new list each summer (change the year) |
| **euets.info** (research extraction of the registry: coordinates, NACE Rev. 2) | `data/raw/ets/source/euets_info/eutl_2024_202410.zip` | `ets/fetch_ets.sh`; editions listed on euets.info | no data licence stated — used on the owner's word that the author agrees | 59 MB | 2026-12-28 (state October 2024) | when a new edition appears |

Where the fetch step of each source lives:

| Source | Fetch step |
|---|---|
| OpenStreetMap, IED, PfA, Overture | address constants in `src/geoextract/config.py`, fetched by the pipeline (`geoextract run`, `download.py`) |
| MaStR | `mastr/README.md` (`fetch_export_segmented.sh`, `parse_export.py`, `parse_storage_units.py`) |
| Handelsregister 2022 | `registers/fetch_handelsregister_2022.sh` (run inside `data/raw/handelsregister/`) |
| Handelsregister 2019, GLEIF, Common Crawl, WZ key, sEEnergies, VG5000 | `fetch_static_files.sh <name>` — all addresses confirmed by a header request on 2026-12-30 |
| Wikidata | `geoextract wikidata enrich`, `geoextract web settle --fetch` |
| Association member lists | `associations/refresh.sh <key>` |
| Emissions trading, DEHSt list, euets.info | `ets/fetch_ets.sh` |

A refresh of OpenStreetMap or MaStR rebuilds the merged table. The website results on the
present table (verdicts, hand checks, group links, candidates) must be carried over to the
new one by entity id and name: keep a copy of the old table, then run
`geoextract extract` → `geoextract attach` → `geoextract carry --scope DE --from <old
…_4326.parquet>` (try `--dry-run` first) → `register match` → `register forms` →
`web siblings` → `web settle` → serve build. Old rows with a result that found no new row
are listed in `geoextract/eval/carry_unmatched_<scope>.csv` for a hand review.

Paid / metered services (no bulk file): Serper (Google results, key `SERPER_API_KEY`,
cache `geoextract/web/search_cache_serper.parquet`), the free search engines behind SearXNG
(`search_cache.parquet`), the imprint cache `geoextract/web/impressum_cache.parquet`.
Websites change: the imprint and search caches age like every other source.

## Association member lists

One script per association, run from the repository root; each saves the fetched pages in
`data/raw/associations/<key>/pages/` and writes `members.csv`. A second run reads the saved
pages and fetches nothing — `refresh.sh <key>` moves the old folder aside
(`<key>.<date>`) and fetches again. One request per second, no login, no personal contact
data in the table.

| key | Association | Start page | Notes |
|---|---|---|---|
| vdma | machinery | https://www.vdma.eu/de/mitglieder | public data request behind the search, 358 pages of 10 |
| vci | chemicals | https://www.vci.de/der-vci/mitglieder/chemie-unternehmen | letter pages; excluded in the site's robots.txt, read on the owner's word that this is cleared |
| vda | automotive | https://www.vda.de/vda/de/mitglieder | five group pages (`vda_fetch.py` then `vda.py`) |
| spectaris | optics, medical technology | https://www.spectaris.de/verband/mitglieder | list + 199 profile pages |
| bdew | energy and water | https://www.bdew.de/verband/mitglieder/mitgliederuebersicht/ | letter pages; excluded in robots.txt, as VCI |
| agfw | district heating | https://www.agfw.de/mitgliedschaft/mitgliedsunternehmen | paging form |
| bsw | solar | https://www.solarwirtschaft.de/unsere-mitglieder/ | 995 profile pages (128 MB) |
| bvse | recycling | https://www.bvse.de/ueber-uns/mitglieder.html | profiles + 30 material filters |
| biogas | biogas companies | https://members.biogas.org/edcom/webfvb.nsf/id/DE_Alle_Firmen_sortiert_nach_Firma | list + one filtered list per criterion |
| ik, prok | plastics | https://kunststoffverpackungen.de/der-verband/mitgliedschaft/ , https://www.pro-kunststoff.de/ueber-uns/mitglieder.html | one page each |
| milch | dairy | https://milchindustrie.de/ueber-uns/unsere-mitglieder/ | per plant |
| papier | paper | https://www.papierindustrie.de/verband/mitgliedsunternehmen | one page |
| glas | glass | https://www.bvglas.de/ueber-den-bv-glas/mitglieder | per plant |
| kalk | lime | https://www.kalk.de/verband/verbandsmitglieder | 7 pages |
| keramik | ceramics | https://www.keramverbaende.de/ | six company lists |
| stahl | steel | https://www.wvstahl.de/unternehmen/ , https://www.wvstahl.de/standorte/ | companies + plants with coordinates |
| zement | cement | https://www.vdz-online.de/mitglieder | one page |
| en2x | refineries and fuels | https://en2x.de/ueber-en2x/mitglieder/ | one page |
| guss | foundries | https://wer-giesst-was.de/ | supplier search, one request per federal state |

After a refresh: `uv run geoextract attach --scope DE` (matches, links and appends again —
the stage first removes what its earlier run wrote), then the served build.

Not usable (checked 2026-12-28): VKU, BDE (no public list); ZVEI, DVGW (names only);
umbrella bodies (WSM, GKV, WVMetalle, BVE …); chambers of commerce and of crafts (no
public nationwide data; paid address data has no website field).
