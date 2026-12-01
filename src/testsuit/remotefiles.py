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

"""The file sources of ``testsuit.toml`` (kind "files"): S3 buckets and Nextcloud folders whose data files the
file pickers (Plot, Extract, the data of Exploit) browse and pick. A file picked is downloaded into the cache folder
of the server, then read as any local file by the data loaders (DataFileMgrs)::

    [sources.lab-s3]
    type = "s3"
    endpoint = "https://s3.lab.example.org"
    bucket = "recordings"
    root = "campaigns/2026"            # what the picker opens on (default: the whole bucket)
    access_key_file = "/run/secrets/s3_access"
    secret_key_file = "/run/secrets/s3_secret"
    retention = "90d"                  # a cached file not used for that long is removed (default 90d)

    [sources.team-cloud]
    type = "nextcloud"
    url = "https://cloud.example.org"
    root = "/Shared/recordings"
    user_file = "secrets/nc_user"
    password_file = "secrets/nc_password"

    [cache]                            # where they are downloaded (default: the user's cache folder)
    folder = "/data/testsuit-cache"
    reserve = "2GB"                    # free space kept: a sync that would leave less is refused

Browsing lists one folder at a time (one S3 ListObjectsV2 with a delimiter, one WebDAV PROPFIND of depth 1): a
bucket is never listed whole. Syncing a folder takes the data files directly in it (those a data loader reads), not
its subfolders. A file already cached is downloaded again only when its size, its ETag or its modification time
changed. Files are written under a temporary name and renamed once complete, one download per file at a time
(a lock file, so that two users, or the app and tsqd, picking the same file download it once: the second waits for
the first, its progress bar following that download). A sync that would leave less than ``cache.reserve`` free
is refused before downloading anything. A cached file not used (synced, plotted, extracted) within its source's
``retention`` is removed (at the start, then daily).

A source is only ever resolved here by its name (source()), with what the route does (use: browse, plot, extract):
the browser never sends a definition nor a credential.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import posixpath
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable, Iterator
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree

from testsuit.datasources import Catalog, EntryType, SourceAccessError, SourceError, register_source_type

MAX_ENTRIES = 2000                 # entries of a folder listed
MAX_FOUND = 2000                   # files a find by pattern gives at most
MAX_FIND_FOLDERS = 5000            # folders a find by pattern lists at most
DEFAULT_RETENTION = "90d"
DEFAULT_RESERVE = "1GB"
CHUNK = 1 << 20
META = ".testsuit"                 # the folder of the cache's bookkeeping (meta data, locks, partial files)
USES = ("browse", "plot", "extract")

_HTTP = {"pattern": r"https?://\S+", "hint": "an address like https://cloud.example.org"}
_RETENTION = {"key": "retention", "label": "Retention", "default": DEFAULT_RETENTION, "pattern": r"\d+\s*[mhdw]",
              "hint": "how long a cached file is kept unused: 90d, 12h, 2w"}
_VERIFY = {"key": "verify_tls", "label": "Verify TLS", "default": "true", "pattern": r"(?i)true|false|yes|no|1|0",
           "hint": "true or false"}

S3_TYPE = EntryType("s3", "S3", "files", [
    {"key": "endpoint", "label": "Endpoint", **_HTTP, "hint": "an address like https://s3.example.org (empty: AWS)"},
    {"key": "region", "label": "Region"},
    {"key": "bucket", "label": "Bucket"},
    {"key": "root", "label": "Root", "hint": "the prefix the picker opens on (empty: the whole bucket)"},
    {"key": "access_key", "label": "Access key", "secret": True},
    {"key": "secret_key", "label": "Secret key", "secret": True},
    _VERIFY, _RETENTION,
], ["bucket"])

NEXTCLOUD_TYPE = EntryType("nextcloud", "Nextcloud", "files", [
    {"key": "url", "label": "URL", **_HTTP},
    {"key": "root", "label": "Root", "hint": "the folder the picker opens on (default: /)"},
    {"key": "user", "label": "User", "secret": True},
    {"key": "password", "label": "Password", "secret": True, "hint": "an app password is best"},
    _VERIFY, _RETENTION,
], ["url", "user", "password"])


def register() -> None:
    register_source_type(S3_TYPE)
    register_source_type(NEXTCLOUD_TYPE)


register()


# ── small helpers ───────────────────────────────────────────────────────────────────────────────────────

def parse_duration(value: str | None, default: str = DEFAULT_RETENTION) -> float:
    """Seconds of '90d', '12h', '2w', '30m'."""
    m = re.fullmatch(r"\s*(\d+)\s*([mhdw])\s*", str(value or default))
    if not m:
        raise SourceError(f"'{value}' is not a duration such as 90d, 12h, 2w")
    return int(m[1]) * {"m": 60, "h": 3600, "d": 86400, "w": 7 * 86400}[m[2]]


def parse_size(value: str | int | None, default: str = DEFAULT_RESERVE) -> int:
    """Bytes of '2GB', '500MB', '1.5 GiB', 1000."""
    if isinstance(value, int):
        return value
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKMGT]?i?)B?\s*", str(value or default))
    if not m:
        raise SourceError(f"'{value}' is not a size such as 2GB or 500MB")
    unit = m[2].upper()
    base = 1024 if unit.endswith("I") else 1000
    power = " KMGT".index(unit[0]) if unit else 0
    return int(float(m[1]) * base ** power)


def human_size(n: float) -> str:
    for unit in ("B", "kB", "MB", "GB", "TB"):
        if n < 1000 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n} B"


def clean_rel(path: str | None) -> str:
    """A path inside a source, relative to its root, as a/b/c (no '..', no leading /)."""
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise SourceError(f"'{path}': '..' is not allowed")
    return "/".join(parts)


def _true(v: Any) -> bool:
    return str(v).strip().lower() in ("true", "yes", "1")


def default_cache_folder() -> Path:
    """%LOCALAPPDATA%\\testsuit\\sources on Windows, $XDG_CACHE_HOME/testsuit/sources or ~/.cache/... elsewhere."""
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "testsuit" / "sources"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "testsuit" / "sources"


@contextlib.contextmanager
def file_lock(path: Path, wait: Callable[[], None] | None = None, blocking: bool = True) -> Iterator[bool]:
    """An exclusive lock on path (created), held by the block, between threads and processes. wait: called about
    every 0.2 s while another holds it. blocking False: yields False at once when it is held."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            import fcntl

            def attempt() -> bool:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return True
                except OSError:
                    return False

            def release():
                fcntl.flock(fd, fcntl.LOCK_UN)
        except ImportError:  # pragma: no cover - Windows
            import msvcrt

            def attempt() -> bool:
                try:
                    os.lseek(fd, 0, 0)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    return True
                except OSError:
                    return False

            def release():
                os.lseek(fd, 0, 0)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        got = attempt()
        while not got and blocking:
            if wait:
                wait()
            time.sleep(0.2)
            got = attempt()
        try:
            yield got
        finally:
            if got:
                release()
    finally:
        os.close(fd)


