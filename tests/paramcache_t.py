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

"""The params cache of a mexploit run (testsuit.exploit.mexploit.paramcache): its limit, the least recently used
dropped past it, and the time windows of get_param/get_params queried by the databases only."""
import numpy as np
import pandas as pd
import pytest

from testsuit.datatools.DataFileMgrs.ADatabaseFileMgr import ADatabaseFileMgr
from testsuit.datatools.DataFileMgrs.FolderParamMgr import FolderParamMgr
from testsuit.exploit.mexploit import helpers, paramcache
from testsuit.exploit.mexploit.paramcache import Limit, ParamCache, covers, data_bytes, parse_limit
from testsuit.misc.MonitorProgress import MonitorProgress


def _series(n: int, start: float = 0.0, name: str = "p") -> pd.Series:
    s = pd.Series(np.arange(n, dtype="float64"), index=start + np.arange(n, dtype="float64"), name=name)
    s.origin = "data"
    return s


def test_parse_limit():
    assert parse_limit("2GB").size == 2_000_000_000
    assert parse_limit("1GiB").size == 1024 ** 3
    assert parse_limit(1000).size == 1000
    assert parse_limit("90%").share == pytest.approx(0.9) and parse_limit("90%").size is None
    assert parse_limit(None).share == pytest.approx(0.9)        # the default
    nolimit = parse_limit("none")
    assert nolimit.size is None and nolimit.share is None
    for bad in ("lots", "0%", "150%", "x%"):
        with pytest.raises(ValueError):
            parse_limit(bad)


def test_covers():
    assert covers((None, None), (1, 2)) and covers((None, None), (None, None))
    assert covers((0, 10), (1, 2)) and covers((0, 10), (0, 10))
    assert not covers((0, 10), (None, 2)) and not covers((0, 10), (5, 11)) and not covers((1, 2), (None, None))


def test_cache_drops_least_recently_used_past_size():
    size = data_bytes(_series(1000))
    cache = ParamCache(Limit(size=int(size * 2.5)))
    for name in ("a", "b"):
        cache.put(False, name, (None, None), _series(1000, name=name))
    assert cache.get(False, "a") is not None            # a is now the most recently used
    cache.put(False, "c", (None, None), _series(1000, name="c"))
    assert cache.get(False, "b") is None                # b dropped, the least recently used
    assert cache.get(False, "a") is not None and cache.get(False, "c") is not None
    assert cache.total <= cache.limit.size


def test_cache_does_not_keep_data_larger_than_size():
    cache = ParamCache(Limit(size=100))
    cache.put(False, "big", (None, None), _series(1000))
    assert len(cache) == 0 and cache.total == 0


def test_cache_drops_while_machine_memory_over_share(monkeypatch):
    used = {"share": 0.5}
    monkeypatch.setattr(paramcache, "memory_used_share", lambda: used["share"])
    cache = ParamCache(Limit(share=0.9))
    for name in ("a", "b", "c"):
        cache.put(False, name, (None, None), _series(10, name=name))
    assert len(cache) == 3
    used["share"] = 0.95        # another run took memory: the oldest are dropped, the one just added kept
    cache.put(False, "d", (None, None), _series(10, name="d"))
    assert len(cache) == 1 and cache.get(False, "d") is not None


def test_cache_windows():
    cache = ParamCache()
    cache.put(False, "p", (0.0, 10.0), _series(10))
    assert cache.get(False, "p", (2.0, 5.0)) is not None
    assert cache.get(False, "p", (5.0, 20.0)) is None
    assert cache.get(False, "p") is None                 # the whole param was not loaded
    assert cache.get(True, "p", (2.0, 5.0)) is None      # single and multi lookups apart
    cache.put(False, "p", (None, None), _series(10))     # serves every window: replaces the windowed one
    assert len(cache) == 1 and cache.get(False, "p", (5.0, 20.0)) is not None


class _Scanner:
    """A FolderParamMgr stand-in counting the loads and the windows asked."""

    def __init__(self, databases: bool):
        self.databases, self.calls = databases, []

    def hasDatabases(self):
        return self.databases

    def findParams(self, paramPath, **kwargs):
        self.calls.append((paramPath, kwargs.get("dbMinDateSec"), kwargs.get("dbMaxDateSec")))
        df = _series(10, start=100.0).to_frame()
        df.name, df.origin = "p", "data"
        return [df]


@pytest.fixture
def scanner_of(monkeypatch):
    def make(databases: bool):
        scanner = _Scanner(databases)
        monkeypatch.setattr(helpers, "mexploit_params_scanner", scanner)
        monkeypatch.setattr(helpers, "param_cache", ParamCache())
        monkeypatch.setattr(helpers, "timeOrigin", 0)
        return scanner
    return make


def test_files_loaded_once_for_every_window(scanner_of):
    scanner = scanner_of(databases=False)
    helpers.param("p", minDate=101, maxDate=103)
    helpers.param("p", minDate=105, maxDate=108)
    helpers.param("p")
    assert scanner.calls == [("p", None, None)]


def test_databases_query_the_window(scanner_of):
    scanner = scanner_of(databases=True)
    helpers.param("p", minDate=101, maxDate=108)
    helpers.param("p", minDate=102, maxDate=105)     # within the window loaded: reused
    helpers.param("p", minDate=105, maxDate=109)     # outside: queried
    helpers.param("p")                               # the whole param: queried
    helpers.param("p", minDate=0)                    # reused from the whole one
    assert scanner.calls == [("p", 101, 108), ("p", 105, 109), ("p", None, None)]


def test_database_window_in_dates_before_time_origin(scanner_of):
    scanner = scanner_of(databases=True)
    helpers.timeOrigin = 100.0
    helpers.param("p", minDate=1, maxDate=3)
    assert scanner.calls == [("p", 101.0, 103.0)]


class _FakeFile:
    def __init__(self):
        self.dates = None

    def getBaseName(self):
        return "fake"

    def getFileType(self):
        return "fake"

    def findParams(self, *args, minDateSec=None, maxDateSec=None, **kwargs):
        self.dates = (minDateSec, maxDateSec)
        return []


class _FakeDatabase(_FakeFile):
    pass


ADatabaseFileMgr.register(_FakeDatabase)


def test_folder_window_narrows_databases_only():
    scanner = FolderParamMgr.__new__(FolderParamMgr)
    fileMgr, dbMgr = _FakeFile(), _FakeDatabase()
    scanner._FolderParamMgr__fileMgrs = [fileMgr, dbMgr]
    scanner._minDateSec, scanner._maxDateSec = 100.0, 200.0
    scanner._shiftDateSec = scanner._shiftDateRegex = scanner._shiftDateInverted = None
    assert scanner.hasDatabases()

    scanner.findParams("p", silent=True, monitorProgress=MonitorProgress(name="utest"),
                       dbMinDateSec=150.0, dbMaxDateSec=300.0)
    assert fileMgr.dates == (100.0, 200.0)           # files: the global window only
    assert dbMgr.dates == (150.0, 200.0)             # databases: within both

    scanner.findParams("p", silent=True, monitorProgress=MonitorProgress(name="utest"))
    assert dbMgr.dates == (100.0, 200.0)
