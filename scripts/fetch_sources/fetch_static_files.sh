#!/bin/sh
# Single-file sources that are fetched with scripts/fetch_resumable.sh
#   (URL  OUT  EXPECT_BYTES  ETAG  [LOG]; resumable, writes a sha256 beside the file).
# Nothing runs by default: call one block by name, from the repository root, after the
# owner's go:   sh scripts/fetch_sources/fetch_static_files.sh gleif
# For a NEW edition take size and ETag first:  curl -sI <address>
#
# All addresses answered a header request on 2026-12-30 (sizes: register dump 2019
# 260455433 bytes, ETag "5c5944a3-f863c09"; Common Crawl 893039383; VG5000 8826257 —
# the same as the files in use). GLEIF: the address below forwards to the day's zip
# (2026-12-29: 518763587 bytes); ask `curl -sIL` for the final address, size and ETag
# and pass THAT address, the resumable fetch does not follow a forward.
F=scripts/fetch_resumable.sh
case "$1" in
  handelsregister2019)   # OpenCorporates dump of 2019 via offeneregister.de, CC BY 4.0, 260 MB, static
    sh $F "https://daten.offeneregister.de/de_companies_ocdata.jsonl.bz2" \
       data/raw/handelsregister/de_companies_ocdata.jsonl.bz2 260455433 "$2" ;;
  gleif)                 # legal-entity identifiers, golden copy, CC0, about 500 MB, new file daily
    # the file name carries date and hour; list of editions: https://www.gleif.org/en/lei-data/gleif-golden-copy/download-the-golden-copy
    # $2 = final address from: curl -sIL https://goldencopy.gleif.org/api/v2/golden-copies/publishes/lei2/latest.csv
    sh $F "$2" "data/raw/gleif/$(basename "$2")" "$3" "$4" ;;
  commoncrawl)           # domain list of the web graph, 893 MB; release name changes every quarter
    REL=${2:-cc-main-2026-jun-jul-aug}
    sh $F "https://data.commoncrawl.org/projects/hyperlinkgraph/$REL/domain/$REL-domain-vertices.txt.gz" \
       "data/raw/commoncrawl/$REL-domain-vertices.txt.gz" "$3" "$4" ;;
  wz2025)                # Destatis: WZ 2008 → WZ 2025 key, DL-DE-BY 2.0, 76 KB (address from the .meta.json)
    curl -sS -L -o data/raw/wz2025/umsteigeschluessel-wz2008-wz2025.xlsx \
      "https://www.destatis.de/DE/Methoden/Klassifikationen/Gueter-Wirtschaftsklassifikationen/Downloads/Klassifikationen-wz-2025-umsteiger-xlsx.xlsx?__blob=publicationFile&v=3" ;;
    # the classification itself (gliederung-wz2025.xlsx) was saved by hand from the same Destatis page
  seenergies)            # sEEnergies industry dataset D5.1, CC BY 4.0, 0.6 MB, static
    curl -sS -L -o data/raw/seenergies/D5_1_Industry_Dataset_With_Demand_Data.csv \
      "https://opendata.arcgis.com/datasets/5e36c0af918040ed936b4e4c101f611d_0.csv" ;;
  vg5000)                # administrative areas 1:5 000 000 (BKG), DL-DE-BY 2.0, 9 MB, yearly edition
    curl -sS -L -o data/raw/vg5000/vg5000_12-31.utm32s.shape.ebenen.zip \
      "https://daten.gdz.bkg.bund.de/produkte/vg/vg5000_1231/aktuell/vg5000_12-31.utm32s.shape.ebenen.zip" ;;
  *)
    echo "usage: fetch_static_files.sh handelsregister2019 ETAG | gleif ADDRESS BYTES ETAG | commoncrawl [RELEASE] BYTES ETAG | wz2025 | seenergies | vg5000"
    echo "the 2022 register file: scripts/fetch_sources/registers/fetch_handelsregister_2022.sh (run inside data/raw/handelsregister)"
    echo "MaStR: scripts/fetch_sources/mastr/README.md   associations: associations/refresh.sh   emissions trading: ets/fetch_ets.sh"
    echo "OpenStreetMap, IED, PfA, Overture: addresses are constants in src/geoextract/config.py, fetched by the pipeline (geoextract run)" ;;
esac
