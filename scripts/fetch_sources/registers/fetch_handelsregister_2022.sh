#!/usr/bin/env bash
# Resumable, single-copy download of handelsregister.db (offeneregister.de, 2022-10-21).
# Never restarts from zero: curl -C - continues from the current .part size; If-Range pins the ETag.
URL=https://daten.offeneregister.de/handelsregister.db
OUT=handelsregister.db.part
EXPECT=3718012928
ETAG='"63527559-dd9c6000"'
LOG=download.log
for attempt in $(seq 1 60); do
  have=$(stat -c %s "$OUT" 2>/dev/null || echo 0)
  if [ "$have" -ge "$EXPECT" ]; then echo "$(date -Is) complete: $have bytes" >> "$LOG"; break; fi
  echo "$(date -Is) attempt $attempt resuming at $have" >> "$LOG"
  curl -sS -C - -H "If-Range: $ETAG" --speed-limit 10000 --speed-time 60 --max-time 7200 \
       -o "$OUT" -w 'rc=%{http_code} got=%{size_download} avg=%{speed_download}B/s t=%{time_total}s\n' "$URL" >> "$LOG" 2>&1
  echo "$(date -Is) curl exit $?" >> "$LOG"
  sleep 15
done
have=$(stat -c %s "$OUT" 2>/dev/null || echo 0)
echo "$(date -Is) final size $have / $EXPECT" >> "$LOG"
