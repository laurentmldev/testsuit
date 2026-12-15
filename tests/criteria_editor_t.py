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


"""The criteria editor's services (testsuit.exploit.editor): on a folder, through Python and through the
REST routes of the exploit mode of the testsuit app."""
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest
import yaml
import requests

from testsuit import plugins
from testsuit.exploit.editor.service import CriteriaConflict, CriteriaError, CriteriaFolder, NotFound

LIMITS = Path("tests/etc/mexploit/utests/limits")
TMP_ROOT = Path("tests/tmp/criteria_editor")
SCN = "limits/scenario/1_limits.mexploit.yml"


@pytest.fixture(autouse=True)
def no_installed_plugins(monkeypatch):
    monkeypatch.setattr(plugins, "entry_points", lambda group: [])


@pytest.fixture
def folder(request):
    root = TMP_ROOT / request.node.name
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    shutil.copytree(LIMITS, root / "limits")
    service = CriteriaFolder(root)
    yield service
    service.close()


def wait_job(service: CriteriaFolder, job: str, timeout: float = 120) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        state = service.utest_job(job)
        if state["done"]:
            return state
        time.sleep(0.2)
    raise AssertionError("the unit tests did not end")


def test_overview_links_scenarios_and_unit_tests(folder):
    ov = folder.overview()
    assert [s["path"] for s in ov["scenarios"]] == ["limits/scenario"]
    scn = ov["scenarios"][0]
    assert scn["files"] == [SCN] and scn["utests"] == ["limits/utests.yml"] and scn["testdef"] is None
    utests = ov["utests"][0]
    assert utests["scenario"] == "limits/scenario"
    assert [c["name"] for c in utests["cases"]] == ["low", "high", "lowered_limit"]
    assert utests["cases"][1]["data_files"] == ["limits/high/values.csv"]
    assert utests["cases"][1]["expect"]["value_max"] == {"status": "FAILED", "message": "not <="}
    assert folder.scenario_folder("limits/utests.yml") == folder.root / "limits" / "scenario"



def test_quick_search(folder):
    """The files whose name or text holds the query (case ignored), with the first lines; never outside the folder."""
    paths = [SCN, "limits/utests.yml", "limits/high/values.csv", "../outside.yml", "limits/nope.yml"]
    found = {m["path"]: m for m in folder.search("VALUE_MAX", paths)["matches"]}
    assert SCN in found and found[SCN]["count"] >= 1 and not found[SCN]["name"]
    assert all("value_max" in line["text"].lower() for line in found[SCN]["lines"])
    assert "../outside.yml" not in found and "limits/nope.yml" not in found
    by_name = {m["path"]: m for m in folder.search("utests", paths)["matches"]}
    assert by_name["limits/utests.yml"]["name"]
    assert folder.search("  ", paths)["matches"] == []
    assert len(folder.search("e", [SCN], max_lines=2)["matches"][0]["lines"]) == 2


def test_overview_exploit_steps(folder):
    """The exploit steps of a test definition's pipeline name the scenarios it uses: each scenario says which
    steps check it, and a criteria path that does not exist is shown as such."""
    (folder.root / "limits" / "testdef.yml").write_text(yaml.safe_dump({"id": "t", "pipeline": {"phases": [
        {"id": "run", "steps": [{"id": "check", "exploit": {"criteria": ["scenario", "gone"], "data": ["dut/output/x.csv"]}}]}]}}))
    ov = folder.overview()
    [step] = ov["exploit_steps"]
    assert (step["testdef"], step["phase"], step["id"], step["data"]) == ("limits/testdef.yml", "run", "check", ["dut/output/x.csv"])
    assert step["criteria"] == [{"path": "scenario", "folder": "limits/scenario", "exists": True},
                                {"path": "gone", "folder": "limits/gone", "exists": False}]
    assert ov["scenarios"][0]["used_by"] == [{"testdef": "limits/testdef.yml", "phase": "run", "id": "check"}]

