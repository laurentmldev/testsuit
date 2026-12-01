# Copyright (C) 2026 Laurent Millet-Lacombe
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# This file is part of testsuit.
# testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
# General Public License as published by the Free Software Foundation, either version 3 of the License,
# or (at your option) any later version.
# testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
# implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
# Public License for more details.
# You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
# see <https://www.gnu.org/licenses/>.

"""The file sources of testsuit.toml (testsuit.remotefiles): S3 (moto) and Nextcloud (a WebDAV server on a folder)
browsed one folder at a time, synced into the cache once (again only when changed), the free space checked first,
concurrent syncs of one file downloading it once, the cache cleaned after the retention; and their routes."""
import os
import time
from pathlib import Path

import pytest

from fake_webdav import serve
from testsuit.datasources import Catalog, SourceError
from testsuit.remotefiles import (Backend, RemoteEntry, RemoteFiles, SyncRefused, clean_rel, parse_duration,
                                  parse_size)

CSV = "Timestamps,speed\n0,1.0\n1,2.0\n2,3.5\n"


def wait(files: RemoteFiles, job: dict, timeout: float = 20) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        j = files.job(job["id"])
        if j["state"] != "running":
            return j
        time.sleep(0.05)
    raise AssertionError(f"sync still running: {files.job(job['id'])}")


def secrets(tmp_path: Path, **values) -> dict:
    out = {}
    for k, v in values.items():
        p = tmp_path / f"{k}.secret"
        p.write_text(v + "\n")
        out[f"{k}_file"] = str(p)
    return out


# ── helpers ────────────────────────────────────────────────────────────────────────────────────────────

def test_parsing():
    assert parse_duration("90d") == 90 * 86400 and parse_duration("12h") == 43200 and parse_duration("2w") == 1209600
    assert parse_size("2GB") == 2_000_000_000 and parse_size("1.5 GiB") == int(1.5 * 2**30) and parse_size(10) == 10
    assert clean_rel("/a//b/./c/") == "a/b/c"
    with pytest.raises(SourceError):
        clean_rel("a/../../etc")
    with pytest.raises(SourceError):
        parse_duration("forever")


# ── S3 ─────────────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def s3(tmp_path, monkeypatch):
    moto = pytest.importorskip("moto")
    import boto3
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="recordings")
        for key, body in {"campaigns/2026/run1/a.csv": CSV, "campaigns/2026/run1/b.csv": CSV * 2,
                          "campaigns/2026/run1/notes.md": "not data", "campaigns/2026/run1/deep/c.csv": CSV,
                          "campaigns/2026/top.csv": CSV, "other/x.csv": CSV}.items():
            client.put_object(Bucket="recordings", Key=key, Body=body.encode())
        catalog = Catalog({"lab-s3": {"type": "s3", "bucket": "recordings", "root": "campaigns/2026",
                                      "region": "us-east-1", **secrets(tmp_path, access_key="AK", secret_key="SK")},
                           "lab-influx": {"type": "influxdbV3", "url": "http://influx:8181"}}, base_dir=tmp_path)
        files = RemoteFiles(catalog, tmp_path / "cache", reserve="1kB", cleanup_every=None)
        yield files, client


def test_s3_browse_one_level_from_the_root(s3):
    files, _ = s3
    top = files.browse("lab-s3")
    assert [(e["name"], e["dir"]) for e in top["entries"]] == [("run1", True), ("top.csv", False)]
    assert top["parent"] is None
    run1 = files.browse("lab-s3", "run1")
    assert [e["name"] for e in run1["entries"]] == ["deep", "a.csv", "b.csv", "notes.md"]
    assert run1["parent"] == "" and all(not e["cached"] for e in run1["entries"])
    a = next(e for e in run1["entries"] if e["name"] == "a.csv")
    assert a["path"] == "run1/a.csv" and a["size"] == len(CSV) and a["mtime"]
    with pytest.raises(SourceError, match="no folder"):
        files.browse("lab-s3", "missing")