# ── what a source holds ─────────────────────────────────────────────────────────────────────────────────

@dataclass
class RemoteEntry:
    name: str
    rel: str                      # relative to the root of the source
    dir: bool
    size: int | None = None
    mtime: float | None = None    # seconds since the epoch
    etag: str | None = None


def name_matches(name: str, pattern: str) -> bool:
    """Whether a file name matches a glob pattern (*toto.h5, run_??.csv, [ab]*.tdms), case ignored."""
    import fnmatch
    return fnmatch.fnmatchcase(name.lower(), pattern.lower())


class Backend:
    """What a file source does: list one folder, tell what one path is, download one file."""

    def list(self, rel: str) -> list[RemoteEntry]:
        raise NotImplementedError

    def walk(self, rel: str) -> Iterator[RemoteEntry]:
        """Every file under a folder, its subfolders included (by default: listed one folder at a time, at most
        MAX_FIND_FOLDERS of them)."""
        todo, seen = [rel], 0
        while todo and seen < MAX_FIND_FOLDERS:
            folder = todo.pop(0)
            seen += 1
            for e in self.list(folder):
                if e.dir:
                    todo.append(e.rel)
                else:
                    yield e

    def stat(self, rel: str) -> RemoteEntry | None:
        raise NotImplementedError

    def download(self, entry: RemoteEntry, dest: Path, progress: Callable[[int], None]) -> None:
        raise NotImplementedError