def test_read_write_and_conflicts(folder):
    doc = folder.read(SCN)
    written = folder.write(SCN, doc["content"] + "\n# more\n", doc["version"])
    assert written["version"] != doc["version"]
    with pytest.raises(CriteriaConflict) as e:           # saved from the version read before
        folder.write(SCN, doc["content"], doc["version"])
    assert e.value.current["content"].endswith("# more\n")
    with pytest.raises(CriteriaError, match="already exists"):
        folder.write(SCN, "", create=True)
    with pytest.raises(CriteriaError, match="outside the folder"):
        folder.read("../../etc/passwd")
    with pytest.raises(NotFound):
        folder.read("limits/none.yml")


@pytest.mark.parametrize("module", ["testsuit.exploit.editor.service", "testsuit.sequencer.editor"])
def test_big_file_version_not_read(module, tmp_path, monkeypatch):
    """A file over VERSION_HASH_BYTES (a data file the Editor shows, asked for its version every 2 s) is
    versioned by its size and modification time, not read; a change still gives another version."""
    import importlib
    import os
    mod = importlib.import_module(module)
    monkeypatch.setattr(mod, "VERSION_HASH_BYTES", 10)
    small, big = tmp_path / "small.yml", tmp_path / "big.csv"
    small.write_text("a: 1\n")
    big.write_text("time,value\n0,1\n")
    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self.name) or real(self))
    version = mod.file_version(big)
    assert mod.file_version(small) and reads == ["small.yml"]
    assert mod.file_version(big) == version
    big.write_text("time,value\n0,2\n")
    os.utime(big, ns=(1, 1))
    assert mod.file_version(big) != version and reads == ["small.yml"]
    assert mod.file_version(tmp_path / "none.csv") is None


def test_keys_lint_and_params(folder):
    keys = folder.keys("limits/scenario")
    assert {"key": "limits.max", "value": "5", "origin": "limits/limits.yml"} in keys["keys"]
    assert keys["origin"] == "dictionaries of limits/utests.yml"
    assert folder.lint(SCN)["problems"] == []
    # the text being typed, not saved: an unknown helper, a field misspelled
    text = folder.read(SCN)["content"].replace('param("value").max()', 'nosuch(param("value"))') \
        .replace("compOperator", "compOperatr")
    result = folder.lint(SCN, text)
    messages = {(p["entry"], p["field"]): p["message"] for p in result["problems"]}
    assert "unknown name 'nosuch'" in messages[("value_max", "expression_left")]
    assert ("value_max", "compOperatr") in messages
    assert all(p["file"] == SCN for p in result["problems"])
    assert result["data"] == ["limits/low"]           # the parameter names checked against the first case
    assert folder.read(SCN)["content"].count("compOperator") == 1     # nothing written
    assert "values.csv::value" in folder.params("limits/scenario")["params"]


def test_lint_without_the_keys(folder):
    """A key the dictionaries do not give: the values made of keys are not checked, and it is said."""
    (folder.root / "limits" / "limits.yml").write_text("other: 1\n")
    result = folder.lint(SCN)
    assert result["problems"] == [] and "not known" in result["notes"][0]


def test_describe_is_cached(folder):
    first = folder.describe("limits/scenario")
    assert "assert_compare" in first["criteria"] and first["scenario_schema"]["$defs"]
    assert folder.describe("limits/scenario") is first


def test_unit_tests_in_the_background(folder):
    started = folder.start_utests("limits/utests.yml")
    assert started["cases"] == ["low", "high", "lowered_limit"]
    state = wait_job(folder, started["job"])
    assert state["error"] is None and set(state["results"]) == {"low", "high", "lowered_limit"}
    report = state["report"]
    assert report["ok"] and report["coverage"] == {"value_max": "covered"}
    assert report["utests"] == "limits/utests.yml" and report["scenario"] == "limits/scenario"
    high = report["cases"]["high"]
    assert high["checks"]["value_max"]["got"] == "FAILED" and high["report"] == "high/results/pytest_report.html"
    assert folder.job_file(started["job"], high["report"]).read_text().startswith("<")
    with pytest.raises(NotFound):
        folder.job_file(started["job"], "../../x")
    # the last complete run, for the overview
    assert folder.overview()["utests"][0]["last"]["fully_covered"] is True
    assert folder.last_report("limits/utests.yml")["job"] == started["job"]
    with pytest.raises(CriteriaError, match="no case nope"):
        folder.start_utests("limits/utests.yml", ["nope"])


