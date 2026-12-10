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

"""Requirements coverage (testsuit.reqs, sequencer SPEC section 5.4): sources, YAML backend, links, snapshot at
generation, coverage of runs and campaigns, matrices."""
import copy
import json
import zipfile
from pathlib import Path

import pytest
import yaml

from sequencer_t import COUNT_CRITERIA, PIPELINE, TO_CSV, Bench, run_one, write  # noqa: F401  (fixtures below)
from testsuit.datatools.datapack import datapack_tools
from testsuit.datatools.datapack.baseline import nonconform_reasons
from testsuit.datatools.datapack.datapack_tools import DatapackError, datapack, read_baseline
from testsuit.reqs import ReqBackend, Requirement, register_req_backend, unregister_req_backend
from testsuit.reqs.backend import ReqError, list_requirements
from testsuit.reqs.coverage import coverage, rollup
from testsuit.reqs.model import Ref, split_ref
from testsuit.reqs.render import as_csv, as_html, text
from testsuit.reqs.sources import Sources

REQS = {
    "nodes": {"SYS": "System", "SYS/COUNT": "Counting"},
    "requirements": {
        "REQ-1": {"path": "SYS/COUNT", "title": "Counts", "description": "The device counts."},
        "REQ-2": {"path": "SYS/COUNT", "title": "Counts enough", "description": "It reaches min_count.", "version": 2},
        "REQ-3": {"path": "SYS/COUNT/FAST", "title": "Counts fast", "description": "Not tested yet."},
        "REQ-4": {"path": "SYS", "title": "Old one", "status": "rejected"},
        "REQ-5": {"path": "OTHER", "title": "Elsewhere"},
    },
}


@pytest.fixture
def no_git(monkeypatch):
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})


def test_refs():
    assert split_ref("REQ-1", ["reqs", "jama"], "reqs") == Ref("reqs", "REQ-1")
    assert split_ref("jama:SYS-4@3", ["reqs", "jama"], "reqs") == Ref("jama", "SYS-4", "3")
    assert split_ref("urn:x:1", ["reqs"], "reqs") == Ref("reqs", "urn:x:1")      # not a source: part of the id
    with pytest.raises(ValueError):
        split_ref("a b", ["reqs"], "reqs")


def test_yaml_backend_and_sources(tmp_path, monkeypatch):
    write(tmp_path / "requirements.yml", yaml.safe_dump(REQS))
    sources = Sources(tmp_path / "requirements.yml")             # the sources file is itself the 'reqs' source
    assert sources.names == ["reqs"] and sources.default == "reqs"
    [other, sys_node] = sources.tree()
    assert (sys_node.id, sys_node.label, [c.id for c in sys_node.children]) == ("SYS", "System", ["COUNT"])
    assert [c.id for c in sys_node.children[0].children] == ["FAST"]
    assert sorted(sources.list("SYS/COUNT")) == ["REQ-1", "REQ-2"]
    assert sorted(sources.list("SYS/COUNT", children=True)) == ["REQ-1", "REQ-2", "REQ-3"]
    assert sorted(sources.list("", children=True)) == ["REQ-1", "REQ-2", "REQ-3", "REQ-4", "REQ-5"]
    found = sources.get([Ref("reqs", "REQ-2"), Ref("reqs", "NOPE")])
    assert found[Ref("reqs", "REQ-2")].version == "2" and found[Ref("reqs", "NOPE")] is None
    assert len(found[Ref("reqs", "REQ-2")].version) and sources.get([Ref("reqs", "REQ-1")])[Ref("reqs", "REQ-1")].version
    assert "label" not in sources.specs["reqs"]
    write(tmp_path / "requirements.yml", yaml.safe_dump({**REQS, "label": "Counter requirements"}))    # its label
    assert Sources(tmp_path / "requirements.yml").specs["reqs"]["label"] == "Counter requirements"
    write(tmp_path / "requirements.yml", yaml.safe_dump(REQS))

    # several sources: credentials from the environment only
    write(tmp_path / "multi.yml", yaml.safe_dump({"sources": {
        "local": {"backend": "yaml", "options": {"file": "requirements.yml", "url": "https://wiki/{id}"}},
        "remote": {"backend": "fake", "credentials": {"token": "env:FAKE_TOKEN"}}}}))
    seen = {}

    class Fake(ReqBackend):
        def __init__(self, options, credentials, base_dir):
            super().__init__(options, credentials, base_dir)
            seen["credentials"] = credentials

        def tree(self):
            return []

        def list(self, path="", children=False):
            return [Requirement("R1", path="A"), Requirement("R2", path="A/B")]

        def get(self, ids):
            return {i: Requirement(i, version="7") if i.startswith("R") else None for i in ids}

    register_req_backend("fake", Fake)
    try:
        multi = Sources(tmp_path / "multi.yml")
        assert multi.get([Ref("local", "REQ-1")])[Ref("local", "REQ-1")].url == "https://wiki/REQ-1"
        with pytest.raises(ReqError, match="FAKE_TOKEN"):
            multi.backend("remote")
        monkeypatch.setenv("FAKE_TOKEN", "s3cret")
        assert multi.get([Ref("remote", "R9")])[Ref("remote", "R9")].version == "7"
        assert seen["credentials"] == {"token": "s3cret"}
        # no children query: emulated through the tree
        assert [r.id for r in list_requirements(multi.backend("remote"), "A", True)] == ["R1", "R2"]
        write(tmp_path / "bad.yml", yaml.safe_dump({"sources": {"r": {"backend": "fake", "credentials": {"token": "abc"}}}}))
        with pytest.raises(ReqError, match="environment"):
            Sources(tmp_path / "bad.yml").backend("r")
    finally:
        unregister_req_backend("fake")


def test_plain_text_of_html():
    from testsuit.reqs.render import plain_text
    assert plain_text("<p>The device <b>counts</b> &amp; stops.</p><p>Then</p>") == "The device counts & stops.\nThen"
    assert plain_text("a<br/>b") == "a\nb"
    assert plain_text("x<y and y>z, a < b") == "x<y and y>z, a < b"          # not HTML: as written
    assert plain_text("**Markdown** &amp;") == "**Markdown** &amp;"


def test_rollup():
    assert rollup(["passed", "passed"]) == "passed"
    assert rollup(["passed", "failed", "error"]) == "failed"
    assert rollup(["passed", "error"]) == "error"
    assert rollup(["passed", "skipped"]) == "partial"
    assert rollup(["passed", "not run"]) == "partial"
    assert rollup(["skipped", "not run"]) == "skipped"
    assert rollup(["not run"]) == "not run"


CRITERIA = COUNT_CRITERIA.replace("  type: assert_compare\n", "  type: assert_compare\n  reqs: [REQ-2]\n") + \
    "plotted:\n  type: assert\n  reqs: REQ-1\n  expression: 'True'\n"


def _bench(bench: Bench, name: str, testdef_reqs, skip=False, **values) -> Path:
    """The exploit bench, its testdef and checks linked to requirements; skip: the exploit step does not run."""
    write(bench.dp / "requirements.yml", yaml.safe_dump(REQS))
    write(bench.dp / "testdef" / name / "criteria" / "count" / "count.mexploit.yml", CRITERIA)
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][1] = {"id": "exploit", "needs": ["test_run"], "steps": [
        {"id": "to_csv", "python": {"code": TO_CSV}},
        {"id": "criteria", "needs": ["to_csv"], **({"if": "false"} if skip else {}),
         "exploit": {"criteria": ["criteria/count"], "data": ["test_run:dut/output/*.csv"]}}]}
    testdef = {"id": name, "name": name, "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
               "dictionaries": ["values.yml"], "reqs": testdef_reqs, "pipeline": pipeline}
    folder = bench.dp / "testdef" / name
    write(folder / "values.yml", yaml.safe_dump(values))
    write(folder / "testdef.yml", yaml.safe_dump(testdef))
    return folder / "testdef.yml"


@pytest.fixture
def bench(tmp_path, no_git):
    return Bench(tmp_path)


def _member(zip_path, rel):
    with zipfile.ZipFile(zip_path) as z:
        root = z.namelist()[0].split("/")[0]
        return yaml.safe_load(z.read(f"{root}/{rel}"))


