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

"""The Database form of the Extract page: the description files it writes for the sources declared in testsuit.toml
(testsuit.datasources), and the lists of the servers (ADatabaseFileMgr) behind its fields, without servers (the
listings are patched)."""
import os
import stat
import sys
from pathlib import Path

import pytest
import yaml

from testsuit.datasources import BUILTIN_SOURCES, Catalog
from testsuit.datatools.DataFileMgrs import formats
from testsuit.datatools.DataFileMgrs.ADatabaseFileMgr import ADatabaseFileMgr
from testsuit.datatools.DataFileMgrs.ClickhouseFileMgr import ClickhouseFileMgr
from testsuit.datatools.DataFileMgrs.InfluxDbFileMgr import InfluxDbV2FileMgr, InfluxDbV3FileMgr
from testsuit.exploit.editor.extract import ExtractJobs
from testsuit.exploit.editor.service import CriteriaError

# every type left wholly blank: what the ad-hoc form of before was
BLANK = {"v3": {"type": "influxdbV3"}, "v2": {"type": "influxdbV2"}, "ch": {"type": "clickhouse"}}


def _jobs(sources, folder=None, base=None):
    return ExtractJobs(None, folder=folder, catalog=Catalog(sources, {}, base))


def test_every_database_loader_lists():
    for cls in (InfluxDbV3FileMgr, InfluxDbV2FileMgr, ClickhouseFileMgr):
        assert issubclass(cls, ADatabaseFileMgr)
    # each type of the form is read by a database loader, and names fields that exist
    for kind, spec in BUILTIN_SOURCES.items():
        assert formats.find_file_format("x." + spec.extra["suffix"]).name == kind
        keys = {f["key"] for f in spec.fields}
        for needs in (spec.needs, spec.extra["databases"], spec.extra["tables"]):
            assert set(needs) <= keys, kind
        assert sorted(f["list"] for f in spec.fields if f.get("list")) == ["databases", "tables"]


def test_sources_route_hides_secrets(tmp_path):
    jobs = _jobs({**BLANK, "lab": {"type": "influxdbV3", "label": "Lab", "host": "http://lab:8181", "token": "s3cr3t"}})
    listed = jobs.sources()["sources"]
    assert [s["name"] for s in listed] == ["v3", "v2", "ch", "lab"]
    lab = listed[-1]
    assert lab["label"] == "Lab" and lab["kind"] == "database" and "s3cr3t" not in str(listed)
    fields = {f["key"]: f for f in lab["fields"]}
    assert fields["host"]["fixed"] and fields["host"]["value"] == "http://lab:8181"
    assert fields["token"]["fixed"] and fields["token"]["value"] == "" and not fields["database"]["fixed"]
    assert lab["needs"] == ["database"]       # what is left to fill
    assert _jobs({}).sources() == {"sources": [], "error": None}


@pytest.mark.parametrize("name, body, cls, expected", [
    ("v3", {"host": "http://h:8181", "token": "t", "database": "db", "table": ""},
     InfluxDbV3FileMgr, {"host": "http://h:8181", "token": "t", "database": "db", "table": ".*"}),
    ("v2", {"host": "http://h:8086", "token": "t", "org": "o", "bucket": "b", "measurement": "m"},
     InfluxDbV2FileMgr, {"host": "http://h:8086", "token": "t", "org": "o", "bucket": "b", "measurement": "m"}),
    ("ch", {"url": "chhost:9440", "user": "u", "password": "p", "database": "db", "table": "run_.*"},
     ClickhouseFileMgr, {"url": "chhost:9440", "user": "u", "password": "p", "database": "db", "table": "run_.*"}),
])
def test_database_file_per_type(name, body, cls, expected):
    jobs = _jobs(BLANK)
    path = jobs.database({"source": name, **body})["path"]
    assert yaml.safe_load(open(path)) == expected
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    mgr = formats.create_file_mgr(path)
    assert isinstance(mgr, cls)
    if cls is ClickhouseFileMgr:
        assert (mgr._host, mgr._port, mgr._user, mgr._password) == ("chhost", 9440, "u", "p")


def test_declared_fields_fixed_and_secret_files(tmp_path):
    (tmp_path / "secrets").mkdir()
    (tmp_path / "secrets" / "ch").write_text("pw\n")
    jobs = _jobs({"ch": {"type": "clickhouse", "url": "chhost", "password_file": "secrets/ch", "database": "runs",
                         "table": ""}}, base=tmp_path)
    path = jobs.database({"source": "ch", "table": "bench"})["path"]
    data = yaml.safe_load(open(path))
    # the secret file is passed as a reference (absolute), read by the loader: not copied
    assert data == {"url": "chhost", "password": "file:" + str((tmp_path / "secrets/ch").resolve()), "database": "runs",
                    "table": "bench"}
    assert formats.create_file_mgr(path)._password == "pw"
    with pytest.raises(CriteriaError, match="set in testsuit.toml"):
        jobs.database({"source": "ch", "database": "other"})        # a declared field is not the browser's


