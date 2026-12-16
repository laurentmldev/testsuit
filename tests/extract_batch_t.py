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

"""Save JSON and From file of the Extract tool: the job file of an extraction of the page, the same request when
tsdata or the batch reads it back, declared databases written by name, and several job files run at once, those
sharing a database one after the other."""
import json
import shutil
import time
from pathlib import Path

import pytest
import yaml

from testsuit.cli import tsdata
from testsuit.datasources import Catalog
from testsuit.exploit.editor.extract import ExtractJobs
from testsuit.exploit.editor.extract_batch import databases_of, groups_of, jobfile, summary
from testsuit.exploit.editor.plots import PlotData
from testsuit.exploit.editor.service import CriteriaError

SAMPLE = Path(__file__).parent / "etc" / "data" / "csv" / "National_Instruments.csv"
TMP = Path(__file__).parent / "tmp" / "extract_batch"
SOURCES = {"lab": {"type": "influxdbV3", "url": "http://lab:8181", "token": "env:LAB_TOKEN"},
           "typed": {"type": "influxdbV3", "url": "http://lab:8181"}}


@pytest.fixture()
def work():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    return TMP


def _jobs(**kw):
    return ExtractJobs(PlotData(), catalog=Catalog(SOURCES, {"out": {"type": "influxdbV3", "url": "http://o:8181"}}), **kw)


