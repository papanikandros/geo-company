"""Copy a served version from a running geoextract server (the mirror image of
``scripts/serve_push.sh``): ``geoextract serve pull --url https://<host> --scope DE``.

The server hands out every file of its ``current`` version under ``/data/`` and lists them
in ``/v1/manifest`` with size and SHA-256. This module downloads exactly those files into
``data/serve/<scope>/<version>/`` and sets the ``current`` link, so that ``geoextract serve
api`` (or ``docker compose up -d``) serves the same data here. Nothing of the pipeline is
re-run and no pipeline input is needed.

* The password (the server's ``GEOEXTRACT_WEB_PASSWORD``) is read from the environment
  variable ``GEO_PW`` and sent as a bearer token; it is never printed or stored.
* Resumable: an interrupted file continues where it stopped (HTTP Range); a finished file
  is not fetched again. A file that the local ``current`` version already holds with the
  same checksum is linked instead of downloaded, so an update only moves what changed.
* Every file is checked against the manifest's SHA-256 before the version is switched in;
  the version becomes visible only when it is complete.
* A refused password stops the run at once: the server locks an address after five wrong
  attempts, so there is no retry.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
from pathlib import Path

import requests

PASSWORD_ENV = "GEO_PW"
CHUNK = 1 << 20
RETRIES = 5
TIMEOUT = (15, 120)

__all__ = ["pull", "PullError"]


class PullError(RuntimeError):
    """The copy cannot be completed (refused password, missing file, wrong checksum)."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(CHUNK):
            h.update(block)
    return h.hexdigest()


def _matches(path: Path, meta: dict) -> bool:
    return path.is_file() and path.stat().st_size == meta["bytes"] and _sha256(path) == meta["sha256"]


def _safe_rel(rel: str) -> Path:
    """Manifest paths come from the server: accept plain relative paths only."""
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts or not p.parts:
        raise PullError(f"refusing the manifest path {rel!r}")
    return p


def _check(resp: requests.Response, what: str) -> None:
    if resp.status_code in (401, 403, 429):
        raise PullError(f"{what}: the server refused the password (HTTP {resp.status_code}) — "
                        f"check {PASSWORD_ENV}; not retried, wrong attempts lock the address")
    if resp.status_code >= 400:
        raise PullError(f"{what}: HTTP {resp.status_code}")


def _download(session: requests.Session, url: str, dest: Path, meta: dict) -> None:
    """Fetch ``url`` to ``dest`` through ``dest.part``, resuming a partial file."""
    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, RETRIES + 1):
        have = part.stat().st_size if part.exists() else 0
        if have > meta["bytes"]:
            part.unlink()
            have = 0
        if have < meta["bytes"] or not part.exists():
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                with session.get(url, headers=headers, stream=True, timeout=TIMEOUT) as r:
                    _check(r, url)
                    mode = "ab" if (have and r.status_code == 206) else "wb"
                    with part.open(mode) as f:
                        for block in r.iter_content(CHUNK):
                            f.write(block)
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError):
                if attempt == RETRIES:
                    raise PullError(f"{url}: connection kept failing — run the command again to resume") from None
                time.sleep(5 * attempt)
                continue
        if part.stat().st_size == meta["bytes"] and _sha256(part) == meta["sha256"]:
            part.replace(dest)
            return
        if part.stat().st_size >= meta["bytes"]:
            part.unlink()                       # complete but wrong: start this file again
        if attempt == RETRIES:
            raise PullError(f"{url}: size or checksum does not match the manifest")
    raise PullError(f"{url}: not downloaded")


def pull(data_root: Path, scope: str, url: str, password: str | None = None,
         session: requests.Session | None = None) -> Path:
    """Copy the server's current version for ``scope``; return the local version folder."""
    url = url.rstrip("/")
    password = password if password is not None else os.environ.get(PASSWORD_ENV, "")
    session = session or requests.Session()
    if password:
        session.headers["Authorization"] = f"Bearer {password}"

    r = session.get(f"{url}/data/manifest.json", timeout=TIMEOUT)
    _check(r, "manifest")
    manifest_bytes = r.content
    manifest = json.loads(manifest_bytes)
    if manifest.get("scope") != scope:
        raise PullError(f"the server serves scope {manifest.get('scope')!r}, not {scope!r}")
    version = manifest["version"]
    if Path(version).name != version or version in ("", ".", ".."):
        raise PullError(f"refusing the version name {version!r}")
    files = {rel: meta for rel, meta in manifest["files"].items()}
    total = sum(m["bytes"] for m in files.values())
    print(f"[pull] {url}: scope {scope}, version {version}, built {manifest.get('generated_at')}, "
          f"{len(files)} files, {total / 1e6:.0f} MB", flush=True)

    base = data_root / "serve" / scope
    base.mkdir(parents=True, exist_ok=True)
    final, incoming, current = base / version, base / f".{version}.incoming", base / "current"
    live = current.resolve() if current.is_symlink() and current.exists() else None
    if live and (live / "manifest.json").exists() and (live / "manifest.json").read_bytes() == manifest_bytes \
            and all((live / _safe_rel(rel)).is_file() for rel in files):
        print(f"[pull] already up to date: {live}")
        return live
    live_files = {}
    if live and (live / "manifest.json").exists():
        live_files = json.loads((live / "manifest.json").read_text(encoding="utf8")).get("files", {})

    incoming.mkdir(exist_ok=True)
    stats = {"downloaded": 0, "linked": 0, "kept": 0}
    done_bytes, t0 = 0, time.time()
    for n, (rel, meta) in enumerate(sorted(files.items()), 1):
        dest = incoming / _safe_rel(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and _matches(dest, meta):
            stats["kept"] += 1                  # finished in an earlier, interrupted run
        elif live and live_files.get(rel, {}).get("sha256") == meta["sha256"] and _matches(live / rel, meta):
            if dest.exists():
                dest.unlink()
            try:
                os.link(live / rel, dest)       # unchanged since the local version: no transfer
            except OSError:
                shutil.copy2(live / rel, dest)
            stats["linked"] += 1
        else:
            _download(session, f"{url}/data/{rel}", dest, meta)
            stats["downloaded"] += 1
        done_bytes += meta["bytes"]
        if meta["bytes"] > 50e6 or n % 50 == 0 or n == len(files):
            print(f"[pull] {n}/{len(files)} files, {done_bytes / 1e6:.0f} of {total / 1e6:.0f} MB "
                  f"({time.time() - t0:.0f} s)", flush=True)
    # the manifest goes in last: a folder without it is never taken for a version
    (incoming / "manifest.json").write_bytes(manifest_bytes)

    if final.exists():
        old = base / f"{version}.old"
        shutil.rmtree(old, ignore_errors=True)
        final.rename(old)
    incoming.rename(final)
    tmp = base / ".current.new"
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(version)
    tmp.replace(current)
    print(f"[pull] {stats} — current → {final}")
    return final
