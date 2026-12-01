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

"""The Tools tab: the modifier chain (processing.py), the derived parameters (safeexpr.py), Inspect, the renaming
preview, Delete DB data (dbadmin.py, dbdelete.py: roles, what each database can delete, the queries), the clock drift
of the time offset, [tools] of testsuit.toml, and the mexploit sandbox. Without database servers: clients are faked."""
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import testsuit.exploit.editor.extract as extract
from testsuit.auth import User, set_current_user
from testsuit.datasources import Catalog, SourceAccessError
from testsuit.datatools import processing
from testsuit.datatools.processing import StepError, apply_steps, check_steps, parse_instant_ns
from testsuit.exploit.editor.extract import ExtractJobs
from testsuit.exploit.editor.service import CriteriaError
from testsuit.misc.safeexpr import ExprError, SafeExpr

TMP = Path(__file__).parent / "tmp" / "tools"


def frame(values, times=None, name="x"):
    times = np.arange(len(values), dtype="float64") if times is None else np.asarray(times, dtype="float64")
    return pd.DataFrame({name: np.asarray(values, dtype="float64")}, index=times)


# ── the chain ──────────────────────────────────────────────────────────

def test_parse_instant_to_the_nanosecond():
    assert parse_instant_ns("1728735180.123456789") == 1728735180123456789       # exact: no float
    assert parse_instant_ns("2024-10-12 12:13:00.123456") == 1728735180123456000
    assert parse_instant_ns("2024-10-12T14:13:00.123456+02:00") == 1728735180123456000
    assert parse_instant_ns("") is None and parse_instant_ns(None) is None
    with pytest.raises(StepError):
        parse_instant_ns("yesterday")


@pytest.mark.parametrize("steps, error", [
    ([{"type": "nope"}], "unknown type"),
    ([{"type": "scale"}], "give the factor"),
    ([{"type": "scale", "factor": "x"}], "not a number"),
    ([{"type": "downsample", "method": "bucket"}], "give the period"),
    ([{"type": "downsample", "method": "lttb", "points": "2"}], "points"),
    ([{"type": "lowpass", "method": "butterworth"}], "cutoff"),
    ([{"type": "highpass", "method": "moving-average"}], "window"),
    ([{"type": "timeOffset", "by": "parameter"}], "drift parameter"),
    ([{"type": "timeOffset", "offset": "soon"}], "neither a duration"),
])
def test_steps_refused(steps, error):
    with pytest.raises(StepError, match=error):
        check_steps(steps)


def test_defaults_and_hidden_params():
    steps = check_steps([{"type": "lowpass", "cutoff": "2", "window": "1s"}])
    assert steps == [{"type": "lowpass", "method": "butterworth", "cutoff": "2", "order": "4", "phase": "zero"}]


def test_offsets_and_scale():
    df = frame([1, 2, 3, 4])
    out = apply_steps(df, check_steps([{"type": "timeOffset", "offset": "1h"}, {"type": "scale", "factor": "10"},
                                       {"type": "verticalOffset", "offset": "autoz:2s"}]))
    assert out.index.tolist() == [3600, 3601, 3602, 3603] and out["x"].tolist() == [-5, 5, 15, 25]
    assert apply_steps(df, check_steps([{"type": "timeOffset", "offset": "2024-10-12 00:00:00"}])).index[0] == 1728691200


def test_downsample_bucket_minmax_lttb():
    t = np.arange(0, 10, 0.1)
    v = np.sin(t)
    v[33] = 5                                           # a peak
    df = frame(v, t)
    bucket = apply_steps(df, check_steps([{"type": "downsample", "period": "1s", "aggregate": "max"}]))
    assert bucket.index.tolist() == list(range(10)) and bucket["x"].iloc[3] == 5
    mm = apply_steps(df, check_steps([{"type": "downsample", "method": "minmax", "period": "2s"}]))
    assert len(mm) <= 10 and 5 in mm["x"].tolist()
    lt = apply_steps(df, check_steps([{"type": "downsample", "method": "lttb", "points": "20"}]))
    assert len(lt) == 20 and lt.index[0] == 0 and lt.index[-1] == pytest.approx(9.9) and 5 in lt["x"].tolist()
    with pytest.raises(StepError, match="text"):
        apply_steps(pd.DataFrame({"s": ["a", "b"]}, index=[0.0, 1.0]),
                    check_steps([{"type": "downsample", "period": "1s"}]))


