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

"""Extract on many parameters: a CSV input read in batches (not parsed once per parameter), a parameter failing
alone while the others go on, the progress the page reads (elapsed, step, stats read in pieces), the CSV output
merging the parameters of the same times side by side, and the time index of an HDF5 file not listed as a
parameter."""
import time
from pathlib import Path

import h5py
import numpy as np
import pandas as pd

import testsuit.exploit.editor.extract as extract
from testsuit.datasources import Catalog
from testsuit.exploit.editor.extract import ExtractJobs, FileParamSource
from testsuit.exploit.editor.plots import PlotData

TMP = Path(__file__).parent / "tmp" / "extract_heavy"


class Frames:
    def __init__(self, frames):
        self.frames, self.asked = frames, []

    def fields(self):
        return list(self.frames)

    def load(self, field, minSec=None, maxSec=None, abort=None):
        self.asked.append(field)
        df = self.frames[field]
        if isinstance(df, Exception):
            raise df
        return df


def _run(monkeypatch, frames, body, stats_from=None):
    src = Frames(frames)
    monkeypatch.setattr(extract, "FileParamSource", lambda plots, paths: src)
    jobs = ExtractJobs(None, catalog=Catalog({}, {}))
    job = (jobs.inspect if body.get("format") == "inspect" else jobs.start)({"paths": ["x"], "overwrite": True, **body})
    for _ in range(300):
        j = jobs.get(job["id"])
        if j["state"] != "running":
            return jobs, j, src
        time.sleep(0.02)
    raise AssertionError("still running")


def _frame(name, n=50, rate=10.0):
    return pd.DataFrame({name: np.sin(np.arange(n) / 5)}, index=1e9 + np.arange(n) / rate)


def test_one_parameter_failing_the_others_go_on(monkeypatch):
    TMP.mkdir(parents=True, exist_ok=True)
    frames = {"s::a": _frame("a"), "s::bad": RuntimeError("corrupted dataset"), "s::b": _frame("b")}
    jobs, job, _ = _run(monkeypatch, frames, {"fields": list(frames), "format": "hdf5", "output": str(TMP / "one.h5")})
    assert job["state"] == "done", job["error"]
    assert job["done"] == 2 and job["total"] == 2
    assert job["errors"] == [{"field": "s::bad", "error": "'s::bad': corrupted dataset"}]
    assert job["elapsed"] >= 0 and job["ended"] and job["step"] is None and not job["stopping"]


def test_a_step_that_fits_none_stops_early(monkeypatch):
    frames = {f"s::p{i}": _frame(f"p{i}") for i in range(40)}
    steps = [{"type": "lowpass", "method": "butterworth", "cutoff": "100"}]      # above half the rate (10 Hz)
    jobs, job, src = _run(monkeypatch, frames, {"fields": list(frames), "format": "hdf5",
                                                "output": str(TMP / "none.h5"), "steps": steps})
    assert job["state"] == "failed"
    assert f"the first {extract.MAX_FIRST_ERRORS} parameters failed" in job["error"] and "sample rate" in job["error"]
    assert len(src.asked) == extract.MAX_FIRST_ERRORS          # not the 40


def test_every_parameter_failing_says_why(monkeypatch):
    frames = {"s::a": _frame("a"), "s::b": ValueError("nope")}
    steps = [{"type": "lowpass", "method": "butterworth", "cutoff": "100"}]
    jobs, job, _ = _run(monkeypatch, frames, {"fields": list(frames), "format": "hdf5",
                                              "output": str(TMP / "all.h5"), "steps": steps})
    assert job["state"] == "failed" and job["error"].startswith("every parameter failed") and len(job["errors"]) == 2


def test_inspect_stats_read_in_pieces(monkeypatch):
    frames = {f"s::p{i}": _frame(f"p{i}") for i in range(5)}
    jobs, job, _ = _run(monkeypatch, frames, {"fields": list(frames), "format": "inspect"})
    assert job["state"] == "done" and len(job["stats"]) == 5 and job["statsFrom"] == 0
    rest = jobs.get(job["id"], 3)
    assert rest["statsFrom"] == 3 and [s["field"] for s in rest["stats"]] == ["s::p3", "s::p4"]


