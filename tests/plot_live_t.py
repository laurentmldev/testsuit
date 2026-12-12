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

"""The Live mode of the Plot page (testsuit.exploit.editor.live): min/max buckets, a CSV file being written, a database
(a fake loader), the throttle, the aggregated queries of the database loaders, the [plot] settings."""

import json
import os
import shutil
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from testsuit import plugins
from testsuit.datatools.DataFileMgrs import formats
from testsuit.datatools.DataFileMgrs.ADatabaseFileMgr import ADatabaseFileMgr
from testsuit.datatools.minmax import bucket_start, from_bucket_rows, minmax_buckets, nice_bucket
from testsuit.exploit.editor.live import LiveFeeds, parse_window
from testsuit.exploit.editor.plots import PlotData
from testsuit.exploit.editor.service import CriteriaError

TMP_ROOT = Path("tests/tmp/plot_live")
T0 = 1_794_994_200.0          # 2026-11-18 09:30:00 UTC


@pytest.fixture(autouse=True)
def no_installed_plugins(monkeypatch):
    monkeypatch.setattr(plugins, "entry_points", lambda group: [])


@pytest.fixture
def root(request) -> Path:
    path = (TMP_ROOT / request.node.name).resolve()
    shutil.rmtree(path, ignore_errors=True)
    path.mkdir(parents=True)
    return path


def _lines(i0: int, i1: int) -> str:
    return "".join(f"{T0 + i * 0.01:.3f},{np.sin(i / 100):.6f},{i}\n" for i in range(i0, i1))


def _xy(data: dict) -> tuple[list, list]:
    return data["x"], data["y"]


# ── min/max buckets ──────────────────────────────────────────────────────────────────────────────────────

def test_nice_bucket():
    assert nice_bucket(600, 1500) == 0.2            # at most a pixel
    assert nice_bucket(600, 1400) == 0.2            # a slightly narrower plot: the same grid
    assert nice_bucket(3600, 1000) == 2.0
    assert nice_bucket(600, 600) == 1.0
    assert nice_bucket(1, 1500) == pytest.approx(0.0005)
    assert nice_bucket(1e-9, 10) == 1e-6            # the microsecond of the databases at least
    assert bucket_start(12.34, 0.5) == 12.0


def test_minmax_buckets_keep_peaks_at_their_times():
    t = T0 + np.arange(1000) * 0.01
    v = np.zeros(1000)
    v[123], v[456] = 10.0, -7.0                     # peaks
    df = pd.DataFrame({"a": v}, index=t)
    agg = minmax_buckets(df, 1.0)
    assert len(agg) <= 2 * 10 + 2
    assert agg["a"].max() == 10.0 and agg["a"].idxmax() == t[123]
    assert agg["a"].min() == -7.0 and agg["a"].idxmin() == t[456]
    assert agg.index.is_monotonic_increasing
    # buckets are combinable: aggregating the buckets of two halves again gives the same as aggregating all
    again = minmax_buckets(pd.concat([minmax_buckets(df.iloc[:530], 1.0), minmax_buckets(df.iloc[530:], 1.0)]), 1.0)
    pd.testing.assert_frame_equal(again, agg)


def test_from_bucket_rows():
    df = from_bucket_rows("p", [1.0, 3.0], [0.0, 5.0], [2.0, 3.0], [9.0, 5.0])
    assert list(df.index) == [1.0, 2.0, 3.0]        # a bucket of one row gives it once
    assert list(df["p"]) == [0.0, 9.0, 5.0]


def test_parse_window():
    assert parse_window("10m") == 600
    assert parse_window("30s") == parse_window("30") == parse_window(30) == 30
    assert parse_window("2h") == 7200 and parse_window("1d") == 86400
    for bad in ("", "10 minutes", "0s", "400d"):
        with pytest.raises(ValueError):
            parse_window(bad)


def test_plot_settings():
    from testsuit.app.config import AppConfig
    conf = AppConfig.model_validate({"plot": {"live_max_rate": 5, "live_window": "1h"}})
    assert conf.plot.live_settings() == {"enabled": True, "max_rate": 5.0, "window": "1h", "max_window": "24h"}
    assert AppConfig().plot.live_settings()["window"] == "10m"
    for bad in ({"live_window": "2d"}, {"live_window": "soon"}, {"live_max_rate": 0}):
        with pytest.raises(Exception):
            AppConfig.model_validate({"plot": bad})