def _wait(get, key, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        x = get(key)
        if x["state"] != "running":
            return x
        time.sleep(0.1)
    raise AssertionError("still running")


def test_jobfile_of_an_extraction_reads_back_as_the_same_request(work):
    body = {"paths": [str(SAMPLE)], "fields": [f"{SAMPLE.name}::Param1"],
            "derived": [{"name": "sum", "expression": 'p("Param1") + p("Param2")'}, {"name": "", "expression": ""}],
            "modifiers": {"minDate": "1592230645.5", "maxDate": "", "dateUnit": "s", "rename_fields_re_match": "Param(.*)",
                          "rename_fields_re_replace": r"P\1"},
            "steps": [{"type": "scale", "factor": "2", "junk": "x"}, {"type": "downsample", "method": "bucket", "period": "10ms",
                                                                     "aggregate": ""}],
            "format": "csv", "output": str(work / "o.csv"), "overwrite": True}
    data, warnings = tsdata.jobfile_of(body)
    assert warnings == []
    assert data == {"inputs": [str(SAMPLE)], "param": [f"{SAMPLE.name}::Param1"],
                    "derived": [{"name": "sum", "expression": 'p("Param1") + p("Param2")'}],
                    "from": "1592230645.5", "rename": ["Param(.*)", r"P\1"],
                    "step": [{"type": "scale", "factor": "2"}, {"type": "downsample", "method": "bucket", "period": "10ms"}],
                    "output": str(work / "o.csv"), "format": "csv", "overwrite": True}
    (work / "job.json").write_text(json.dumps(data))
    jobs = _jobs()
    again, output = tsdata.jobfile_request(work / "job.json", jobs._plots, jobs)
    assert output == str(work / "o.csv")
    for key in ("paths", "fields", "format", "output", "overwrite"):
        assert again[key] == body[key], key
    assert again["derived"] == data["derived"] and again["steps"] == data["step"]
    assert again["modifiers"] == {"dateUnit": "s", "minDate": "1592230645.5", "rename_fields_re_match": "Param(.*)",
                                  "rename_fields_re_replace": r"P\1"}
    # tsdata runs it: the derived parameter computed from two others, scaled, renamed
    assert tsdata.main(["extract", "-c", str(work / "job.json"), "-q"]) == 0
    head = (work / "o.csv").read_text().splitlines()[0]
    assert head == "Timestamps,P1,sum"


def test_declared_databases_are_written_by_name_without_typed_secrets(work):
    jobs = _jobs()
    lab = jobs.database({"source": "lab", "database": "runs", "table": "t.*"})["path"]
    typed = jobs.database({"source": "typed", "database": "db", "token": "secret"})["path"]
    # the file of a declared database is named after it: its fields keep their names when it is opened again
    assert Path(lab).name == "runs.influxdbV3.yml" and Path(typed).name == "db.influxdbV3.yml"
    body = {"paths": [lab, typed], "fields": ["runs.influxdbV3.yml::t1.v"], "format": "database", "destination": "out",
            "db": {"database": "copy", "token": "typed"}}
    out = jobfile(jobs, {**body, "grafana": {"org": 1},
                         "databases": {lab: {"source": "lab", "values": {"database": "runs", "table": "t.*"}},
                                       typed: {"source": "typed", "values": {"database": "db"}}}})
    data = out["jobfile"]
    assert data["inputs"] == [{"source": "lab", "database": "runs", "table": "t.*"}, {"source": "typed", "database": "db"}]
    assert data["destination"] == "out" and data["db"] == {"database": "copy"} and "output" not in data
    assert "secret" not in out["text"] and "typed" not in json.dumps(data["db"])
    assert any("'typed': its token" in w for w in out["warnings"]) and any("Grafana" in w for w in out["warnings"])
    assert not any("'lab'" in w for w in out["warnings"])     # declared in testsuit.toml: nothing to add
    assert out["name"] == "out.json"
    # a database input whose form is not known any more
    with pytest.raises(CriteriaError, match="pick it again"):
        jobfile(jobs, {**body, "databases": {}})
    # read back: the declared database made a description file again, named the same
    (work / "toml").mkdir()
    (work / "toml" / "testsuit.toml").write_text('[sources.lab]\ntype = "influxdbV3"\nurl = "http://lab:8181"\n'
                                                 'token = "env:LAB_TOKEN"\n')
    args = tsdata.build_parser().parse_args(["extract", "--testsuit-toml", str(work / "toml" / "testsuit.toml"),
                                             "-o", str(work / "x.h5")])
    args.inputs = [{"source": "lab", "database": "runs", "table": "t.*"}]
    tsdata.apply_config(args)
    _, back = tsdata.new_jobs(args)
    path = tsdata.resolve_inputs(args, back)[0]
    assert Path(path).name == "runs.influxdbV3.yml"
    assert yaml.safe_load(open(path)) == {"host": "http://lab:8181", "token": "env:LAB_TOKEN", "database": "runs", "table": "t.*"}
    args.inputs = [{"source": "nope"}]
    with pytest.raises(tsdata.UsageError, match="no source 'nope'"):
        tsdata.resolve_inputs(args, back)


def test_tsdata_derived_destination_and_config_errors(capsys, work):
    code = tsdata.main(["extract", str(SAMPLE), "--derived", 'twice=2 * p("Param1")', "-o", str(work / "d.csv"), "-q"])
    assert code == 0
    assert (work / "d.csv").read_text().splitlines()[0] == "Timestamps,twice"      # derived alone: only it
    assert tsdata.main(["extract", str(SAMPLE), "--derived", "nothing", "-o", str(work / "e.csv"), "-q"]) == 2
    assert "NAME=EXPRESSION" in capsys.readouterr().err
    assert tsdata.main(["extract", str(SAMPLE), "-o", str(work / "e.h5"), "--destination", "out"]) == 2
    assert "not both" in capsys.readouterr().err
    (work / "nothing").mkdir()
    code = tsdata.main(["extract", str(SAMPLE), "--destination", "out", "--testsuit-toml", str(work / "nothing" / "t.toml")])
    assert code == 2 and "no file" in capsys.readouterr().err


def test_databases_and_groups(work):
    a = {"inputs": [{"source": "lab", "database": "runs"}, "x.csv"], "output": "a.h5"}
    b = {"inputs": [{"source": "lab", "database": "runs"}], "destination": "out", "db": {"database": "copy"}}
    c = {"inputs": [{"source": "lab", "database": "other"}], "output": "c.h5"}
    d = {"inputs": ["y.csv"], "destination": "out", "db": {"database": "copy"}}
    keys = [databases_of(x) for x in (a, b, c, d)]
    assert keys[0] == ["source:lab/runs"] and keys[1] == ["source:lab/runs", "destination:out/copy"]
    # a and b read the same database, b and d write the same one: one after the other; c on its own
    assert groups_of([{"databases": k} for k in keys]) == [[0, 1, 3], [2]]
    assert groups_of([{"databases": []}, {"databases": []}]) == [[0], [1]]
    (work / "a.json").write_text(json.dumps(a))
    s = summary(work / "a.json")
    assert s["error"] is None and s["output"] == "a.h5" and s["inputs"][0] == "lab (runs)" and s["databases"] == ["source:lab/runs"]
    (work / "bad.json").write_text('{"inputs": ["x"], "outptu": "y"}')
    assert "unknown option 'outptu'" in summary(work / "bad.json")["error"]


def test_batch_runs_the_files_side_by_side_and_says_how_each_ended(work):
    def job(name, **kw):
        data = {"inputs": [str(SAMPLE)], "output": str(work / f"{name}.h5"), "overwrite": True, **kw}
        (work / f"{name}.json").write_text(json.dumps(data))
        return {"path": str(work / f"{name}.json")}
    jobs = _jobs(max_jobs=2)
    files = [job("one", param=["Param1"]), job("two", match=["Param*"], format="csv", output=str(work / "two.csv")),
             job("bad", param=["Nope"])]
    listed = jobs.batches.read({"files": files})["files"]
    assert [f["name"] for f in listed] == ["one.json", "two.json", "bad.json"] and listed[1]["patterns"] == 1
    # a file sent by the page (its paths absolute)
    files.append({"name": "sent.json", "text": json.dumps({"inputs": [str(SAMPLE)], "param": ["Param3"],
                                                           "output": str(work / "sent.h5"), "overwrite": True})})
    batch = jobs.batches.start({"files": files})
    assert batch["total"] == 4 and len({f["group"] for f in batch["files"]}) == 4
    end = _wait(jobs.batches.get, batch["id"])
    states = {f["name"]: f["state"] for f in end["files"]}
    assert states == {"one.json": "done", "two.json": "done", "bad.json": "failed", "sent.json": "done"}
    assert "no parameter 'Nope'" in next(f for f in end["files"] if f["name"] == "bad.json")["error"]
    two = next(f for f in end["files"] if f["name"] == "two.json")
    assert two["job"]["done"] == 3 and two["output"] == str(work / "two.csv") and (work / "two.csv").is_file()
    assert end["done"] == 4 and end["failed"] == 1 and (work / "sent.h5").is_file()
    # the copies of the files sent are removed once the batch is over
    assert not list(jobs.connections.glob("job-*"))
    with pytest.raises(CriteriaError, match="pick the job files"):
        jobs.batches.start({"files": []})
    with pytest.raises(CriteriaError, match="no file"):
        jobs.batches.start({"files": [{"path": str(work / "missing.json")}]})


def test_batch_stop(work):
    jobs = _jobs(max_jobs=1)
    files = []
    for i in range(4):
        (work / f"j{i}.json").write_text(json.dumps({"inputs": [str(SAMPLE)], "output": str(work / f"j{i}.h5"), "overwrite": True}))
        files.append({"path": str(work / f"j{i}.json")})
    batch = jobs.batches.start({"files": files})
    jobs.batches.stop(batch["id"])
    end = _wait(jobs.batches.get, batch["id"])
    assert end["state"] == "stopped"
    assert sum(1 for f in end["files"] if f["state"] == "stopped") >= 3      # one may have ended before the stop


def test_two_extractions_never_write_the_same_file(work):
    jobs = _jobs(max_jobs=2)
    for name, out in (("a", "same.h5"), ("b", str(work / "same")), ("c", "other.csv")):
        (work / f"{name}.json").write_text(json.dumps({"inputs": [str(SAMPLE)], "output": out, "overwrite": True}))
    files = [{"path": str(work / f"{n}.json")} for n in "abc"]
    listed = jobs.batches.read({"files": files})["files"]
    # b names the same file as a (relative to its job file, the suffix of its format added): refused unless told
    assert listed[0]["error"] is None and listed[2]["error"] is None
    assert "writes the same file as a.json" in listed[1]["error"] and listed[1]["sameAs"] == "a.json"
    batch = _wait(jobs.batches.get, jobs.batches.start({"files": files})["id"])
    assert [f["state"] for f in batch["files"]] == ["done", "failed", "done"]
    # nor two extractions of the page: the second is refused while the first writes it
    body = {"paths": [str(SAMPLE)], "fields": [f"{SAMPLE.name}::Param1"], "format": "hdf5", "output": str(work / "x.h5"),
            "overwrite": True}
    first = jobs.start(body)
    with jobs._lock:
        jobs._jobs[first["id"]]["state"] = "running"     # still writing, whatever its pace
    with pytest.raises(CriteriaError, match="being written by another extraction"):
        jobs.start(body)
    end = time.time() + 30
    while not jobs.get(first["id"])["ended"] and time.time() < end:     # its thread done before the folder goes
        time.sleep(0.05)


def test_job_files_writing_the_same_file_are_added_to_it_or_renamed(work):
    jobs = _jobs(max_jobs=2)

    def job(name, out, **kw):
        (work / f"{name}.json").write_text(json.dumps({"inputs": [str(SAMPLE)], "output": out, **kw}))
        return {"path": str(work / f"{name}.json")}
    # the first half of the run, then the second, then a part overlapping what is there already
    files = [job("first", "run.h5", param=["Param1"], to="1592230645.45", overwrite=True),
             job("second", "run.h5", param=["Param1", "Param2"], **{"from": "1592230645.5"}),
             job("again", "run.h5", param=["Param1"], **{"from": "1592230645.4"}),
             job("csv", "other.csv"), job("csv2", "other.csv")]
    listed = jobs.batches.read({"files": files, "sameFile": "append"})["files"]
    assert [f.get("note") for f in listed[:3]] == [None, "added to the file of first.json, after it"] * 1 + \
        ["added to the file of first.json, after it"]
    assert "a CSV file cannot be added to" in listed[4]["error"]
    batch = jobs.batches.start({"files": files[:3], "sameFile": "append"})
    assert len({f["group"] for f in batch["files"]}) == 1          # one after the other
    end = _wait(jobs.batches.get, batch["id"])
    first, second, again = end["files"]
    assert first["state"] == "done" and second["state"] == "done"
    # the overlapping one changes nothing: refused, the file as it was
    assert again["state"] == "failed" and "overlaps the data already in the file" in again["error"]
    import h5py
    with h5py.File(work / "run.h5") as h:
        group = h["National_Instruments_csv"]
        t = h[group["Param1"].attrs["TimestampRef"]][:group["Param1"].shape[0]]
        # both halves, in time order, nothing of the gap nor twice
        assert (t[1:] > t[:-1]).all() and not ((t > 1592230645.45) & (t < 1592230645.5)).any()
        assert t[0] < 1592230645.4 and t[-1] > 1592230645.55 and len(t) == 119
        assert "ExtractedBy_2" in h.attrs and "ExtractedBy_3" not in h.attrs
    assert not (work / "run.h5.part").exists()
    # renamed: each its own file, next to the first, of a name no other file has
    (work / "run_2.h5").write_text("there already")
    listed = jobs.batches.read({"files": files[:2], "sameFile": "rename"})["files"]
    assert listed[1]["note"] == "renamed to run_3.h5" and listed[1]["output"] == str(work / "run_3.h5")
    end = _wait(jobs.batches.get, jobs.batches.start({"files": files[:2], "sameFile": "rename"})["id"])
    assert [f["state"] for f in end["files"]] == ["done", "done"] and (work / "run_3.h5").is_file()
    with pytest.raises(CriteriaError, match="sameFile"):
        jobs.batches.read({"files": files, "sameFile": "merge"})


def test_append_checks_protect_the_data_already_there(work):
    import pandas as pd
    from testsuit.exploit.editor.extract import append_problem
    from testsuit.datatools.DataframeToHdf5 import DataframeToHdf5
    path = work / "x.h5"
    DataframeToHdf5(str(path), "g", pd.DataFrame({"a": [1.0, 2.0, 3.0]}, index=[10.0, 11.0, 12.0]))
    ok = pd.DataFrame({"a": [4.0]}, index=[13.0])
    assert append_problem(path, "g", ok) is None
    assert append_problem(path, "g", pd.DataFrame({"b": [1.0]}, index=[1.0])) is None       # a new parameter
    assert "overlaps" in append_problem(path, "g", pd.DataFrame({"a": [4.0]}, index=[12.0]))
    assert "comes before" in append_problem(path, "g", pd.DataFrame({"a": [4.0]}, index=[5.0]))
    assert "text here, numbers in the file" in append_problem(path, "g", pd.DataFrame({"a": ["x"]}, index=[13.0]))
    jobs = _jobs()
    with pytest.raises(CriteriaError, match="not both"):
        jobs.start({"paths": [str(SAMPLE)], "fields": [f"{SAMPLE.name}::Param1"], "output": str(path), "append": True,
                    "overwrite": True})
    with pytest.raises(CriteriaError, match="only an HDF5 file"):
        jobs.start({"paths": [str(SAMPLE)], "fields": [f"{SAMPLE.name}::Param1"], "format": "csv",
                    "output": str(work / "y.csv"), "append": True})


def test_a_file_replaced_is_kept_aside_until_the_new_one_is_written(work):
    jobs = _jobs()
    out = work / "r.h5"
    out.write_text("the old one")
    # failed (the writer fails): the old file comes back, the part of the new one removed
    from testsuit.exploit.editor import extract as ex
    real = ex.ExtractJobs._run_hdf5

    def failing(cls, job, *args, **kw):
        assert (work / "r.h5.old").read_text() == "the old one" and job["replaced"].endswith("r.h5.old")
        open(args[-1] if isinstance(args[-1], Path) else args[-2], "w").write("half")
        raise RuntimeError("disk full")
    ex.ExtractJobs._run_hdf5 = classmethod(failing)
    try:
        job = _wait(jobs.get, jobs.start({"paths": [str(SAMPLE)], "fields": [f"{SAMPLE.name}::Param1"], "output": str(out),
                                          "overwrite": True})["id"])
    finally:
        ex.ExtractJobs._run_hdf5 = real
    assert job["state"] == "failed" and job["restored"] and out.read_text() == "the old one"
    assert not (work / "r.h5.old").exists()
    # done: the new one, the old one deleted
    job = _wait(jobs.get, jobs.start({"paths": [str(SAMPLE)], "fields": [f"{SAMPLE.name}::Param1"], "output": str(out),
                                      "overwrite": True})["id"])
    assert job["state"] == "done" and out.read_bytes()[:4] == b"\x89HDF" and not list(work.glob("r.h5.old*"))
    # From file: an output there already is refused unless the batch replaces it or adds to it
    (work / "j.json").write_text(json.dumps({"inputs": [str(SAMPLE)], "param": ["Param2"], "output": "r.h5"}))
    files = [{"path": str(work / "j.json")}]
    assert "exists already" in jobs.batches.read({"files": files})["files"][0]["error"]
    assert "added to the file there" == jobs.batches.read({"files": files, "existing": "append"})["files"][0]["note"]
    listed = jobs.batches.read({"files": files, "existing": "replace"})["files"][0]
    assert listed["error"] is None and listed["note"].startswith("replaces the file there") and listed["existsAsked"]
    end = _wait(jobs.batches.get, jobs.batches.start({"files": files, "existing": "replace"})["id"])
    assert end["files"][0]["state"] == "done" and not list(work.glob("r.h5.old*"))
    import h5py
    with h5py.File(out) as h:
        assert list(h["National_Instruments_csv"]) == ["Param2", "Timestamps"]
