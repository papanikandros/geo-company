"""Download files with a streaming size cap. Usage: ets_dl.py OUTDIR CAP_MB NAME=URL [NAME=URL...]
Appends one line per file to OUTDIR/_manifest.tsv (name, url, date, bytes, sha256, last-modified)."""
import sys, time, hashlib, pathlib, datetime
import requests

UA = {"User-Agent": "Mozilla/5.0 (compatible; research-fetch/1.0)"}
out = pathlib.Path(sys.argv[1])
cap = int(float(sys.argv[2]) * 1024 * 1024)
out.mkdir(parents=True, exist_ok=True)
for spec in sys.argv[3:]:
    name, url = spec.split("=", 1)
    dest = out / name
    if dest.exists():
        print("exists", name, dest.stat().st_size)
        continue
    r = requests.get(url, headers=UA, timeout=120, stream=True)
    if r.status_code != 200:
        print("FAIL", r.status_code, url)
        continue
    cl = r.headers.get("content-length")
    if cl and int(cl) > cap:
        print("TOO BIG", cl, url)
        r.close()
        continue
    h = hashlib.sha256()
    n = 0
    tmp = dest.with_suffix(dest.suffix + ".part")
    ok = True
    with open(tmp, "wb") as f:
        for chunk in r.iter_content(1 << 16):
            n += len(chunk)
            if n > cap:
                ok = False
                break
            h.update(chunk)
            f.write(chunk)
    if not ok:
        tmp.unlink()
        print("ABORTED over cap", name, url)
        continue
    tmp.rename(dest)
    line = "\t".join([name, url, datetime.date.today().isoformat(), str(n), h.hexdigest(), r.headers.get("last-modified") or ""])
    with open(out / "_manifest.tsv", "a") as m:
        m.write(line + "\n")
    print("ok", name, n, r.headers.get("content-type"))
    time.sleep(1)
