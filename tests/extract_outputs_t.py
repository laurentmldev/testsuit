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

"""The outputs of the Extract page (HDF5, CSV, the databases of data2db) and the modifiers of data2db applied to
them: the CSV merged in time by windows, the time range given to the loaders (in the query of a database), the
checks of the form. Without servers: the database writer is patched."""
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import testsuit.exploit.editor.extract as extract
from testsuit.datasources import Catalog
from testsuit.exploit.editor.extract import ExtractJobs, check_modifiers, check_steps, source_range
from testsuit.exploit.editor.service import CriteriaError

TMP = Path(__file__).parent / "tmp" / "extract_outputs"


class FakeSource:
    """Parameters in memory, recording the time range each load is asked for."""

    def __init__(self, frames: dict):
        self.frames, self.asked = frames, []

    def fields(self):
        return list(self.frames)

    def load(self, field, minSec=None, maxSec=None, abort=None):
        self.asked.append((field, minSec, maxSec))
        df = self.frames[field]
        df = df[(df.index >= minSec) if minSec is not None else slice(None)]
        df = df[(df.index <= maxSec) if maxSec is not None else slice(None)]
        return df if len(df) else None


def _wait(jobs, job):
    for _ in range(200):
        j = jobs.get(job["id"])
        if j["state"] != "running":
            return j
        time.sleep(0.02)
    raise AssertionError("still running")


DESTS = {"ch": {"type": "clickhouse", "user": "u"}, "v2": {"type": "influxdbV2"}, "v3": {"type": "influxdbV3"}}


def _start(monkeypatch, frames, body):
    src = FakeSource(frames)
    monkeypatch.setattr(extract, "FileParamSource", lambda plots, paths: src)
    jobs = ExtractJobs(None, catalog=Catalog({}, DESTS))
    return jobs, _wait(jobs, jobs.start({"paths": ["x"], "overwrite": True, **body})), src


def test_outputs_list_files_and_destinations():
    jobs = ExtractJobs(None, catalog=Catalog({}, {"ch": {"type": "clickhouse", "url": "h", "password": "pw"},
                                                  "v3": {"type": "influxdbV3"}}))
    out = jobs.outputs()
    assert [f["type"] for f in out["formats"]] == ["hdf5", "csv"]
    assert [d["name"] for d in out["destinations"]] == ["ch", "v3"] and "pw" not in str(out)
    assert out["destinations"][1]["needs"] == ["url", "database", "table"]
    keys = [m["key"] for m in out["modifiers"]]
    assert keys == ["dateUnit", "minDate", "maxDate", "rename_fields_re_match", "rename_fields_re_replace"]
    assert [s["type"] for s in out["steps"]] == ["timeOffset", "verticalOffset", "scale", "downsample", "lowpass",
                                                 "highpass"]


@pytest.mark.parametrize("offset", ["42", "-2.5", "1e3", "autoz", "autoz:5s", "autoz:0.5s"])
def test_vertical_offset_syntaxes(offset):
    """The vertical offset of before the chain: its first step."""
    assert check_steps({"modifiers": {"verticalOffset": offset}}) == [{"type": "verticalOffset", "offset": offset}]


@pytest.mark.parametrize("offset", ["__import__('os')", "autoz:5"])
def test_vertical_offset_refused(offset):
    with pytest.raises(CriteriaError, match="Vertical offset"):
        check_steps({"steps": [{"type": "verticalOffset", "offset": offset}]})


@pytest.mark.parametrize("mods, error", [
    ({"dateUnit": "h"}, "Date unit"),
    ({"minDate": "yesterday"}, "Min date"),
    ({"minDate": "2024-10-12 12:00", "maxDate": "2024-10-12 11:00"}, "after"),
    ({"rename_fields_re_match": "("}, "Rename: match"),
    ({"rename_fields_re_replace": "x"}, "needs Rename: match"),
])
def test_modifiers_refused(mods, error):
    with pytest.raises(CriteriaError, match=error):
        check_modifiers(mods)


def test_source_range_on_the_source_times_in_their_unit():
    assert source_range({}) == (None, None)
    lo, hi = source_range(check_modifiers({"minDate": "100", "maxDate": "200"}))
    assert lo == pytest.approx(100, abs=1e-5) and hi == pytest.approx(200, abs=1e-5) and lo < 100 < 200 < hi
    lo, hi = source_range(check_modifiers({"minDate": "100", "dateUnit": "ms"}))
    assert lo == pytest.approx(100_000, abs=1e-2) and hi is None