def test_snapshot_and_coverage_of_runs(bench, tmp_path):
    ok = datapack(_bench(bench, "ok", ["REQ-1@1"], min_count=3), nocheck=True, output_dir=tmp_path / "zips")
    snap = _member(ok, "definition/requirements.yml")
    assert snap["testdef"] == ["REQ-1"] and sorted(snap["requirements"]) == ["REQ-1", "REQ-2"]
    assert snap["checks"] == [
        {"step": "criteria", "criteria": "criteria/count", "scenario": "count", "file": "count.mexploit.yml",
         "check": "counted_enough", "reqs": ["REQ-2"]},
        {"step": "criteria", "criteria": "criteria/count", "scenario": "count", "file": "count.mexploit.yml",
         "check": "plotted", "reqs": ["REQ-1"]}]
    # pinned to a version that is not the current one: a warning, recorded
    assert snap["requirements"]["REQ-1"]["pinned"] == "1" and snap["requirements"]["REQ-1"]["changed"]
    assert any("changed since version 1" in w for w in snap["warnings"])
    assert read_baseline(ok)["requirements"]["linked"] == 2
    assert any(s["role"] == "requirements" for s in read_baseline(ok)["sources"])

    # linked, not run
    cov = coverage([ok])
    assert cov.status("REQ-1") == "not run"

    run_ok = run_one(bench, ok)
    bad = datapack(_bench(bench, "bad", [], min_count=100000), nocheck=True, output_dir=tmp_path / "zips")
    run_bad = run_one(bench, bad)
    skipped = datapack(_bench(bench, "skip", [], skip=True, min_count=3), nocheck=True, output_dir=tmp_path / "zips")
    run_skip = run_one(bench, skipped)

    cov = coverage([Path(run_ok["results"])])
    assert [t.verdict for t in cov.tests] == ["succeeded"]
    assert (cov.status("REQ-1"), cov.status("REQ-2")) == ("passed", "passed")

    # a campaign: the requirements rolled up over its runs; the uncovered ones under a path
    cov = coverage([Path(run_ok["results"]), Path(run_bad["results"]), Path(run_skip["results"])],
                   sources_file=bench.dp / "requirements.yml", paths=["SYS/COUNT"], children=True)
    assert cov.status("REQ-2") == "failed"                         # bad's check not met
    assert cov.status("REQ-1") == "partial"                        # passed in ok and bad, skipped in skip
    [_, t_bad, t_skip] = cov.tests
    assert (t_bad.status("REQ-2"), t_bad.status("REQ-1"), t_skip.status("REQ-2")) == ("failed", "passed", "skipped")
    assert cov.uncovered() == ["REQ-3"]
    assert cov.by_path()["SYS/COUNT"] == {"failed": 1, "partial": 1, "uncovered": 1}
    cov2 = coverage([Path(run_ok["results"]), Path(run_skip["results"])])
    assert cov2.status("REQ-2") == "partial"
    assert cov.stale("REQ-1", cov.tests[0]) is False                # the snapshot holds the current version

    out = text(cov)
    assert "Requirements × tests" in out and "Tests × requirements" in out and "Uncovered requirements (1 of 3)" in out
    page = as_html(cov, sequencer="http://tsq:8640/")
    assert "Requirements × tests" in page and "Tests × requirements" in page
    assert f'href="http://tsq:8640/#/runs/{run_ok["id"]}"' in page and "exploit report" in page
    assert as_csv(cov).splitlines()[0].startswith("requirement,path,title,coverage,")
    assert as_csv(cov).splitlines()[0].endswith(",covered by")
    # each requirement lists the tests that cover it (Covered by), with their status for it and their runs
    assert [r["covered_by"] for r in cov.as_dict()["requirements"] if r["key"] == "REQ-2"] == [[t.key for t in cov.tests]]
    assert "<th>Covered by</th>" in page and "covered by: " in out
    assert "Coverage (latest runs)" in as_html(cov, latest=True) and "Coverage (latest runs)" not in page
    assert "criteria: criteria/count/count.mexploit.yml::counted_enough,REQ-2,failed" in as_csv(cov, "tests")

    # the requirement changed since the run: flagged
    reqs = copy.deepcopy(REQS)
    reqs["requirements"]["REQ-2"]["version"] = 3
    write(bench.dp / "requirements.yml", yaml.safe_dump(reqs))
    cov = coverage([Path(run_ok["results"])], sources_file=bench.dp / "requirements.yml")
    assert cov.stale("REQ-2", cov.tests[0]) and "changed since" in as_html(cov)


def test_testdef_coverage_and_cli(bench, tmp_path, capsys):
    from testsuit.cli import reqs as cli
    testdef = _bench(bench, "td", ["REQ-5"], min_count=3)
    cov = coverage([testdef])
    assert sorted(cov.linked()) == ["REQ-1", "REQ-2", "REQ-5"] and cov.status("REQ-5") == "not run"
    assert cli.main(["--sources", str(bench.dp / "requirements.yml"), "uncovered", str(testdef), "--paths", "SYS",
                     "-r"]) == 1
    assert capsys.readouterr().out.split()[0] == "REQ-3"            # not REQ-4: rejected
    out = tmp_path / "m.html"
    assert cli.main(["matrix", str(testdef), "--format", "html", "-o", str(out)]) == 0
    assert "REQ-5" in out.read_text()
    assert cli.main(["--sources", str(bench.dp / "requirements.yml"), "show", "REQ-1", "NOPE"]) == 1
    assert "REQ-1:" in capsys.readouterr().out


def test_dangling_links(bench, tmp_path, monkeypatch):
    testdef = _bench(bench, "dangling", ["REQ-4", "REQ-404"], min_count=3)
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": "v1", "clean": True})
    with pytest.raises(DatapackError, match="REQ-4' is rejected.*REQ-404' is unknown.*--nocheck"):
        datapack(testdef, output_dir=tmp_path / "zips")
    zip_path = datapack(testdef, nocheck=True, output_dir=tmp_path / "zips")
    baseline = read_baseline(zip_path)
    assert baseline["datapack"]["conform"] is False
    assert any("REQ-404" in r for r in nonconform_reasons(baseline))
    # no sources file
    (bench.dp / "requirements.yml").unlink()
    with pytest.raises(DatapackError, match="no requirements.yml"):
        datapack(testdef, output_dir=tmp_path / "zips")


def test_check_reqs_field_is_known():
    from testsuit.exploit.mexploit import criteria
    from testsuit.exploit.mexploit.spec import check_entry
    entry = {"type": "assert", "expression": "True", "reqs": ["REQ-1"]}
    assert check_entry(criteria.crit_assert, entry) == []


def test_editor_problems(tmp_path):
    """Unknown, deleted or rejected requirements: errors of the test definition (the generation would fail), with
    the check that lists them; a pinned version that changed: a warning."""
    from editor_t import Repos
    repos = Repos(tmp_path)
    editor = repos.editor
    session = editor.open("workspace0")
    editor.write(session, "requirements.yml", content=yaml.safe_dump(REQS))
    editor.write(session, "testdef/count/criteria/count/count.mexploit.yml",
                 content="ok:\n  type: assert\n  reqs: [REQ-404]\n  expression: 1 == 1\n")
    testdef = {"id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
               "reqs": ["REQ-4", "REQ-2@1"],
               "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
                   {"id": "start", "slot": "dut", "do": "start"},
                   {"id": "check", "needs": ["start"], "exploit": {"criteria": ["criteria/count"],
                                                                   "data": ["run:dut/output/*.csv"]}}]}]}}
    problems = editor.write(session, "testdef/count/testdef.yml", data=testdef)["problems"]
    found = {(p["severity"], p["message"]) for p in problems if p["message"].startswith("requirements:")}
    assert found == {
        ("error", "requirements: requirement 'REQ-4' is rejected"),
        ("error", "requirements: requirement 'REQ-404' is unknown to source 'reqs' "
                  "(listed by check 'ok' of criteria/count/count/count.mexploit.yml)"),
        ("warning", "requirements: requirement 'REQ-2' changed since version 1 (now 2)")}
    [line] = [p["line"] for p in problems if "REQ-4' is rejected" in p["message"]]
    assert "REQ-4" in editor.path(session, "testdef/count/testdef.yml").read_text().splitlines()[line - 1]


def test_sequencer_and_campaign_report(bench, tmp_path):
    """tsqd: the coverage of a run (its steps as they are), and the requirements section of the campaign report."""
    import asyncio
    from testsuit.sequencer.api import create_app
    from testsuit.sequencer.campaigns import report_html
    from testsuit.reqs.coverage import coverage_of_runs
    zip_path = datapack(_bench(bench, "api", ["REQ-1"], min_count=3), nocheck=True, output_dir=tmp_path / "zips")
    run = run_one(bench, zip_path)

    async def main():
        seq = bench.sequencer()
        routes = {r.path: r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint")}
        try:
            data = await routes["/runs/{run_id}/requirements"](run["id"])
            page = (await routes["/runs/{run_id}/requirements/report"](run["id"])).body.decode()
            report = seq.run_report_html(run["id"])
        finally:
            await seq.close()
        return data, page, report
    data, page, report = asyncio.run(main())
    # the run's report: both matrices, the tests covering each requirement
    assert all(h in report for h in ("Requirements × tests", "Tests × requirements", "Coverage by path", "Covered by"))
    assert data["linked"] and {r["key"]: r["coverage"] for r in data["requirements"]} == {"REQ-1": "passed", "REQ-2": "passed"}
    [test] = data["tests"]
    assert test["run"] == run["id"] and test["reports"]["criteria"].endswith("exploit_synthesis.html")
    assert test["ended"] and data["requirements"][0]["covered_by"] == [test["key"]]
    assert "Tests × requirements" in page and f'href="../../../#/runs/{run["id"]}"' in page
    view = {"id": "c1", "campaign": "camp", "runs": [], "counts": {}}
    html_page = report_html(view, base="../", requirements=coverage_of_runs([{**run, "dir": None}]))
    assert "<h2>Requirements</h2>" in html_page and "../campaigns/c1/requirements/report" in html_page
    assert "<h2>Requirements</h2>" not in report_html(view, base="../")


def test_editor_requirements_page(tmp_path):
    from editor_t import Repos
    repos = Repos(tmp_path)
    editor = repos.editor
    session = editor.open("workspace0")
    assert editor.requirements(session)["sources_file"] is None
    editor.write(session, "requirements.yml", content=yaml.safe_dump(REQS))
    testdef = {"id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
               "reqs": ["REQ-1"], "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
                   {"id": "start", "slot": "dut", "do": "start"}]}]}}
    editor.write(session, "testdef/count/testdef.yml", data=testdef)
    assert editor.kind(session, "requirements.yml") == "requirements"
    data = editor.requirements(session)
    assert data["sources_file"] == "requirements.yml" and [n["id"] for n in data["tree"]] == ["OTHER", "SYS"]
    rows = {r["key"]: r["coverage"] for r in data["coverage"]["requirements"]}
    assert rows == {"REQ-1": "not run", "REQ-2": "uncovered", "REQ-3": "uncovered", "REQ-5": "uncovered"}
    assert data["coverage"]["tests"][0]["origin"] == "testdef/count/testdef.yml"
    assert data["edit"] == {"file": "requirements.yml", "source": None}       # a yaml source: its requirements file
    # a source of another backend: the sources file, at that source, even when the source does not read
    editor.write(session, "reqs/system.yml", content=yaml.safe_dump(REQS))
    editor.write(session, "requirements.yml", content=yaml.safe_dump({"sources": {
        "reqs": {"backend": "yaml", "options": {"file": "reqs/system.yml"}},
        "alm": {"backend": "rest", "options": {"base": "http://127.0.0.1:9", "list": {"url": "x"}}}}}, sort_keys=False))
    assert editor.requirements(session)["edit"] == {"file": "requirements.yml", "source": None}   # every source: the sources file
    assert editor.requirements(session, "reqs")["edit"] == {"file": "reqs/system.yml", "source": None}
    data = editor.requirements(session, "alm")
    assert data["edit"] == {"file": "requirements.yml", "source": "alm"} and data["error"] and data["sources"] == ["reqs", "alm"]
    editor.write(session, "requirements.yml", content=yaml.safe_dump(REQS))
    # the overview of the test definition (Datapacks) lists the requirements it covers
    covered = editor.synthesis(session, "testdef/count/testdef.yml", versions=False, run_checks=False)["requirements"]
    assert [(i["key"], i["title"], i["by"], i["found"]) for i in covered["items"]] == [
        ("REQ-1", REQS["requirements"]["REQ-1"]["title"], ["run verdict"], True)] and not covered["problems"]

    # the quick search of the test definition form: active requirements of every source, by reference
    found = editor.requirements_search(session, "testdef/count/testdef.yml")
    assert found["sources_file"] == "requirements.yml" and found["default"] == "reqs" and not found["errors"]
    assert {i["key"] for i in found["items"]} == {"REQ-1", "REQ-2", "REQ-3", "REQ-5"}         # REQ-4: rejected
    assert next(i for i in found["items"] if i["key"] == "REQ-1")["path"] == "SYS/COUNT"


