"""`geoextract serve pull` (serve/pull.py): copy a served version from a gated server —
complete and checksummed, resumable, no retry on a refused password, unchanged files are
not transferred again."""
import json

import pytest
from fastapi.testclient import TestClient
from test_serve_build import data_root  # noqa: F401  (fixture reuse)

from geoextract.serve import api, auth, build, pull

URL = "http://testserver"


class _Resp:
    def __init__(self, r):
        self.status_code, self.content = r.status_code, r.content

    def iter_content(self, n):
        for i in range(0, len(self.content), n):
            yield self.content[i:i + n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Session:
    """The slice of requests.Session that pull uses, answered by the real API app."""

    def __init__(self, client):
        self.client, self.headers, self.calls = client, {}, []

    def get(self, url, headers=None, stream=False, timeout=None):
        hdr = {**self.headers, **(headers or {})}
        self.calls.append((url[len(URL):], hdr.get("Range")))
        return _Resp(self.client.get(url[len(URL):], headers=hdr))


@pytest.fixture
def server(data_root, monkeypatch):  # noqa: F811
    version_dir = build.build(data_root, "bremen", tiles=False)
    monkeypatch.setenv("GEOEXTRACT_WEB_PASSWORD", "open-sesame")
    monkeypatch.setenv("GEOEXTRACT_WEB_SECRET", "x" * 32)
    auth._attempts.clear(); auth._locked.clear()
    return version_dir, TestClient(api.create_app(version_dir))


def _files(version_dir):
    return json.loads((version_dir / "manifest.json").read_text(encoding="utf8"))["files"]


def test_pull_copies_the_whole_version(server, tmp_path):
    src, client = server
    out = pull.pull(tmp_path / "copy", "bremen", URL, password="open-sesame", session=_Session(client))
    assert out.name == src.name and (out.parent / "current").resolve() == out
    assert (out / "manifest.json").read_bytes() == (src / "manifest.json").read_bytes()
    for rel in _files(src):
        assert (out / rel).read_bytes() == (src / rel).read_bytes()
    assert not list(out.rglob("*.part")) and not (out.parent / f".{out.name}.incoming").exists()
    api.Store(out)                                   # the copy is servable as it is


def test_refused_password_stops_without_retry(server, tmp_path):
    _, client = server
    s = _Session(client)
    with pytest.raises(pull.PullError, match="refused the password"):
        pull.pull(tmp_path / "copy", "bremen", URL, password="wrong", session=s)
    assert len(s.calls) == 1
    assert not (tmp_path / "copy" / "serve" / "bremen" / "current").exists()


def test_wrong_scope_is_refused(server, tmp_path):
    _, client = server
    with pytest.raises(pull.PullError, match="scope"):
        pull.pull(tmp_path / "copy", "DE", URL, password="open-sesame", session=_Session(client))


def test_interrupted_file_resumes_and_finished_files_stay(server, tmp_path):
    src, client = server
    rel = "companies_full.parquet"
    blob = (src / rel).read_bytes()
    inc = tmp_path / "copy" / "serve" / "bremen" / f".{src.name}.incoming"
    inc.mkdir(parents=True)
    (inc / (rel + ".part")).write_bytes(blob[:1000])                              # cut off mid-file
    (inc / "ui.json").write_bytes((src / "ui.json").read_bytes())                 # already complete
    s = _Session(client)
    out = pull.pull(tmp_path / "copy", "bremen", URL, password="open-sesame", session=s)
    assert (out / rel).read_bytes() == blob
    assert (f"/data/{rel}", "bytes=1000-") in s.calls
    assert not any(path == "/data/ui.json" for path, _ in s.calls)


def test_second_pull_transfers_only_what_changed(server, tmp_path):
    src, client = server
    root = tmp_path / "copy"
    pull.pull(root, "bremen", URL, password="open-sesame", session=_Session(client))
    s = _Session(client)
    pull.pull(root, "bremen", URL, password="open-sesame", session=s)
    assert [path for path, _ in s.calls] == ["/data/manifest.json"]             # already up to date

    # the server gets a new build in which one file differs
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf8"))
    (src / "ui.json").write_bytes((src / "ui.json").read_bytes() + b"\n")
    manifest["files"]["ui.json"] = {"bytes": (src / "ui.json").stat().st_size,
                                    "sha256": pull._sha256(src / "ui.json")}
    (src / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    s = _Session(client)
    out = pull.pull(root, "bremen", URL, password="open-sesame", session=s)
    assert sorted(path for path, _ in s.calls) == ["/data/manifest.json", "/data/ui.json"]
    assert (out / "ui.json").read_bytes() == (src / "ui.json").read_bytes()
    assert (out.parent / f"{out.name}.old").is_dir()                               # previous copy kept


def test_corrupt_download_is_rejected(server, tmp_path):
    src, client = server
    manifest = json.loads((src / "manifest.json").read_text(encoding="utf8"))
    manifest["files"]["ui.json"]["sha256"] = "0" * 64
    (src / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    with pytest.raises(pull.PullError, match="checksum"):
        pull.pull(tmp_path / "copy", "bremen", URL, password="open-sesame", session=_Session(client))
    assert not (tmp_path / "copy" / "serve" / "bremen" / "current").exists()


def test_manifest_paths_cannot_leave_the_version_folder():
    for bad in ("../x", "/etc/passwd", "a/../../b"):
        with pytest.raises(pull.PullError):
            pull._safe_rel(bad)