# ── a CSV file being written ─────────────────────────────────────────────────────────────────────────────

def _spec(path: Path, fields: list[str], **live) -> dict:
    return {"sources": [str(path)], "projection": "2d", "xTimestamp": False,
            "traces": [{"id": f"t{i}", "fields": [f]} for i, f in enumerate(fields)],
            "live": {"window": "60s", "width": 600, **live}}


def test_live_csv(root):
    path = root / "bench.csv"
    path.write_text("time,a,b\n" + _lines(0, 20000))           # 200 s at 100 Hz
    plots = PlotData(live={"max_rate": 1000})
    spec = _spec(path, ["bench.csv::a", "bench.csv::b"], shown=58)     # Smooth flow: a little more asked than shown
    first = json.loads(plots.live_poll(spec))
    assert "figure" in first and not first["errors"]
    assert first["figure"]["layout"]["xaxis"]["title"]["text"] == "Live: the last 58s"
    assert first["bucket"] == 0.1 and first["window"] == 60
    x, y = _xy(first["figure"]["data"][1])
    assert x[-1] == pytest.approx(T0 + 199.99) and x[0] >= T0 + 199.99 - 60
    assert 1000 < len(x) <= 2 * 601                            # min and max of each bucket of the window, no more
    assert max(y) == pytest.approx(19999)

    # rows appended, and a line still being written: only the complete ones, the page given what changed
    with open(path, "a") as f:
        f.write(_lines(20000, 20500) + f"{T0 + 205:.3f},0.5")
    spec["live"].update(signature=first["signature"], have=[x[-1], x[-1]])
    more = json.loads(plots.live_poll(spec))
    assert "figure" not in more
    assert [s["index"] for s in more["series"]] == [0, 1]
    s = more["series"][1]
    assert s["since"] == pytest.approx(bucket_start(T0 + 199.99 - 2, 0.1))
    assert s["x"][0] >= s["since"] and s["x"][-1] == pytest.approx(T0 + 204.99)
    assert more["newest"] == pytest.approx(T0 + 204.99)

    # the rest of the line, and a row out of time order: left out, counted
    with open(path, "a") as f:
        f.write(f",20500\n{T0 + 100:.3f},1,1\n{T0 + 205.01:.3f},1,20501\n")
    late = json.loads(plots.live_poll(spec))
    assert late["dropped"] == 1
    assert late["series"][1]["x"][-1] == pytest.approx(T0 + 205.01)

    # the file written again from scratch: read again
    path.write_text("time,a,b\n" + _lines(0, 100))
    again = json.loads(plots.live_poll(spec))
    assert again["newest"] == pytest.approx(T0 + 0.99)

    # a zoom: the range again, aggregated to the plot's width at that zoom
    path.write_text("time,a,b\n" + _lines(0, 20000))
    spec["live"]["detail"] = {"x0": T0 + 150, "x1": T0 + 160}
    detail = json.loads(plots.live_detail(spec))
    dx, _ = _xy(detail["series"][0])
    assert dx[0] >= T0 + 150 - 0.02 and dx[-1] <= T0 + 160 and len(dx) > 900


def test_live_3d(root):
    path = root / "traj.csv"
    rows = [(T0 + i * 0.01, np.cos(i / 300), np.sin(i / 300), 50.0 if i == 17345 else i / 1000) for i in range(20000)]
    # X and Y peak away from Z's spike: Z's lone sample still makes a point
    path.write_text("time,x,y,z\n" + "".join(f"{t:.3f},{x:.6f},{y:.6f},{z}\n" for t, x, y, z in rows))
    plots = PlotData(live={"max_rate": 1000})
    spec = {"sources": [str(path)], "projection": "3d", "xTimestamp": False, "maxPoints": 6000,
            "traces": [{"id": "t", "fields": ["traj.csv::x", "traj.csv::y", "traj.csv::z"]}], "live": {"window": "60s"}}
    first = json.loads(plots.live_poll(spec))
    assert not first["errors"] and first["traces"][0]["error"] is None
    assert first["bucket"] == 0.1                              # 6000 points / 6 a bucket: 1000 buckets of 60 s at most
    d = first["figure"]["data"][0]
    assert d["type"] == "scatter3d" and len(d["x"]) == len(d["z"]) == len(d["customdata"]) <= 6 * 601
    t = d["customdata"]
    assert t == sorted(t) and t[-1] == pytest.approx(T0 + 199.99) and t[0] >= T0 + 199.99 - 60 - 0.1
    assert max(d["z"]) == 50.0                                 # the spike of Z kept where it happened
    k = d["z"].index(50.0)
    assert t[k] == pytest.approx(T0 + 173.45)
    assert d["x"][k] == pytest.approx(np.cos(17345 / 300), abs=1e-3)   # X there interpolated within its bucket

    # rows appended: only the points from the last bucket held minus the lateness, with their time and z
    with open(path, "a") as f:
        f.write("".join(f"{T0 + i * 0.01:.3f},0,0,{i / 1000}\n" for i in range(20000, 20300)))
    spec["live"].update(signature=first["signature"], have=[t[-1]])
    more = json.loads(plots.live_poll(spec))
    s = more["series"][0]
    assert s["since"] == pytest.approx(bucket_start(T0 + 199.99 - 2, 0.1))
    assert len(s["x"]) == len(s["z"]) == len(s["t"]) and s["t"][0] >= s["since"] and s["t"][-1] == pytest.approx(T0 + 202.99)
    with pytest.raises(CriteriaError, match="3D"):
        plots.live_detail({**spec, "live": {"window": "60s", "detail": {"x0": T0 + 150, "x1": T0 + 160}}})


