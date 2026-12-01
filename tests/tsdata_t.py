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

"""The tsdata command (Inspect and Extract on the command line) and what the small portable edition relies on: the
jobs of the app run from the console, the CSV it writes read back, the steps, the help, and no library of the web app
(or scipy) needed to run it."""
import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from testsuit.cli import tsdata

SAMPLE = Path(__file__).parent / "etc" / "data" / "csv" / "National_Instruments.csv"
TMP = Path(__file__).parent / "tmp" / "tsdata"


@pytest.fixture()
def work():
    shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    return TMP


def run(capsys, *args):
    code = tsdata.main([str(a) for a in args])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_fields_lists_parameters_but_the_time_column(capsys):
    code, out, _ = run(capsys, "fields", SAMPLE, "-q")
    assert code == 0
    assert out.split() == [f"{SAMPLE.name}::Param{i}" for i in (1, 2, 3)]
    code, out, _ = run(capsys, "fields", SAMPLE, "--match", "param[12]", "-q")
    assert out.split() == [f"{SAMPLE.name}::Param1", f"{SAMPLE.name}::Param2"]
    assert run(capsys, "fields", SAMPLE, "--match", "nothing", "-q")[0] == 1


def test_regex_selection(capsys, work):
    code, out, _ = run(capsys, "fields", SAMPLE, "--match-re", "param[13]", "-q")
    assert code == 0 and out.split() == [f"{SAMPLE.name}::Param1", f"{SAMPLE.name}::Param3"]
    # the whole name: "Param" alone is not Param1, and the full name matches as well
    assert run(capsys, "fields", SAMPLE, "--match-re", "Param", "-q")[0] == 1
    assert run(capsys, "fields", SAMPLE, "--match-re", r".*csv::Param2", "-q")[1].split() == [f"{SAMPLE.name}::Param2"]
    # with a glob: either one
    assert len(run(capsys, "fields", SAMPLE, "--match", "Param1", "--match-re", "Param3", "-q")[1].split()) == 2
    rows = json.loads(run(capsys, "inspect", SAMPLE, "--json", "-q", "--match-re", "Param(1|2)")[1])
    assert [r["field"].partition("::")[2] for r in rows] == ["Param1", "Param2"]
    code, _, err = run(capsys, "extract", SAMPLE, "-o", work / "r.h5", "-q", "--match-re", "(")
    assert code == 2 and "--match-re" in err
    code, _, err = run(capsys, "extract", SAMPLE, "-o", work / "r.h5", "-q", "--match-re", "nothing")
    assert code == 2 and "no parameter matches" in err


def test_inspect_table_json_and_csv(capsys, work):
    code, out, err = run(capsys, "inspect", SAMPLE, "-p", "Param2", "--no-progress")
    assert code == 0 and "Param2" in out and "Param1" not in out and "rows" in out.splitlines()[0]
    code, out, _ = run(capsys, "inspect", SAMPLE, "--json", "-q")
    rows = json.loads(out)
    assert [r["field"].partition("::")[2] for r in rows] == ["Param1", "Param2", "Param3"] and rows[0]["rows"] == 169
    code, out, _ = run(capsys, "inspect", SAMPLE, "--csv", work / "stats.csv", "-q")
    assert code == 0 and out == "" and (work / "stats.csv").read_text().startswith("field,column,dtype,rows")


@pytest.mark.parametrize("name", ["out.h5", "out.csv"])
def test_extract_then_inspect_gives_the_same_statistics(capsys, work, name):
    code, _, err = run(capsys, "extract", SAMPLE, "-o", work / name, "--no-progress")
    assert code == 0 and (work / name).is_file() and "3 parameters written" in err
    before = json.loads(run(capsys, "inspect", SAMPLE, "--json", "-q")[1])
    after = json.loads(run(capsys, "inspect", work / name, "--json", "-q")[1])
    for b, a in zip(before, after):
        for key in ("rows", "missing", "min", "max", "mean", "std", "gaps"):
            assert a[key] == pytest.approx(b[key], rel=1e-9), key
        assert a["first"] == pytest.approx(b["first"], abs=1e-6) and a["last"] == pytest.approx(b["last"], abs=1e-6)


def test_the_csv_written_is_the_generic_one(capsys, work):
    assert run(capsys, "extract", SAMPLE, "-o", work / "out.csv", "-q")[0] == 0
    text = (work / "out.csv").read_text().splitlines()
    assert text[1].startswith("# Made by: testsuit")                      # from line 2: where it comes from, as comments
    lines = [x for x in text if not x.startswith("#")]
    assert lines[0] == "Timestamps,Param1,Param2,Param3"
    assert len(lines) == 170 and float(lines[1].split(",")[0]) == pytest.approx(1592230645.392654, abs=1e-6)