@pytest.mark.parametrize("method", ["butterworth", "bessel", "moving-average"])
def test_filters_separate_low_and_high_frequencies(method):
    t = np.arange(0, 20, 0.01)                          # 100 Hz
    slow, fast = np.sin(2 * np.pi * 0.2 * t), 0.5 * np.sin(2 * np.pi * 20 * t)
    df = frame(slow + fast, t)
    params = {"method": method, "cutoff": "2", "window": "0.05s"}
    low = apply_steps(df, check_steps([{"type": "lowpass", **params}]))["x"].to_numpy()
    high = apply_steps(df, check_steps([{"type": "highpass", **params}]))["x"].to_numpy()
    core = slice(200, -200)
    assert np.abs(low[core] - slow[core]).max() < 0.15
    assert np.abs(high[core] - fast[core]).max() < 0.15


def test_filter_segments_gaps_and_refuses_irregular_or_too_high():
    t = np.concatenate([np.arange(0, 5, 0.01), np.arange(100, 105, 0.01)])   # a gap: two segments
    out = apply_steps(frame(np.ones(len(t)), t), check_steps([{"type": "lowpass", "cutoff": "1"}]))
    assert np.allclose(out["x"], 1)                     # no ringing across the gap
    with pytest.raises(StepError, match="below half the sample rate"):
        apply_steps(frame(np.ones(100), np.arange(100) * 0.1), check_steps([{"type": "lowpass", "cutoff": "6"}]))
    rng = np.random.default_rng(1)
    irregular = np.cumsum(rng.uniform(0.05, 0.3, 200))
    with pytest.raises(StepError, match="irregular"):
        apply_steps(frame(np.ones(200), irregular), check_steps([{"type": "lowpass", "cutoff": "0.5"}]))
    causal = apply_steps(frame(np.ones(300), np.arange(300) * 0.01),
                         check_steps([{"type": "lowpass", "cutoff": "5", "phase": "causal"}]))
    assert np.allclose(causal["x"], 1)                  # started on the first value: no transient


def test_order_warning():
    steps = check_steps([{"type": "downsample", "method": "lttb", "points": "100"}, {"type": "lowpass", "cutoff": "1"}])
    assert "aliasing" in processing.order_warnings(steps)[0]
    assert not processing.order_warnings(check_steps([{"type": "lowpass", "cutoff": "1"},
                                                      {"type": "downsample", "period": "1s"}]))


def test_clock_drift_time_offset():
    """The drift's value at each time is added (interpolated); times outside the drift dropped."""
    drift = frame([10, 20], [0, 100])
    df = frame([1, 2, 3], [50, 100, 150])
    steps = check_steps([{"type": "timeOffset", "by": "parameter", "param": "s::drift"}])
    steps[0]["_drift"] = drift
    out = apply_steps(df, steps)
    assert out.index.tolist() == [65, 120] and out["x"].tolist() == [1, 2]
    steps[0]["inverted"] = "yes"
    out = apply_steps(df, steps)                     # indexed by corrected times (10, 120), opposite correction
    assert out.index.tolist() == pytest.approx([50 - (10 + 40 * 10 / 110), 100 - (10 + 90 * 10 / 110)])
    steps[0]["_drift"] = frame([1], [1000])
    with pytest.raises(StepError, match="do not overlap"):
        apply_steps(df, steps)


def test_clock_drift_of_the_file_loaders_handles_repeated_dates_and_series():
    from testsuit.datatools.datatoolbox import applyClockDrift
    df = frame([1, 2, 3, 4], [0, 1, 1, 2])          # a date repeated: reindexing used to fail
    drift = pd.Series([1.0, 1.0, 3.0], index=[0.0, 0.0, 2.0])
    out = applyClockDrift(df, drift)
    assert out.index.tolist() == [1, 3, 3, 5] and out["x"].tolist() == [1, 2, 3, 4]


# ── derived parameters: a safe evaluator ────────────────────────────────