def test_editor_requirements_form(tmp_path, monkeypatch):
    """The Editor's requirements form: its schema (backends of the plugins), the file kinds, the problems of a file."""
    from editor_t import Repos

    from testsuit.reqs.backend import describe_req_backends
    from testsuit.sequencer.editor_schemas import schemas
    monkeypatch.delenv("REQ_T_TOKEN", raising=False)
    repos = Repos(tmp_path)
    editor = repos.editor
    session = editor.open("workspace0")
    yaml_backend = next(b for b in describe_req_backends() if b["name"] == "yaml")
    assert set(yaml_backend["options"]) == {"file", "url"} and "versions" in yaml_backend["capabilities"]
    ctx = editor.context(session)
    assert any(b["name"] == "yaml" for b in ctx["req_backends"])
    backend = schemas(ctx)["requirements"]["properties"]["sources"]["additionalProperties"]["properties"]["backend"]
    assert "yaml" in backend["enum"]

    # a sources file, and the requirements file its yaml source reads
    editor.write(session, "reqs/sys.yml", content=yaml.safe_dump(REQS))
    sources = {"default": "reqs", "sources": {
        "reqs": {"backend": "yaml", "options": {"file": "reqs/sys.yml"}},
        "jama": {"backend": "jama", "options": {"url": "https://jama"}},
        "wiki": {"backend": "yaml", "options": {"file": "reqs/sys.yml"}, "credentials": {"token": "env:REQ_T_TOKEN"}}}}
    editor.write(session, "requirements.yml", content=yaml.safe_dump(sources, sort_keys=False))
    assert editor.kind(session, "requirements.yml") == "requirements"
    assert editor.kind(session, "reqs/sys.yml") == "requirements"
    assert sorted(editor.scan_workspace(session.folder, session.folder)["requirements"]) == ["reqs/sys.yml",
                                                                                            "requirements.yml"]
    problems = editor.check_file(session, "requirements.yml")
    by = {(p["severity"], p["line"]) for p in problems}
    assert any("unknown requirements backend 'jama'" in p["message"] and p["severity"] == "error" for p in problems)
    assert any("REQ_T_TOKEN" in p["message"] and p["severity"] == "warning" for p in problems)
    assert all(line > 1 for _, line in by)
    assert editor.check_file(session, "reqs/sys.yml") == []
    editor.write(session, "reqs/sys.yml", content="requirements:\n  REQ-1: {path: SYS, title: x, colour: red}\n")
    assert editor.kind(session, "reqs/sys.yml") == "requirements"
    assert "unknown field(s) colour" in editor.check_file(session, "reqs/sys.yml")[0]["message"]


REQIF = """<?xml version="1.0" encoding="UTF-8"?>
<REQ-IF xmlns="http://www.omg.org/spec/ReqIF/20110401/reqif.xsd" xmlns:xhtml="http://www.w3.org/1999/xhtml">
  <THE-HEADER><REQ-IF-HEADER IDENTIFIER="h1"><TITLE>Train system</TITLE></REQ-IF-HEADER></THE-HEADER>
  <CORE-CONTENT><REQ-IF-CONTENT>
    <DATATYPES>
      <DATATYPE-DEFINITION-STRING IDENTIFIER="dt-str" LONG-NAME="String" MAX-LENGTH="1000"/>
      <DATATYPE-DEFINITION-XHTML IDENTIFIER="dt-xhtml" LONG-NAME="XHTML"/>
      <DATATYPE-DEFINITION-ENUMERATION IDENTIFIER="dt-status" LONG-NAME="Status">
        <SPECIFIED-VALUES>
          <ENUM-VALUE IDENTIFIER="st-ok" LONG-NAME="approved"/><ENUM-VALUE IDENTIFIER="st-no" LONG-NAME="rejected"/>
        </SPECIFIED-VALUES>
      </DATATYPE-DEFINITION-ENUMERATION>
    </DATATYPES>
    <SPEC-TYPES>
      <SPEC-OBJECT-TYPE IDENTIFIER="t-head" LONG-NAME="Heading">
        <SPEC-ATTRIBUTES><ATTRIBUTE-DEFINITION-STRING IDENTIFIER="a-chap" LONG-NAME="ReqIF.ChapterName">
          <TYPE><DATATYPE-DEFINITION-STRING-REF>dt-str</DATATYPE-DEFINITION-STRING-REF></TYPE>
        </ATTRIBUTE-DEFINITION-STRING></SPEC-ATTRIBUTES>
      </SPEC-OBJECT-TYPE>
      <SPEC-OBJECT-TYPE IDENTIFIER="t-req" LONG-NAME="Requirement">
        <SPEC-ATTRIBUTES>
          <ATTRIBUTE-DEFINITION-STRING IDENTIFIER="a-id" LONG-NAME="ReqIF.ForeignID"><TYPE><DATATYPE-DEFINITION-STRING-REF>dt-str</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>
          <ATTRIBUTE-DEFINITION-STRING IDENTIFIER="a-name" LONG-NAME="ReqIF.Name"><TYPE><DATATYPE-DEFINITION-STRING-REF>dt-str</DATATYPE-DEFINITION-STRING-REF></TYPE></ATTRIBUTE-DEFINITION-STRING>
          <ATTRIBUTE-DEFINITION-XHTML IDENTIFIER="a-text" LONG-NAME="ReqIF.Text"><TYPE><DATATYPE-DEFINITION-XHTML-REF>dt-xhtml</DATATYPE-DEFINITION-XHTML-REF></TYPE></ATTRIBUTE-DEFINITION-XHTML>
          <ATTRIBUTE-DEFINITION-ENUMERATION IDENTIFIER="a-status" LONG-NAME="Status" MULTI-VALUED="false"><TYPE><DATATYPE-DEFINITION-ENUMERATION-REF>dt-status</DATATYPE-DEFINITION-ENUMERATION-REF></TYPE></ATTRIBUTE-DEFINITION-ENUMERATION>
        </SPEC-ATTRIBUTES>
      </SPEC-OBJECT-TYPE>
      <SPECIFICATION-TYPE IDENTIFIER="t-spec" LONG-NAME="Specification"/>
    </SPEC-TYPES>
    <SPEC-OBJECTS>
      <SPEC-OBJECT IDENTIFIER="o-brake" LAST-CHANGE="2026-01-01T00:00:00Z"><TYPE><SPEC-OBJECT-TYPE-REF>t-head</SPEC-OBJECT-TYPE-REF></TYPE>
        <VALUES><ATTRIBUTE-VALUE-STRING THE-VALUE="Braking / stopping"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-chap</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING></VALUES>
      </SPEC-OBJECT>
      <SPEC-OBJECT IDENTIFIER="o-12" LAST-CHANGE="2026-02-01T00:00:00Z"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE>
        <VALUES>
          <ATTRIBUTE-VALUE-STRING THE-VALUE="SYS-12"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-id</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
          <ATTRIBUTE-VALUE-STRING THE-VALUE="Stopping distance"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-name</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
          <ATTRIBUTE-VALUE-XHTML><DEFINITION><ATTRIBUTE-DEFINITION-XHTML-REF>a-text</ATTRIBUTE-DEFINITION-XHTML-REF></DEFINITION>
            <THE-VALUE><xhtml:div><xhtml:p>The train stops within <xhtml:b>30 m</xhtml:b>.</xhtml:p><xhtml:ul><xhtml:li>dry rail</xhtml:li><xhtml:li>10 m/s</xhtml:li></xhtml:ul></xhtml:div></THE-VALUE>
          </ATTRIBUTE-VALUE-XHTML>
          <ATTRIBUTE-VALUE-ENUMERATION><DEFINITION><ATTRIBUTE-DEFINITION-ENUMERATION-REF>a-status</ATTRIBUTE-DEFINITION-ENUMERATION-REF></DEFINITION><VALUES><ENUM-VALUE-REF>st-ok</ENUM-VALUE-REF></VALUES></ATTRIBUTE-VALUE-ENUMERATION>
        </VALUES>
      </SPEC-OBJECT>
      <SPEC-OBJECT IDENTIFIER="o-13" LAST-CHANGE="2026-02-02T00:00:00Z"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE>
        <VALUES>
          <ATTRIBUTE-VALUE-STRING THE-VALUE="SYS-13"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-id</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
          <ATTRIBUTE-VALUE-ENUMERATION><DEFINITION><ATTRIBUTE-DEFINITION-ENUMERATION-REF>a-status</ATTRIBUTE-DEFINITION-ENUMERATION-REF></DEFINITION><VALUES><ENUM-VALUE-REF>st-no</ENUM-VALUE-REF></VALUES></ATTRIBUTE-VALUE-ENUMERATION>
        </VALUES>
      </SPEC-OBJECT>
      <SPEC-OBJECT IDENTIFIER="o-14" LAST-CHANGE="2026-02-03T00:00:00Z"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE>
        <VALUES>
          <ATTRIBUTE-VALUE-STRING THE-VALUE="SYS-14"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-id</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
          <ATTRIBUTE-VALUE-STRING THE-VALUE="Brake light"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-name</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
        </VALUES>
      </SPEC-OBJECT>
      <SPEC-OBJECT IDENTIFIER="o-intro" LAST-CHANGE="2026-01-01T00:00:00Z"><TYPE><SPEC-OBJECT-TYPE-REF>t-req</SPEC-OBJECT-TYPE-REF></TYPE>
        <VALUES>
          <ATTRIBUTE-VALUE-STRING THE-VALUE="SYS-1"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-id</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
          <ATTRIBUTE-VALUE-STRING THE-VALUE="Scope"><DEFINITION><ATTRIBUTE-DEFINITION-STRING-REF>a-name</ATTRIBUTE-DEFINITION-STRING-REF></DEFINITION></ATTRIBUTE-VALUE-STRING>
        </VALUES>
      </SPEC-OBJECT>
    </SPEC-OBJECTS>
    <SPECIFICATIONS>
      <SPECIFICATION IDENTIFIER="s-sys" LONG-NAME="System"><TYPE><SPECIFICATION-TYPE-REF>t-spec</SPECIFICATION-TYPE-REF></TYPE>
        <CHILDREN>
          <SPEC-HIERARCHY IDENTIFIER="h-intro"><OBJECT><SPEC-OBJECT-REF>o-intro</SPEC-OBJECT-REF></OBJECT></SPEC-HIERARCHY>
          <SPEC-HIERARCHY IDENTIFIER="h-brake"><OBJECT><SPEC-OBJECT-REF>o-brake</SPEC-OBJECT-REF></OBJECT>
            <CHILDREN>
              <SPEC-HIERARCHY IDENTIFIER="h-12"><OBJECT><SPEC-OBJECT-REF>o-12</SPEC-OBJECT-REF></OBJECT>
                <CHILDREN><SPEC-HIERARCHY IDENTIFIER="h-14"><OBJECT><SPEC-OBJECT-REF>o-14</SPEC-OBJECT-REF></OBJECT></SPEC-HIERARCHY></CHILDREN>
              </SPEC-HIERARCHY>
              <SPEC-HIERARCHY IDENTIFIER="h-13"><OBJECT><SPEC-OBJECT-REF>o-13</SPEC-OBJECT-REF></OBJECT></SPEC-HIERARCHY>
            </CHILDREN>
          </SPEC-HIERARCHY>
        </CHILDREN>
      </SPECIFICATION>
    </SPECIFICATIONS>
  </REQ-IF-CONTENT></CORE-CONTENT>
</REQ-IF>
"""


