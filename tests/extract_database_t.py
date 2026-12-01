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
    jobs = _jobs({**BLANK, "lab": {"type": "influxdbV3", "label": "Lab", "url": "http://lab:8181", "token": "s3cr3t"}})
    listed = jobs.sources()["sources"]
    assert [s["name"] for s in listed] == ["v3", "v2", "ch", "lab"]
    lab = listed[-1]
    assert lab["label"] == "Lab" and lab["kind"] == "database" and "s3cr3t" not in str(listed)
    fields = {f["key"]: f for f in lab["fields"]}
    assert fields["url"]["fixed"] and fields["url"]["value"] == "http://lab:8181"
    assert fields["token"]["fixed"] and fields["token"]["value"] == "" and not fields["database"]["fixed"]
    assert lab["needs"] == ["database"]       # what is left to fill
    assert _jobs({}).sources() == {"sources": [], "error": None}


@pytest.mark.parametrize("name, body, cls, expected", [
    ("v3", {"url": "http://h:8181", "token": "t", "database": "db", "table": ""},
     InfluxDbV3FileMgr, {"host": "http://h:8181", "token": "t", "database": "db", "table": ".*"}),
    ("v2", {"url": "http://h:8086", "token": "t", "org": "o", "bucket": "b", "measurement": "m"},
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
        jobs.database({"source": "v2", "url": "http://h", "org": "o", "bucket": "b"})
    with pytest.raises(CriteriaError, match="URL"):
        jobs.database({"source": "v2", "url": "h:8086", "org": "o", "bucket": "b", "measurement": "m"})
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
    assert jobs.database_list({"source": "v2", "url": "http://h", "what": "databases"}) == {"items": ["b1", "b2"]}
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
    entry = Catalog({"old": {"type": "influxdbV3", "url": "http://h:8181", "org": "lab", "database": "db"}}, {}, tmp_path).entry("sources", "old")
    assert entry.error is None and "org" not in entry.values


def test_extract_info_and_reveal(tmp_path, monkeypatch):
    """The Downloads folder is offered as the default place, and a finished extraction can be shown in its folder."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from testsuit.exploit.editor import routes
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert routes.downloads_folder() is None
    (tmp_path / "Downloads").mkdir()
    assert routes.downloads_folder() == str(tmp_path / "Downloads")
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Telechargements"\n')
    (tmp_path / "Telechargements").mkdir()
    assert routes.downloads_folder() == str(tmp_path / "Telechargements")      # Linux: the folder may be renamed

    out = tmp_path / "out.h5"
    out.write_bytes(b"x")
    jobs = _jobs({})
    monkeypatch.setattr(jobs, "get", lambda job_id, stats_from=0: {"state": "done", "output": str(out), "format": "hdf5"})
    shown = []
    monkeypatch.setattr(routes, "reveal_in_folder", lambda path: shown.append(path))
    app = FastAPI()
    app.include_router(routes.extract_routes(lambda: jobs), prefix="/extract")
    client = TestClient(app)
    info = client.get("/extract/info").json()
    assert info["downloads"] == str(tmp_path / "Telechargements") and info["local"] is True
    assert client.post("/extract/j1/reveal").json() == {"folder": str(tmp_path)} and shown == [str(out)]
    out.unlink()
    assert client.post("/extract/j1/reveal").status_code == 404


def test_remember_secrets_setting(tmp_path):
    from testsuit.app.config import ConfigError, load_config
    file = tmp_path / "testsuit.toml"
    file.write_text("")
    assert load_config(file).ui.remember_secrets_seconds == 600       # 10 min by default
    file.write_text('[ui]\nremember_secrets = "2h"\n')
    assert load_config(file).ui.remember_secrets_seconds == 7200
    file.write_text('[ui]\nremember_secrets = "off"\n')
    assert load_config(file).ui.remember_secrets_seconds == 0
    file.write_text('[ui]\nremember_secrets = "soon"\n')
    with pytest.raises(ConfigError, match="remember_secrets"):
        load_config(file)


def test_injecting_dataframes_names_their_fields_without_name_attribute():
    """A field to write is a DataFrame (a recording's parameter): it has columns, not a .name (a Series has both)."""
    import pandas as pd

    from testsuit.datatools.data2db import _fieldLabel
    assert _fieldLabel(pd.DataFrame({"a": [1], "b": [2]})) == "a, b"
    assert _fieldLabel(pd.DataFrame({c: [1] for c in "abcd"})) == "a, b, c, ..."
    assert _fieldLabel(pd.Series([1], name="p")) == "p"


def test_influxdb3_writes_line_protocol_over_http_and_stops_between_chunks(monkeypatch):
    """The InfluxDB 3 writer posts line protocol to /api/v3/write_lp with a timeout of its own (the client library's
    write could hang until it timed out), in small chunks, and a Stop ends it before the next chunk."""
    import threading

    import pandas as pd
    import requests

    from testsuit.datatools.data2db import InfluxdbV3Data2Db
    from testsuit.misc.MonitorProgress import MonitorProgress, consoleSilentProgressCb
    posts = []
    stop = threading.Event()

    class Answer:
        status_code, text = 204, ""

    def post(self, url, params=None, data=None, headers=None, timeout=None):
        posts.append((url, params, data.decode(), headers.get("Authorization"), timeout))
        if len(posts) == 2:
            stop.set()
        return Answer()
    monkeypatch.setattr(requests.Session, "post", post)
    writer = InfluxdbV3Data2Db()
    monkeypatch.setattr(writer, "ensure_db_and_table_if_missing", lambda *a, **k: None)
    monkeypatch.setattr(InfluxdbV3Data2Db, "DATA_INFLUXDB3_CHUNCK_SIZE_API", 2)
    df = pd.DataFrame({"new name": [1.0, 2.0, float("nan"), 4.0, 5.0, 6.0]}, index=[1, 2, 3, 4, 5, 6])
    mp = MonitorProgress(name="t", progressCb=consoleSilentProgressCb)
    writer.inject_to_db(dbconf={"url": "http://h:8181/", "database": "db", "table": "t", "dateUnit": "s"},
                        fieldsDfList=[df], token="tok", monitorProgress=mp, nbWorkers=1, abortEvent=stop)
    assert len(posts) == 2                                  # the third chunk never went: stopped
    url, params, body, auth, timeout = posts[0]
    assert url == "http://h:8181/api/v3/write_lp" and params == {"db": "db", "precision": "nanosecond"}
    assert body == "t new\\ name=1 1000000000\nt new\\ name=2 2000000000" and auth == "Bearer tok"
    assert timeout == InfluxdbV3Data2Db.WRITE_TIMEOUT
    assert posts[1][2] == "t new\\ name=4 4000000000"     # a row without value is not written


def test_influxdb3_write_errors_say_what_the_server_answered(monkeypatch):
    import pandas as pd
    import requests

    from testsuit.datatools.data2db import InfluxdbV3Data2Db
    from testsuit.misc.MonitorProgress import MonitorProgress, consoleSilentProgressCb

    def timeout(self, *a, **k):
        raise requests.ReadTimeout("Read timed out")

    class Refused:
        status_code, text = 400, '{"error": "invalid field type"}'
    writer = InfluxdbV3Data2Db()
    monkeypatch.setattr(writer, "ensure_db_and_table_if_missing", lambda *a, **k: None)
    conf = {"url": "http://h:8181", "database": "db", "table": "t", "dateUnit": "s"}
    df = pd.DataFrame({"p": [1.0]}, index=[1])
    for fake, match in ((timeout, "chunk 1/1 to http://h:8181/api/v3/write_lp: Read timed out"),
                        (lambda self, *a, **k: Refused(), "HTTP 400 .*invalid field type")):
        monkeypatch.setattr(requests.Session, "post", fake)
        with pytest.raises(Exception, match=match):
            writer.inject_to_db(dbconf=conf, fieldsDfList=[df], token="", nbWorkers=1,
                                monitorProgress=MonitorProgress(name="t", progressCb=consoleSilentProgressCb))


def test_influxdb3_reader_queries_the_schema_once(tmp_path, monkeypatch):
    """Reading several parameters lists the tables once and the columns of each table once."""
    import pandas as pd
    conf = tmp_path / "a.influxdbV3.yml"
    conf.write_text("host: http://h:8181\ntoken: t\ndatabase: db\ntable: dummy\n")
    mgr = InfluxDbV3FileMgr(str(conf), 0)
    monkeypatch.setattr(mgr, "_connect", lambda: None)
    queries = []

    def query(q):
        queries.append(" ".join(q.split()))
        if "information_schema.tables" in q:
            return pd.DataFrame({"table_name": ["dummy"]})
        if "information_schema.columns" in q:
            return pd.DataFrame({"column_name": ["time", "humidity", "temp"]})
        if "COUNT(*)" in q:
            return pd.DataFrame({"count_value": [1]})
        return pd.DataFrame({"time": [pd.Timestamp("2026-01-01")], "value": [1.0], "param_name": [q.split("'")[1]]})
    monkeypatch.setattr(mgr, "_query_to_dataframe", query)
    from testsuit.misc.MonitorProgress import MonitorProgress, consoleSilentProgressCb
    mp = MonitorProgress(name="t", progressCb=consoleSilentProgressCb)
    assert mgr.getFieldNames() == ["dummy.humidity", "dummy.temp"]
    for p in ("dummy.humidity", "dummy.temp"):
        mp = MonitorProgress(name="t", progressCb=consoleSilentProgressCb)
        assert len(mgr.loadParams([p], monitorProgress=mp, silent=True)) == 1
    schema = [q for q in queries if "information_schema" in q]
    assert len(schema) == 2, schema


def test_destination_lists_its_databases_and_tables(monkeypatch):
    """The destination form lists the databases and tables too, with the data loader of the same database (an
    InfluxDB 2 destination's database and table are its bucket and measurement there)."""
    seen = []
    monkeypatch.setattr(InfluxDbV3FileMgr, "listTables", lambda self: seen.append((self._host, self._database)) or ["t1"])
    monkeypatch.setattr(InfluxDbV2FileMgr, "listTables", lambda self: seen.append(self._bucket) or ["m1"])
    jobs = ExtractJobs(None, catalog=Catalog({}, {
        "v3": {"type": "influxdbV3", "url": "http://h:8181", "token": "t"},
        "v2": {"type": "influxdbV2", "url": "http://h:8086", "org": "o"}}))
    assert jobs.database_list({"source": "v3", "kind": "destinations", "database": "db", "what": "tables"}) == {"items": ["t1"]}
    assert jobs.database_list({"source": "v2", "kind": "destinations", "database": "b", "what": "tables"}) == {"items": ["m1"]}
    assert seen == [("http://h:8181", "db"), "b"]
    with pytest.raises(CriteriaError, match="'Database' is needed"):
        jobs.database_list({"source": "v3", "kind": "destinations", "what": "tables"})
    assert list(jobs.connections.iterdir()) == []


def test_localhost_is_given_as_the_loopback_address_that_answers(monkeypatch):
    """localhost tried as ::1 first (Windows) on a server listening on IPv4 only waits seconds per connection: the
    URL takes the address that answers, once per port; https and other hosts stay as they are."""
    from testsuit.datatools import nethost
    tried = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def connect(addr, timeout=None):
        tried.append(addr)
        if addr[0] != "::1":
            raise OSError("refused")
        return Conn()
    monkeypatch.setattr(nethost.socket, "create_connection", connect)
    monkeypatch.setattr(nethost, "_cache", {})
    assert nethost.reachable_url("http://localhost:8181") == "http://[::1]:8181"
    assert nethost.reachable_url("http://localhost:8181/x") == "http://[::1]:8181/x"
    assert tried == [("127.0.0.1", 8181), ("::1", 8181)]          # probed once
    assert nethost.reachable_url("https://localhost:8181") == "https://localhost:8181"
    assert nethost.reachable_url("http://lab:8181") == "http://lab:8181"
    monkeypatch.setattr(nethost.socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError()))
    assert nethost.reachable_url("http://localhost:9999") == "http://localhost:9999"   # none answers: as it is