@pytest.mark.parametrize("text", [
    '__import__("os").system("id")', 'p("a").__class__', '(lambda: 1)()', '[x for x in t]', 'open("/etc/passwd")',
    'p("a") if 1 else 2', 'np.sum(t)', 'sin(x=t)', 't[0]', '"text"', 'getattr(t, "x")', 'p(t)', 'sqrt',
    'x := 1', 'exec("1")', 'globals()', "a" * 2001,
])
def test_safe_expressions_refused(text):
    with pytest.raises(ExprError):
        SafeExpr(text)


def test_safe_expression_values():
    t = np.array([0.0, 1.0, 2.0])
    e = SafeExpr('sqrt(p("ax")**2 + p("ay")**2) + 0 * t')
    assert e.refs == ["ax", "ay"]
    assert e.evaluate({"ax": np.array([3.0, 0, 1]), "ay": np.array([4.0, 2, 0])}, {"t": t}).tolist() == [5, 2, 1]
    assert SafeExpr('diff(p("x"))').evaluate({"x": t * 3}, {"t": t}).tolist() == [3, 3, 3]
    assert SafeExpr('integral(p("x"))').evaluate({"x": np.ones(3)}, {"t": t}).tolist() == [0, 1, 2]
    assert SafeExpr('where(p("x") > 1, nan, p("x"))').evaluate({"x": t}, {"t": t})[2] != 2
    assert np.isinf(SafeExpr("10**10**10 + p('x')").evaluate({"x": t}, {"t": t})).all()   # floats: no huge int


class FakeSource:
    def __init__(self, frames):
        self.frames = frames

    def fields(self):
        return list(self.frames)

    def load(self, field, minSec=None, maxSec=None, abort=None):
        df = self.frames[field]
        df = df[(df.index >= minSec) if minSec is not None else slice(None)]
        df = df[(df.index <= maxSec) if maxSec is not None else slice(None)]
        return df if len(df) else None


def _wait(jobs, job):
    for _ in range(300):
        j = jobs.get(job["id"])
        if j["state"] != "running":
            return j
        time.sleep(0.02)
    raise AssertionError("still running")


def _jobs(monkeypatch, frames, tools=None):
    monkeypatch.setattr(extract, "FileParamSource", lambda plots, paths: FakeSource(frames))
    return ExtractJobs(None, catalog=Catalog(), tools=tools)


def test_derived_parameter_written(monkeypatch):
    TMP.mkdir(parents=True, exist_ok=True)
    frames = {"s::speed": frame([1, 2, 3, 4], name="speed"), "s::gain": frame([10, 20], [0, 3], name="gain")}
    jobs = _jobs(monkeypatch, frames)
    job = _wait(jobs, jobs.start({"paths": ["x"], "fields": ["s::speed"], "format": "csv", "overwrite": True,
                                  "output": str(TMP / "derived.csv"),
                                  "derived": [{"name": "kmh", "expression": 'p("speed") * p("s::gain")'}]}))
    assert job["state"] == "done", job["error"]
    got = pd.read_csv(job["output"], comment="#")
    assert list(got.columns) == ["Timestamps", "speed", "kmh"]
    assert got["kmh"].tolist() == pytest.approx([10, 2 * 40 / 3, 3 * 50 / 3, 80])   # gain interpolated


def test_derived_in_each_source(monkeypatch):
    """A name several sources hold (runs): the derived parameter computed in each, in its group."""
    TMP.mkdir(parents=True, exist_ok=True)
    frames = {"r1::x": frame([1, 2]), "r2::x": frame([3, 4]), "r2::y": frame([1, 1]), "r3::y": frame([5])}
    jobs = _jobs(monkeypatch, frames)
    job = _wait(jobs, jobs.start({"paths": ["x"], "fields": [], "format": "csv", "overwrite": True,
                                  "output": str(TMP / "each.csv"), "derived": [{"name": "d", "expression": 'p("x") * 2'}]}))
    assert job["state"] == "done", job["error"]
    got = pd.read_csv(job["output"], comment="#")
    assert list(got.columns) == ["Timestamps", "d", "r2_d"] and got["r2_d"].tolist() == [6, 8]
    both = extract.check_derived({"derived": [{"name": "z", "expression": 'p("x") + p("y")'}]}, list(frames))
    assert [d["field"] for d in both] == ["=r2::z"]                      # only r2 holds both
    with pytest.raises(CriteriaError, match="several sources"):          # r9::y: no such field
        extract.check_derived({"derived": [{"name": "z", "expression": 'p("x") + p("r9::y")'}]}, list(frames))