def test_align_xyz():
    from testsuit.datatools.minmax import align_xyz
    x = pd.Series([0.0, 10.0], index=[0.0, 10.0])
    y = pd.Series([5.0, 5.0, 5.0], index=[1.0, 4.0, 12.0])
    z = pd.Series([1.0, 3.0], index=[2.0, 6.0])
    out = align_xyz([x, y, z])
    assert list(out.index) == [2.0, 4.0, 6.0]                  # only where all three are known
    assert list(out["x"]) == [2.0, 4.0, 6.0] and list(out["z"]) == [1.0, 2.0, 3.0]


def test_live_needs_a_live_input(root):
    (root / "a.csv").write_text("time,a\n" + "".join(f"{T0 + i},{i}\n" for i in range(10)))
    plots = PlotData()
    with pytest.raises(CriteriaError, match="can be followed live"):
        plots.live_poll(_spec(root, ["plot_live_t (2)::a"]) | {"sources": [str(root)]})     # a folder
    with pytest.raises(CriteriaError, match="at most"):
        plots.live_poll(_spec(root / "a.csv", ["a.csv::a"], window="2d"))
    off = PlotData(live={"enabled": False})
    assert off.live_settings()["enabled"] is False
    with pytest.raises(CriteriaError, match="turned off"):
        off.live_poll(_spec(root / "a.csv", ["a.csv::a"]))


# ── a database (a fake loader) ───────────────────────────────────────────────────────────────────────────

class FakeDb(ADatabaseFileMgr):
    """A "database" of one parameter, whose rows the test adds; counts the queries."""
    rows = pd.DataFrame({"speed": []}, dtype="float64")
    calls: list = []

    def getFieldNames(self):
        return ["speed"]

    def getNbEntries(self):
        return len(self.rows)

    def getFileType(self):
        return "fakedb"

    def listDatabases(self):
        return []

    def listTables(self):
        return []

    def loadParams(self, paramNamesList, indexNamesList=None, monitorProgress=None, abortEvent=None, minDateSec=None,
                   maxDateSec=None, callback=None, shiftDateSec=None, shiftDateRegex=None, shiftDateInverted=None,
                   silent=False):
        FakeDb.calls.append(("load", minDateSec, maxDateSec))
        df = self.rows
        if minDateSec is not None:
            df = df[df.index >= minDateSec]
        if maxDateSec is not None:
            df = df[df.index <= maxDateSec]
        return [df.copy()] if len(df) else []

    def getLastTimeSec(self, paramName):
        FakeDb.calls.append(("last",))
        return float(self.rows.index[-1]) if len(self.rows) else None


@pytest.fixture
def fakedb(root):
    formats.register_file_format("fakedb", ["fakedb.yml"], FakeDb)
    FakeDb.calls = []
    t = T0 + np.arange(36000) * 0.1                            # an hour at 10 Hz
    FakeDb.rows = pd.DataFrame({"speed": np.cos(np.arange(36000) / 50)}, index=t)
    path = root / "lab.fakedb.yml"
    path.write_text("host: nowhere\n")
    yield path
    formats.unregister_file_format("fakedb")


