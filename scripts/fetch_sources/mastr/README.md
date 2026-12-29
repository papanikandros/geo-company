# MaStR (Marktstammdatenregister, energy plant register) — fetch and parse

Full export of the Bundesnetzagentur, one zip per day (about 3.2 GB), licence DL-DE-BY 2.0.
Copy in use: export of 2026-08-27, parsed into `data/raw/mastr/mastr.db` (11 GB); the zip is
kept as `data/raw/mastr/Gesamtdatenexport_20260827.zip.bak`.

Steps for a refresh (run from the repository root; a download needs the owner's go):

1. Pick the export date and take the day's address from
   https://www.marktstammdatenregister.de/MaStR/Datendownload (the file name carries the
   date and a version, e.g. `Gesamtdatenexport_20260827_26.1.zip`). Set `URL`, `DEST` and
   `TOTAL` (bytes) in `fetch_export_segmented.sh`. The script fetches 16 MB pieces and
   accepts only exact partial answers — the server sometimes ignores the range and sends
   the whole file — then tests the zip.
2. Copy the zip to `data/raw/mastr/<name>.bak` BEFORE parsing.
3. Set the same date in `parse_export.py` and `parse_storage_units.py` and run both
   (`uv run python scripts/fetch_sources/mastr/parse_export.py`; about 1 h).
   **Always pin `date=`**: without it open-mastr downloads again AND deletes its cache
   folder `~/.open-MaStR/data/xml_download/`.
4. `uv run python scripts/mastr_acceptance_checks.py`, then the pipeline (`geoextract run`)
   and every later stage.