class S3Backend(Backend):
    def __init__(self, fields: dict):
        try:
            import boto3
            from botocore.config import Config
        except ImportError as e:  # pragma: no cover - a default dependency
            raise SourceError("S3 sources need boto3: pip install boto3") from e
        self.bucket = fields["bucket"]
        self.prefix = clean_rel(fields.get("root"))
        self.client = boto3.client(
            "s3", endpoint_url=fields.get("endpoint") or None, region_name=fields.get("region") or None,
            aws_access_key_id=fields.get("access_key") or None, aws_secret_access_key=fields.get("secret_key") or None,
            verify=_true(fields.get("verify_tls", "true")),
            config=Config(connect_timeout=10, read_timeout=60, retries={"max_attempts": 3}))

    def _key(self, rel: str) -> str:
        return "/".join(p for p in (self.prefix, rel) if p)

    def _rel(self, key: str) -> str:
        return key[len(self.prefix) + 1:] if self.prefix else key

    def list(self, rel: str) -> list[RemoteEntry]:
        prefix = self._key(rel)
        prefix = prefix + "/" if prefix else ""
        dirs, files = [], []
        try:
            for page in self.client.get_paginator("list_objects_v2").paginate(
                    Bucket=self.bucket, Prefix=prefix, Delimiter="/", PaginationConfig={"PageSize": 1000}):
                for cp in page.get("CommonPrefixes", []):
                    p = cp["Prefix"].rstrip("/")
                    dirs.append(RemoteEntry(p.rsplit("/", 1)[-1], self._rel(p), True))
                for obj in page.get("Contents", []):
                    if obj["Key"].endswith("/"):
                        continue        # a folder marker
                    files.append(RemoteEntry(obj["Key"].rsplit("/", 1)[-1], self._rel(obj["Key"]), False,
                                             obj["Size"], obj["LastModified"].timestamp(), obj.get("ETag", "").strip('"')))
                if len(dirs) + len(files) >= MAX_ENTRIES:
                    break
        except Exception as e:
            raise SourceError(f"cannot list '{prefix or '/'}' of bucket '{self.bucket}': {e}") from e
        return dirs + files

    def walk(self, rel: str) -> Iterator[RemoteEntry]:
        """Every object under the prefix of a folder, in one listing (no delimiter)."""
        prefix = self._key(rel)
        prefix = prefix + "/" if prefix else ""
        try:
            for page in self.client.get_paginator("list_objects_v2").paginate(
                    Bucket=self.bucket, Prefix=prefix, PaginationConfig={"PageSize": 1000}):
                for obj in page.get("Contents", []):
                    if not obj["Key"].endswith("/"):
                        yield RemoteEntry(obj["Key"].rsplit("/", 1)[-1], self._rel(obj["Key"]), False, obj["Size"],
                                          obj["LastModified"].timestamp(), obj.get("ETag", "").strip('"'))
        except Exception as e:
            raise SourceError(f"cannot list '{prefix or '/'}' of bucket '{self.bucket}': {e}") from e

    def stat(self, rel: str) -> RemoteEntry | None:
        from botocore.exceptions import ClientError
        if rel:
            try:
                h = self.client.head_object(Bucket=self.bucket, Key=self._key(rel))
                return RemoteEntry(rel.rsplit("/", 1)[-1], rel, False, h["ContentLength"],
                                   h["LastModified"].timestamp(), h.get("ETag", "").strip('"'))
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") not in ("404", "NoSuchKey", "NotFound"):
                    raise SourceError(f"cannot read '{rel}' of bucket '{self.bucket}': {e}") from e
        prefix = self._key(rel)
        r = self.client.list_objects_v2(Bucket=self.bucket, Prefix=prefix + "/" if prefix else "", MaxKeys=1)
        if r.get("KeyCount", 0) or not rel:
            return RemoteEntry(rel.rsplit("/", 1)[-1] if rel else "", rel, True)
        return None

    def download(self, entry: RemoteEntry, dest: Path, progress: Callable[[int], None]) -> None:
        self.client.download_file(self.bucket, self._key(entry.rel), str(dest), Callback=progress)


_DAV = "{DAV:}"
_PROPFIND = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getcontentlength/><d:getlastmodified/>'
             '<d:getetag/><d:resourcetype/></d:prop></d:propfind>')