def test_reqif_backend(tmp_path):
    """The built-in ReqIF backend: specifications and headings as the tree, attributes guessed or named, XHTML text,
    enumerations, .reqifz archives, versions; through a sources file and its references."""
    from testsuit.reqs.backend import create_req_backend, describe_req_backends
    (tmp_path / "system.reqif").write_text(REQIF, encoding="utf-8")
    b = create_req_backend("reqif", {"file": "system.reqif", "url": "https://doors/{id}?o={identifier}"}, None, tmp_path)
    assert [n.as_dict() for n in b.tree()] == [{"id": "System", "label": "System", "children": [
        {"id": "Braking - stopping", "label": "Braking / stopping", "children": []}]}]
    reqs = {r.id: r for r in b.list("", True)}
    assert set(reqs) == {"SYS-1", "SYS-12", "SYS-13", "SYS-14"}
    r12 = reqs["SYS-12"]
    assert (r12.path, r12.title, r12.status) == ("System/Braking - stopping", "Stopping distance", "approved")
    assert r12.description == "The train stops within **30 m**.\n- dry rail\n- 10 m/s"
    assert r12.url == "https://doors/SYS-12?o=o-12" and len(r12.version) == 8
    assert reqs["SYS-14"].path == r12.path                   # under a requirement: in its node
    assert reqs["SYS-1"].path == "System" and reqs["SYS-13"].inactive
    assert [r.id for r in b.list("System", False)] == ["SYS-1"]
    assert b.get(["SYS-12", "NOPE"])["NOPE"] is None and b.revision()

    # options: another id attribute, the last change as version, one specification
    b2 = create_req_backend("reqif", {"file": "system.reqif", "id_attribute": "ReqIF.Name",
                                      "version_attribute": "LAST-CHANGE", "specifications": ["System"]}, None, tmp_path)
    assert b2.get(["Stopping distance"])["Stopping distance"].version == "2026-02-01T00:00:00Z"
    with pytest.raises(ReqError, match="no specification 'Other'"):
        create_req_backend("reqif", {"file": "system.reqif", "specifications": "Other"}, None, tmp_path)

    # a .reqifz archive, through a sources file: references, versions changed since
    with zipfile.ZipFile(tmp_path / "export.reqifz", "w") as z:
        z.writestr("export/system.reqif", REQIF)
    (tmp_path / "requirements.yml").write_text(yaml.safe_dump(
        {"sources": {"sys": {"backend": "reqif", "options": {"file": "export.reqifz"}}}}), encoding="utf-8")
    sources = Sources(tmp_path / "requirements.yml")
    assert sources.backend("sys").get(["SYS-12"])["SYS-12"].description.startswith("The train stops")
    (tmp_path / "bad.reqif").write_text("<html/>", encoding="utf-8")
    with pytest.raises(ReqError, match="not a ReqIF file"):
        create_req_backend("reqif", {"file": "bad.reqif"}, None, tmp_path)
    reqif = next(d for d in describe_req_backends() if d["name"] == "reqif")
    assert {"file", "id_attribute", "specifications"} <= set(reqif["options"])


ALM = [{"key": f"ALM-{i}", "fields": {"name": f"Item {i}", "text": f"Text {i}", "status": {"name": "approved" if i != 3 else "rejected"}},
        "folder": [{"name": "SYS"}, {"name": "BRAKE" if i < 3 else "SPEED"}], "labels": [{"name": "critical"}] if i == 1 else []}
       for i in range(1, 6)]