def test_derived_refusals(monkeypatch):
    jobs = _jobs(monkeypatch, {"a::x": frame([1]), "b::x": frame([2])})
    with pytest.raises(CriteriaError, match="no parameter 'z'"):
        jobs.start({"fields": [], "output": str(TMP / "d.h5"), "derived": [{"name": "y", "expression": 'p("z")'}]})
    with pytest.raises(CriteriaError, match="not allowed"):
        jobs.start({"fields": [], "output": str(TMP / "d.h5"),
                    "derived": [{"name": "y", "expression": 'p("a::x").real'}]})


def test_inspect(monkeypatch):
    t = np.concatenate([np.arange(0, 10, 0.5), np.arange(50, 52, 0.5)])
    jobs = _jobs(monkeypatch, {"s::x": frame(np.arange(len(t)), t), "s::txt": pd.DataFrame({"c": ["a"]}, index=[1.0])})
    job = _wait(jobs, jobs.inspect({"paths": ["x"], "fields": ["s::x", "s::txt"], "modifiers": {"maxDate": "51"}}))
    assert job["state"] == "done", job["error"]
    x, txt = job["stats"]
    assert x["rows"] == 23 and x["first"] == 0 and x["last"] == 51 and x["period"] == 0.5 and x["rate"] == 2
    assert x["gaps"] == 1 and x["largestGap"] == pytest.approx(40.5) and x["min"] == 0 and x["max"] == 22
    assert txt["rows"] == 1 and txt["mean"] is None


def test_tools_turned_off(monkeypatch):
    jobs = _jobs(monkeypatch, {"s::x": frame([1])}, tools=["delete"])
    with pytest.raises(CriteriaError, match="turned off"):
        jobs.start({"fields": ["s::x"], "output": "o.h5"})
    with pytest.raises(CriteriaError, match="turned off"):
        jobs.inspect({"fields": ["s::x"]})


def test_rename_preview():
    jobs = ExtractJobs(None)
    out = jobs.rename_preview({"fields": ["s::dev/a temp", "t::dev/b", "u::other/b"], "derived": [{"name": "k"}],
                               "modifiers": {"rename_fields_re_match": r".*/([^/]+)$", "rename_fields_re_replace": r"\1"}})
    assert [n["name"] for n in out["names"]] == ["a_temp", "b", "b", "k"] and out["duplicates"] == []    # hdf5: groups
    csv = jobs.rename_preview({"fields": ["s::dev/a temp", "t::dev/b", "u::other/b"], "format": "csv",
                               "modifiers": {"rename_fields_re_match": r".*/([^/]+)$", "rename_fields_re_replace": r"\1"}})
    assert csv["duplicates"] == ["b"] and csv["clashing"] == ["t::dev/b", "u::other/b"]
    with pytest.raises(CriteriaError, match="Rename"):
        jobs.rename_preview({"fields": ["a"], "modifiers": {"rename_fields_re_match": "("}})


def test_config_tools(tmp_path):
    from testsuit.app.config import ConfigError, load_config
    f = tmp_path / "testsuit.toml"
    f.write_text('title = "x"\n')
    assert load_config(f).tools.enabled == ["extract", "inspect", "delete", "grafana"]  # default: all
    f.write_text('[tools]\nenabled = ["delete", "extract"]\n')
    assert load_config(f).tools.enabled == ["extract", "delete"]                       # in the tab's order
    f.write_text('[tools]\nenabled = ["shredder"]\n')
    with pytest.raises(ConfigError, match="unknown tool 'shredder'"):
        load_config(f)


# ── Delete DB data ─────────────────────────────────────────────────────

class FakeClickhouse:
    """clickhouse_driver.Client, recording the queries; columns from system.columns."""

    def __init__(self, columns):
        self.columns, self.queries = columns, []

    def execute(self, q, params=None):
        self.queries.append((q, params))
        if "system.columns" in q:
            return list(self.columns.items())
        if "system.databases" in q:
            return [("system",), ("bench",)]
        if "system.tables" in q:
            return [("runs",)]
        return []

    def disconnect(self):
        pass


DESTS = {
    "ch": {"type": "clickhouse", "url": "ch", "database": "", "roles_delete": ["data-admin"]},
    "v2": {"type": "influxdbV2", "url": "http://i", "org": "o", "roles_delete": []},
    "v3": {"type": "influxdbV3", "url": "http://i3", "roles_delete": []},
    "closed": {"type": "clickhouse", "url": "ch"},           # no roles_delete: never
}