class NextcloudBackend(Backend):
    """WebDAV of Nextcloud: <url>/remote.php/dav/files/<user>/<root>/..., or <url> as it is when it already names
    a WebDAV folder (/remote.php/...)."""

    def __init__(self, fields: dict):
        import requests
        url = fields["url"].rstrip("/")
        user = fields["user"]
        if "/remote.php/" not in url:
            url = f"{url}/remote.php/dav/files/{quote(user)}"
        root = clean_rel(fields.get("root"))
        self.base = url + ("/" + quote(root) if root else "")
        self.base_path = unquote(urlparse(self.base).path).rstrip("/")
        self.session = requests.Session()
        self.session.auth = (user, fields["password"])
        self.session.verify = _true(fields.get("verify_tls", "true"))

    def _url(self, rel: str) -> str:
        return self.base + ("/" + quote(rel) if rel else "") + "/"

    def _propfind(self, rel: str, depth: int) -> list[RemoteEntry]:
        try:
            r = self.session.request("PROPFIND", self._url(rel), data=_PROPFIND, timeout=(10, 120),
                                     headers={"Depth": str(depth), "Content-Type": "application/xml"})
        except Exception as e:
            raise SourceError(f"cannot reach the Nextcloud server: {e}") from e
        if r.status_code == 404:
            return []
        if r.status_code in (401, 403):
            raise SourceError(f"the Nextcloud server refuses the credentials of the source ({r.status_code})")
        if r.status_code != 207:
            raise SourceError(f"cannot list '{rel or '/'}' on the Nextcloud server: HTTP {r.status_code}")
        out = []
        for resp in ElementTree.fromstring(r.content).iter(_DAV + "response"):
            href = unquote(urlparse(resp.findtext(_DAV + "href") or "").path).rstrip("/")
            if not href.startswith(self.base_path):
                continue
            entry_rel = href[len(self.base_path):].strip("/")
            prop = resp.find(f"{_DAV}propstat/{_DAV}prop")
            if prop is None:
                continue
            isdir = prop.find(f"{_DAV}resourcetype/{_DAV}collection") is not None
            size = prop.findtext(_DAV + "getcontentlength")
            modified = prop.findtext(_DAV + "getlastmodified")
            out.append(RemoteEntry(entry_rel.rsplit("/", 1)[-1], entry_rel, isdir,
                                   None if isdir or not size else int(size),
                                   parsedate_to_datetime(modified).timestamp() if modified else None,
                                   (prop.findtext(_DAV + "getetag") or "").strip('"') or None))
        return out

    def list(self, rel: str) -> list[RemoteEntry]:
        entries = [e for e in self._propfind(rel, 1) if e.rel != rel]
        entries.sort(key=lambda e: (not e.dir, e.name.lower()))
        return entries[:MAX_ENTRIES]

    def stat(self, rel: str) -> RemoteEntry | None:
        found = [e for e in self._propfind(rel, 0) if e.rel == rel]
        return found[0] if found else None

    def download(self, entry: RemoteEntry, dest: Path, progress: Callable[[int], None]) -> None:
        with self.session.get(self._url(entry.rel).rstrip("/"), stream=True, timeout=(10, 300)) as r:
            if r.status_code != 200:
                raise SourceError(f"cannot download '{entry.rel}': HTTP {r.status_code}")
            with open(dest, "wb") as f:
                for chunk in r.iter_content(CHUNK):
                    f.write(chunk)
                    progress(len(chunk))


BACKENDS: dict[str, Callable[[dict], Backend]] = {"s3": S3Backend, "nextcloud": NextcloudBackend}


# ── the sources, their cache, the syncs ─────────────────────────────────────────────────────────────────

class SyncRefused(SourceError):
    """Not enough free space in the cache folder."""