def test_csv_merges_the_parameters_of_the_same_times_side_by_side(monkeypatch):
    monkeypatch.setattr(extract, "CSV_BATCH_ROWS", 7)
    TMP.mkdir(parents=True, exist_ok=True)
    frames = {f"s::p{i}": _frame(f"p{i}", 30) for i in range(4)}
    frames["t::q"] = pd.DataFrame({"q": [1.0, 2.0]}, index=[1e9 + 0.05, 1e9 + 2.0])     # other times
    jobs, job, _ = _run(monkeypatch, frames, {"fields": list(frames), "format": "csv", "output": str(TMP / "side.csv")})
    assert job["state"] == "done", job["error"]
    got = pd.read_csv(job["output"], comment="#")
    assert list(got.columns) == ["Timestamps", "p0", "p1", "p2", "p3", "q"]
    assert len(got) == 30 + 1 and got["Timestamps"].is_monotonic_increasing        # 2.0 is one of the 30 times
    assert got["p3"].notna().sum() == 30 and got["q"].dropna().tolist() == [1.0, 2.0]


def test_csv_input_read_in_batches(tmp_path, monkeypatch):
    path = tmp_path / "wide.csv"
    df = pd.DataFrame({f"c{i}": np.arange(20.0) + i for i in range(30)})
    df.insert(0, "Timestamps", 1e9 + np.arange(20.0))
    df.to_csv(path, index=False)
    plots = PlotData()
    src = FileParamSource(plots, [str(path)])
    fields = [f for f in src.fields() if not f.endswith("::Timestamps")]
    assert src.batch_size(fields[0]) > 1
    reads = []
    mgr = plots._open([str(path)])[1][0].mgr
    for f in mgr.getFileMgrs():
        orig = f.loadParams
        monkeypatch.setattr(f, "loadParams", lambda names, *a, _o=orig, **k: reads.append(len(names)) or _o(names, *a, **k))
    monkeypatch.setattr(extract, "MAX_BATCH_PARAMS", 12)
    monkeypatch.setattr(extract, "FileParamSource", lambda p, paths: src)
    jobs = ExtractJobs(plots, catalog=Catalog({}, {}))
    job = jobs.start({"paths": [str(path)], "fields": fields, "format": "hdf5", "output": str(tmp_path / "w.h5")})
    for _ in range(300):
        job = jobs.get(job["id"])
        if job["state"] != "running":
            break
        time.sleep(0.02)
    assert job["state"] == "done", job["error"]
    assert job["done"] == 30 and reads == [12, 12, 6]           # 3 reads of the file, not 30
    with h5py.File(tmp_path / "w.h5") as h:
        names = []
        h.visititems(lambda n, o: names.append(n) if isinstance(o, h5py.Dataset) and "Timestamps" not in n else None)
    assert len(names) == 30


def test_hdf5_time_index_not_a_parameter(tmp_path):
    path = tmp_path / "ref.h5"
    with h5py.File(path, "w") as f:
        f.create_dataset("bench/timestamp", data=1e9 + np.arange(5.0))
        for n in ("a", "b"):
            f.create_dataset(f"bench/{n}", data=np.arange(5.0)).attrs["TimestampRef"] = "/bench//timestamp"
    fields = PlotData().sources([str(path)])["fields"]
    assert fields == ["ref.h5::bench/a", "ref.h5::bench/b"]


def _jobs(monkeypatch, frames, **kw):
    src = Frames(frames)
    monkeypatch.setattr(extract, "FileParamSource", lambda plots, paths: src)
    return ExtractJobs(None, catalog=Catalog({}, {}), **kw), src


def _until(jobs, job, cond, n=400):
    for _ in range(n):
        j = jobs.get(job["id"])
        if cond(j):
            return j
        time.sleep(0.02)
    raise AssertionError(f"never: {jobs.get(job['id'])}")


def test_jobs_queued_beyond_max_jobs(monkeypatch):
    import threading
    gate = threading.Event()

    class Slow(Frames):
        def load(self, field, *a, **k):
            if field == "s::slow":
                gate.wait(5)
            return super().load(field, *a, **k)

    src = Slow({"s::slow": _frame("slow"), "s::a": _frame("a")})
    monkeypatch.setattr(extract, "FileParamSource", lambda plots, paths: src)
    jobs = ExtractJobs(None, catalog=Catalog({}, {}), max_jobs=1)
    first = jobs.inspect({"paths": ["x"], "fields": ["s::slow"]})
    second = jobs.inspect({"paths": ["x"], "fields": ["s::a"]})
    third = jobs.inspect({"paths": ["x"], "fields": ["s::a"]})
    j2 = _until(jobs, second, lambda j: j["queued"] == 1)
    assert "queued: 1 job running, 0 ahead" in j2["phase"] and j2["done"] == 0
    assert _until(jobs, third, lambda j: j["queued"] == 2)["queued"] == 2
    jobs.stop(third["id"])                                       # stopped while queued: never runs
    assert _until(jobs, third, lambda j: j["state"] != "running")["state"] == "stopped"
    gate.set()
    assert _until(jobs, first, lambda j: j["state"] != "running")["state"] == "done"
    j2 = _until(jobs, second, lambda j: j["state"] != "running")
    assert j2["state"] == "done" and j2["queued"] is None and j2["done"] == 1
    assert jobs.get(third["id"])["done"] == 0