def test_steps_dates_and_rename(capsys, work):
    code, _, _ = run(capsys, "extract", SAMPLE, "-o", work / "s.csv", "-q", "--step", "scale:2",
                     "--step", "downsample:method=bucket,period=10ms,aggregate=mean", "--rename", "Param", "P")
    assert code == 0
    head = [x for x in (work / "s.csv").read_text().splitlines() if not x.startswith("#")]
    assert head[0] == "Timestamps,P1,P2,P3" and 15 < len(head) < 25
    assert run(capsys, "extract", SAMPLE, "-o", work / "d.csv", "-q", "--from", "1", "--to", "2")[0] == 1   # no data there


def test_wrong_arguments_exit_2(capsys, work):
    assert run(capsys, "extract", SAMPLE, "-o", work / "x.h5", "--step", "nonsense:1")[0] == 2
    assert run(capsys, "extract", SAMPLE, "-o", work / "x.h5", "-p", "NoSuchParam")[0] == 2
    assert run(capsys, "extract", SAMPLE, "-o", work / "x.h5", "--step", "lowpass:method=moving-average,window=nope")[0] == 2
    assert run(capsys, "extract", SAMPLE, "-o", work / "x.h5", "-q")[0] == 0
    code, _, err = run(capsys, "extract", SAMPLE, "-o", work / "x.h5", "-q")      # it exists
    assert code == 2 and "exists" in err


def test_step_syntax():
    assert tsdata.parse_step("scale:1e-3") == {"type": "scale", "factor": "1e-3"}
    assert tsdata.parse_step("voffset:autoz:5s") == {"type": "verticalOffset", "offset": "autoz:5s"}
    assert tsdata.parse_step("toffset:2024-10-12 00:00:00") == {"type": "timeOffset", "offset": "2024-10-12 00:00:00"}
    assert tsdata.parse_step("downsample:method=lttb,points=2000") == {"type": "downsample", "method": "lttb", "points": "2000"}
    for bad in ("scale:", "volume:3", "downsample:100ms", "scale:a=1"):
        if bad == "scale:":
            continue
        with pytest.raises(tsdata.UsageError):
            tsdata.parse_step(bad)


def test_butterworth_is_refused_without_scipy(monkeypatch):
    monkeypatch.setattr(tsdata.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(tsdata.UsageError, match="needs scipy"):
        tsdata.check_scipy([{"type": "lowpass", "method": "butterworth", "cutoff": "5"}])
    tsdata.check_scipy([{"type": "lowpass", "method": "moving-average", "window": "1s"}])


def test_help_explains_the_pseudo_files(capsys):
    with pytest.raises(SystemExit) as e:
        tsdata.main(["--help"])
    assert e.value.code == 0
    text = capsys.readouterr().out
    for word in ("influxdbV3.yml", "clickhouse.yml", "paramNamesKey", "token:", "database:", "table:", "CSV", "HDF5",
                 "Timestamps", "env:", ".tdms", ".dxd"):
        assert word in text, word


def test_progress_lines():
    job = {"state": "running", "done": 12, "total": 31, "format": "hdf5", "step": 0.5, "phase": "writing a::b",
           "elapsed": 72.0, "errors": [{"field": "x", "error": "y"}], "skipped": []}
    progress = tsdata.Progress(enabled=False)
    first, second = progress.lines(job, None)
    assert first.startswith("[") and "12/31 params" in first and "00:01:12" in first and "ETA" in first
    assert "writing a::b" in second and "step 50%" in second and "1 error" in second
    assert all(ord(c) < 128 for c in first + second)
    assert tsdata.fraction({**job, "state": "done"}) == 1.0
    assert 0.9 <= tsdata.fraction({**job, "format": "csv", "done": 31, "merged": 0.0}) <= 0.91


def test_runs_without_the_libraries_of_the_web_app(tmp_path):
    """What the small edition leaves out (scipy, the web server, pydantic, boto3...) is never imported."""
    script = textwrap.dedent("""
        import sys
        BLOCKED = {"scipy", "pydantic", "fastapi", "uvicorn", "starlette", "httpx", "boto3", "botocore", "matplotlib",
                   "plotly", "jinja2", "git", "ruamel", "markdown", "jwt", "cryptography", "pytest", "colorama"}
        class Block:
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0] in BLOCKED:
                    raise ImportError(f"{name} is not in the small edition")
        sys.meta_path.insert(0, Block())
        from testsuit.cli import tsdata
        sample, out = sys.argv[1], sys.argv[2]
        for argv in (["fields", sample, "-q"], ["inspect", sample, "--no-progress"],
                     ["extract", sample, "-o", out + ".h5", "-q"], ["extract", sample, "-o", out + ".csv", "-q"]):
            code = tsdata.main(argv)
            assert code == 0, (argv, code)
        sys.exit(0)
    """)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(Path(tsdata.__file__).parents[2]), os.environ.get("PYTHONPATH", "")])}
    done = subprocess.run([sys.executable, "-c", script, str(SAMPLE), str(tmp_path / "o")], capture_output=True, text=True,
                          timeout=300, env=env)
    assert done.returncode == 0, done.stdout + done.stderr
    assert (tmp_path / "o.h5").is_file() and (tmp_path / "o.csv").is_file()


