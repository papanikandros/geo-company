#!/bin/sh
# Emissions trading (EU ETS = European Union Emissions Trading System), German installations.
# Run from the repository root; downloads about 100 MB into data/raw/ets/source/ and rebuilds the
# three tables in data/raw/ets/. A download needs the owner's go (see CLAUDE.md, golden rule 3).
# Needs the system tool pdftotext (poppler) for the list of the German authority DEHSt.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
OUT=data/raw/ets
SRC=$OUT/source
EC=https://climate.ec.europa.eu/document/download
UR=https://dlsclimabi.blob.core.windows.net/public-data/eutlpublic_prod/extracts/_all_extracts

# 1. Union Registry of the European Commission (licence CC BY 4.0, Commission legal notice).
#    The three daily extracts are the working files; the spreadsheets are kept as originals.
#    The spreadsheet addresses change with every yearly edition: take the current ones from
#    https://climate.ec.europa.eu/eu-action/carbon-markets/eu-emissions-trading-system-eu-ets/union-registry_en
uv run python "$HERE/ets_dl.py" "$SRC" 60 \
  "operators_daily.csv.gz=$UR/operator/operators_daily.csv.gz" \
  "operators_yearly_activity_daily.csv.gz=$UR/operators_yearly_activity/operators_yearly_activity_daily.csv.gz" \
  "accounts_daily.csv.gz=$UR/account/accounts_daily.csv.gz" \
  "compliance_2025_code_en.xlsx=$EC/f7de3320-ca3d-43d1-afd4-bf0b5d3d355f_en?filename=compliance_2025_code_en.xlsx" \
  "verified_emissions_2025_en.xlsx=$EC/53018483-62b3-499e-9ab9-b4a831cc44f4_en?filename=verified_emissions_2025_en.xlsx" \
  "policy_ets_registry_operators_ets_en.xlsx=$EC/ab2c1214-decb-40bc-bb0d-d37f080bdebd_en?filename=policy_ets_registry_operators_ets_en.xlsx"

# 2. DEHSt installation list (PDF, one edition per year: change the year in the address and in
#    ets_dehst_parse.py / ets_build.py when a new list is out). No reuse licence stated.
uv run python "$HERE/ets_dl.py" "$SRC" 60 \
  "dehst_anlagenliste_2025.pdf=https://www.dehst.de/SharedDocs/downloads/DE/anlagenlisten/2021-2030/2025.pdf?__blob=publicationFile&v=3"
pdftotext -tsv "$SRC/dehst_anlagenliste_2025.pdf" "$SRC/dehst_anlagenliste_2025.tsv"
uv run python "$HERE/ets_dehst_parse.py" "$SRC/dehst_anlagenliste_2025.tsv" "$OUT/dehst_2025.csv"

# 3. euets.info (research extraction of the transaction log by J. Abrell: coordinates, industry
#    codes, parent company; no data licence stated — used with the author's consent assumed by
#    the owner). The file name carries the edition: see https://www.euets.info/download/
uv run python "$HERE/ets_dl.py" "$SRC/euets_info" 120 \
  "eutl_2024_202410.zip=https://euets-info-public.s3.eu-central-1.amazonaws.com/eutl_2024_202410.zip"

# 4. Build installations_DE.csv and emissions_DE.csv (reads source/, cwd = data/raw/ets)
cd "$OUT"
uv run python "$HERE/ets_build.py"
uv run python "$HERE/ets_sources.py"
