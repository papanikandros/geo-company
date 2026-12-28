#!/bin/sh
# Fetch one association's member list again. Run from the repository root:
#   sh scripts/fetch_sources/associations/refresh.sh vdma
# The present folder is kept as data/raw/associations/<key>.<date>; a download needs the
# owner's go (sizes: see scripts/fetch_sources/README.md).
set -e
KEY=$1
HERE=$(cd "$(dirname "$0")" && pwd)
DIR=${GEOEXTRACT_DATA_DIR:-data}/raw/associations
if [ -z "$KEY" ] || [ ! -f "$HERE/$KEY.py" ]; then
  echo "usage: refresh.sh <key>   (one of the scripts in $HERE)"
  exit 1
fi
if [ -d "$DIR/$KEY" ]; then
  mv "$DIR/$KEY" "$DIR/$KEY.$(date +%Y-%m-%d)"
fi
if [ "$KEY" = "vda" ]; then
  uv run python "$HERE/vda_fetch.py"
fi
uv run python "$HERE/$KEY.py"