def test_s3_sync_file_then_up_to_date_then_changed(s3, monkeypatch):
    files, client = s3
    calls = []
    original = files.backend("lab-s3").download

    def counted(entry, dest, progress):
        calls.append(entry.rel)
        original(entry, dest, progress)
    monkeypatch.setattr(files.backend("lab-s3"), "download", counted)

    job = wait(files, files.start_sync("lab-s3", ["run1/a.csv"], "plot"))
    assert job["state"] == "done", job["error"]
    local = Path(job["paths"][0])
    assert local == files.cache_dir("lab-s3") / "run1" / "a.csv" and local.read_text() == CSV
    assert job["bytes_done"] == job["bytes"] == len(CSV) and calls == ["run1/a.csv"]
    assert next(e for e in files.browse("lab-s3", "run1")["entries"] if e["name"] == "a.csv")["cached"]

    job = wait(files, files.start_sync("lab-s3", ["run1/a.csv"], "plot"))
    assert job["state"] == "done" and job["skipped"] == 1 and calls == ["run1/a.csv"]     # up to date: kept

    client.put_object(Bucket="recordings", Key="campaigns/2026/run1/a.csv", Body=(CSV + "3,4.0\n").encode())
    job = wait(files, files.start_sync("lab-s3", ["run1/a.csv"], "extract"))
    assert job["state"] == "done" and calls == ["run1/a.csv", "run1/a.csv"]
    assert local.read_text().endswith("3,4.0\n")


def test_s3_sync_folder_takes_its_data_files(s3):
    files, _ = s3
    job = wait(files, files.start_sync("lab-s3", ["run1"]))
    assert job["state"] == "done", job["error"]
    folder = Path(job["paths"][0])
    assert folder == files.cache_dir("lab-s3") / "run1"
    assert sorted(p.name for p in folder.iterdir()) == ["a.csv", "b.csv"]      # not notes.md (no loader reads it), not deep/
    assert job["files"] == 2 and job["bytes"] == len(CSV) * 3
    # nothing of the cache's bookkeeping in the folder read by the loaders
    assert not any(p.name.startswith(".") for p in folder.rglob("*"))


def test_s3_refused_when_not_enough_space(s3, monkeypatch):
    files, _ = s3
    import shutil
    usage = shutil.disk_usage(files.folder.parent)
    monkeypatch.setattr("testsuit.remotefiles.shutil.disk_usage",
                        lambda p: usage._replace(free=len(CSV) + files.reserve - 1))
    job = wait(files, files.start_sync("lab-s3", ["run1/a.csv"]))
    assert job["state"] == "failed" and "not enough space" in job["error"] and "missing 1 B" in job["error"]
    assert not (files.cache_dir("lab-s3") / "run1" / "a.csv").exists()


def test_not_a_file_source_and_unknown_use(s3):
    files, _ = s3
    with pytest.raises(SourceError, match="not a file source"):
        files.browse("lab-influx")
    with pytest.raises(SourceError, match="unknown use"):
        files.start_sync("lab-s3", ["top.csv"], "delete")
    with pytest.raises(SourceError, match="no source"):
        files.browse("nope")
    listing = files.listing()["sources"]
    assert [s["name"] for s in listing] == ["lab-s3"]
    assert listing[0]["root"] == "/campaigns/2026" and "SK" not in str(listing) and "AK" not in str(listing)


# ── the cache: retention, concurrent syncs ─────────────────────────────────────────────────────────────

class SlowBackend(Backend):
    """One 'big.csv' of 1 MB, downloaded slowly; counts its downloads."""

    def __init__(self):
        self.downloads = 0
        self.entry = RemoteEntry("big.csv", "big.csv", False, 1_000_000, 1_700_000_000.0, "e1")

    def list(self, rel):
        return [self.entry] if rel == "" else []

    def stat(self, rel):
        return self.entry if rel == "big.csv" else RemoteEntry("", "", True) if rel == "" else None

    def download(self, entry, dest, progress):
        self.downloads += 1
        with open(dest, "wb") as f:
            for _ in range(10):
                f.write(b"x" * 100_000)
                progress(100_000)
                time.sleep(0.05)


@pytest.fixture
def slow(tmp_path, monkeypatch):
    catalog = Catalog({"nc": {"type": "nextcloud", "url": "http://nc.invalid", "user": "u", "password": "p",
                              "retention": "1d"}}, base_dir=tmp_path)
    files = RemoteFiles(catalog, tmp_path / "cache", reserve=0, cleanup_every=None)
    backend = SlowBackend()
    monkeypatch.setattr(files, "backend", lambda name, use="browse", user=None: backend)
    return files, backend


def test_concurrent_syncs_download_once(slow):
    files, backend = slow
    first = files.start_sync("nc", ["big.csv"])
    time.sleep(0.15)
    second = files.start_sync("nc", ["big.csv"])
    seen_waiting = False
    while files.job(second["id"])["state"] == "running":
        j = files.job(second["id"])
        seen_waiting |= j["waiting"] and j["bytes_done"] > 0     # follows the other download
        time.sleep(0.02)
    a, b = wait(files, first), wait(files, second)
    assert a["state"] == b["state"] == "done" and backend.downloads == 1 and seen_waiting
    assert Path(a["paths"][0]).stat().st_size == 1_000_000 and a["paths"] == b["paths"]
    assert not list((files.folder / ".testsuit" / "partial").glob("*"))