def test_unit_tests_stopped(folder):
    started = folder.start_utests("limits/utests.yml")
    assert folder.stop_utests(started["job"])["stopping"] is True
    state = wait_job(folder, started["job"])
    stopped = [c for c in state["report"]["cases"].values() if c["error"] == "stopped"]
    assert stopped, state["report"]["cases"]
    assert folder.last_report("limits/utests.yml") is None     # a stopped run is not the last report


def test_mxp_edit_routes(folder):
    """The routes of the exploit mode of the testsuit app, through HTTP."""
    import uvicorn

    from testsuit.exploit.editor.standalone import create_app

    app = create_app(folder.root, plugins=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            requests.get(f"{url}/mode", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    try:
        assert requests.get(f"{url}/mode").json()["mode"] == "exploit"
        ov = requests.get(f"{url}/criteria").json()
        assert ov["scenarios"][0]["utests"] == ["limits/utests.yml"]
        doc = requests.get(f"{url}/criteria/files/{SCN}").json()
        r = requests.put(f"{url}/criteria/files/{SCN}", json={"content": doc["content"] + "\n", "base": doc["version"]})
        assert r.status_code == 200
        r = requests.put(f"{url}/criteria/files/{SCN}", json={"content": "x: 1\n", "base": doc["version"]})
        assert r.status_code == 409 and r.json()["current"]["content"] == doc["content"] + "\n"
        assert requests.get(f"{url}/criteria/files/../x").status_code in (400, 404)
        assert requests.get(f"{url}/criteria/files/limits/none.yml").status_code == 404
        lint = requests.post(f"{url}/criteria/lint", json={"path": SCN, "text": "a: {type: nosuch}\n"}).json()
        assert lint["problems"][0]["message"] == "unknown criterion 'nosuch'"
        runner = requests.post(f"{url}/criteria/runner/lint", json={"path": "c.yml", "text": "s:\n  testruns_path: nope\n"}).json()
        assert [p["message"] for p in runner["problems"]][0] == "scenario not found: nope"
        assert "assert_compare" in requests.get(f"{url}/criteria/describe", params={"scenario": "limits/scenario"}).json()["criteria"]
        job = requests.post(f"{url}/criteria/utests/jobs", json={"utests": "limits/utests.yml", "cases": ["high"]})
        assert job.status_code == 201
        jobId = job.json()["job"]
        for _ in range(600):
            state = requests.get(f"{url}/criteria/utests/jobs/{jobId}").json()
            if state["done"]:
                break
            time.sleep(0.2)
        assert state["report"]["ok"], state
        page = requests.get(f"{url}/criteria/utests/jobs/{jobId}/files/{state['report']['cases']['high']['report']}")
        assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
        assert requests.post(f"{url}/criteria/utests/last", json={"utests": "limits/utests.yml"}).json()["report"]["partial"] is True
    finally:
        server.should_exit = True
        thread.join(10)


def test_mxp_vscode_keeps_the_settings_there(folder):
    import json

    from testsuit.exploit.mexploit.vscode import SCHEMA_FILE, TASK_LABELS, UTEST_PLUGIN, setup_vscode
    vscode = folder.root / ".vscode"
    vscode.mkdir()
    (vscode / "settings.json").write_text(json.dumps({"editor.tabSize": 2, "yaml.schemas": {"other.json": "*.x.yml"},
                                                      "python.testing.pytestArgs": ["tests"]}))
    (vscode / "tasks.json").write_text(json.dumps({"version": "2.0.0", "tasks": [{"label": "mine"}, {"label": TASK_LABELS[0]}]}))
    for _ in range(2):                      # twice: nothing is added twice
        setup_vscode(folder.root, plugins=False)
    settings = json.loads((vscode / "settings.json").read_text())
    assert settings["editor.tabSize"] == 2 and settings["yaml.schemas"]["other.json"] == "*.x.yml"
    assert settings["yaml.schemas"][f".vscode/{SCHEMA_FILE}"] == ["*.mexploit.yml", "*.mexploit.yaml"]
    assert settings["python.testing.pytestArgs"] == ["tests", "-p", UTEST_PLUGIN]
    tasks = [t["label"] for t in json.loads((vscode / "tasks.json").read_text())["tasks"]]
    assert tasks == ["mine", *TASK_LABELS]
    schema = json.loads((vscode / SCHEMA_FILE).read_text())
    assert "crit.assert_compare" in schema["$defs"]
    # a settings file with comments is not overwritten
    (vscode / "settings.json").write_text('{\n  // mine\n  "a": 1\n}\n')
    with pytest.raises(ValueError, match="not plain JSON"):
        setup_vscode(folder.root, plugins=False)
    assert "// mine" in (vscode / "settings.json").read_text()


def test_mxp_lint_auto(folder):
    """mxp lint --auto: the keys of the unit tests, problems printed as the VSCode task reads them."""
    import re
    import subprocess
    import sys
    scn = folder.root / SCN
    scn.write_text(scn.read_text().replace("compOperator", "compOperatr"))
    out = subprocess.run([sys.executable, "-m", "testsuit.cli.mxp", "lint", "--auto", str(scn.parent)],
                         capture_output=True, text=True, cwd=folder.root)
    lines = [line for line in out.stdout.splitlines() if line.strip()]
    assert lines and all(re.match(r"^(.+?):(\d+): (error|warning): (.*)$", line) for line in lines), out.stdout
    assert "compOperatr" in out.stdout and lines[0].startswith(str(scn))


# ── Jinja includes ────────────────────────────────────────────────────────────────────────────────

INC = "limits/scenario/inc/max.inc.yml"


def split_with_include(service: CriteriaFolder, keys: bool = True) -> None:
    """The scenario of the limits, its value_max check moved to an included file (in a sub-folder)."""
    scn = service.root / SCN
    text = scn.read_text()
    head, _, rest = text.partition("value_max:")
    check, _, tail = rest.partition("\n\n")
    (service.root / INC).parent.mkdir()
    (service.root / INC).write_text("# the check of the limit\nvalue_max:" + check + "\n")
    scn.write_text(head + '{% include "inc/max.inc.yml" %}\n\n' + tail)
    if not keys:
        (service.root / INC).write_text((service.root / INC).read_text().replace('"{{ limits.max }}"', "5"))
        utests = service.root / "limits/utests.yml"
        utests.write_text(utests.read_text().replace("dictionaries: [limits.yml]\n", "")
                          .split("  lowered_limit:")[0])


def test_included_files_are_part_of_the_scenario(folder):
    split_with_include(folder)
    scn = folder.overview()["scenarios"][0]
    assert scn["files"] == [SCN] and scn["included"] == [INC]
    assert folder.scenario_folder(INC) == folder.root / "limits" / "scenario"
    assert folder.lint(SCN)["problems"] == []
    # a problem of the included file, on its own line, the file being typed
    text = (folder.root / INC).read_text().replace("compOperator", "compOperatr")
    problems = folder.lint(INC, text)["problems"]
    assert [(p["file"], p["line"], p["field"]) for p in problems if p["severity"] == "warning"] == \
        [(INC, 6, "compOperatr")]
    # after the include, the lines of the including file are its own
    (folder.root / SCN).write_text((folder.root / SCN).read_text().replace('param("value") * 2', "nosuch(1)"))
    problems = folder.lint(SCN)["problems"]
    line = (folder.root / SCN).read_text().split("\n").index("  expression: nosuch(1)") + 1
    assert [(p["file"], p["line"]) for p in problems] == [(SCN, line)]


def test_included_files_problems(folder):
    from testsuit.exploit.mexploit.lint import lint
    split_with_include(folder)
    scn = folder.root / SCN
    scn.write_text(scn.read_text() + '{% include "nope.yml" %}\n{% include "nope.yml" ignore missing %}\n')
    (folder.root / "limits/scenario/inc/self.inc.yml").write_text('{% include "inc/self.inc.yml" %}\n')
    scn.write_text(scn.read_text() + '{% include "inc/self.inc.yml" %}\n')
    (folder.root / "limits/scenario/inc/also.mexploit.yml").write_text("")
    scn.write_text(scn.read_text() + '{% include "inc/also.mexploit.yml" %}\n')
    messages = [(Path(p.file).name, p.message) for p in lint(scn, (), {"limits.max": 5}, plugins=False)]
    assert ("1_limits.mexploit.yml", f"included file 'nope.yml' not found in {scn.parent}") in messages
    assert ("self.inc.yml", "'inc/self.inc.yml' is included in itself") in messages
    assert any(m.startswith("'inc/also.mexploit.yml' is also a scenario file") for _, m in messages)
    assert len(messages) == 3


def test_unit_tests_of_a_scenario_with_includes(folder):
    split_with_include(folder)
    state = wait_job(folder, folder.start_utests("limits/utests.yml")["job"])
    report = state["report"]
    assert state["error"] is None and report["ok"], report
    assert report["coverage"] == {"value_max": "covered"}     # the check of the included file


def test_unit_tests_include_without_keys(folder):
    from testsuit.exploit.mexploit.utest import load_utests, render_scenario
    split_with_include(folder, keys=False)
    utests = load_utests(folder.root / "limits/utests.yml")
    target = folder.root / "rendered"
    render_scenario(utests, utests.cases["high"], target)
    text = (target / "1_limits.mexploit.yml").read_text()
    assert "{%" not in text and "value_max:" in text and "expression_right: 5" in text
    state = wait_job(folder, folder.start_utests("limits/utests.yml")["job"])
    assert state["error"] is None and state["report"]["ok"], state["report"]


def test_loops_lines_and_entries(folder):
    """A Jinja loop: problems on the lines written, after the loop too; one entry per pass, as they run."""
    scn = folder.root / SCN
    scn.write_text(scn.read_text() + """
{% for p in ["value", "other"] %}
{{ p }}_cp:
  type: computed_param
  expression: |
    x = param("{{ p }}")
    return nosuch(x)
{% endfor %}

after_loop:
  type: assert
  expression: cp.nope > 1
""")
    lines = scn.read_text().split("\n")
    result = folder.lint(SCN)
    got = sorted((p["line"], p["entry"]) for p in result["problems"] if p["severity"] == "error")
    loop = lines.index("  expression: |") + 1
    assert got == [(loop, "other_cp"), (loop, "value_cp"), (lines.index("  expression: cp.nope > 1") + 1, "after_loop")]
    entries = [(e["name"], e["line"]) for e in result["entries"]]
    assert entries[-3:] == [("value_cp", lines.index("{{ p }}_cp:") + 1), ("other_cp", lines.index("{{ p }}_cp:") + 1),
                            ("after_loop", lines.index("after_loop:") + 1)]
    assert entries[0] == ("value_max", 2)


RUNNER = """# Exploitation of the limits
name: Limits campaign
dictionaries: [values.yml]
defaultDataPath: limits/high
minDate: 3
nominal:
  testruns_path: limits/scenario
  maxDate: 10
"""


def test_overview_lists_exploit_runner_configurations(folder):
    """The exploit_runner configurations of the folder (YAML files of sessions with a testruns_path) are listed with
    their sessions; other YAML files, scenarios and unit tests are not."""
    (folder.root / "values.yml").write_text("limits: {max: 7}\n")
    (folder.root / "campaign.yml").write_text(RUNNER)
    (folder.root / "other.yml").write_text("a: {b: 1}\nnote: testruns_path is a word here\n")
    ov = folder.overview()
    assert ov["runner_configs"] == [{"path": "campaign.yml", "name": "Limits campaign", "sessions": ["nominal"],
                                     "dictionaries": ["values.yml"], "scenarios": {"nominal": "limits/scenario"}}]
    # one that does not read as a configuration any more stays listed, with its error, to be fixed
    (folder.root / "broken.yml").write_text("name: Broken\ns:\n  testruns_path: limits/scenario\n  minDate: [\n")
    (folder.root / "emptied.yml").write_text("name: Emptied\ntestruns_path: limits/scenario\n")      # not in a session
    found = {r["path"]: r for r in folder.overview()["runner_configs"]}
    assert found["broken.yml"]["error"].startswith("not YAML") and found["broken.yml"]["sessions"] == []
    assert found["emptied.yml"]["error"] == "no session with a testruns_path" and found["emptied.yml"]["name"] == "Emptied"
    assert "other.yml" not in found
    # a *.runner.yml file is one whatever it holds: its sessions all removed, its name left
    (folder.root / "campaign.runner.yml").write_text("name: Kept\n")
    (folder.root / "fresh.runner.yml").write_text("")
    found = {r["path"]: r for r in folder.overview()["runner_configs"]}
    assert found["campaign.runner.yml"]["name"] == "Kept" and found["campaign.runner.yml"]["error"] == "no session with a testruns_path"
    assert found["fresh.runner.yml"]["sessions"] == []
    assert not any(d["path"].endswith(".runner.yml") for d in folder.overview()["dictionaries"])


def test_overview_lists_dictionaries(folder):
    """The dictionaries of the folder, each with who names it (here an exploit_runner configuration); in the exploit
    mode (outside), also the YAML mappings named by nothing yet, outside the test definitions' folders."""
    (folder.root / "values.yml").write_text("limits: {max: 7}\nother: 1\n")
    (folder.root / "campaign.yml").write_text(RUNNER)
    (folder.root / "loose.yml").write_text("a: 1\n")
    (folder.root / "list.yml").write_text("- 1\n")
    dicts = folder.overview()["dictionaries"]
    assert {"path": "values.yml", "used_by": ["campaign.yml"], "keys": ["limits", "other"]} in dicts
    assert not any(d["path"] == "loose.yml" for d in dicts)
    folder.outside = True
    paths = [d["path"] for d in folder.overview()["dictionaries"]]
    assert "loose.yml" in paths and "list.yml" not in paths and "campaign.yml" not in paths


def test_runner_lint(folder):
    """The problems of an exploit_runner configuration, on its text not saved yet, each on its line; and the test runs
    each session finds."""
    (folder.root / "values.yml").write_text("limits: {max: 7}\n")
    (folder.root / "campaign.yml").write_text(RUNNER)
    ok = folder.runner_lint("campaign.yml")
    assert ok["problems"] == []
    assert ok["sessions"] == [{"name": "nominal", "testruns_path": "limits/scenario", "testruns": ["limits/scenario"],
                               "exists": True}]
    text = RUNNER.replace("values.yml", "gone.yml").replace("defaultDataPath: limits/high\n", "").replace("maxDate", "maxdate") \
        + "speling: 1\nsecond:\n  testruns_path: limits/nope\n  defaultDataPath: testrun_path(nominal)/x.h5\nthird: {}\n" \
        + "old:\n  testruns_path: limits/scenario\n  data_path: limits/high\n"
    lint = folder.runner_lint("campaign.yml", text)
    found = {(p["entry"], p["field"]): p for p in lint["problems"]}
    assert found[(None, "dictionaries")]["message"] == "dictionary not found: gone.yml" and found[(None, "dictionaries")]["line"] == 3
    assert found[("nominal", "maxdate")]["severity"] == "warning" and found[("nominal", "maxdate")]["line"] == 7
    assert not any(p["entry"] == "nominal" and "data" in p["field"] for p in lint["problems"])   # no data: given when run
    assert found[("old", "data_path")]["message"].startswith("'data_path' of a session is now 'defaultDataPath'")
    assert found[(None, "speling")]["severity"] == "warning"
    assert found[("second", "testruns_path")]["message"] == "scenario not found: limits/nope"
    assert ("second", "defaultDataPath") not in found          # a result of an earlier session: not checked
    assert found[("third", "testruns_path")]["message"].startswith("session 'third' has no testruns_path")
    assert folder.runner_lint("campaign.yml", "a: [")["problems"][0]["message"].startswith("not YAML")
    assert folder.runner_lint("campaign.yml", "name: x\n")["problems"][0]["message"].startswith("no session")
    renamed = folder.runner_lint("campaign.yml", RUNNER.replace("defaultDataPath", "data_path"))["problems"]
    assert [p["message"] for p in renamed if p["field"] == "data_path" and not p["entry"]][0].startswith("'data_path' at the top is now 'defaultDataPath'")


def test_runner_lint_outside_the_folder(folder, tmp_path):
    """A path outside the folder is checked only when the folder says so (the exploit mode, on the user's machine)."""
    text = f"defaultDataPath: {tmp_path / 'nope'}\ns:\n  testruns_path: limits/scenario\n"
    assert folder.runner_lint("campaign.yml", text)["problems"] == []
    folder.outside = True
    assert folder.runner_lint("campaign.yml", text)["problems"][0]["message"].startswith("data not found")