def test_csv_merged_in_time_by_windows(monkeypatch):
    monkeypatch.setattr(extract, "CSV_BATCH_ROWS", 3)
    TMP.mkdir(parents=True, exist_ok=True)
    a = pd.DataFrame({"a": np.arange(10.0)}, index=np.arange(10.0))
    b = pd.DataFrame({"b": [1, 2, 3, 4, 5, 6]}, index=[0.5, 2.0, 2.0, 2.0, 7.0, 20.0])  # times shared, repeated
    c = pd.DataFrame({"c": ["x", "y"]}, index=[3.0, 4.0])                                  # text
    jobs, job, _ = _start(monkeypatch, {"s::a": a, "s::b": b, "t::a": c.set_axis(["a"], axis=1)},
                          {"fields": ["s::a", "s::b", "t::a"], "format": "csv", "output": str(TMP / "m")})
    assert job["state"] == "done", job["error"]
    assert job["output"].endswith("m.csv") and job["size"] > 0
    lines = open(job["output"]).read().splitlines()
    assert lines[0] == "Timestamps,a,b,t_a"                            # the header stays the first line
    comments = [x for x in lines[1:] if x.startswith("#")]             # from line 2: where the columns come from
    assert comments[0].startswith("# Made by: testsuit") and lines[1] == comments[0] and any(x.startswith("# Inputs:") for x in comments)
    assert "#   a: s::a" in comments and "#   t_a: t::a" in comments
    assert not lines[len(comments) + 1].startswith("#")                # then the data
    got = pd.read_csv(job["output"], comment="#")
    assert list(got.columns) == ["Timestamps", "a", "b", "t_a"]
    assert got["Timestamps"].is_monotonic_increasing and len(got) == 10 + 4  # 0.5, 2.0 twice more, 20
    assert got["a"].notna().sum() == 10 and got["b"].tolist()[-1] == 6 and got["t_a"].dropna().tolist() == ["x", "y"]
    rows = got[got["Timestamps"] == 2.0]
    assert rows["b"].tolist() == [2, 3, 4] and rows["a"].tolist()[0] == 2.0


def test_modifiers_applied_and_range_pushed_to_the_loader(monkeypatch):
    TMP.mkdir(parents=True, exist_ok=True)
    a = pd.DataFrame({"dev/temp": np.arange(100.0) + 5}, index=np.arange(100.0))
    mods = {"minDate": "10.0", "maxDate": "20.0",       # on the source times, before the steps
            "rename_fields_re_match": r".*/([^/]+)$", "rename_fields_re_replace": r"\1"}
    steps = [{"type": "timeOffset", "offset": "1000s"}, {"type": "verticalOffset", "offset": "autoz:2s"}]
    jobs, job, src = _start(monkeypatch, {"s::dev/temp": a, "s::none": a.iloc[:5]},
                            {"fields": ["s::dev/temp", "s::none"], "format": "csv", "output": str(TMP / "r.csv"),
                             "modifiers": mods, "steps": steps})
    assert job["state"] == "done", job["error"]
    assert job["skipped"] == ["s::none"] and job["done"] == job["total"] == 1
    lo, hi = src.asked[0][1:]
    assert lo == pytest.approx(10, abs=1e-5) and hi == pytest.approx(20, abs=1e-5)
    got = pd.read_csv(job["output"], comment="#")
    assert list(got.columns) == ["Timestamps", "temp"]
    assert got["Timestamps"].tolist() == list(range(1010, 1021))
    assert got["temp"].tolist()[:2] == [-0.5, 0.5]       # zeroed on the mean of its first 2 s (in the range)


def test_hdf5_still_written(monkeypatch):
    h5py = pytest.importorskip("h5py")
    TMP.mkdir(parents=True, exist_ok=True)
    a = pd.DataFrame({"x": np.arange(5.0)}, index=np.arange(5.0))
    jobs, job, _ = _start(monkeypatch, {"s::x": a}, {"fields": ["s::x"], "output": str(TMP / "o"),
                                                    "modifiers": {"verticalOffset": "1"}})
    assert job["state"] == "done" and job["format"] == "hdf5" and job["output"].endswith("o.h5")
    with h5py.File(job["output"]) as f:
        assert list(f["s"]["x"][()]) == [1, 2, 3, 4, 5]


