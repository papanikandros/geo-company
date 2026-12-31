"""The imprint cache in parts.

Until 2026-12-30 the cache was ONE parquet file (`web/impressum_cache.parquet`, 630 MB for
231 000 hosts) that every stage read whole and wrote whole after each 500 hosts. With the
≈ 1.5 million hosts of the map sources it would grow to ≈ 5 GB: too large for memory and a
rewrite of the whole file every few minutes.

Now: `web/impressum_cache/part_NNN.parquet`, 256 parts, a host always in the part given by
a checksum of its name. A stage reads only the records of the hosts it works on
(`read(root, hosts=…)`) and a save rewrites only the parts that received new records
(`upsert`). One part is written to a temporary file and moved into place, so a stop in
the middle never leaves a half file.

The first access moves an old single file into the parts (`split`) and keeps it as
`impressum_cache.pre_split.parquet`.
"""
from __future__ import annotations

import os
import zlib
from collections.abc import Iterable
from pathlib import Path

import pandas as pd

__all__ = ["PARTS", "Progress", "folder", "hosts", "part_of", "read", "split", "upsert"]

PARTS = 256
_LISTS = ("tokens", "postcodes")


def folder(data_root: Path) -> Path:
    return Path(data_root) / "geoextract" / "web" / "impressum_cache"


def _single(data_root: Path) -> Path:
    return Path(data_root) / "geoextract" / "web" / "impressum_cache.parquet"


def part_of(host: str) -> int:
    return zlib.crc32(host.encode("utf-8", "replace")) % PARTS


def _part(data_root: Path, k: int) -> Path:
    return folder(data_root) / f"part_{k:03d}.parquet"


def _normalise(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.drop_duplicates("host", keep="last").reset_index(drop=True)
    for c in frame.columns:
        if c in _LISTS:
            continue
        frame[c] = pd.to_numeric(frame[c], errors="coerce") if c == "imp_score" else frame[c].astype("string")
    return frame


def _write(path: Path, frame: pd.DataFrame) -> None:
    tmp = path.with_suffix(f".tmp{os.getpid()}")
    frame.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def split(data_root: Path) -> int:
    """Move the old single file into the parts (once). Returns the number of hosts moved."""
    old = _single(data_root)
    if not old.exists():
        return 0
    cache = pd.read_parquet(old)
    folder(data_root).mkdir(parents=True, exist_ok=True)
    key = cache["host"].astype(str).map(part_of)
    for k, g in cache.groupby(key):
        _write(_part(data_root, int(k)), _normalise(g))
    os.replace(old, old.with_name("impressum_cache.pre_split.parquet"))
    print(f"[impcache] {len(cache)} hosts moved into {key.nunique()} parts; old file kept as impressum_cache.pre_split.parquet")
    return len(cache)


def _ready(data_root: Path) -> None:
    if _single(data_root).exists():
        if folder(data_root).exists() and any(folder(data_root).glob("part_*.parquet")):
            raise RuntimeError("both the single imprint cache file and the parts exist — remove or rename one of them")
        split(data_root)


def read(data_root: Path, hosts: Iterable[str] | None = None, columns: list[str] | None = None) -> pd.DataFrame:
    """The records of ``hosts`` (all records when None), optionally only some columns."""
    _ready(data_root)
    want: dict[int, set[str]] | None = None
    if hosts is not None:
        want = {}
        for h in hosts:
            if isinstance(h, str):
                want.setdefault(part_of(h), set()).add(h)
    cols = None if columns is None else list(dict.fromkeys(["host", *columns]))
    frames = []
    for k in (range(PARTS) if want is None else sorted(want)):
        p = _part(data_root, k)
        if not p.exists():
            continue
        if cols is not None:
            import pyarrow.parquet as pq
            have = set(pq.read_schema(p).names)
            f = pd.read_parquet(p, columns=[c for c in cols if c in have])
        else:
            f = pd.read_parquet(p)
        if want is not None:
            f = f[f["host"].isin(want[k])]
        if len(f):
            frames.append(f)
    if not frames:
        return pd.DataFrame(columns=cols or ["host", "status"])
    return pd.concat(frames, ignore_index=True)


def hosts(data_root: Path) -> set[str]:
    return set(read(data_root, columns=["host"])["host"])


def upsert(data_root: Path, records: list[dict] | pd.DataFrame) -> int:
    """Add or replace the records of their hosts; only the parts concerned are rewritten."""
    new = records if isinstance(records, pd.DataFrame) else pd.DataFrame(records)
    if not len(new):
        return 0
    _ready(data_root)
    folder(data_root).mkdir(parents=True, exist_ok=True)
    key = new["host"].astype(str).map(part_of)
    for k, g in new.groupby(key):
        p = _part(data_root, int(k))
        if p.exists():
            g = pd.concat([pd.read_parquet(p), g], ignore_index=True)
        _write(p, _normalise(g))
    return len(new)


class Progress:
    """Hosts a long fetching step has already tried, kept in a text file (`web/progress_<name>.txt`), so
    a restart after a crash or a reboot continues instead of trying a day's hosts again. The imprints found
    are in the cache anyway; this file remembers the hosts where nothing was found. `clear()` when the
    step's results are written to the table."""

    def __init__(self, data_root: Path, name: str):
        self.path = Path(data_root) / "geoextract" / "web" / f"progress_{name}.txt"
        self.done: set[str] = set()
        if self.path.exists():
            self.done = {line.strip() for line in self.path.read_text().splitlines() if line.strip()}

    def add(self, hosts: Iterable[str]) -> None:
        new = [h for h in hosts if h not in self.done]
        if not new:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write("".join(h + "\n" for h in new))
        self.done.update(new)

    def clear(self) -> None:
        self.done = set()
        self.path.unlink(missing_ok=True)