def test_memory_guard_waits_then_goes_on(monkeypatch):
    import testsuit.misc.resources as resources
    free = [10_000_000]        # 10 MB, under the 1 GB kept free
    monkeypatch.setattr(resources, "available_memory", lambda: free[0])
    jobs, _ = _jobs(monkeypatch, {"s::a": _frame("a"), "s::b": _frame("b")})
    job = jobs.inspect({"paths": ["x"], "fields": ["s::a", "s::b"]})
    j = _until(jobs, job, lambda j: j["waiting"])
    assert j["waiting"].startswith("waiting for memory: 10 MB available") and j["done"] == 0
    free[0] = 8 << 30
    j = _until(jobs, job, lambda j: j["state"] != "running")
    assert j["state"] == "done" and j["done"] == 2 and j["waiting"] is None


def test_memory_guard_gives_up(monkeypatch):
    import testsuit.misc.resources as resources
    monkeypatch.setattr(resources, "available_memory", lambda: 1_000_000)
    monkeypatch.setattr(extract, "MEMORY_WAIT", 0.2)
    jobs, _ = _jobs(monkeypatch, {"s::a": _frame("a")}, memory_reserve="512MB")
    job = jobs.inspect({"paths": ["x"], "fields": ["s::a"]})
    j = _until(jobs, job, lambda j: j["state"] != "running")
    assert j["state"] == "failed" and "not enough memory" in j["error"] and "512 MB are kept free" in j["error"]


def test_memory_left_is_read():
    from testsuit.misc.resources import available_memory
    left = available_memory()
    assert left is None or left > 0


def test_hdf5_output_lists_what_was_applied(monkeypatch):
    TMP.mkdir(parents=True, exist_ok=True)
    out = TMP / "prov.h5"
    frames = {"bench::speed": _frame("speed", 200), "bench::ax": _frame("ax", 200)}
    jobs, _ = _jobs(monkeypatch, frames)
    body = {"paths": ["x"], "fields": list(frames), "format": "hdf5", "output": str(out), "overwrite": True,
            "modifiers": {"minDate": str(1e9 + 1), "rename_fields_re_match": "^(.*)$", "rename_fields_re_replace": r"r_\1"},
            "steps": [{"type": "lowpass", "cutoff": "2"}, {"type": "downsample", "period": "1s"}],
            "derived": [{"name": "acc", "expression": 'p("ax") * 2'}]}
    job = jobs.start(body)
    j = _until(jobs, job, lambda j: j["state"] != "running")
    assert j["state"] == "done", j["error"]
    with h5py.File(out) as h:
        root = dict(h.attrs)
        assert root["ExtractedBy"].startswith("testsuit ") and "Extract tool" in root["ExtractedBy"]
        assert root["ExtractSteps"] == ("1. Low-pass filter (method butterworth, cutoff 2, order 4, phase zero); "
                                        "2. Downsample (method bucket, period 1s, aggregate mean)")
        assert root["ExtractRange"].startswith("from 1000000001.0 to the end")
        assert root["ExtractRename"] == r"^(.*)$ -> r_\1" and root["ExtractDerived"] == 'acc = p("ax") * 2'
        ds = {}
        h.visititems(lambda n, o: ds.update({n.rsplit("/", 1)[-1]: dict(o.attrs)}) if isinstance(o, h5py.Dataset) else None)
        assert ds["r_speed"]["ExtractSource"] == "bench::speed"
        assert ds["r_speed"]["ExtractSteps"] == root["ExtractSteps"]
        assert ds["r_speed"]["ExtractRenamed"] == r"from 'speed' (^(.*)$ -> r_\1)"
        assert ds["r_acc"]["ExtractSource"] == 'derived: p("ax") * 2 (with p("ax") = bench::ax)'


def test_tools_limits_in_the_config(tmp_path):
    import pytest

    from testsuit.app.config import ConfigError, load_config
    p = tmp_path / "testsuit.toml"
    p.write_text('[tools]\nmax_jobs = 3\nmemory_reserve = "2GB"\n')
    t = load_config(p).tools
    assert t.max_jobs == 3 and t.memory_reserve == "2GB"
    p.write_text('[tools]\nmax_jobs = 0\n')
    with pytest.raises(ConfigError):
        load_config(p)
    p.write_text('[tools]\nmemory_reserve = "lots"\n')
    with pytest.raises(ConfigError, match="memory_reserve"):
        load_config(p)