@pytest.fixture
def alm_server():
    """A requirements tool with a JSON REST API: bearer token, pages, a cursor, get by ids and by id."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import parse_qs, urlparse
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            calls.append(self.path)
            if self.headers.get("Authorization") != "Bearer s3cret":
                return self.answer(401, {"error": "who are you"})
            if url.path == "/api/items":                       # ?page=N, 2 per page
                page = int(q.get("page", 1))
                return self.answer(200, {"data": ALM[(page - 1) * 2:page * 2]})
            if url.path == "/api/cursor":                      # links.next
                start = int(q.get("from", 0))
                nxt = f"/api/cursor?from={start + 3}" if start + 3 < len(ALM) else None
                return self.answer(200, {"data": ALM[start:start + 3], "links": {"next": nxt}})
            if url.path == "/api/byids":
                ids = q.get("ids", "").split(",")
                return self.answer(200, {"data": [a for a in ALM if a["key"] in ids]})
            if url.path == "/api/systems":                     # the system, by branch (steps)
                if q.get("branch") != "main":
                    return self.answer(404, {"error": "no such branch"})
                return self.answer(200, {"items": [{"name": "Brakes", "id": 7}, {"name": "Speed", "id": 9},
                                                   {"name": "Speed limiter", "id": 10}]})
            if url.path.startswith("/api/sub/"):              # the items of a subsystem
                folder = {"7": "BRAKE", "9": "SPEED"}.get(url.path.split("/")[3])
                return self.answer(200, {"data": [a for a in ALM if a["folder"][1]["name"] == folder]})
            if url.path.startswith("/api/item/"):
                found = [a for a in ALM if a["key"] == url.path.rsplit("/", 1)[1]]
                return self.answer(200, found[0]) if found else self.answer(404, {"error": "no such item"})
            self.answer(404, {})

        def answer(self, status, body):
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", calls
    server.shutdown()


def test_rest_backend(tmp_path, alm_server, monkeypatch):
    """The built-in generic REST backend: authentication, pagination by page or cursor, jq fields, get by ids or id."""
    from testsuit.reqs.backend import create_req_backend
    base, calls = alm_server
    fields = {"id": ".key", "title": ".fields.name", "description": ".fields.text", "status": ".fields.status.name",
              "path": '[.folder[]?.name] | join("/")', "tags": "[.labels[]?.name]"}
    options = {"base": base + "/api", "auth": {"bearer": "token"}, "fields": fields, "url": "https://alm/{id}",
               "list": {"url": "items?page={page}", "items": ".data[]"}}
    b = create_req_backend("rest", options, {"token": "s3cret"}, tmp_path)
    reqs = {r.id: r for r in b.list("", True)}
    assert list(reqs) == [f"ALM-{i}" for i in range(1, 6)] and len(calls) == 4     # 3 pages and an empty one
    r1 = reqs["ALM-1"]
    assert (r1.title, r1.description, r1.path, r1.tags, r1.status, r1.url) == (
        "Item 1", "Text 1", "SYS/BRAKE", ["critical"], "approved", "https://alm/ALM-1")
    assert reqs["ALM-3"].inactive and len(r1.version) == 8
    assert [n.as_dict()["id"] for n in b.tree()] == ["SYS"] and [r.id for r in b.list("SYS/SPEED")] == ["ALM-3", "ALM-4", "ALM-5"]

    # a cursor (next), get by ids then by id (404: unknown)
    cursor = {**options, "list": {"url": "cursor", "items": ".data[]", "next": ".links.next // empty"},
              "get": {"url": "byids?ids={ids}", "items": ".data[]"}}
    calls.clear()
    b = create_req_backend("rest", cursor, {"token": "s3cret"}, tmp_path)
    got = b.get(["ALM-2", "ALM-9"])
    assert got["ALM-2"].title == "Item 2" and got["ALM-9"] is None and calls == ["/api/byids?ids=ALM-2,ALM-9"]
    assert len(b.list("", True)) == 5 and len(calls) == 3
    one = {**options, "get": {"url": "item/{id}", "items": "."}}
    b = create_req_backend("rest", one, {"token": "s3cret"}, tmp_path)
    got = b.get(["ALM-4", "NOPE"])
    assert got["ALM-4"].path == "SYS/SPEED" and got["NOPE"] is None

    # errors: a bad token, a bad jq expression, an unknown credential, an unknown field
    with pytest.raises(ReqError, match="HTTP 401"):
        create_req_backend("rest", options, {"token": "wrong"}, tmp_path).list()
    with pytest.raises(ReqError, match="field 'title': jq expression"):
        create_req_backend("rest", {**options, "fields": {**fields, "title": ".fields[["}}, {"token": "x"}, tmp_path)
    with pytest.raises(ReqError, match=r"field 'title': jq expression 'def f: \.x; \.fields\[\['"):
        create_req_backend("rest", {**options, "fields": {**fields, "title": "def f: .x;\n.fields[["}}, {"token": "x"}, tmp_path)
    # an expression written over several lines, as a form writes it
    multi = {**fields, "path": 'def names:\n  [.folder[]?.name];\nnames | join("/")'}
    b = create_req_backend("rest", {**options, "fields": multi}, {"token": "s3cret"}, tmp_path)
    assert {r.id: r.path for r in b.list("", True)}["ALM-1"] == "SYS/BRAKE"
    with pytest.raises(ReqError, match="credential 'token'"):
        create_req_backend("rest", options, None, tmp_path)
    with pytest.raises(ReqError, match="unknown field"):
        create_req_backend("rest", {**options, "fields": {"colour": ".c"}}, {"token": "x"}, tmp_path)

    # through a sources file and the Editor's Test connection
    from editor_t import Repos
    monkeypatch.setenv("ALM_TOKEN", "s3cret")
    repos = Repos(tmp_path / "repos")
    editor = repos.editor
    session = editor.open("workspace0")
    editor.write(session, "requirements.yml", content=yaml.safe_dump({"sources": {"alm": {
        "backend": "rest", "credentials": {"token": "env:ALM_TOKEN"}, "options": options}}}))
    assert editor.check_file(session, "requirements.yml") == []
    result = editor.requirements_test(session, "requirements.yml", "alm")
    assert result["ok"] and result["count"] == 5 and result["nodes"] == 3 and result["sample"][0]["id"] == "ALM-1"
    monkeypatch.setenv("ALM_TOKEN", "wrong")
    result = editor.requirements_test(session, "requirements.yml", "alm")
    assert not result["ok"] and "HTTP 401" in result["error"]

    # a credential read from a file (a Docker secret): absolute, or relative to the sources file
    secret = tmp_path / "secrets" / "alm_token"
    secret.parent.mkdir()
    secret.write_text("s3cret\n", encoding="utf-8")
    for where in (str(secret), "../../secrets/alm_token"):
        (tmp_path / "repos" / "x").mkdir(exist_ok=True)
        sources_file = tmp_path / "repos" / "x" / "requirements.yml"
        sources_file.write_text(yaml.safe_dump({"sources": {"alm": {
            "backend": "rest", "credentials": {"token": f"file:{where}"}, "options": options}}}), encoding="utf-8")
        assert len(Sources(sources_file).backend("alm").list("", True)) == 5
    editor.write(session, "requirements.yml", content=yaml.safe_dump({"sources": {"alm": {
        "backend": "rest", "credentials": {"token": "file:/nonexistent/secret"}, "options": options}}}))
    problems = editor.check_file(session, "requirements.yml")
    assert [p["severity"] for p in problems] == ["warning"] and "is not readable" in problems[0]["message"]
    with pytest.raises(ReqError, match="env:<VARIABLE>'\\) or a file"):
        (tmp_path / "repos" / "x" / "requirements.yml").write_text(yaml.safe_dump({"sources": {"alm": {
            "backend": "rest", "credentials": {"token": "s3cret"}, "options": options}}}), encoding="utf-8")
        Sources(tmp_path / "repos" / "x" / "requirements.yml").backend("alm")



def test_requirements_server_down(tmp_path, alm_server, monkeypatch):
    """A requirements server down: its requirements as last read (each saying when), a warning, not a problem; one
    wait, not one per call; a requirement never read before is a problem."""
    import requests

    from testsuit import netguard
    from testsuit.reqs.snapshot import resolve
    base, calls = alm_server
    fields = {"id": ".key", "title": ".fields.name", "status": ".fields.status.name"}
    options = {"base": base + "/api", "auth": {"bearer": "token"}, "fields": fields,
               "list": {"url": "items?page={page}", "items": ".data[]"}, "get": {"url": "byids?ids={ids}", "items": ".data[]"}}
    monkeypatch.setenv("ALM_TOKEN", "s3cret")
    file = tmp_path / "requirements.yml"
    file.write_text(yaml.safe_dump({"sources": {"alm": {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN"},
                                                        "options": options}}}))
    reqs, _, problems, warnings = resolve(Sources(file), ["ALM-1", "ALM-2"])
    assert problems == [] and warnings == [] and "stale" not in reqs["ALM-1"]
    tried, real = [], requests.Session.request

    def down(self, method, url, **k):
        tried.append(url)
        raise requests.ConnectionError("connection refused")
    monkeypatch.setattr(requests.Session, "request", down)
    reqs, _, problems, warnings = resolve(Sources(file), ["ALM-1", "ALM-2"])
    assert problems == [] and reqs["ALM-1"]["title"] == "Item 1" and reqs["ALM-2"]["stale"]
    assert "cannot be reached: 2 requirement(s) as last read" in warnings[0]
    reqs, _, problems, _ = resolve(Sources(file), ["ALM-1", "ALM-3"])           # ALM-3 never read: a problem
    assert "ALM-3" not in reqs and "cannot be reached since" in problems[0]
    assert len(tried) == 1 and base in netguard.down_hosts()                  # the server called once
    monkeypatch.setattr(requests.Session, "request", real)
    for d in netguard._down.values():                                          # its pause over
        d["until"] = 0
    reqs, _, problems, warnings = resolve(Sources(file), ["ALM-1"])          # back: read again
    assert problems == [] and warnings == [] and "stale" not in reqs["ALM-1"] and netguard.down_hosts() == {}


def test_rest_variables_and_steps(tmp_path, alm_server):
    """Variables of a source in URLs ({{ name }}) and jq ($name); steps extracting variables, mandatory or not, their
    answers cached; the context recorded with the requirements."""
    from testsuit.reqs import rest
    from testsuit.reqs.sources import Sources
    base, calls = alm_server
    rest.clear_cache()
    fields = {"id": ".key", "title": ".fields.name", "path": '[.folder[]?.name] | join("/")'}
    options = {"base": base + "/api", "auth": {"bearer": "token"}, "fields": fields,
               "url": "https://alm/{{ branch }}/{{ id }}",
               "steps": [{"url": "systems?branch={{ branch }}", "cache": "1h",
                          "extract": {"sub_id": {"jq": ".items[] | select(.name == $subsystem) | .id", "mandatory": True},
                                      "other": ".items[] | select(.name == \"none\") | .id"}}],
               "list": {"url": "sub/{{ sub_id }}/items", "items": ".data[] | select(.key != $skip)"}}
    spec = {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN"}, "options": options,
            "vars": {"branch": {"value": "{{ sut.branch | default('main') }}", "mandatory": True},
                     "subsystem": "Speed", "skip": "ALM-5"}}
    file = tmp_path / "requirements.yml"
    file.write_text(yaml.safe_dump({"sources": {"alm": spec}}), encoding="utf-8")
    import os
    os.environ["ALM_TOKEN"] = "s3cret"
    try:
        sources = Sources(file)
        reqs = sources.list("", True)
        assert list(reqs) == ["ALM-3", "ALM-4"] and reqs["ALM-3"].url == "https://alm/main/ALM-3"
        assert calls == ["/api/systems?branch=main", "/api/sub/9/items"]
        record = sources.record()[0]
        assert record["context"] == {"branch": "main", "sub_id": 9}
        assert record["vars"] == {"branch": "main", "subsystem": "Speed", "skip": "ALM-5", "sub_id": 9, "other": ""}

        # Debug of a step: any jq on its answer, with the variables known before it (the source's)
        b = sources.backend("alm")
        b.trace = []
        e = b.probe("step:1", expr="[.items[] | select(.name == $subsystem)] | length")["expr"]
        assert e["values"] == [1] and e["on"] == "the answer of step 1"
        assert "error" in b.probe("step:1", expr="$sub_id")["expr"]          # not known before step 1

        # the snapshot records the variables, and the coverage shows the context
        from testsuit.reqs.coverage import Coverage, Test, add_test
        from testsuit.reqs.render import text
        snap = __import__("testsuit.reqs.snapshot", fromlist=["build"]).build(file, ["ALM-3"], [])
        assert snap["sources"][0]["context"] == {"branch": "main", "sub_id": 9} and "problems" not in snap
        cov = Coverage()
        add_test(cov, snap, Test(key="t", testdef="t"))
        assert cov.as_dict()["tests"][0]["context"] == {"alm": {"branch": "main", "sub_id": 9}}
        assert "context: alm: branch=main, sub_id=9" in text(cov)

        # the step's answer is cached across backends; datapack keys set a variable
        calls.clear()
        assert list(Sources(file).list("", True)) == ["ALM-3", "ALM-4"] and calls == ["/api/sub/9/items"]
        calls.clear()                                   # a refresh asked for: the step called again, cached again
        with rest.fresh():
            assert list(Sources(file).list("", True)) == ["ALM-3", "ALM-4"]
        assert calls == ["/api/systems?branch=main", "/api/sub/9/items"]
        calls.clear()
        Sources(file).list("", True)
        assert calls == ["/api/sub/9/items"]
        with pytest.raises(ReqError, match="HTTP 404"):
            Sources(file, {"sut": {"branch": "dev"}}).list("", True)

        def fails(match, **change):
            file.write_text(yaml.safe_dump({"sources": {"alm": {**spec, **change}}}), encoding="utf-8")
            rest.clear_cache()
            with pytest.raises(ReqError, match=match):
                Sources(file).list("", True)

        # a mandatory step variable without a value; several values; a mandatory source variable without one
        fails("variable 'sub_id': no value, and it is mandatory", vars={**spec["vars"], "subsystem": "Nope"})
        fails("variable 'sub_id': 2 values", options={**options, "steps": [{**options["steps"][0], "extract": {
            "sub_id": ".items[] | select(.name | startswith(\"Speed\")) | .id"}}]})
        fails("mandatory variable 'branch' has no value", vars={**spec["vars"], "branch": {"value": "", "mandatory": True}})
        fails("'sut' is undefined", vars={**spec["vars"], "branch": "{{ sut.branch }}"})
        # unknown variables: in a URL, in jq
        fails("unknown variable 'nope'", options={**options, "list": {"url": "sub/{{ nope }}/items"}})
        fails(r"\$nope is not defined", options={**options, "list": {**options["list"], "items": ".data[] | $nope"}})
        # a fallback in the jq expression (no 'default' key: refused)
        fails("variable 'sub_id': {jq, mandatory} expected", options={**options, "steps": [{**options["steps"][0], "extract": {
            "sub_id": {"jq": ".id", "default": 7}}}]})
        file.write_text(yaml.safe_dump({"sources": {"alm": {**spec, "vars": {**spec["vars"], "subsystem": "Nope"},
                                         "options": {**options, "steps": [{**options["steps"][0], "extract": {
                                             "sub_id": {"jq": "(.items[] | select(.name == $subsystem) | .id) // 7",
                                                        "mandatory": True}}}]}}}}), encoding="utf-8")
        assert list(Sources(file).list("", True)) == ["ALM-1", "ALM-2"]
    finally:
        os.environ.pop("ALM_TOKEN", None)
        rest.clear_cache()


def test_rest_details(tmp_path, alm_server):
    """Details calls: made only for the requirements needed in full (get), several at once, their fields added to
    those of the list; item variables; cached by request and version; brief (the coverage's versions) without them."""
    import os
    from testsuit.reqs import rest
    from testsuit.reqs.sources import Sources
    base, calls = alm_server
    rest.clear_cache()
    options = {"base": base + "/api", "auth": {"bearer": "token"},
               "fields": {"id": ".key", "title": ".fields.name", "path": '[.folder[]?.name] | join("/")',
                          "description": ".nothing"},
               "list": {"url": "items?page={{ page }}", "items": ".data[]"},
               "item_vars": {"k": ".key"},
               "details": [{"url": "item/{{ k }}", "fields": {"description": ".fields.text", "title": '"Full " + .fields.name'},
                            "cache": "1h"},
                           {"url": "item/{{ id }}", "fields": {"comments": '"c " + .key', "rationale": ".nope"}}]}
    file = tmp_path / "requirements.yml"
    file.write_text(yaml.safe_dump({"sources": {"alm": {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN"},
                                                        "options": options}}}), encoding="utf-8")
    os.environ["ALM_TOKEN"] = "s3cret"
    try:
        sources = Sources(file)
        listed = sources.list("", True)
        assert len(listed) == 5 and not listed["ALM-1"].description and listed["ALM-1"].title == "Item 1"
        assert not [c for c in calls if "/item/" in c]                          # listing: no details call
        from testsuit.reqs.model import Ref
        found = sources.get([Ref("alm", "ALM-1"), Ref("alm", "ALM-2"), Ref("alm", "NOPE")])
        one = found[Ref("alm", "ALM-1")]
        assert (one.description, one.title, one.comments, one.rationale) == ("Text 1", "Full Item 1", "c ALM-1", "")
        assert one.version == listed["ALM-1"].version and one.path == "SYS/BRAKE" and found[Ref("alm", "NOPE")] is None
        assert sorted(c for c in calls if "/item/" in c) == ["/api/item/ALM-1", "/api/item/ALM-1", "/api/item/ALM-2",
                                                             "/api/item/ALM-2"]
        # the coverage's check of the versions: no details call
        calls.clear()
        brief = Sources(file).get([Ref("alm", "ALM-3")], brief=True)[Ref("alm", "ALM-3")]
        assert brief.version and not brief.description and not [c for c in calls if "/item/" in c]
        # another backend: the cached call is not made again, the other one is
        calls.clear()
        assert Sources(file).get([Ref("alm", "ALM-1")])[Ref("alm", "ALM-1")].description == "Text 1"
        assert [c for c in calls if "/item/" in c] == ["/api/item/ALM-1"]
        # the snapshot of a generation keeps the details
        snap = __import__("testsuit.reqs.snapshot", fromlist=["build"]).build(file, ["alm:ALM-2"], [])
        assert snap["requirements"]["ALM-2"]["description"] == "Text 2", snap
        # the Editor's test of a details call: on the first requirement of the list
        backend = Sources(file).backend("alm")
        backend.trace = []
        probe = backend.probe("details:1")
        assert probe["item_vars"] == {"k": "ALM-1"} and probe["requirement"]["description"] == "Text 1"
        assert [c["call"] for c in backend.trace] == ["list, page 1", "details 1 of ALM-1"]
        assert "comments" not in probe["requirement"]

        def fails(match, **change):
            bad = Sources(file)
            bad.replace("alm", {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN"}, "options": {**options, **change}})
            with pytest.raises(ReqError, match=match):
                bad.backend("alm")
        fails("come.s. from the list only", details=[{"url": "item/{{ id }}", "fields": {"version": ".v"}}])
        fails("unknown variable 'nope'", details=[{"url": "item/{{ nope }}", "fields": {"title": ".t"}}])
        fails("unknown field", details=[{"url": "item/{{ id }}", "fields": {"colour": ".c"}}])
        fails("a built-in one", item_vars={"id": ".key"})
        # the Editor's field test: the ids of the list, then each field of one of them, errors per field
        backend = Sources(file).backend("alm")
        backend.trace = []
        ids = backend.probe("ids")
        assert ids["items"] == 5 and ids["ids"][1] == {"id": "ALM-2", "title": "Item 2"}
        broken = Sources(file)
        broken.replace("alm", {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN"}, "options": {
            **options, "fields": {**options["fields"], "status": ".fields.status.name | ascii_downcase | tonumber"}}})
        backend = broken.backend("alm")
        backend.trace = []
        probe = backend.probe("item:ALM-3")
        rows = {(r["field"], r["from"]): r for r in probe["fields"]}
        assert rows[("title", "list")]["value"] == "Item 3" and rows[("description", "details:1")]["value"] == "Text 3"
        assert rows[("comments", "details:2")]["value"] == "c ALM-3" and "error" in rows[("status", "list")]
        assert ("tags", "list") not in rows and probe["item_vars"] == {"k": "ALM-3"}        # a default giving nothing: not shown
        assert '"key": "ALM-3"' in probe["first_item"]
        with pytest.raises(ReqError, match="no requirement 'NOPE'"):
            backend.probe("item:NOPE")

        # any expression, on the list item or a details answer: every value it gives, or its error
        e = backend.probe("item:ALM-3", expr=".fields.name, .key")["expr"]
        assert e == {"jq": ".fields.name, .key", "on": "the list item of ALM-3", "values": ["Item 3", "ALM-3"], "count": 2}
        e = backend.probe("item:ALM-3", expr="{t: .fields.text}", on="details:1")["expr"]
        assert e["values"] == [{"t": "Text 3"}] and "of ALM-3" in e["on"]
        assert backend.probe("details:1", expr=".key")["expr"]["values"] == ["ALM-1"]      # the first requirement
        assert backend.probe("list", expr=".data | length")["expr"]["values"] == [2]       # the first page
        assert "error" in backend.probe("item:ALM-3", expr=".key | tonumber")["expr"]
        with pytest.raises(ReqError, match="no details call 9"):
            backend.probe("item:ALM-3", expr=".", on="details:9")

        # a details call no field is read from yet (being written in the Editor): not made
        calls.clear()
        idle = Sources(file)
        idle.replace("alm", {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN"},
                             "options": {**options, "details": [{"url": "item/{{ id }}", "fields": {}}]}})
        assert idle.get([Ref("alm", "ALM-4")])[Ref("alm", "ALM-4")].title == "Item 4"
        assert not [c for c in calls if "/item/" in c]
    finally:
        os.environ.pop("ALM_TOKEN", None)


def test_rest_debugging(tmp_path, alm_server, monkeypatch):
    """Debugging a rest source: an error names the call and its full URL (credentials masked); the Editor's tests
    describe each call (URL, headers, status, answer, what it extracted), up to a step or the list call, with the
    source as being edited."""
    from testsuit.reqs import rest
    from testsuit.reqs.backend import create_req_backend
    base, calls = alm_server
    rest.clear_cache()
    fields = {"id": ".key", "title": ".fields.name"}
    options = {"base": base + "/api", "auth": {"bearer": "token", "query": {"api_key": "token"}}, "fields": fields,
               "steps": [{"url": "systems?branch={{ branch }}", "cache": "1h",
                          "extract": {"sub_id": {"jq": ".items[] | select(.name == $subsystem) | .id", "mandatory": True}}}],
               "list": {"url": "sub/{{ sub_id }}/items", "items": ".data[]"}}
    b = create_req_backend("rest", options, {"token": "s3cret"}, tmp_path, {"branch": "dev", "subsystem": "Speed"})
    with pytest.raises(ReqError) as e:
        b.list()
    assert f"step 1: GET {base}/api/systems?branch=dev&api_key=***: HTTP 404" in str(e.value)
    assert "s3cret" not in str(e.value)

    from editor_t import Repos
    monkeypatch.setenv("ALM_TOKEN", "s3cret")
    editor = Repos(tmp_path / "repos").editor
    session = editor.open("workspace0")
    spec = {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN"}, "options": options,
            "vars": {"branch": "main", "subsystem": "Speed"}}
    editor.write(session, "requirements.yml", content=yaml.safe_dump({"sources": {"alm": spec}}))

    # up to the step: its call, and the variable it extracts (the cache not used)
    for _ in range(2):
        result = editor.requirements_test(session, "requirements.yml", "alm", upto="step:1")
        assert result["ok"] and result["vars"]["sub_id"] == 9 and len(result["calls"]) == 1
    call = result["calls"][0]
    assert (call["call"], call["method"], call["status"], call["extracted"]) == ("step 1", "GET", 200, {"sub_id": 9})
    assert call["url"] == f"{base}/api/systems?branch=main&api_key=***" and call["headers"]["Authorization"] == "Bearer ***"
    assert '"Speed limiter"' in call["answer"] and "s3cret" not in json.dumps(result)

    # up to the list call: its first page, its items, the requirements their fields give
    result = editor.requirements_test(session, "requirements.yml", "alm", upto="list")
    assert result["ok"] and result["items"] == 3 and [r["id"] for r in result["sample"]] == ["ALM-3", "ALM-4", "ALM-5"]
    assert [c["call"] for c in result["calls"]] == ["step 1", "list, page 1"] and result["calls"][1]["items"] == 3
    assert '"ALM-3"' in result["first_item"]

    # the source as being edited (not saved): a jq expression extracting several values, shown with the answer
    edited = {**spec, "options": {**options, "steps": [{**options["steps"][0], "extract": {
        "sub_id": ".items[] | select(.name | startswith(\"Speed\")) | .id"}}]}}
    result = editor.requirements_test(session, "requirements.yml", "alm", spec=edited, upto="step:1")
    assert not result["ok"] and "2 values" in result["error"] and "2 values" in result["calls"][0]["error"]
    assert result["calls"][0]["status"] == 200 and result["calls"][0]["extracted"] == {}
    result = editor.requirements_test(session, "requirements.yml", "alm", upto="step:2")
    assert not result["ok"] and "no step 2" in result["error"]

    # the whole test: each call; a server error shows the call with its full URL and the answer
    result = editor.requirements_test(session, "requirements.yml", "alm")
    assert result["ok"] and result["count"] == 3 and [c["call"] for c in result["calls"]] == ["step 1", "list, page 1"]
    result = editor.requirements_test(session, "requirements.yml", "alm", spec={**spec, "vars": {**spec["vars"], "branch": "dev"}})
    assert not result["ok"] and "api_key=***" in result["error"] and result["calls"][0]["status"] == 404
    assert "no such branch" in result["calls"][0]["answer"]
    monkeypatch.setenv("ALM_TOKEN", "wrong")
    result = editor.requirements_test(session, "requirements.yml", "alm")
    assert result["calls"][0]["status"] == 401 and "wrong" not in json.dumps(result)
    rest.clear_cache()


def test_source_variables_for_any_backend(tmp_path):
    """A backend without a vars argument gets its options with {{ name }} replaced (the yaml backend's file)."""
    from testsuit.reqs.sources import Sources
    (tmp_path / "v3.yml").write_text(yaml.safe_dump({"requirements": {"R-1": {"title": "One"}}}), encoding="utf-8")
    file = tmp_path / "requirements.yml"
    file.write_text(yaml.safe_dump({"sources": {"reqs": {
        "backend": "yaml", "options": {"file": "v{{ version }}.yml"},
        "vars": {"version": {"value": "{{ sut.version | default(3) }}", "mandatory": True}}}}}), encoding="utf-8")
    sources = Sources(file)
    assert list(sources.list("", True)) == ["R-1"]
    assert sources.record()[0]["context"] == {"version": 3}
    with pytest.raises(ReqError, match="v4.yml"):
        Sources(file, {"sut": {"version": 4}}).list("", True)


def test_input_file_tags(bench, tmp_path, monkeypatch):
    """@uid and @tr in the input files of a datapack: links with their file and line, verified by the run verdict;
    an unknown requirement or a test case defined twice fails the generation (unless nocheck); the Editor flags them
    in the file."""
    from testsuit.reqs.links import scan_text
    cases, links, problems = scan_text("# @tr{REQ-3}\n# @uid{TC-1} first\n// @tr{REQ-2, jama:X@2}\n@uid{bad id}\n@tr{}\n",
                                       "f.py")
    assert cases == [{"uid": "TC-1", "file": "f.py", "line": 2}]
    assert links == [{"file": "f.py", "line": 1, "reqs": ["REQ-3"]},
                     {"file": "f.py", "line": 3, "uid": "TC-1", "reqs": ["REQ-2", "jama:X@2"]}]
    assert len(problems) == 2 and "f.py:4" in problems[0] and "f.py:5" in problems[1]
    # Spexygen: a title after the id, other @uid_... tags left alone, @enduid ends the test case
    cases, links, problems = scan_text("## \n# @uid{TC-FEEDODIDO-10, test case 1}\n# @uid_bw_trace{brief}\n# - @tr{requirement-uid-1}\n"
                                       "# - @tr{requirement-uid-2}\n# @uid_fw_trace{1}\n# @enduid\n# @tr{REQ-9}\n", "g.py")
    assert cases == [{"uid": "TC-FEEDODIDO-10", "file": "g.py", "line": 2, "title": "test case 1"}] and problems == []
    assert links == [{"file": "g.py", "line": 4, "uid": "TC-FEEDODIDO-10", "reqs": ["requirement-uid-1"]},
                     {"file": "g.py", "line": 5, "uid": "TC-FEEDODIDO-10", "reqs": ["requirement-uid-2"]},
                     {"file": "g.py", "line": 8, "reqs": ["REQ-9"]}]
    # Spexygen code form, in a Python docstring: @code_alias (or @code_uid) opens the test case, @endcode_uid ends it,
    # @code_litem, @test, @code_bw_trace and @code_fw_trace left alone, "- " list items and a trailing blank allowed
    sample = ('def tc1(ctx):\n'
              '    """!\n'
              '    @code_alias{TC-FEEDER-10, test case 1}\n'
              '    @code_litem{Description}\n'
              '    @test\n'
              '    In MODULE_A Mode NONE, shall not do anything\n'
              '    @code_bw_trace{brief}\n'
              '    - @tr{REQ_SYS_001}\n'
              '    - @tr{requirement-uid-1}\n'
              '    - @tr{requirement-uid-2}\n'
              '    @code_fw_trace{1}\n'
              '    @endcode_uid  \n'
              '    """\n'
              '\n'
              'def tc2(ctx):\n'
              '    """!\n'
              '    @code_uid{TC-FEEDER-11}\n'
              '    - @tr{REQ_SYS_002}\n'
              '    @endcode_uid\n'
              '    """\n'
              '# @tr{REQ_SYS_009}\n')
    cases, links, problems = scan_text(sample, "feeder.py")
    assert problems == []
    assert cases == [{"uid": "TC-FEEDER-10", "file": "feeder.py", "line": 3, "title": "test case 1"},
                     {"uid": "TC-FEEDER-11", "file": "feeder.py", "line": 17}]
    assert links == [{"file": "feeder.py", "line": 8, "uid": "TC-FEEDER-10", "reqs": ["REQ_SYS_001"]},
                     {"file": "feeder.py", "line": 9, "uid": "TC-FEEDER-10", "reqs": ["requirement-uid-1"]},
                     {"file": "feeder.py", "line": 10, "uid": "TC-FEEDER-10", "reqs": ["requirement-uid-2"]},
                     {"file": "feeder.py", "line": 18, "uid": "TC-FEEDER-11", "reqs": ["REQ_SYS_002"]},
                     {"file": "feeder.py", "line": 21, "reqs": ["REQ_SYS_009"]}]
    assert "@code_alias{bad id}" in scan_text("@code_alias{bad id}\n", "h.py")[2][0]
    from testsuit.reqs.links import has_tags
    assert has_tags("@code_alias{TC-1}") and has_tags("@endcode_uid") and not has_tags("@code_litem{x} @test")

    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": "v1", "clean": True})
    write(bench.dp / "setup" / "files" / "conf.txt", "{{ testdef.id }}\n# @tr{REQ-3}\n# @uid{TC-1}\n# @tr{REQ-2, REQ-5}\n")
    ok = datapack(_bench(bench, "tags", [], min_count=3), output_dir=tmp_path / "zips")
    snap = _member(ok, "definition/requirements.yml")
    [slot] = {lk["file"].split("/")[1] for lk in snap["inputs"]}
    conf = f"data/{slot}/input/conf.txt"
    assert snap["cases"] == [{"uid": "TC-1", "file": conf, "line": 3}]
    assert snap["inputs"] == [{"file": conf, "line": 2, "reqs": ["REQ-3"]},
                              {"file": conf, "line": 4, "uid": "TC-1", "reqs": ["REQ-2", "REQ-5"]}]
    assert {"REQ-2", "REQ-3", "REQ-5"} <= set(snap["requirements"])
    run = run_one(bench, ok)
    cov = coverage([Path(run["results"])])
    assert (cov.status("REQ-3"), cov.status("REQ-5")) == ("passed", "passed")
    wheres = {lk.where for lk in cov.tests[0].links if lk.level == "input"}
    assert wheres == {f"{conf}:2", f"TC-1 ({conf}:4)"}
    page = as_html(cov, sequencer="http://tsq:8640/")
    assert (f'href="http://tsq:8640/#/runs/{run["id"]}?tab=files&amp;file=data%2F{slot}%2Finput%2Fconf.txt&amp;line=4"'
            in page)
    link = next(lk for lk in cov.as_dict()["tests"][0]["links"] if lk["level"] == "input")
    assert link["file"] == conf and link["line"] in (2, 4)

    # an unknown requirement, a test case defined twice: generation fails, unless nocheck
    write(bench.dp / "setup" / "files" / "conf.txt", "{{ testdef.id }}\n# @uid{TC-1}\n# @tr{REQ-9}\n# @uid{TC-1}\n")
    with pytest.raises(DatapackError, match="REQ-9.*unknown|unknown.*REQ-9"):
        datapack(_bench(bench, "tags", [], min_count=3), output_dir=tmp_path / "zips")
    snap = _member(datapack(_bench(bench, "tags", [], min_count=3), nocheck=True, output_dir=tmp_path / "zips"),
                   "definition/requirements.yml")
    assert any("'TC-1' defined twice" in p for p in snap["problems"])

    # the Editor: problems at their lines in the file
    from editor_t import Repos
    repos = Repos(tmp_path / "repos")
    editor = repos.editor
    session = editor.open("workspace0")
    editor.write(session, "requirements.yml", content=yaml.safe_dump(REQS))
    editor.write(session, "scripts/run.py", content="# @uid{TC-1}\n# @tr{REQ-1, REQ-9}\nx = 1  # @tr{REQ-4}\n# @uid{TC-1}\n")
    found = {(p["line"], p["severity"], p["message"].split(": ", 1)[-1][:40]) for p in editor.check_file(session, "scripts/run.py")}
    assert (2, "error", "requirement 'REQ-9' is unknown to source") in found
    assert (3, "error", "requirement 'REQ-4' is rejected") in found
    assert any(line == 4 and "already defined line 1" in msg for line, _, msg in found)
    assert not any(line == 2 and "REQ-1" in msg for line, _, msg in found)


def test_rest_test_limit(tmp_path, alm_server):
    """A test of the Editor answers within its limit: past it, the next call is not made, and says why."""
    import time

    from testsuit.reqs.backend import ReqError, create_req_backend
    base, calls = alm_server
    options = {"base": base + "/api", "auth": {"bearer": "token"}, "fields": {"id": ".key", "title": ".fields.name"},
               "list": {"url": "items?page={page}", "items": ".data[]"}}
    b = create_req_backend("rest", options, {"token": "s3cret"}, tmp_path)
    b.trace, b.test_limit, b.deadline = [], 30.0, time.monotonic() - 1
    with pytest.raises(ReqError, match="more than 30 s"):
        b.probe("list")
    assert calls == [] and "more than 30 s" in b.trace[0]["error"]
    b.deadline = time.monotonic() + 30                  # within it: the call is made, waiting at most what is left
    assert b.probe("list") and len(calls) == 1


def test_source_classes(tmp_path, alm_server, monkeypatch):
    """A class: a source written once, used by sources that give values to its variables (another subsystem of the
    same tool), credentials named after them; nothing else overridden; the class recorded with its version; a test
    of the class with values given at that test."""
    from testsuit.reqs.backend import ReqError
    from testsuit.reqs.sources import Sources
    base, calls = alm_server
    monkeypatch.setenv("ALM_TOKEN_SPEED", "s3cret")
    monkeypatch.setenv("ALM_TOKEN_BRAKE", "s3cret")
    alm = {"backend": "rest", "label": "ALM", "credentials": {"token": "env:ALM_TOKEN_{{ name }}"},
           "options": {"base": base + "/api", "auth": {"bearer": "token"}, "fields": {"id": ".key", "title": ".fields.name"},
                       "list": {"url": "sub/{{ sub }}/items", "items": ".data[]"}},
           "vars": {"sub": {"mandatory": True, "help": "The subsystem's id"}, "name": {"mandatory": True}}}
    data = {"classes": {"alm": alm}, "sources": {
        "brakes": {"class": "alm", "vars": {"sub": 7, "name": "BRAKE"}},
        "speed": {"class": "alm", "label": "Speed", "vars": {"sub": 9, "name": "SPEED"}}}}
    file = tmp_path / "requirements.yml"
    file.write_text(yaml.safe_dump(data), encoding="utf-8")
    sources = Sources(file)
    assert list(sources.list(source="brakes")) == ["ALM-1", "ALM-2"]
    assert list(sources.list(source="speed")) == ["speed:ALM-3", "speed:ALM-4", "speed:ALM-5"]
    assert sources.specs["brakes"]["label"] == "ALM" and sources.specs["speed"]["label"] == "Speed"
    record = {r["name"]: r for r in sources.record()}
    assert record["speed"]["class"] == "alm" and len(record["speed"]["class_version"]) == 8
    assert record["speed"]["context"] == {"sub": 9, "name": "SPEED"}

    def fails(match, **change):
        bad = {**data, "sources": {**data["sources"], "brakes": change.get("brakes", data["sources"]["brakes"])},
               **({"classes": change["classes"]} if "classes" in change else {})}
        file.write_text(yaml.safe_dump(bad), encoding="utf-8")
        with pytest.raises(ReqError, match=match):
            s = Sources(file)
            s.backend("brakes")
    fails("a source of a class sets only its label and the values", brakes={"class": "alm", "options": {"x": 1}})
    fails("colour: not a variable of class 'alm'", brakes={"class": "alm", "vars": {"sub": 7, "name": "B", "colour": 1}})
    fails("mandatory variable 'name' has no value", brakes={"class": "alm", "vars": {"sub": 7}})
    fails("unknown class 'jira'", brakes={"class": "jira"})
    fails("class 'alm' names its 'backend'", classes={"alm": {"options": {}}})
    monkeypatch.delenv("ALM_TOKEN_BRAKE")
    fails("ALM_TOKEN_BRAKE", brakes={"class": "alm", "vars": {"sub": 7, "name": "BRAKE"}})

    # the Editor: the file checks, a test of the class with the values given at the test, as being edited
    from editor_t import Repos
    editor = Repos(tmp_path / "repos").editor
    session = editor.open("workspace0")
    editor.write(session, "requirements.yml", content=yaml.safe_dump(data))
    assert [p for p in editor.check_file(session, "requirements.yml") if p["severity"] == "error"] == []
    result = editor.requirements_test(session, "requirements.yml", "", klass="alm", values={"sub": 9, "name": "SPEED"})
    assert result["ok"] and result["count"] == 3
    result = editor.requirements_test(session, "requirements.yml", "", klass="alm", values={"sub": 9})
    assert not result["ok"] and "'name' has no value" in result["error"]
    edited = {**alm, "options": {**alm["options"], "list": {"url": "sub/{{ sub }}/items", "items": ".data[:1][]"}}}
    result = editor.requirements_test(session, "requirements.yml", "", spec=edited, klass="alm",
                                      values={"sub": 9, "name": "SPEED"}, upto="list")
    assert result["ok"] and result["items"] == 1
    result = editor.requirements_test(session, "requirements.yml", "speed", classes={"alm": edited})
    assert result["ok"] and result["count"] == 1               # a source of it, with the class as being edited


def test_source_class_defaults(tmp_path):
    """A source of a class need not give a variable the class gives a default to: the default is used."""
    from testsuit.reqs.sources import Sources
    (tmp_path / "r.yml").write_text("requirements: {R1: {title: t}}\n", encoding="utf-8")
    (tmp_path / "requirements.yml").write_text(yaml.safe_dump({
        "classes": {"c": {"backend": "yaml", "options": {"file": "r.yml"},
                          "vars": {"sub": {"value": "BRAKE", "help": "x"}, "branch": "main", "need": {"mandatory": True, "value": "d"}}}},
        "sources": {"a": {"class": "c"}, "b": {"class": "c", "vars": {"sub": "SPEED"}}}}), encoding="utf-8")
    s = Sources(tmp_path / "requirements.yml")
    assert s.vars("a") == {"sub": "BRAKE", "branch": "main", "need": "d"} and s.vars("b")["sub"] == "SPEED"
    assert list(s.list(source="a")) == ["R1"]


def test_dynamic_tags(tmp_path):
    """Dynamic tags: given to the requirements whose texts hold one of their words (whole, case independent, any
    white space in a phrase, HTML and escaped line breaks as spaces), from a source or its class; not in versions."""
    from testsuit.reqs.backend import ReqError
    from testsuit.reqs.model import Ref
    from testsuit.reqs.sources import Sources
    (tmp_path / "r.yml").write_text(yaml.safe_dump({"requirements": {
        "R1": {"title": "Brakes", "description": "Pressure is tbd."},
        "R2": {"title": "Speed", "description": "<p>It is <b>to be\n  defined</b></p>"},
        "R3": {"title": "TBDX not a word", "rationale": "fine\\nTBC"},
        "R4": {"title": "Done", "comments": "all good"}}}), encoding="utf-8")
    tags = {"Maturity Warning": ["TBD", "to be defined"], "Check": {"words": ["TBC", "later"], "color": "#c0392b"}}
    file = tmp_path / "requirements.yml"
    file.write_text(yaml.safe_dump({"classes": {"c": {"backend": "yaml", "options": {"file": "r.yml"}, "dynamic_tags": tags}},
                                    "sources": {"a": {"backend": "yaml", "options": {"file": "r.yml"}, "dynamic_tags": tags},
                                                "b": {"class": "c"}}}), encoding="utf-8")
    s = Sources(file)
    for source in ("a", "b"):
        found = {r.id: r.dynamic_tags for r in s.list(source=source).values()}
        assert found == {"R1": ["Maturity Warning"], "R2": ["Maturity Warning"], "R3": ["Check"], "R4": []}
    assert s.tag_colors() == {"Check": "#c0392b"}
    from testsuit.reqs.coverage import Coverage, add_sources
    from testsuit.reqs.render import as_html
    cov = Coverage()
    add_sources(cov, s, ["a:"], True)
    assert cov.as_dict()["tag_colors"] == {"Check": "#c0392b"} and "color: #c0392b" in as_html(cov)
    r1 = s.get([Ref("a", "R1")])[Ref("a", "R1")]
    assert r1.dynamic_tags == ["Maturity Warning"] and r1.as_dict()["dynamic_tags"] == ["Maturity Warning"]
    plain = Sources(file)
    plain.replace("a", {"backend": "yaml", "options": {"file": "r.yml"}})
    assert plain.list(source="a")["R1"].version == r1.version                # not part of the version
    file.write_text(yaml.safe_dump({"sources": {"a": {"backend": "yaml", "dynamic_tags": {"x": 3}}}}), encoding="utf-8")
    with pytest.raises(ReqError, match="dynamic tag 'x': a list"):
        Sources(file)
    file.write_text(yaml.safe_dump({"sources": {"a": {"backend": "yaml", "dynamic_tags": {"x": {"words": ["a"], "color": "red;x"}}}}}),
                    encoding="utf-8")
    with pytest.raises(ReqError, match="is not #rgb"):
        Sources(file)
    # a /regex/ word: Python re, found anywhere (TBD_x is not the whole word TBD), case independent
    (tmp_path / "r.yml").write_text(yaml.safe_dump({"requirements": {
        "R1": {"title": "See TBD_Blablabla"}, "R2": {"title": "tbd_other"}, "R3": {"title": "TBD"}, "R4": {"title": "Fine"}}}),
        encoding="utf-8")
    rules = {"Draft": [r"/TBD_\w+/"], "Plain": ["TBD"]}
    file.write_text(yaml.safe_dump({"sources": {"a": {"backend": "yaml", "options": {"file": "r.yml"}, "dynamic_tags": rules}}}),
                    encoding="utf-8")
    assert {r.id: r.dynamic_tags for r in Sources(file).list(source="a").values()} == {
        "R1": ["Draft"], "R2": ["Draft"], "R3": ["Plain"], "R4": []}
    file.write_text(yaml.safe_dump({"sources": {"a": {"backend": "yaml", "dynamic_tags": {"x": ["/TBD(/"]}}}}), encoding="utf-8")
    with pytest.raises(ReqError, match=r"/TBD\(/ is not a regular expression"):
        Sources(file)


def test_reading_progress(tmp_path, alm_server, monkeypatch):
    """The progress of a reading: the steps of the sources and each call to a server, echoed to a log at most every
    few seconds; nothing reported outside a reading."""
    from testsuit.reqs import progress
    from testsuit.reqs.sources import Sources
    base, calls = alm_server
    monkeypatch.setenv("ALM_TOKEN_SPEED", "s3cret")
    spec = {"backend": "rest", "credentials": {"token": "env:ALM_TOKEN_SPEED"},
            "options": {"base": base + "/api", "auth": {"bearer": "token"}, "fields": {"id": ".key", "title": ".fields.name"},
                        "list": {"url": "sub/9/items", "items": ".data[]"}}}
    file = tmp_path / "requirements.yml"
    file.write_text(yaml.safe_dump({"sources": {"speed": spec}}), encoding="utf-8")
    sources = Sources(file)
    lines = []
    with progress.reporting(progress.Progress(echo=lines.append, every=0)) as p:
        assert len(sources.list(source="speed")) == 3
    assert p.done and p.calls >= 1 and "sub/9/items" in p.last_call
    assert p.steps == ["source 'speed': listing its requirements", "source 'speed': 3 requirement(s)"]
    assert lines[0] == p.steps[0] and any("call 1:" in line for line in lines)
    assert set(p.as_dict()) >= {"seconds", "steps", "calls", "last_call", "done"}
    sources.list(source="speed")                      # no reading: nothing reported, nothing fails
    assert p.calls == len([x for x in lines if "call" in x])