def test_database_file_refusals(tmp_path):
    jobs = _jobs(BLANK)
    with pytest.raises(CriteriaError, match="no source 'mongo'"):
        jobs.database({"source": "mongo"})
    with pytest.raises(CriteriaError, match="'Measurement' is needed"):
        jobs.database({"source": "v2", "host": "http://h", "org": "o", "bucket": "b"})
    with pytest.raises(CriteriaError, match="Host"):
        jobs.database({"source": "v2", "host": "h:8086", "org": "o", "bucket": "b", "measurement": "m"})
    with pytest.raises(CriteriaError, match="Host"):
        jobs.database({"source": "ch", "url": "a b", "database": "db"})
    with pytest.raises(CriteriaError, match="unknown type 'mongo'"):
        _jobs({"m": {"type": "mongo"}}).database({"source": "m"})
    # in tsqd (a folder), a secret typed is given as it is: a reference would read the files of the server
    served = _jobs(BLANK, folder=Path("."))
    with pytest.raises(CriteriaError, match="password itself"):
        served.database({"source": "ch", "url": "h", "database": "db", "password": "file:/etc/x"})
    # ... but one declared in testsuit.toml is the administrator's: read
    (tmp_path / "pw").write_text("x")
    ok = _jobs({"ch": {"type": "clickhouse", "url": "h", "password_file": str(tmp_path / "pw")}}, folder=Path("."))
    assert ok.database({"source": "ch", "database": "db"})["path"]


def test_database_list(monkeypatch):
    seen = []
    monkeypatch.setattr(InfluxDbV2FileMgr, "listDatabases", lambda self: seen.append(self._org) or ["b1", "b2"])
    monkeypatch.setattr(ClickhouseFileMgr, "listTables", lambda self: seen.append(self._database) or ["t1"])
    jobs = _jobs(BLANK)
    assert jobs.database_list({"source": "v2", "host": "http://h", "what": "databases"}) == {"items": ["b1", "b2"]}
    assert jobs.database_list({"source": "ch", "url": "h", "database": "db", "what": "tables"}) == {"items": ["t1"]}
    assert seen == [None, "db"]
    with pytest.raises(CriteriaError, match="'Database' is needed"):
        jobs.database_list({"source": "ch", "url": "h", "what": "tables"})
    assert list(jobs.connections.iterdir()) == []      # the files of the listings are removed


def test_clickhouse_listings_queries(tmp_path, monkeypatch):
    conf = tmp_path / "db.clickhouse.yml"
    conf.write_text("host: h\n")
    mgr = ClickhouseFileMgr(str(conf), 0)
    queries = []

    def execute(query, params=None, columnar=False):
        queries.append((query, params))
        return [("INFORMATION_SCHEMA",), ("default",), ("runs",), ("system",)] if "databases" in query else [("a",), ("b",)]
    monkeypatch.setattr(mgr, "_execute", execute)
    monkeypatch.setattr(mgr, "_connect", lambda needsDatabase=True: queries.append(("connect", needsDatabase)))
    assert mgr.listDatabases() == ["default", "runs"]
    assert queries[0] == ("connect", False)        # no database needed to list them
    mgr._database = "runs"
    assert mgr.listTables() == ["a", "b"]
    assert queries[-1][1] == {"db": "runs"}


def test_influxdb_v2_listings(tmp_path, monkeypatch):
    conf = tmp_path / "db.influxdbV2.yml"
    conf.write_text("host: http://h:8086\norg: o\nbucket: b\"x\n")
    mgr = InfluxDbV2FileMgr(str(conf), 0)

    class Bucket:
        def __init__(self, name): self.name = name

    class BucketsApi:
        def find_buckets_iter(self, **kwargs):
            assert kwargs == {"org": "o"}
            return iter([Bucket("runs"), Bucket("_monitoring"), Bucket("_tasks"), Bucket("bench")])

    class Client:
        def buckets_api(self): return BucketsApi()
        def close(self): pass
    mgr._client = Client()
    assert mgr.listDatabases() == ["bench", "runs"]

    import pandas as pd
    queries = []
    monkeypatch.setattr(mgr, "_query_to_dataframe", lambda q: queries.append(q) or pd.DataFrame({"_value": ["m2", "m1"]}))
    assert mgr.listTables() == ["m1", "m2"]
    assert 'schema.measurements(bucket: "b\\"x")' in queries[0]


def test_org_of_influxdb3_is_not_needed_nor_refused(tmp_path):
    """InfluxDB 3 reads without an organization: the loader needs host and database only, and a testsuit.toml or a
    description file written before, with org, keeps working."""
    conf = tmp_path / "a.influxdbV3.yml"
    conf.write_text("host: http://h:8181\ntoken: t\ndatabase: db\ntable: x\n")
    mgr = InfluxDbV3FileMgr(str(conf), 0)
    assert mgr._org is None
    calls = {}
    import types
    fake = types.SimpleNamespace(InfluxDBClient3=lambda **kw: calls.update(kw) or object())
    sys.modules["influxdb_client_3"] = fake
    try:
        mgr._connect()
    finally:
        del sys.modules["influxdb_client_3"]
    assert calls == {"host": "http://h:8181", "token": "t", "database": "db"}
    entry = Catalog({"old": {"type": "influxdbV3", "host": "http://h:8181", "org": "lab", "database": "db"}}, {}, tmp_path).entry("sources", "old")
    assert entry.error is None and "org" not in entry.values
