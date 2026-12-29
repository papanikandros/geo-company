#!/usr/bin/env bash
# Segmented MaStR fetch v3 — accepts ONLY HTTP 206 responses with exact size
# (the server intermittently ignores Range and sends 200/full-file).
set -u
URL="https://download.marktstammdatenregister.de/Gesamtdatenexport_20260827_26.1.zip"
DEST="$HOME/.open-MaStR/data/xml_download/Gesamtdatenexport_20260827.zip"
PARTDIR="$HOME/.open-MaStR/data/xml_download/parts"
TOTAL=3160162484
CHUNK=$((16 * 1024 * 1024))
mkdir -p "$PARTDIR"

fetch_chunk() {
  local idx=$1
  local start=$((idx * CHUNK))
  local end=$((start + CHUNK - 1)); [ $end -ge $TOTAL ] && end=$((TOTAL - 1))
  local want=$((end - start + 1)) part="$PARTDIR/part_$(printf %05d $idx)" tries=0
  [ "$(stat -c %s "$part" 2>/dev/null || echo 0)" -eq "$want" ] && return 0
  while [ $tries -lt 60 ]; do
    local code
    code=$(curl -sf --max-time 900 --speed-limit 1024 --speed-time 60 --max-filesize "$want" \
                -r "$start-$end" -o "$part.tmp" -w "%{http_code}" "$URL" 2>/dev/null) || code=000
    if [ "$code" = "206" ] && [ "$(stat -c %s "$part.tmp" 2>/dev/null || echo 0)" -eq "$want" ]; then
      mv "$part.tmp" "$part"; echo "chunk $idx done"; return 0
    fi
    rm -f "$part.tmp"; tries=$((tries + 1)); sleep 2
  done
  echo "chunk $idx FAILED"; return 1
}
export -f fetch_chunk; export URL PARTDIR TOTAL CHUNK

NCHUNKS=$(( (TOTAL + CHUNK - 1) / CHUNK ))
echo "v3: fetching $NCHUNKS validated chunks with 12 workers"
seq 0 $((NCHUNKS - 1)) | xargs -P 12 -I{} bash -c 'fetch_chunk {}' || true

missing=0
for i in $(seq 0 $((NCHUNKS - 1))); do
  start=$((i * CHUNK)); end=$((start + CHUNK - 1)); [ $end -ge $TOTAL ] && end=$((TOTAL - 1))
  want=$((end - start + 1))
  [ "$(stat -c %s "$PARTDIR/part_$(printf %05d $i)" 2>/dev/null || echo 0)" -ne "$want" ] \
    && { echo "MISSING chunk $i"; missing=1; }
done
[ $missing -eq 1 ] && { echo "ASSEMBLY ABORTED — rerun to resume"; exit 1; }
cat "$PARTDIR"/part_* > "$DEST"
echo "assembled $(stat -c %s "$DEST") bytes — verifying zip"
if python3 - <<'PY'
import os, sys, zipfile
z = zipfile.ZipFile(os.path.expanduser("~/.open-MaStR/data/xml_download/Gesamtdatenexport_20260827.zip"))
sys.exit(0 if z.testzip() is None else 1)
PY
then rm -rf "$PARTDIR"; echo "ZIP VERIFIED OK"
else echo "ZIP STILL CORRUPT"; exit 1; fi