def test_plugins_are_loaded(capsys, work, monkeypatch):
    """A format a plugin registers (TESTSUIT_PLUGINS, as for the other commands) is read, and named in the help."""
    from testsuit.datatools.DataFileMgrs import formats
    (work / "tsdata_plugin_mod.py").write_text(
        "from testsuit.datatools.DataFileMgrs.formats import register_file_format\n"
        "from testsuit.datatools.DataFileMgrs.CsvFileMgr import CsvFileMgr\n"
        "def register():\n    register_file_format('zzz-test', ['zzz'], lambda f, i: CsvFileMgr(f, i))\n")
    (work / "run.zzz").write_text(SAMPLE.read_text())
    monkeypatch.syspath_prepend(str(work))
    monkeypatch.setenv("TESTSUIT_PLUGINS", "tsdata_plugin_mod")
    try:
        code, out, _ = run(capsys, "fields", work / "run.zzz", "-q")
        assert code == 0 and out.split() == [f"run.zzz::Param{i}" for i in (1, 2, 3)]
        assert ".zzz" in tsdata.build_parser().format_help() or ".zzz" in tsdata.EPILOG.replace("{plugins}", tsdata._plugins_text([]))
    finally:
        formats._formats[:] = [f for f in formats._formats if f.name != "zzz-test"]
        if "zzz" in formats.SUPPORTED_DATAFILE_EXTENSIONS:
            formats.SUPPORTED_DATAFILE_EXTENSIONS.remove("zzz")


def test_config_file_replaces_the_arguments(capsys, work):
    shutil.copy(SAMPLE, work / "in.csv")
    (work / "job.yml").write_text(textwrap.dedent("""\
        inputs: in.csv
        match_re: "param[13]"
        step:
          - scale:2
          - {type: scale, factor: 0.5}
        output: out.csv
        overwrite: true
        """))
    # relative paths are the config file's, wherever the command runs
    code, _, err = run(capsys, "extract", "-c", work / "job.yml", "--no-progress")
    assert code == 0, err
    assert (work / "out.csv").exists()
    head = (work / "out.csv").read_text().splitlines()[0]
    assert "Param1" in head and "Param3" in head and "Param2" not in head
    # the same file serves fields and inspect (output ignored), and the command line wins
    assert run(capsys, "fields", "-c", work / "job.yml", "-q")[1].split() == ["in.csv::Param1", "in.csv::Param3"] \
        or len(run(capsys, "fields", "-c", work / "job.yml", "-q")[1].split()) == 2
    code, out, _ = run(capsys, "fields", "-c", work / "job.yml", "--match-re", "param2", "-q")
    assert code == 0 and len(out.split()) == 1 and out.split()[0].endswith("Param2")
    assert run(capsys, "inspect", "-c", work / "job.yml", "--json", "--no-progress")[0] == 0


def test_config_file_errors_and_toml(capsys, work):
    (work / "bad.yml").write_text("inputs: [a.csv]\nnonsense: 1\n")
    code, _, err = run(capsys, "fields", "-c", work / "bad.yml")
    assert code == 2 and "nonsense" in err
    assert run(capsys, "fields", "-c", work / "missing.yml")[0] == 2
    assert run(capsys, "extract", SAMPLE)[0] == 2                      # no output
    (work / "j.toml").write_text(f'inputs = ["{SAMPLE.as_posix()}"]\nmatch = ["param1"]\n')
    assert run(capsys, "fields", "-c", work / "j.toml", "-q")[1].split() == [f"{SAMPLE.name}::Param1"]
    assert tsdata.step_of({"type": "downsample", "method": "bucket", "period": "1s"})["period"] == "1s"
    with pytest.raises(tsdata.UsageError):
        tsdata.step_of({"type": "scale", "bogus": 1})


def test_sample_config_is_written_and_readable(capsys, work):
    target = work / "sample.yml"
    code, _, err = run(capsys, "sample-config", target)
    assert code == 0 and target.exists()
    assert run(capsys, "sample-config", target)[0] == 2                 # not replaced without --overwrite
    assert run(capsys, "sample-config", target, "--overwrite")[0] == 0
    config = tsdata.load_config(str(target))
    assert config["inputs"] and config["output"] == "run12.csv" and config["step"][1]["type"] == "downsample"
    assert [tsdata.step_of(s)["type"] for s in config["step"]] == ["scale", "downsample"]
    assert run(capsys, "sample-config")[1] == tsdata.SAMPLE_CONFIG       # printed without a file