class RemoteFiles:
    """The file sources of a catalog, the cache folder they are downloaded into, and the sync jobs."""

    def __init__(self, catalog: Catalog | None = None, folder: str | os.PathLike | None = None,
                 reserve: str | int | None = None, cleanup_every: float | None = 86400):
        self.catalog = catalog or Catalog()
        self.folder = Path(folder or default_cache_folder()).expanduser().resolve()
        self.reserve = parse_size(reserve)
        self._jobs: dict[str, dict] = {}
        self._active: dict[str, dict] = {}     # file key -> {done, total} of the download in this process
        self._reserved = 0                      # bytes of the downloads of this process not written yet
        self._lock = threading.Lock()
        self._backends: dict[str, tuple[str, Backend]] = {}
        if cleanup_every:
            threading.Thread(target=self._cleanup_loop, args=(cleanup_every,), daemon=True,
                             name="testsuit-cache-cleanup").start()

    @classmethod
    def from_config(cls, config, catalog: Catalog | None = None, **kw) -> "RemoteFiles":
        """The file sources of an AppConfig, cached in its [cache] folder."""
        return cls(catalog or Catalog.from_config(config), config.path(config.cache.folder) if config.cache.folder
                   else None, config.cache.reserve, **kw)

    @classmethod
    def load(cls, **kw) -> "RemoteFiles":
        """Those of testsuit.toml (as Catalog.load): for tsqd."""
        from testsuit.app.config import ConfigError, load_config
        try:
            return cls.from_config(load_config(), **kw)
        except ConfigError as e:
            return cls(Catalog(error=str(e)), **kw)

    # ── the sources ─────────────────────────────────────────────────────────────────────────────────

    def source(self, name: str, use: str = "browse", user: Any = None) -> tuple[Any, dict]:
        """(the entry, its fields with the defaults of its type, secrets read) of the file source of that name, for
        that use (browse | plot | extract): the one place where access to a source is to be checked."""
        if use not in USES:
            raise SourceError(f"unknown use '{use}' (one of {', '.join(USES)})")
        if user is None:
            from testsuit.auth import current_user
            user = current_user()
        if use == "extract" and user is not None and not user.can("editor"):
            raise SourceAccessError(f"extracting from source '{name}' needs the editor role")
        entry = self.catalog.entry("sources", name, user)
        if entry.spec.kind != "files":
            raise SourceError(f"source '{name}' is not a file source (its type is {entry.type})")
        _, fields = self.catalog.resolve("sources", name, {}, served=True, needs=[], user=user)
        out = {f["key"]: f["default"] for f in entry.spec.fields if f.get("default")}
        out.update(fields)
        missing = [f["label"] for f in entry.spec.fields if f["key"] in entry.spec.needs and not out.get(f["key"])]
        if missing:
            raise SourceError(f"source '{entry.label}': declare {', '.join(missing)} in testsuit.toml")
        return entry, out

    def backend(self, name: str, use: str = "browse", user: Any = None) -> Backend:
        entry, fields = self.source(name, use, user)
        stamp = hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()
        with self._lock:
            cached = self._backends.get(name)
            if cached and cached[0] == stamp:
                return cached[1]
        backend = BACKENDS[entry.type](fields)
        with self._lock:
            self._backends[name] = (stamp, backend)
        return backend

    def listing(self, user: Any = None) -> dict:
        """The file sources, as the pickers show them: {sources: [{name, label, type, typeLabel, root, cache,
        error}], folder, error}."""
        out = []
        for e in self.catalog.entries("sources"):
            if e.spec is None or e.spec.kind != "files" or not self.catalog.allowed(e, user):
                continue
            error = e.error
            if not error:
                missing = [f["label"] for f in e.spec.fields if f["key"] in e.spec.needs and f["key"] in e.blank]
                error = f"declare {', '.join(missing)} in testsuit.toml" if missing else None
            out.append({"name": e.name, "label": e.label, "type": e.type, "typeLabel": e.spec.label,
                        "root": "/" + clean_rel(e.values.get("root")), "cache": str(self.cache_dir(e.name)),
                        "error": error})
        return {"sources": out, "folder": str(self.folder), "error": self.catalog.error}

    # ── the cache ───────────────────────────────────────────────────────────────────────────────────

    def cache_dir(self, name: str) -> Path:
        return self.folder / name

    def local_path(self, name: str, rel: str) -> Path:
        return self.cache_dir(name) / rel if rel else self.cache_dir(name)

    def _meta_path(self, name: str, rel: str) -> Path:
        return self.folder / META / "meta" / name / (rel + ".json")

    def _lock_path(self, name: str, rel: str) -> Path:
        return self.folder / META / "locks" / name / (hashlib.sha1(rel.encode()).hexdigest() + ".lock")

    def _read_meta(self, name: str, rel: str) -> dict | None:
        try:
            return json.loads(self._meta_path(name, rel).read_text())
        except (OSError, ValueError):
            return None

    def _write_meta(self, name: str, rel: str, meta: dict) -> None:
        p = self._meta_path(name, rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + f".{uuid.uuid4().hex}.tmp")
        tmp.write_text(json.dumps(meta))
        os.replace(tmp, p)

    def fresh(self, name: str, entry: RemoteEntry) -> bool:
        """Whether the cached copy of the entry is the same file: same size, and same ETag (else same
        modification time)."""
        local = self.local_path(name, entry.rel)
        meta = self._read_meta(name, entry.rel)
        if meta is None or not local.is_file() or local.stat().st_size != entry.size or meta.get("size") != entry.size:
            return False
        if entry.etag and meta.get("etag"):
            return meta["etag"] == entry.etag
        return meta.get("mtime") == entry.mtime

    def touch(self, path: str | os.PathLike) -> None:
        """A file (or folder) of the cache was used: it is kept for its retention from now on."""
        try:
            p = Path(path).resolve()
            if not p.is_relative_to(self.folder) or p.is_relative_to(self.folder / META):
                return
            parts = p.relative_to(self.folder).parts
            if not parts:
                return
            name, rel = parts[0], "/".join(parts[1:])
            targets = [rel] if p.is_file() else [
                "/".join(c.relative_to(self.cache_dir(name)).parts) for c in p.iterdir() if c.is_file()] \
                if p.is_dir() else []
            now = time.time()
            for r in targets:
                meta = self._read_meta(name, r)
                if meta and now - meta.get("used", 0) > 600:
                    meta["used"] = now
                    self._write_meta(name, r, meta)
        except OSError:
            pass

    def cleanup(self, now: float | None = None) -> list[str]:
        """Removes the cached files not used within their source's retention (those of a source no longer
        declared: the default retention), and partial downloads a day old. The files removed (relative)."""
        now = now or time.time()
        retention = {}
        for e in self.catalog.entries("sources"):
            if e.spec is not None and e.spec.kind == "files":
                try:
                    retention[e.name] = parse_duration(e.values.get("retention"))
                except SourceError:
                    retention[e.name] = parse_duration(DEFAULT_RETENTION)
        removed = []
        meta_root = self.folder / META / "meta"
        for meta_file in sorted(meta_root.rglob("*.json")) if meta_root.is_dir() else []:
            parts = meta_file.relative_to(meta_root).parts
            name, rel = parts[0], "/".join(parts[1:])[:-len(".json")]
            meta = self._read_meta(name, rel) or {}
            if now - meta.get("used", 0) <= retention.get(name, parse_duration(DEFAULT_RETENTION)):
                continue
            with file_lock(self._lock_path(name, rel), blocking=False) as got:
                if not got:
                    continue        # being downloaded
                with contextlib.suppress(OSError):
                    self.local_path(name, rel).unlink()
                with contextlib.suppress(OSError):
                    meta_file.unlink()
                removed.append(f"{name}/{rel}")
        partial = self.folder / META / "partial"
        for p in partial.rglob("*") if partial.is_dir() else []:
            with contextlib.suppress(OSError):
                if p.is_file() and now - p.stat().st_mtime > 86400:
                    p.unlink()
        # folders left empty
        roots = [meta_root] + ([d for d in self.folder.iterdir() if d.is_dir() and d.name != META]
                               if self.folder.is_dir() else [])
        for root in roots:
            for d in sorted((d for d in root.rglob("*") if d.is_dir()), key=lambda d: -len(d.parts)):
                with contextlib.suppress(OSError):
                    d.rmdir()
        return removed

    def _cleanup_loop(self, every: float) -> None:
        while True:
            with contextlib.suppress(Exception):
                self.cleanup()
            time.sleep(every)

    # ── browsing ────────────────────────────────────────────────────────────────────────────────────

    def browse(self, name: str, path: str | None = None, user: Any = None) -> dict:
        """One folder of a source: {source, path, parent, entries: [{name, path, dir, size, mtime, cached}]}
        (path: relative to the root of the source; cached: the file is in the cache, up to date)."""
        rel = clean_rel(path)
        backend = self.backend(name, "browse", user)
        entries = backend.list(rel)
        if not entries and rel and backend.stat(rel) is None:
            raise SourceError(f"no folder '/{rel}' in source '{name}'")
        return {"source": name, "path": rel, "parent": None if not rel else posixpath.dirname(rel),
                "entries": [{"name": e.name, "path": e.rel, "dir": e.dir, "size": e.size, "mtime": e.mtime,
                             "cached": (not e.dir) and self.fresh(name, e)} for e in entries]}

    def find(self, name: str, paths: list[str], pattern: str, user: Any = None) -> dict:
        """The files whose name matches pattern (name_matches) in the folders paths of a source and their subfolders
        (none: its root): {source, pattern, entries (as browse), truncated: more than MAX_FOUND matched}."""
        pattern = str(pattern or "").strip()
        if not pattern:
            raise SourceError("give a pattern for the file names: *toto.h5")
        backend = self.backend(name, "browse", user)
        found: dict[str, RemoteEntry] = {}
        truncated = False
        for rel in [clean_rel(p) for p in paths or []] or [""]:
            for e in backend.walk(rel):
                if name_matches(e.name, pattern):
                    found.setdefault(e.rel, e)
                    if len(found) >= MAX_FOUND:
                        truncated = True
                        break
            if truncated:
                break
        entries = sorted(found.values(), key=lambda e: e.rel.lower())
        return {"source": name, "pattern": pattern, "truncated": truncated,
                "entries": [{"name": e.name, "path": e.rel, "dir": False, "size": e.size, "mtime": e.mtime,
                             "cached": self.fresh(name, e)} for e in entries]}

    # ── syncing ─────────────────────────────────────────────────────────────────────────────────────

    def start_sync(self, name: str, paths: list[str], use: str = "extract", user: Any = None) -> dict:
        """Downloads the files and folders picked of a source (a folder: the data files directly in it) into the
        cache, in a thread: the job {id, state: running | done | failed, phase, files, files_done, bytes,
        bytes_done, current, waiting, paths (the local paths, once done), error}."""
        backend = self.backend(name, use, user)
        rels = [clean_rel(p) for p in paths or []]
        if not rels:
            raise SourceError("pick files or folders to sync")
        job = {"id": uuid.uuid4().hex[:12], "source": name, "state": "running", "phase": "listing", "files": 0,
               "files_done": 0, "bytes": 0, "bytes_done": 0, "current": None, "waiting": False, "paths": [],
               "skipped": 0, "error": None, "started": time.time()}
        with self._lock:
            self._prune()
            self._jobs[job["id"]] = job
        threading.Thread(target=self._sync, args=(job, backend, name, rels), daemon=True).start()
        return dict(job)

    def job(self, job_id: str) -> dict:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            return dict(job)

    def _prune(self) -> None:
        old = time.time() - 3600
        for k in [k for k, j in self._jobs.items() if j["state"] != "running" and j["started"] < old]:
            del self._jobs[k]

    def plan(self, backend: Backend, name: str, rels: list[str]) -> tuple[list[RemoteEntry], list[Path]]:
        """(the files to have in the cache, the local paths of what was picked)."""
        from testsuit.datatools.DataFileMgrs import formats
        files, local = [], []
        for rel in rels:
            entry = backend.stat(rel)
            if entry is None:
                raise SourceError(f"no '/{rel}' in source '{name}'")
            local.append(self.local_path(name, rel))
            if entry.dir:
                files += [e for e in backend.list(rel) if not e.dir and formats.find_file_format(e.name) is not None]
            else:
                files.append(entry)
        unique = {e.rel: e for e in files}
        return list(unique.values()), local

    def _sync(self, job: dict, backend: Backend, name: str, rels: list[str]) -> None:
        reserved = 0
        try:
            files, local = self.plan(backend, name, rels)
            stale = [e for e in files if not self.fresh(name, e)]
            needed = sum(e.size or 0 for e in stale)
            with self._lock:
                job.update(phase="checking", files=len(files), bytes=sum(e.size or 0 for e in files),
                           skipped=len(files) - len(stale), files_done=len(files) - len(stale),
                           bytes_done=sum(e.size or 0 for e in files) - needed)
            self.folder.mkdir(parents=True, exist_ok=True)
            with self._lock:
                free = shutil.disk_usage(self.folder).free - self._reserved
                if needed and free - needed < self.reserve:
                    raise SyncRefused(
                        f"not enough space in the cache folder {self.folder}: {human_size(needed)} to download, "
                        f"{human_size(max(free, 0))} free and {human_size(self.reserve)} kept free "
                        f"(missing {human_size(needed + self.reserve - free)})")
                self._reserved += needed
                reserved = needed
            with self._lock:
                job["phase"] = "downloading"
            for e in stale:
                self._fetch(job, backend, name, e)
                with self._lock:
                    self._reserved -= e.size or 0
                    reserved -= e.size or 0
            now = time.time()
            for e in files:
                meta = self._read_meta(name, e.rel)
                if meta:
                    meta["used"] = now
                    self._write_meta(name, e.rel, meta)
            with self._lock:
                job.update(state="done", phase="done", current=None, waiting=False,
                           paths=[str(p) for p in local], bytes_done=job["bytes"], files_done=job["files"])
        except Exception as e:
            with self._lock:
                job.update(state="failed", error=str(e), current=None, waiting=False)
        finally:
            with self._lock:
                self._reserved -= reserved

    def _fetch(self, job: dict, backend: Backend, name: str, entry: RemoteEntry) -> None:
        key = f"{name}/{entry.rel}"
        base_done = job["bytes_done"]

        def waiting():
            # another download of that file (another user here, or another process): follow it
            with self._lock:
                shared = self._active.get(key)
                job.update(current=entry.rel, waiting=True,
                           bytes_done=base_done + (shared["done"] if shared else 0))

        with file_lock(self._lock_path(name, entry.rel), wait=waiting):
            with self._lock:
                job.update(current=entry.rel, waiting=False, bytes_done=base_done)
            if not self.fresh(name, entry):     # still to do: nobody downloaded it meanwhile
                partial = self.folder / META / "partial" / f"{uuid.uuid4().hex}.part"
                partial.parent.mkdir(parents=True, exist_ok=True)
                progress = {"done": 0, "total": entry.size or 0}
                with self._lock:
                    self._active[key] = progress

                def advance(n: int):
                    with self._lock:
                        progress["done"] += n
                        job["bytes_done"] = base_done + progress["done"]
                try:
                    backend.download(entry, partial, advance)
                    if entry.size is not None and partial.stat().st_size != entry.size:
                        raise SourceError(f"'{entry.rel}': {partial.stat().st_size} bytes received, "
                                          f"{entry.size} expected")
                    target = self.local_path(name, entry.rel)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if entry.mtime:
                        os.utime(partial, (time.time(), entry.mtime))
                    os.replace(partial, target)
                    self._write_meta(name, entry.rel, {"size": entry.size, "etag": entry.etag, "mtime": entry.mtime,
                                                       "used": time.time()})
                finally:
                    with self._lock:
                        self._active.pop(key, None)
                    with contextlib.suppress(OSError):
                        partial.unlink()
            with self._lock:
                job["files_done"] += 1
                job["bytes_done"] = base_done + (entry.size or 0)


