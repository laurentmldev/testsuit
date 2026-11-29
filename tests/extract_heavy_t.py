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
    got = pd.read_csv(job["output"])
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