def test_cleanup_after_retention(slow):
    files, _ = slow
    job = wait(files, files.start_sync("nc", ["big.csv"]))
    local = Path(job["paths"][0])
    assert files.cleanup(time.time() + 3600) == [] and local.exists()          # used an hour ago: kept
    files.touch(local)
    assert files.cleanup(time.time() + 2 * 86400) == ["nc/big.csv"]
    assert not local.exists() and not any(files.cache_dir("nc").iterdir())


def test_cleanup_spares_a_file_being_synced(slow):
    files, _ = slow
    wait(files, files.start_sync("nc", ["big.csv"]))
    from testsuit.remotefiles import file_lock
    with file_lock(files._lock_path("nc", "big.csv")):
        assert files.cleanup(time.time() + 10 * 86400) == []
    assert files.cleanup(time.time() + 10 * 86400) == ["nc/big.csv"]


# ── Nextcloud ──────────────────────────────────────────────────────────────────────────────────────────

@pytest.fixture
def nextcloud(tmp_path):
    served = tmp_path / "served"
    (served / "Shared" / "recordings" / "bench 1").mkdir(parents=True)
    (served / "Shared" / "recordings" / "bench 1" / "speed.csv").write_text(CSV)
    (served / "Shared" / "recordings" / "summary.csv").write_text(CSV)
    (served / "Private").mkdir()
    url, stop = serve(served, "alice", "s3cret")
    catalog = Catalog({
        "team": {"type": "nextcloud", "url": url, "root": "/Shared/recordings",
                 **secrets(tmp_path, user="alice", password="s3cret")},
        "wrong": {"type": "nextcloud", "url": url, "user": "alice", "password": "nope"}}, base_dir=tmp_path)
    yield RemoteFiles(catalog, tmp_path / "cache", reserve=0, cleanup_every=None)
    stop()


def test_nextcloud_browse_and_sync(nextcloud):
    files = nextcloud
    top = files.browse("team")
    assert [(e["name"], e["dir"]) for e in top["entries"]] == [("bench 1", True), ("summary.csv", False)]
    inner = files.browse("team", "bench 1")
    assert [e["path"] for e in inner["entries"]] == ["bench 1/speed.csv"] and inner["entries"][0]["size"] == len(CSV)
    job = wait(files, files.start_sync("team", ["bench 1"], "plot"))
    assert job["state"] == "done", job["error"]
    assert (Path(job["paths"][0]) / "speed.csv").read_text() == CSV
    assert files.browse("team", "bench 1")["entries"][0]["cached"]


def test_nextcloud_wrong_credentials(nextcloud):
    with pytest.raises(SourceError, match="refuses the credentials"):
        nextcloud.browse("wrong")


# ── the routes ─────────────────────────────────────────────────────────────────────────────────────────

def test_routes(nextcloud, tmp_path):
    from fastapi.testclient import TestClient

    from testsuit.exploit.editor.standalone import create_app
    app = create_app(None, plugins=False, catalog=nextcloud.catalog, files=nextcloud)
    with TestClient(app) as client:
        listing = client.get("/sources").json()
        assert [s["name"] for s in listing["sources"]] == ["team", "wrong"]
        assert "s3cret" not in str(listing)
        assert client.get("/sources/team/browse", params={"path": "bench 1"}).json()["entries"][0]["name"] == "speed.csv"
        assert client.get("/sources/team/browse", params={"path": "../.."}).status_code == 400
        job = client.post("/sources/team/sync", json={"paths": ["summary.csv"], "use": "plot"})
        assert job.status_code == 201
        for _ in range(200):
            j = client.get(f"/sources/sync/{job.json()['id']}").json()
            if j["state"] != "running":
                break
            time.sleep(0.05)
        assert j["state"] == "done" and Path(j["paths"][0]).read_text() == CSV
        # the file synced is read as any local file by the Plot page
        readable = client.get("/plot/readable", params={"path": j["paths"][0]}).json()
        assert readable["format"]
        assert client.get("/sources/sync/nope").status_code == 404


def test_config_cache_section(tmp_path):
    from testsuit.app.config import ConfigError, load_config
    cfg = tmp_path / "testsuit.toml"
    cfg.write_text('[cache]\nfolder = "cache"\nreserve = "2GB"\n[sources.s]\ntype = "s3"\nbucket = "b"\n')
    config = load_config(cfg)
    files = RemoteFiles.from_config(config, cleanup_every=None)
    assert files.folder == (tmp_path / "cache").resolve() and files.reserve == 2_000_000_000
    assert files.listing()["sources"][0]["error"] is None
    cfg.write_text('[cache]\nreserve = "lots"\n')
    with pytest.raises(ConfigError, match="cache.reserve"):
        load_config(cfg)