# ── a file of a mounted folder that cannot be read where it is ──────────────────────────────────────────

MOUNTED = "_mounted"        # the cache folder of those copies, cleaned up as the files of a source (DEFAULT_RETENTION)
_mounted_cache: RemoteFiles | None = None


def unreadable_in_place(error: BaseException) -> bool:
    """An error of a file that a copy may read: [Errno 22] Invalid argument at its first read, as a cloud client's
    mounted folder gives (Nextcloud's virtual files on Windows, a file not yet downloaded); h5py and the CSV reader
    wrap it, hence also its text."""
    import errno
    for e in (error, getattr(error, "__cause__", None), getattr(error, "__context__", None)):
        if isinstance(e, OSError) and e.errno == errno.EINVAL:
            return True
    return "[Errno 22]" in str(error) or "errno = 22" in str(error)


def mounted_copy(path: str | os.PathLike, cache: RemoteFiles | None = None, attempts: int = 5,
                 pause: float = 1.0) -> Path:
    """A copy of a file in the cache folder (as a file source's download: under its lock, written as a partial file
    then moved, its size and modification time recorded so that the copy is made again only when the file changes,
    removed once unused for DEFAULT_RETENTION), read in plain chunks, which a cloud client's mounted folder serves
    where the loaders' own reads fail. A read that fails is tried again (the client may be downloading the file)."""
    global _mounted_cache
    if cache is None:
        if _mounted_cache is None:
            _mounted_cache = RemoteFiles.load(cleanup_every=None)
        cache = _mounted_cache
    src = Path(path)
    st = src.stat()
    rel = f"{hashlib.sha1(str(src.resolve()).encode()).hexdigest()[:12]}/{src.name}"
    target = cache.local_path(MOUNTED, rel)
    entry = RemoteEntry(name=src.name, rel=rel, dir=False, size=st.st_size, mtime=st.st_mtime, etag=None)
    with file_lock(cache._lock_path(MOUNTED, rel)):
        if cache.fresh(MOUNTED, entry):
            cache.touch(target)
            return target
        partial = cache.folder / META / "partial" / f"{uuid.uuid4().hex}.part"
        partial.parent.mkdir(parents=True, exist_ok=True)
        try:
            for attempt in range(attempts):
                try:
                    with open(src, "rb") as f, open(partial, "wb") as out:
                        while chunk := f.read(CHUNK):
                            out.write(chunk)
                    break
                except OSError:
                    if attempt == attempts - 1:
                        raise
                    time.sleep(pause)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.utime(partial, (time.time(), st.st_mtime))
            os.replace(partial, target)
            cache._write_meta(MOUNTED, rel, {"size": st.st_size, "etag": None, "mtime": st.st_mtime,
                                             "used": time.time(), "from": str(src)})
        finally:
            with contextlib.suppress(OSError):
                partial.unlink()
    return target