@pytest.fixture
def tool(monkeypatch):
    from testsuit.exploit.editor.dbdelete import DeleteTool
    client = FakeClickhouse({"ts": "DateTime64(6)", "a": "Float64", "b": "Nullable(Float64)", "c": "LowCardinality(String)"})
    monkeypatch.setattr("testsuit.datatools.data2db.ClickhouseData2Db._createClickhouseClient",
                        lambda self, conf, token: client)
    yield DeleteTool(Catalog({}, DESTS)), client
    set_current_user(None)


def as_user(role, *oidc):
    set_current_user(User("u", "U", list(oidc), role))


def test_roles_delete(tool):
    t, _ = tool
    as_user("editor")
    assert [d["name"] for d in t.destinations()["destinations"]] == ["v2", "v3"]       # ch: not data-admin
    with pytest.raises(SourceAccessError, match="data-admin"):
        t.delete({"destination": "ch", "database": "bench", "table": "runs", "scope": "params", "params": ["a"]})
    with pytest.raises(SourceAccessError, match="roles_delete"):
        t.delete({"destination": "closed", "database": "d", "table": "t", "scope": "params", "params": ["a"]})
    as_user("editor", "data-admin")
    listing = t.destinations()
    ch = next(d for d in listing["destinations"] if d["name"] == "ch")
    assert ch["caps"]["paramsRange"] and not listing["admin"] and listing["others"] == 1
    v2 = next(d for d in listing["destinations"] if d["name"] == "v2")
    assert not v2["caps"]["params"] and "_field" in v2["note"]
    assert Catalog({}, {"bad": {"type": "influxdbV3", "roles_delete": "x"}}).entries("destinations")[0].error
    assert "destinations only" in Catalog({"s": {"type": "influxdbV3", "roles_delete": []}}).entries("sources")[0].error


def test_list_calls_are_traced_without_secrets(tool):
    """The page reads the calls of a listing live (dblog): the queries, never the password or token."""
    from testsuit.datatools import dblog
    t, client = tool
    as_user("editor", "data-admin")
    body = {"destination": "ch", "database": "bench", "table": "runs", "what": "databases"}
    with dblog.tracing("trace-1"):
        dblog.hide("s3cret-pw")
        dblog.note("connect with s3cret-pw and Authorization: Bearer abc123.def")
        t.listing(body)
    got = dblog.lines("trace-1")
    texts = [x["text"] for x in got["lines"]]
    assert got["done"] and any("SELECT name FROM system.databases" in x for x in texts)
    assert "s3cret-pw" not in " ".join(texts) and "abc123" not in " ".join(texts) and "***" in texts[0]
    assert dblog.lines("trace-1", got["next"])["lines"] == []          # only what is new
    assert dblog.lines("nobody") == {"lines": [], "next": 0, "done": False}
    with dblog.tracing(None):                                           # no id: nothing kept
        dblog.note("lost")


def test_editor_deletes_params_admin_drops(tool):
    t, client = tool
    as_user("editor", "data-admin")
    body = {"destination": "ch", "database": "bench", "table": "runs"}
    assert t.listing({**body, "what": "databases"})["items"] == ["bench"]
    assert t.listing({**body, "what": "params"})["items"] == ["a", "b", "c"]
    done = t.delete({**body, "scope": "params", "params": ["a"]})
    assert "columns dropped" in done["done"] and client.queries[-1][0] == "ALTER TABLE `bench`.`runs` DROP COLUMN `a`"
    with pytest.raises(SourceAccessError, match="admin"):
        t.delete({**body, "scope": "table", "confirm": "runs"})
    with pytest.raises(SourceAccessError, match="admin"):
        t.delete({**body, "scope": "database", "confirm": "bench"})
    as_user("admin", "data-admin")
    with pytest.raises(CriteriaError, match="type the name of the table"):
        t.delete({**body, "scope": "table", "confirm": "nope"})
    t.delete({**body, "scope": "table", "confirm": "runs"})
    assert client.queries[-1][0] == "DROP TABLE `bench`.`runs`"
    t.delete({**body, "scope": "database", "confirm": "bench"})
    assert client.queries[-1][0] == "DROP DATABASE `bench`"