def test_live_database_and_throttle(fakedb):
    plots = PlotData(live={"max_rate": 2})
    spec = _spec(fakedb, ["lab.fakedb.yml::speed"], window="10m", width=1200)
    first = json.loads(plots.live_poll(spec))
    assert first["bucket"] == 0.5
    # the newest value asked first, then only the window, aggregated
    assert FakeDb.calls[0] == ("last",)
    assert FakeDb.calls[1] == ("load", bucket_start(T0 + 3599.9 - 600, 0.5), None)
    x, _ = _xy(first["figure"]["data"][0])
    assert len(x) <= 2 * 1201 and x[-1] == pytest.approx(T0 + 3599.9)

    # another page polling at once: no query, the data held
    n = len(FakeDb.calls)
    spec["live"].update(signature=first["signature"], have=[x[-1]])
    again = json.loads(plots.live_poll(spec))
    assert again["throttled"] and len(FakeDb.calls) == n

    # half a second later: new rows, asked from the newest one minus the lateness, on the grid
    FakeDb.rows = pd.concat([FakeDb.rows, pd.DataFrame({"speed": [5.0, 6.0]}, index=[T0 + 3600.0, T0 + 3600.1])])
    time.sleep(0.55)
    more = json.loads(plots.live_poll(spec))
    assert not more["throttled"]
    assert FakeDb.calls[-1] == ("load", bucket_start(T0 + 3599.9 - 2, 0.5), None)
    s = more["series"][0]
    assert s["x"][-1] == pytest.approx(T0 + 3600.1) and max(s["y"]) == 6.0


def test_live_database_failure_backs_off(fakedb, monkeypatch):
    plots = PlotData(live={"max_rate": 100})
    spec = _spec(fakedb, ["lab.fakedb.yml::speed"])

    def down(self, paramName):
        raise ConnectionError("connection refused")
    monkeypatch.setattr(FakeDb, "getLastTimeSec", down)
    out = json.loads(plots.live_poll(spec))
    assert out["errors"] == {"lab.fakedb.yml::speed": "connection refused"}
    assert out["traces"][0]["error"] == "connection refused"
    src = next(iter(plots.live._sources.values()))
    assert src.next_at - time.monotonic() > 0.5                 # tried again after a second, not at once
    status = out["status"]
    assert status["state"] == "error" and status["kind"] == "unreachable" and status["retry"] > 0.5


def test_live_status_light(fakedb, monkeypatch):
    plots = PlotData(live={"max_rate": 100})
    spec = _spec(fakedb, ["lab.fakedb.yml::speed"])
    out = json.loads(plots.live_poll(spec))
    assert out["status"]["state"] == "ok" and out["status"]["quiet"] < 1 and out["status"]["last"] < 1

    # connected, nothing new for a while (what was there at first counts as new for 5 s at most): quiet, the light blinks
    src = next(iter(plots.live._sources.values()))
    src.watched -= 60
    time.sleep(0.02)
    out = json.loads(plots.live_poll(spec))
    assert out["status"]["state"] == "quiet" and out["status"]["quiet"] >= 60

    # new values again: ok
    FakeDb.rows = pd.concat([FakeDb.rows, pd.DataFrame({"speed": [5.0]}, index=[T0 + 3600.0])])
    time.sleep(0.02)
    out = json.loads(plots.live_poll(spec))
    assert out["status"]["state"] == "ok"

    # refused: credentials
    def refused(self, *args, **kwargs):
        raise RuntimeError("HTTP 401: unauthorized, invalid token")
    monkeypatch.setattr(FakeDb, "loadParams", refused)
    time.sleep(0.02)
    out = json.loads(plots.live_poll(spec))
    assert out["status"]["state"] == "error" and out["status"]["kind"] == "credentials"


def test_live_status_empty_source(fakedb):
    FakeDb.rows = pd.DataFrame({"speed": []}, dtype="float64")
    plots = PlotData(live={"max_rate": 100})
    out = json.loads(plots.live_poll(_spec(fakedb, ["lab.fakedb.yml::speed"])))
    assert out["status"]["state"] == "quiet" and out["status"]["empty"]


def test_classify():
    from testsuit.exploit.editor.live import classify
    assert classify(ConnectionRefusedError("[Errno 111] Connection refused")) == "unreachable"
    assert classify(RuntimeError("Max retries exceeded with url")) == "unreachable"
    assert classify(RuntimeError("Code: 516. Authentication failed: password is incorrect")) == "credentials"
    assert classify(FileNotFoundError("bench.csv")) == "missing"
    assert classify(RuntimeError("table 'bench' not found")) == "query"