def test_database_output(monkeypatch):
    seen = []

    class Writer:
        def inject_to_db(self, dbconf, fieldsDfList, token, monitorProgress=None, nbWorkers=1, abortEvent=None):
            seen.append((dbconf, fieldsDfList[0].copy(), token))

    monkeypatch.setattr("testsuit.datatools.data2db.create_data2db", lambda t: Writer())
    a = pd.DataFrame({"x": np.arange(10.0)}, index=np.arange(10.0))
    jobs, job, _ = _start(monkeypatch, {"s::x": a, "s::y": a.iloc[:2]}, {
        "fields": ["s::x", "s::y"], "format": "database", "destination": "ch",
        "db": {"url": "ch:9440", "password": "pw", "database": "d", "table": "t"},
        "modifiers": {"minDate": "3", "maxDate": "5"}})
    assert job["state"] == "done", job["error"]
    assert job["skipped"] == ["s::y"] and "pw" not in str(job)
    conf, df, token = seen[0]
    assert token == "pw" and conf["url"] == "http://ch:9440" and conf["dbtype"] == "clickhouse"
    assert conf["user"] == "u" and conf["dateUnit"] == "s" and "minDate" not in conf
    assert "password" not in conf and "token" not in conf
    assert df.index.tolist() == [3.0, 4.0, 5.0]       # in seconds, within the range, already through the steps


def test_database_output_refusals(monkeypatch):
    monkeypatch.setattr(extract, "FileParamSource", lambda plots, paths: FakeSource({}))
    jobs = ExtractJobs(None, catalog=Catalog({}, DESTS))
    with pytest.raises(CriteriaError, match="unknown output"):
        jobs.start({"fields": ["a"], "format": "mongo"})
    with pytest.raises(CriteriaError, match="no destination 'x'"):
        jobs.start({"fields": ["a"], "format": "database", "destination": "x"})
    with pytest.raises(CriteriaError, match="'Measurement' is needed"):
        jobs.start({"fields": ["a"], "format": "database", "destination": "v2",
                    "db": {"url": "http://h", "org": "o", "database": "b"}})
    with pytest.raises(CriteriaError, match="'User' is set in testsuit.toml"):
        jobs.start({"fields": ["a"], "format": "database", "destination": "ch",
                    "db": {"url": "h", "user": "admin", "database": "d", "table": "t"}})
    served = ExtractJobs(None, folder=TMP, catalog=Catalog({}, DESTS))
    with pytest.raises(CriteriaError, match="token itself"):
        served.start({"fields": ["a"], "format": "database", "destination": "v3",
                      "db": {"url": "http://h", "database": "d", "table": "t", "token": "env:X"}})


def test_stop(monkeypatch):
    gate = threading.Event()

    class Slow(FakeSource):
        def load(self, field, minSec=None, maxSec=None, abort=None):
            gate.wait(2)
            return super().load(field, minSec, maxSec, abort)

    TMP.mkdir(parents=True, exist_ok=True)
    a = pd.DataFrame({"x": [1.0]}, index=[0.0])
    src = Slow({"s::x": a, "s::y": a})
    monkeypatch.setattr(extract, "FileParamSource", lambda plots, paths: src)
    jobs = ExtractJobs(None)
    job = jobs.start({"fields": ["s::x", "s::y"], "format": "csv", "output": str(TMP / "stop.csv"), "overwrite": True})
    jobs.stop(job["id"])
    gate.set()
    assert _wait(jobs, job)["state"] == "stopped"


def test_influxdb2_range_in_query_to_the_microsecond(tmp_path, monkeypatch):
    """min/max dates reach the Flux query, sub-second parts kept, the max date included (stop is excluded)."""
    from testsuit.datatools.DataFileMgrs.InfluxDbFileMgr import InfluxDbV2FileMgr
    from testsuit.misc.MonitorProgress import MonitorProgress, consoleSilentProgressCb
    path = tmp_path / "x.influxdbV2.yml"
    path.write_text("host: http://h:8086\norg: o\nbucket: b\nmeasurement: m\n")
    mgr = InfluxDbV2FileMgr(str(path), 0)
    queries = []
    monkeypatch.setattr(mgr, "_connect", lambda: None)
    monkeypatch.setattr(mgr, "_query_to_dataframe", lambda q: queries.append(q) or None)
    t0 = pd.Timestamp("2024-10-12 12:13:00.250").timestamp()
    try:
        mgr.loadParams(["p"], monitorProgress=MonitorProgress(name="t", progressCb=consoleSilentProgressCb),
                       minDateSec=t0, maxDateSec=t0 + 10, silent=True)
    except Exception:
        pass        # no data: what matters is the query
    import re
    m = re.search(r"range\(start: (\S+), stop: (\S+)\)", queries[0])
    assert m and m[1] == "2024-10-12T12:13:00.250000Z" and m[2].startswith("2024-10-12T12:13:10.2500")
    assert pd.Timestamp(m[2]).timestamp() > t0 + 10