def test_clickhouse_params_within_a_range(tool):
    """Values set to NULL to the nanosecond (the column made Nullable first), then the rows left empty deleted."""
    t, client = tool
    as_user("editor", "data-admin")
    t.delete({"destination": "ch", "database": "bench", "table": "runs", "scope": "params", "params": ["a", "c"],
              "minDate": "1728735180.000001", "maxDate": "2024-10-12 12:13:01.5"})
    q = [x[0] for x in client.queries if not x[0].startswith("SELECT")]
    assert q[0] == "ALTER TABLE `bench`.`runs` MODIFY COLUMN `a` Nullable(Float64) SETTINGS mutations_sync = 1"
    assert q[1].endswith("`c` LowCardinality(Nullable(String)) SETTINGS mutations_sync = 1")
    assert q[2].startswith("ALTER TABLE `bench`.`runs` UPDATE `a` = NULL, `c` = NULL WHERE `ts` >= "
                           "fromUnixTimestamp64Nano(toInt64(%(lo)s)) AND `ts` <= ")
    assert client.queries[-2][1] == {"lo": 1728735180000001000, "hi": 1728735181500000000}
    assert q[3].startswith("DELETE FROM `bench`.`runs` WHERE") and "isNull(`a`) AND isNull(`b`) AND isNull(`c`)" in q[3]
    t.delete({"destination": "ch", "database": "bench", "table": "runs", "scope": "table", "minDate": "10"})
    assert client.queries[-1][0].startswith("DELETE FROM `bench`.`runs` WHERE `ts` >= ")


def test_influxdb2_measurement_in_range_no_fields(tool, monkeypatch):
    t, _ = tool
    calls = []

    class Delete:
        def delete(self, start, stop, predicate, bucket, org):
            calls.append((start, stop, predicate, bucket, org))

    class Client:
        def __init__(self, **kw):
            pass

        def delete_api(self):
            return Delete()

        def close(self):
            pass

    monkeypatch.setattr("influxdb_client.InfluxDBClient", Client)
    as_user("editor")
    body = {"destination": "v2", "database": "bkt", "table": 'm"1'}
    t.delete({**body, "scope": "table", "minDate": "1728735180.123456789", "maxDate": "1728735190"})
    assert calls[-1] == ("2024-10-12T12:13:00.123456789Z", "2024-10-12T12:13:10.000000000Z", '_measurement="m\\"1"',
                         "bkt", "o")
    with pytest.raises(CriteriaError, match="_field"):
        t.delete({**body, "scope": "params", "params": ["f"]})


def test_influxdb3_drops_only(tool, monkeypatch):
    t, _ = tool
    calls = []

    class Resp:
        status_code = 200
        text = ""

    monkeypatch.setattr("requests.delete", lambda url, params, headers, timeout: calls.append((url, params)) or Resp())
    as_user("admin")
    t.delete({"destination": "v3", "database": "db", "table": "tb", "scope": "table", "confirm": "tb"})
    assert calls[-1] == ("http://i3/api/v3/configure/table", {"db": "db", "table": "tb"})
    with pytest.raises(CriteriaError, match="no points"):
        t.delete({"destination": "v3", "database": "db", "table": "tb", "scope": "table", "minDate": "1"})


def test_delete_turned_off():
    from testsuit.exploit.editor.dbdelete import DeleteTool
    with pytest.raises(CriteriaError, match="turned off"):
        DeleteTool(Catalog({}, DESTS), tools=["extract"]).destinations()


# ── the mexploit sandbox ───────────────────────────────────────────────

@pytest.mark.parametrize("code", [
    "import os\nreturn os.getcwd()",
    "import sys\nreturn sys.modules",
    "import pathlib\nreturn pathlib.Path('/etc').iterdir()",
    "g = (x for x in [1])\nreturn g.gi_frame",
    "return __builtins__",
])
def test_mexploit_sandbox_refuses(code):
    from testsuit.exploit.mexploit.criteria import _eval_expression
    with pytest.raises((ImportError, SyntaxError)):
        _eval_expression(code)


def test_mexploit_sandbox_keeps_data_imports():
    from testsuit.exploit.mexploit.criteria import _eval_expression
    assert _eval_expression("import math\nreturn math.sqrt(4)") == 2