def test_threads_safe_reserve(slow):
    """Two syncs at once count each other's bytes before checking the free space."""
    files, _ = slow
    files.reserve = 0
    assert files._reserved == 0
    jobs = [files.start_sync("nc", ["big.csv"]) for _ in range(3)]
    for j in jobs:
        assert wait(files, j)["state"] == "done"
    assert files._reserved == 0


# ── find by pattern ─────────────────────────────────────────────────────────────────────────────────────

def test_s3_find_by_pattern_in_subfolders(s3):
    """One listing of the prefix (no delimiter): the files of the subfolders too, case ignored."""
    files, _ = s3
    found = files.find("lab-s3", ["run1"], "*.CSV")
    assert [e["path"] for e in found["entries"]] == ["run1/a.csv", "run1/b.csv", "run1/deep/c.csv"]
    assert not found["truncated"] and all(not e["dir"] for e in found["entries"])
    everywhere = files.find("lab-s3", [], "c.csv")
    assert [e["path"] for e in everywhere["entries"]] == ["run1/deep/c.csv"]
    with pytest.raises(SourceError, match="pattern"):
        files.find("lab-s3", ["run1"], " ")


def test_nextcloud_find_walks_the_folders(nextcloud):
    found = nextcloud.find("team", [""], "*.csv")
    assert [e["path"] for e in found["entries"]] == ["bench 1/speed.csv", "summary.csv"]


def test_local_find(tmp_path):
    from testsuit.exploit.editor.runs import ExploitRuns
    (tmp_path / "a" / "deep").mkdir(parents=True)
    (tmp_path / ".hidden").mkdir()
    for p in ("a/x_toto.h5", "a/deep/y_TOTO.h5", "a/deep/z.h5", ".hidden/w_toto.h5", "toto.h5.bak"):
        (tmp_path / p).write_text("x")
    runs = ExploitRuns([], tmp_path / "results", anywhere=True)
    found = runs.find([str(tmp_path)], "*toto.h5")
    assert [Path(e["path"]).name for e in found["entries"]] == ["y_TOTO.h5", "x_toto.h5"]   # by path


def test_a_file_unreadable_in_place_is_read_from_a_local_copy(tmp_path, monkeypatch):
    """[Errno 22] at the first read (a cloud client's mounted folder: Nextcloud's virtual files on Windows): the file
    is copied into the cache folder of the file sources, once while it does not change, and loaded from there."""
    import errno

    from testsuit import remotefiles
    from testsuit.datatools.DataFileMgrs import formats
    from testsuit.datatools.DataFileMgrs.FolderParamMgr import FolderParamMgr
    mount = tmp_path / "nextcloud_mount"
    mount.mkdir()
    data = mount / "demo.csv"
    data.write_text("Timestamps,p\n0,1\n1,2\n")
    cache = RemoteFiles(folder=tmp_path / "cache", cleanup_every=None)
    monkeypatch.setattr(remotefiles, "_mounted_cache", cache)
    real = formats.create_file_mgr

    def mounted(filename, idx=0):
        if str(filename).startswith(str(mount)):
            raise OSError(errno.EINVAL, "Invalid argument")
        return real(filename, idx)
    monkeypatch.setattr(formats, "create_file_mgr", mounted)
    mgr = FolderParamMgr(str(data))
    assert [m.getFileName().startswith(str(cache.folder)) for m in mgr.getFileMgrs()] == [True]
    copy = remotefiles.mounted_copy(data)
    assert copy.read_text() == data.read_text() and copy.is_relative_to(cache.folder / remotefiles.MOUNTED)
    stamp = copy.stat().st_mtime_ns
    assert remotefiles.mounted_copy(data).stat().st_mtime_ns == stamp           # not copied again
    data.write_text("Timestamps,p\n0,1\n1,2\n2,3\n")
    assert remotefiles.mounted_copy(data).read_text().count("\n") == 4           # changed: copied again
    # the page: the file under its own path, the copy named, and a warning over COPY_WARNING
    from testsuit.exploit.editor import plots
    found = plots.PlotData().sources([str(data)])
    f = found["sources"][0]["files"][0]
    assert f["path"] == str(data) and f["copy"].startswith(str(cache.folder)) and found["warnings"] == []
    monkeypatch.setattr(plots, "COPY_WARNING", 10)
    assert "copied to the cache folder" in plots.PlotData().sources([str(data)])["warnings"][0]
    assert remotefiles.unreadable_in_place(Exception("Unable to open file (errno = 22, error message = 'Invalid argument')"))
    assert not remotefiles.unreadable_in_place(FileNotFoundError(2, "no such file"))