# ── the aggregated queries of the database loaders ───────────────────────────────────────────────────────

def test_clickhouse_aggregated_query(tmp_path):
    from testsuit.datatools.DataFileMgrs.ClickhouseFileMgr import ClickhouseFileMgr
    conf = tmp_path / "db.clickhouse.yml"
    conf.write_text("host: ch\ndatabase: lab\ntable: run\n")
    mgr = ClickhouseFileMgr(str(conf), 0)
    mgr._fields = {"run.speed": ("run", "speed", None)}
    asked = []

    def execute(query, params=None, columnar=False):
        asked.append(query)
        if "argMin" in query:
            return [[1, 2], [1_000_000, 2_600_000], [0.5, 1.0], [1_400_000, 2_600_000], [3.0, 1.0]]
        return [(5_000_000, 10)]
    mgr._execute = execute
    df = mgr.loadAggregated("run.speed", 1.0, None, 1.0)
    assert "intDiv(t, 1000000)" in asked[0] and "GROUP BY b" in asked[0] and ">= fromUnixTimestamp64Micro(toInt64(1000000))" in asked[0]
    assert list(df.index) == [1.0, 1.4, 2.6] and list(df["run.speed"]) == [0.5, 3.0, 1.0]
    assert mgr.getLastTimeSec("run.speed") == 5.0


def test_influxdb3_aggregated_query(tmp_path):
    from testsuit.datatools.DataFileMgrs.InfluxDbFileMgr import InfluxDbV3FileMgr
    conf = tmp_path / "db.influxdbV3.yml"
    conf.write_text("host: http://influx:8181\ntoken: x\ndatabase: lab\ntable: run\n")
    mgr = InfluxDbV3FileMgr(str(conf), 0)
    mgr._connect = lambda: None
    mgr._matching_tables = ["run"]
    mgr._columns = {"run": ["time", "speed"]}
    mgr._table_columns = lambda table: ["time", "speed"]
    asked = []

    def query(q):
        asked.append(q)
        if "max(time)" in q:
            return pd.DataFrame({"t": [pd.Timestamp(T0, unit="s", tz="UTC")]})
        return pd.DataFrame({"b": [0, 1], "tmin": pd.to_datetime([T0, T0 + 1.2], unit="s", utc=True), "vmin": [1.0, 2.0],
                             "tmax": pd.to_datetime([T0 + 0.5, T0 + 1.2], unit="s", utc=True), "vmax": [4.0, 2.0]})
    mgr._query_to_dataframe = query
    df = mgr.loadAggregated("run.speed", T0, None, 1.0)
    assert "date_bin(INTERVAL '1000000 microseconds', time" in asked[0] and "selector_max(value, time)" in asked[0]
    assert '"speed" as value' in asked[0] and "time >= '2026-11-18T09:30:00.000000Z'" in asked[0]
    assert list(df.index) == pytest.approx([T0, T0 + 0.5, T0 + 1.2]) and list(df.iloc[:, 0]) == [1.0, 4.0, 2.0]
    assert mgr.getLastTimeSec("run.speed") == pytest.approx(T0)


def test_influxdb2_aggregated_query(tmp_path):
    from testsuit.datatools.DataFileMgrs.InfluxDbFileMgr import InfluxDbV2FileMgr
    conf = tmp_path / "db.influxdbV2.yml"
    conf.write_text("host: http://influx:8086\ntoken: x\norg: lab\nbucket: b\nmeasurement: m\n")
    mgr = InfluxDbV2FileMgr(str(conf), 0)
    mgr._connect = lambda: None
    asked = []

    def query(q):
        asked.append(q)
        return pd.DataFrame({"_time": pd.to_datetime([T0, T0 + 0.5, T0 + 0.5], unit="s", utc=True), "_value": [1.0, 4.0, 4.0]})
    mgr._query_to_dataframe = query
    df = mgr.loadAggregated("speed", T0, None, 0.25)
    assert "window(every: 250000us)" in asked[0] and "data |> min(), data |> max()" in asked[0]
    assert 'r["_field"] == "speed"' in asked[0]
    assert list(df.index) == pytest.approx([T0, T0 + 0.5])
    assert mgr.getLastTimeSec("speed") == pytest.approx(T0)
    assert "|> last()" in asked[-1]
