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

"""Editor mode of the sequencer (README section 13.2): comment-keeping YAML edits, editing sessions on clones of
the lab and tests repositories, their checks and helpers, and pushing to the upstream repository."""
import json
import logging
import shutil
import subprocess
import time
from pathlib import Path

import pytest
import yaml
from sequencer_t import Bench

from testsuit.sequencer import yamledit
from testsuit.sequencer.config import Config
from testsuit.sequencer.editor import Editor
from testsuit.sequencer.editor_schemas import schemas
from testsuit.sequencer.sequencer import Sequencer, SequencerError

# ── yamledit ────────────────────────────────────────────────────────────

TEXT = """\
# A test definition
id: count            # kept
name: Count
pipeline:
  phases:
    - id: run
      steps:
        - {id: start, slot: dut, do: start}
        - id: wait     # a comment on a step
          delay: 1s
          needs: [start]
"""


def test_round_trip_is_identical():
    assert yamledit.merge(TEXT, yaml.safe_load(TEXT)) == TEXT


def test_merge_keeps_comments_and_style():
    data = yaml.safe_load(TEXT)
    data["name"] = "Counter"
    data["pipeline"]["phases"][0]["steps"][1]["delay"] = "2s"
    data["pipeline"]["phases"][0]["steps"].append({"id": "stop", "slot": "dut", "do": "stop", "needs": ["wait"]})
    out = yamledit.merge(TEXT, data)
    assert yaml.safe_load(out) == data
    assert "# A test definition" in out and "id: count            # kept" in out
    assert "- id: wait     # a comment on a step" in out and "delay: 2s" in out
    # the new step takes the flow style of its siblings? the first one is flow, the second block: either is
    # fine, but only the changed lines differ
    changed = [line for line in out.splitlines() if line not in TEXT.splitlines()]
    assert len(changed) <= 6, changed


def test_merge_keeps_lists_indented_as_written():
    # lists right under their key ("- a"), as PyYAML writes them, while the dump indents them
    text = "inputs:\n- source: a.txt   # first\n  target: a\n- source: b.txt\n  target: b\nother: 1\n"
    data = {"inputs": [{"source": "a.txt", "target": "a"}, {"source": "c.txt", "target": "b"}, {"source": "d"}],
            "other": 1}
    merged = yamledit.merge(text, data)
    assert yaml.safe_load(merged) == data
    assert merged.startswith("inputs:\n- source: a.txt   # first\n  target: a\n- source: c.txt\n"), merged


def test_merge_writes_several_lines_as_a_block():
    """A string of several lines from a form (a jq expression with a def) is written as a "|" block, read back the
    same; one a block cannot keep exactly (blanks at an end of line) stays a quoted string."""
    text = "options:\n  list: {url: items, items: '.data[]'}\n  fields:\n    id: .id\n"
    jq = 'def find(f): .. | objects | select(f);\n[find(.type == "folder") | .name] | join("/")'
    data = {"options": {"list": {"url": "items", "items": jq}, "fields": {"id": ".id", "path": jq, "title": "a \nb"}}}
    merged = yamledit.merge(text, data)
    assert yaml.safe_load(merged) == data, merged
    assert '    path: |-\n      def find(f): .. | objects | select(f);\n      [find(.type' in merged, merged
    assert 'title: "a \\nb"' in merged, merged
    assert yamledit.merge(merged, data) == merged


def test_merge_empties_a_mapping_or_a_list():
    """Removing the last item of a commented block leaves "key: {}" (or "[]"), not a bare "{}" line (a broken file)."""
    text = ("all:\n  hosts:                 # ad hoc components (no stage)\n    abc:\n      ansible_host: 10.0.1.2\n"
            "      tsq_role: plop\n  children:\n    st:\n      hosts: {x: {}}\n")
    data = yaml.safe_load(text)
    data["all"]["hosts"] = {}
    merged = yamledit.merge(text, data)
    assert yaml.safe_load(merged) == data
    assert "  hosts: {}" in merged and "# ad hoc components" in merged and "\n{}" not in merged, merged
    text = "steps:              # the steps\n  - id: a\n    run: true\nother: 1\n"
    merged = yamledit.merge(text, {"steps": [], "other": 1})
    assert yaml.safe_load(merged) == {"steps": [], "other": 1} and "steps: []" in merged, merged


def test_merge_keeps_a_renamed_key_as_written():
    text = ("types:\n  sim:   # the simulator\n    # how it starts\n    start: {run: \"go\"}\n"
            "    checks:\n      - {id: a, run: \"x\"}\n  other: {}\n")
    data = yaml.safe_load(text)
    data["types"] = {"simx": data["types"]["sim"], "other": {}}
    merged = yamledit.merge(text, data)
    assert yaml.safe_load(merged) == data
    assert merged == text.replace("  sim:   #", "  simx:  #"), merged          # the comment stays in its column


def test_merge_matches_list_items_by_id():
    data = yaml.safe_load(TEXT)
    steps = data["pipeline"]["phases"][0]["steps"]
    steps.reverse()                                  # same items, another order: comments follow their item
    out = yamledit.merge(TEXT, data)
    assert yaml.safe_load(out) == data
    assert "- id: wait     # a comment on a step" in out


def test_merge_breaks_an_alias_only_where_it_changes():
    text = "a: &shared\n  x: 1\n  y: 2\nb: *shared\nc: *shared\n"
    data = json.loads(json.dumps(yaml.safe_load(text)))     # as a form sends it: no shared objects
    data["b"]["x"] = 5
    out = yamledit.merge(text, data)
    assert yaml.safe_load(out) == {"a": {"x": 1, "y": 2}, "b": {"x": 5, "y": 2}, "c": {"x": 1, "y": 2}}
    assert "c: *shared" in out


def test_locate_and_syntax_error():
    assert yamledit.locate(TEXT, ["pipeline", "phases", 0, "steps", 1, "delay"])[0] == 10
    error = yamledit.syntax_error("a: [1, 2\nb: 3\n")
    assert error and error["line"] >= 1
    assert yamledit.syntax_error(TEXT) is None


# ── editing sessions ────────────────────────────────────────────────────

CREDS = {"username": "ada", "password": "token"}     # a push needs the user's own: unused by a local upstream


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


class Repos:
    """The bench lab and datapack in one repository, with a bare upstream; tsqd has a clone of each."""

    def __init__(self, root: Path):
        bench = Bench(root / "work")
        work = root / "work"
        (work / ".gitignore").write_text(".current_datapack/\n")
        git(work, "init", "-q", "-b", "main")
        git(work, "add", "-A")
        git(work, "commit", "-qm", "init")
        git(work, "tag", "v1")
        git(root, "init", "-q", "--bare", "-b", "main", "upstream.git")
        git(work, "push", "-q", str(root / "upstream.git"), "main", "--tags")
        git(root, "clone", "-q", "upstream.git", "lab-clone")
        git(root / "lab-clone", "checkout", "-q", "v1")     # a lab on a tag
        git(root, "clone", "-q", "upstream.git", "tests-clone")
        config = bench.config.model_dump(exclude={"file", "given"})
        config["lab"]["folder"] = str(root / "lab-clone" / "lab")
        config["server"] = {"editor": True, "workspaces": [str(root / "tests-clone" / "datapack")]}
        self.config = Config.model_validate(config)
        self.root = root
        self.editor = Editor(Sequencer(self.config))

    def upstream_file(self, path: str) -> str:
        return git(self.root / "upstream.git", "show", f"main:{path}")


@pytest.fixture
def repos(tmp_path):
    return Repos(tmp_path)


def test_exploit_step_criteria_checked(repos):
    """A criteria folder an exploit step names that does not exist: a problem of the test definition, and of the
    datapack before it is generated (paths relative to the test definition)."""
    editor = repos.editor
    session = editor.open("workspace0")
    testdef = {"id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
               "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
                   {"id": "start", "slot": "dut", "do": "start"},
                   {"id": "check", "needs": ["start"], "exploit": {"criteria": ["criteria/count", "criteria/gone"],
                                                                   "data": ["run:dut/output/*.csv"]}}]}]}}
    editor.write(session, "testdef/count/criteria/count/count.mexploit.yml", content="ok:\n  type: assert\n  expression: 1 == 1\n")
    written = editor.write(session, "testdef/count/testdef.yml", data=testdef)
    errors = [p["message"] for p in written["problems"] if p["severity"] == "error"]
    assert errors == ["step 'check': criteria 'criteria/gone' not found (exploit criteria are scenario folders, "
                      "relative to the test definition)"]
    assert [p for p in editor.run_problems(session, "testdef/count/testdef.yml") if p.startswith("criteria:")] == \
        ["criteria: " + errors[0]]
    overview = editor.criteria(session).overview()
    assert overview["scenarios"][0]["used_by"] == [{"testdef": "testdef/count/testdef.yml", "phase": "run", "id": "check"}]

def test_step_params_and_exploit_keys_checked(repos):
    """A do: step's with: against the parameters its role declares; an exploit step's with: (no override of a key
    of the test, a warning for a plain key) and the keys its criteria read that nothing defines."""
    editor = repos.editor
    session = editor.open("workspace0")
    testdef = {"id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
               "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
                   {"id": "start", "slot": "dut", "do": "start", "with": {"speed": 2}},
                   {"id": "check", "needs": ["start"], "with": {"params.least": "{{ min_count }}", "extra": 1},
                    "exploit": {"criteria": ["criteria/count"], "data": ["run:dut/output/*.csv"]}},
                   {"id": "over", "needs": ["start"], "with": {"min_count": 1},
                    "exploit": {"criteria": ["criteria/count"], "data": ["run:dut/output/*.csv"]}}]}]}}
    editor.write(session, "testdef/count/criteria/count/count.mexploit.yml",
                 content="ok:\n  type: assert\n  expression: '{{ params.least }} >= {{ params.most }}'\n")
    problems = editor.write(session, "testdef/count/testdef.yml", data=testdef)["problems"]
    messages = {(p["severity"], p["message"]) for p in problems}
    assert ("error", "phase 'run', step 'start': command 'start' has no parameter 'speed' (it declares none)") in messages
    assert any(sev == "warning" and "'extra' is not a 'params.*' key" in m for sev, m in messages), messages
    assert any(sev == "error" and "step 'over': 'with' key 'min_count' is a key of the test" in m for sev, m in messages)
    assert any(sev == "error" and "step 'check': criteria 'criteria/count' (count.mexploit.yml) read 'params.most'" in m
               for sev, m in messages), messages
    assert not any("params.least" in m for _, m in messages)
    run = editor.run_problems(session, "testdef/count/testdef.yml")
    assert any(p.startswith("exploit: ") and "params.most" in p for p in run)
    assert not any("'extra'" in p for p in run)                       # a warning does not stop the generation
    # the exploit step form: the keys its criteria read that nothing defines, to give in its with:
    keys = editor.exploit_keys(session, "testdef/count/testdef.yml", ["criteria/count"], {"params.least": 1})
    assert keys["missing"] == [{"key": "params.most", "criteria": "criteria/count", "file": "count.mexploit.yml"}]
    assert keys["problems"] == [] and keys["warnings"] == []
    keys = editor.exploit_keys(session, "testdef/count/testdef.yml", ["criteria/count"], {"min_count": 1})
    assert "is a key of the test" in keys["problems"][0]
    assert {m["key"] for m in keys["missing"]} == {"params.least", "params.most"}


def test_exploit_step_config_checked(repos):
    """An exploit step naming an exploit_runner configuration: the criteria of its sessions and its dictionaries
    checked as the step's, the keys its dictionaries and keys give defined for its criteria."""
    editor = repos.editor
    session = editor.open("workspace0")
    testdef = {"id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
               "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
                   {"id": "start", "slot": "dut", "do": "start"},
                   {"id": "check", "needs": ["start"], "exploit": {"config": "criteria/count.runner.yml",
                                                                   "data": ["run:dut/output/*.csv"]}}]}]}}
    editor.write(session, "testdef/count/criteria/count/count.mexploit.yml",
                 content="ok:\n  type: assert\n  expression: '{{ params.least }} >= {{ limits.most }}'\n")
    editor.write(session, "testdef/count/criteria/count.runner.yml",
                 content="dictionaries: [limits.yml, gone.yml]\nkeys: {params.least: 3}\n"
                         "counting: {testruns_path: count}\nother: {testruns_path: nope}\n")
    editor.write(session, "testdef/count/criteria/limits.yml", content="limits: {most: 2}\n")
    written = editor.write(session, "testdef/count/testdef.yml", data=testdef)
    errors = sorted(p["message"] for p in written["problems"] if p["severity"] == "error")
    assert errors == ["step 'check': criteria 'criteria/nope' of 'criteria/count.runner.yml' not found (a session's "
                      "testruns_path, relative to the configuration)",
                      "step 'check': dictionary 'criteria/gone.yml' of 'criteria/count.runner.yml' not found"], errors
    keys = editor.exploit_keys(session, "testdef/count/testdef.yml", [], {}, config="criteria/count.runner.yml")
    assert keys["missing"] == [] and keys["sessions"] == {"counting": "criteria/count", "other": "criteria/nope"}
    editor.write(session, "testdef/count/criteria/count.runner.yml", content="counting: {testruns_path: count}\n")
    keys = editor.exploit_keys(session, "testdef/count/testdef.yml", [], {}, config="criteria/count.runner.yml")
    assert {m["key"] for m in keys["missing"]} == {"params.least", "limits.most"}
    keys = editor.exploit_keys(session, "testdef/count/testdef.yml", [], {}, config="criteria/gone.runner.yml")
    assert "not found" in keys["problems"][0]


def test_workspace_session(repos):
    editor = repos.editor
    session = editor.open("workspace0")
    assert session.branch == "main" and session.kind == "workspace"
    kinds = {f["path"]: f["kind"] for f in editor.tree(session)}
    assert kinds["setup/bench_setup.yml"] == "setup" and kinds["setup/globals.yml"] == "dictionary"

    # a test definition, written as data: checked, then the helpers
    testdef = {"id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
               "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
                   {"id": "start", "slot": "dut", "do": "start"},
                   {"id": "wait", "delay": "{{ duration }}", "needs": ["start"]},
                   {"id": "stop", "slot": "dut", "do": "stop", "needs": ["wait"]}],
                   # comment cards: notes, checked as such and never read for keys
                   "comments": [{"text": "Why **wait**: {{ nowhere }}", "x": 10, "y": 200}, "short note", {"text": " "},
                                {"text": "pinned", "step": "wait", "x": 0, "y": -60, "color": "blue"}]}]}}
    written = editor.write(session, "testdef/count/testdef.yml", data=testdef)
    assert written["kind"] == "testdef"
    # its criteria: a kind of their own, and the criteria editor's services on the session's folder
    scn = editor.write(session, "testdef/count/criteria/count/count.mexploit.yml",
                       content="ok:\n  type: assert\n  expression: 1 == 1\n")
    assert scn["kind"] == "criteria"
    overview = editor.criteria(session).overview()
    assert [(s["path"], s["testdef"]) for s in overview["scenarios"]] == [("testdef/count/criteria/count", "testdef/count/testdef.yml")]
    assert editor.criteria(session).lint("testdef/count/criteria/count/count.mexploit.yml")["problems"] == []
    editor.delete(session, "testdef/count/criteria")
    assert not [p for p in written["problems"] if p["severity"] == "error"], written["problems"]
    assert not [p for p in editor.validate(session)["problems"] if p["severity"] == "error"]

    palette = editor.palette(session, "testdef/count/testdef.yml")
    assert {"start", "stop", "ready", "deploy"} <= set(palette["slots"]["dut"]["commands"])
    start_cmd = palette["slots"]["dut"]["commands"]["start"]
    assert start_cmd["from"] == "role dut" and start_cmd["description"] == "Starts the counter."
    assert start_cmd["implementations"]["counter_1"]["from"] == "class counter_host"
    flat = editor.flatten(session, "testdef/count/testdef.yml")
    start = next(s for s in flat["phases"][0]["steps"] if s["id"] == "start")
    assert start["targets"][0]["concrete"] == "counter_1" and "app.sh" in str(start["targets"][0]["command"])
    top = {"group": "", "part": "steps"}
    assert flat["phases"][0]["comments"] == [{"text": "Why **wait**: {{ nowhere }}", "step": None, "color": None, **top},
                                             {"text": "short note", "step": None, "color": None, **top},
                                             {"text": "pinned", "step": "wait", "color": "blue", **top}]
    assert not flat["key_problems"]
    # a card pinned to a step the phase does not have: a warning on its line
    testdef["pipeline"]["phases"][0]["comments"].append({"text": "lost", "step": "gone"})
    pinned = editor.write(session, "testdef/count/testdef.yml", data=testdef)["problems"]
    assert [(p["severity"], p["message"]) for p in pinned] == [
        ("warning", "phase 'run': comment 5 is pinned to unknown step 'gone' (it is shown free)")], pinned
    testdef["pipeline"]["phases"][0]["comments"].pop()
    editor.write(session, "testdef/count/testdef.yml", data=testdef)

    keys = {k["key"]: k for k in editor.keys(session, "testdef/count/testdef.yml")["keys"]}
    assert keys["min_count"]["value"] == "3" and keys["min_count"]["origin"].endswith("globals.yml")
    preview = editor.preview(session, "testdef/count/testdef.yml", "setup/files/check.sh")
    assert preview["ok"] and "min 3" in preview["text"] and preview["slot"] == "analysis"

    # a run-time key in an input template: said to be one, not a bare 'undefined'
    check = session.folder / "setup/files/check.sh"
    original = check.read_text()
    check.write_text(original + "# on {{ component.host }}\n")
    preview = editor.preview(session, "testdef/count/testdef.yml", "setup/files/check.sh")
    assert not preview["ok"] and "run-time key" in preview["error"] and "slot.*" in preview["error"], preview
    check.write_text(original)

    # an unknown command is a problem of the step, located in the file
    testdef["pipeline"]["phases"][0]["steps"][0]["do"] = "launch"
    problems = editor.write(session, "testdef/count/testdef.yml", data=testdef)["problems"]
    assert any("launch" in p["message"] for p in problems)
    testdef["pipeline"]["phases"][0]["steps"][0]["do"] = "start"
    editor.write(session, "testdef/count/testdef.yml", data=testdef)

    generated = editor.generate(session, "testdef/count/testdef.yml")
    assert generated["ok"], generated
    assert "datapack.yml" in {f["path"] for f in generated["files"]}
    assert editor.generated(session, generated["name"]).is_file()

    # push in the user's name, with a tag
    diff = editor.diff(session)
    assert [f["path"] for f in diff["files"]] == ["datapack/testdef/count/testdef.yml"]
    pushed = editor.push(session, "Add the count test", "Ada", "ada@example.com", tag="v2", credentials=CREDS)
    assert pushed["ok"], pushed
    assert "id: count" in repos.upstream_file("datapack/testdef/count/testdef.yml")
    assert git(repos.root / "upstream.git", "log", "-1", "--format=%an <%ae> %s", "v2").strip() == \
        "Ada <ada@example.com> Add the count test"


def test_datapacks_synthesis_and_baseline(repos, tmp_path):
    editor = repos.editor
    session = editor.open("workspace0", local=True)
    # a dataset from a git repository, its version written as a key of a setup dictionary
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.txt").write_text("a\n")
    git(data, "init", "-q", "-b", "main")
    git(data, "add", "-A")
    git(data, "commit", "-qm", "data")
    for tag in ("v1.9.0", "v1.10.0"):
        git(data, "tag", tag)
    setup = yaml.safe_load(editor.read(session, "setup/bench_setup.yml")["content"])
    setup["datarepositories"] = [{"id": "repo", "path": str(tmp_path / "datarepo"), "datasources": [
        {"id": "src", "importer": "git", "source": str(data), "datasets": [{"id": "ds", "version": "{{ data_version }}"}]}]}]
    editor.write(session, "setup/bench_setup.yml", data=setup)
    editor.write(session, "setup/globals.yml",
                 content="duration: 0.5s\nmin_count: 3\ndata_version: v1.9.0   # the data in use\n")
    editor.write(session, "testdef/count/testdef.yml", data={
        "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
        "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [{"id": "start", "slot": "dut", "do": "start"}]}]}})

    quick = editor.synthesis(session, "testdef/count/testdef.yml", versions=False)   # the versions listed after
    assert quick["baseline"][0]["versions_pending"] and quick["baseline"][0]["versions"] is None
    listed = editor.versions(quick["baseline"][0]["importer"], quick["baseline"][0]["source"])
    assert listed["versions"] == ["v1.10.0", "v1.9.0", "main"] and listed["error"] is None
    found = editor.synthesis(session, "testdef/count/testdef.yml")
    assert not found["baseline"][0]["versions_pending"]                 # listed less than a minute ago: kept
    # the checks before generating, one at a time: the same problems as the synthesis in one go
    split = editor.synthesis(session, "testdef/count/testdef.yml", versions=False, run_checks=False)["problems"]
    assert split + editor.run_problems(session, "testdef/count/testdef.yml") == found["problems"]
    assert not [p for p in found["problems"] if p.startswith("keys:")]

    # the keys the commands of the steps read: those that nothing defines at run time are listed
    testdef = yaml.safe_load(editor.read(session, "testdef/count/testdef.yml")["content"])
    testdef["pipeline"]["phases"][0]["steps"] += [
        {"id": "known", "slot": "dut", "run": "echo {{ min_count }} {{ slot.id }} {{ component.vars }} {{ params }} {{ run.id }}",
         "env": {"WHERE": "{{ lab.hosts }}"}},
        {"id": "unknown", "slot": "dut", "run": "echo {{ nowhere.speed }}", "env": {"X": "{{ slot.nothing }}"}},
        {"id": "phase_wide", "run": "echo {{ slot.id }}"}]
    editor.write(session, "testdef/count/testdef.yml", data=testdef)
    keys = [p for p in editor.run_problems(session, "testdef/count/testdef.yml") if p.startswith("keys:")]
    assert keys == ["keys: phase 'run', step 'unknown': its 'run' on slot 'dut' reads 'nowhere.speed', which no "
                    "dictionary nor run-time key defines: define it in a dictionary, set it by hand when generating, or declare it in "
                    "the user_keys of the test definition",
                    "keys: phase 'run', step 'unknown': its 'run' on slot 'dut' reads 'slot.nothing', which no "
                    "dictionary nor run-time key defines",
                    "keys: phase 'run', step 'phase_wide': its 'run' reads 'slot.id', which no "
                    "dictionary nor run-time key defines"], keys
    # those that can be set by hand for the generation are proposed (not those of the run: slot.*...), and a key
    # set by hand is defined for the commands
    checks = editor.run_checks(session, "testdef/count/testdef.yml")
    assert checks["missing_keys"] == ["nowhere.speed"]
    checks = editor.run_checks(session, "testdef/count/testdef.yml", by_hand={"nowhere.speed": "3"})
    assert checks["missing_keys"] == [] and not any("nowhere.speed" in p for p in checks["problems"])
    assert any("slot.nothing" in p for p in checks["problems"])
    # declared as given at each generation (user_keys): defined for the checks, listed for the Generate form
    editor.write(session, "testdef/count/testdef.yml", data={**testdef, "user_keys": {"nowhere.speed": {"choices": [1, 2]}}})
    assert editor.run_checks(session, "testdef/count/testdef.yml")["missing_keys"] == []
    assert editor.keys(session, "testdef/count/testdef.yml")["user_keys"] == {"nowhere.speed": {"description": "", "choices": [1, 2]}}
    assert editor.slot_keys(session, "testdef/count/testdef.yml", "dut")["generation_origins"]["nowhere.speed"]["from"].startswith(
        "given at each generation")
    testdef["pipeline"]["phases"][0]["steps"] = testdef["pipeline"]["phases"][0]["steps"][:1]
    editor.write(session, "testdef/count/testdef.yml", data=testdef)

    # the keys explorer of a slot: at generation, and in its commands on the lab component it would be bound to
    explored = editor.slot_keys(session, "testdef/count/testdef.yml", "dut")
    assert explored["generation"]["min_count"] == 3 and explored["generation"]["slot"]["id"] == "dut"
    assert explored["component"] and explored["run"]["component"]["id"] == explored["component"]
    assert explored["run"]["slot"]["component"] == explored["component"] and "min_count" not in explored["run"]
    assert "lab" in explored["run"] and "succeeded('<step>')" in explored["run_functions"]
    origins = explored["generation_origins"]
    assert origins["min_count"]["from"] == "setup/globals.yml" and origins["testdef.id"]["from"] == "built in"
    assert explored["run_origins"]["component"]["from"].startswith("the lab component")
    # the lab stage and component it is bound to can be chosen, among those that fit the slot
    assert explored["stages"] == ["bench_1", "bench_2"] and explored["components"] == [explored["component"]]
    other = editor.slot_keys(session, "testdef/count/testdef.yml", "dut", stage="bench_2")
    assert other["stage"] == "bench_2" and other["run"]["stage"]["id"] == "bench_2"
    assert other["component"] in other["components"] and other["component"] != explored["component"]
    assert editor.slot_keys(session, "testdef/count/testdef.yml", "dut", stage="nope")["stage"] == explored["stage"]
    assert editor.eval_key(session, "testdef/count/testdef.yml", "dut", "component.id", "run", stage="bench_2")["value"] == other["component"]
    # an expression on those keys, as a template would read it
    td = "testdef/count/testdef.yml"
    assert editor.eval_key(session, td, "dut", "min_count + 1") == {"value": 4, "error": None}
    host = explored["run"]["lab"]["components"][explored["component"]]["host"]
    assert editor.eval_key(session, td, "dut", "{{ lab.components[slots.dut.component].host }}", "run")["value"] == host
    assert "min_count" in editor.eval_key(session, td, "dut", "min_count", "run")["error"]
    assert editor.eval_key(session, td, "dut", "succeeded('x')", "run")["value"] == "<verdict>"
    assert editor.eval_key(session, td, "dut", "slot.id |")["error"]
    assert editor.eval_key(session, td, "dut", "slot.__class__.__mro__")["value"] is None     # sandboxed
    # a text holding {{ elsewhere than around it all: a template, rendered as a string
    assert editor.eval_key(session, td, "dut", "/tmp/{{ min_count + 1 }}-img") == {"value": "/tmp/4-img", "error": None, "template": True}
    assert editor.eval_key(session, td, "dut", "{{ min_count }}-{{ min_count }}")["value"] == "3-3"
    assert "nope" in editor.eval_key(session, td, "dut", "/tmp/{{ nope }}")["error"]
    editor.write(session, "testdef/count/override.yml", content="min_count: 5\n")    # a test definition dictionary
    testdef = yaml.safe_load(editor.read(session, "testdef/count/testdef.yml")["content"])
    editor.write(session, "testdef/count/testdef.yml", data={**testdef, "dictionaries": ["override.yml"]})
    origins = editor.slot_keys(session, "testdef/count/testdef.yml", "dut")["generation_origins"]
    assert origins["min_count"] == {"from": "testdef/count/override.yml", "overrides": [{"from": "setup/globals.yml", "value": "3"}]}
    editor.write(session, "testdef/count/testdef.yml", data=testdef)
    with pytest.raises(SequencerError, match="no slot 'nowhere'"):
        editor.slot_keys(session, "testdef/count/testdef.yml", "nowhere")
    assert found["testdef"]["id"] == "count" and found["testdef"]["setup_config"] == "bench"
    assert "dut" in {c["id"] for c in found["slots"]}
    assert any(i["files"] for c in found["slots"] for i in c["inputs"])
    dictionary = next(d for d in found["dictionaries"] if d["path"] == "setup/globals.yml")
    assert {"key": "min_count", "value": "3", "overridden_by": None} in dictionary["keys"]
    (ds,) = found["baseline"]
    assert ds["version"] == "v1.9.0" and ds["key"] == "data_version" and ds["defined_in"] == "setup/globals.yml"
    assert ds["editable"] and ds["versions"] == ["v1.10.0", "v1.9.0", "main"], ds

    assert ds["source"] == str(data) and ds["local_path"] == str((tmp_path / "datarepo" / "ds" / "v1.9.0").resolve())
    assert ds["repository_path"] == str((tmp_path / "datarepo").resolve()) and not ds["imported"]
    resolved = editor.datasets(session, "setup/bench_setup.yml")
    assert resolved["testdef"] == "testdef/count/testdef.yml" and resolved["datasets"][0]["version"] == "v1.9.0"
    assert editor.datasets(session, "setup/other.yml")["error"]

    changed = editor.set_version(session, "testdef/count/testdef.yml", "ds", "v1.10.0")
    assert changed["file"] == "setup/globals.yml"
    assert "data_version: v1.10.0  # the data in use" in editor.read(session, "setup/globals.yml")["content"]
    with pytest.raises(SequencerError, match="no dataset"):
        editor.set_version(session, "testdef/count/testdef.yml", "other", "v1")

    # generation in the background: the git output (stderr included) is in its log, line by line
    editor.set_version(session, "testdef/count/testdef.yml", "ds", "v404")
    job = editor.start_generate(session, "testdef/count/testdef.yml")["job"]
    lines, since, state = [], 0, {"done": False}
    for _ in range(300):
        state = editor.generation_job(session, job, since)
        lines += state["lines"]
        since = state["next"]
        if state["done"]:
            break
        time.sleep(0.1)
    assert state["done"] and not state["result"]["ok"] and "v404" in state["result"]["error"]
    assert any("v404" in line and "not found" in line.lower() for line in lines), lines
    assert any("git clone" in line and "failed" in line for line in lines), lines
    with pytest.raises(SequencerError, match="no generation"):
        editor.generation_job(session, "nope")


def _follow(editor, session, job):
    lines, since, state = [], 0, {"done": False}
    for _ in range(300):
        state = editor.generation_job(session, job, since)
        lines += state["lines"]
        since = state["next"]
        if state["done"]:
            break
        time.sleep(0.1)
    return state, lines


def test_generation_errors_and_stop(repos):
    editor = repos.editor
    session = editor.open("workspace0", local=True)
    editor.write(session, "testdef/count/testdef.yml", data={
        "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
        "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [{"id": "start", "slot": "dut", "do": "start"}]}]}})
    # the inputs of the dut are generated, but no step deploys them
    problems = editor.synthesis(session, "testdef/count/testdef.yml")["problems"]
    assert len(problems) == 1 and problems[0].startswith("inputs: slot 'dut': 2 input(s) generated for it, but no step deploys them"), problems
    deploy = {"id": "deploy", "slot": "dut", "do": "deploy"}
    editor.write(session, "testdef/count/testdef.yml", data={
        "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
        "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [deploy, {"id": "start", "slot": "dut", "do": "start"}]}]}})
    assert editor.synthesis(session, "testdef/count/testdef.yml")["problems"] == []
    # a push on the slot counts as deploying too
    editor.write(session, "testdef/count/testdef.yml", data={
        "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
        "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
            {"id": "push", "slot": "dut", "push": {"from": "data/dut/input", "to": "/tmp/in"}}, {"id": "start", "slot": "dut", "do": "start"}]}]}})
    assert not [p for p in editor.synthesis(session, "testdef/count/testdef.yml")["problems"] if p.startswith("inputs:")]
    setup = yaml.safe_load(editor.read(session, "setup/bench_setup.yml")["content"])
    inputs = setup["slot_classes"]["dut_app"]["configurations"]["standard"]["inputs"]

    # what the sequencer would refuse at posting (a phase naming a slot the setup does not have): listed before generating
    editor.write(session, "testdef/count/testdef.yml", data={
        "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
        "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench", "rig"], "slots": ["test_sequencer"],
                                 "steps": [deploy, {"id": "start", "slot": "dut", "do": "start"}]}]}})
    problems = editor.synthesis(session, "testdef/count/testdef.yml")["problems"]
    assert problems == ["pipeline: phase 'run': unknown stage slot 'rig' (setup stage_slots: bench)",
                        "pipeline: phase 'run': unknown slot 'test_sequencer' (setup ad hoc slots: analysis)"], problems
    # the same, on the setup file: a setup changed without the pipelines using it
    setup_warnings = [p["message"] for p in editor.check_file(session, "setup/bench_setup.yml")]
    assert "testdef/count/testdef.yml (bench): phase 'run': unknown stage slot 'rig' (setup stage_slots: bench)" in setup_warnings, setup_warnings
    editor.write(session, "testdef/count/testdef.yml", data={
        "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
        "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [deploy, {"id": "start", "slot": "dut", "do": "start"}]}]}})

    # a missing template: the error, in the result and as the last line of the log
    inputs[1]["source"] = "files/nope.txt"
    editor.write(session, "setup/bench_setup.yml", data=setup)
    state, lines = _follow(editor, session, editor.start_generate(session, "testdef/count/testdef.yml")["job"])
    assert state["done"] and "files/nope.txt' not found" in state["result"]["error"]
    assert lines[-1].startswith("ERROR: ") and "nope.txt" in lines[-1], lines

    # empty source and target (keys with an empty value): listed before generating, an error when generating,
    # skipped with a warning when generating anyway (lenient)
    editor.write(session, "setup/globals.yml", content="duration: 0.5s\nmin_count: 3\nempty: ''\n")
    inputs[0]["source"] = "{{ empty }}"
    inputs[1]["target"] = ""
    editor.write(session, "setup/bench_setup.yml", data=setup)
    problems = editor.synthesis(session, "testdef/count/testdef.yml")["problems"]
    assert any("input 1: empty source" in p for p in problems) and any("input 2: empty target" in p for p in problems), problems
    result = editor.generate(session, "testdef/count/testdef.yml")
    assert not result["ok"] and "input 1: empty source" in result["error"], result["error"]
    result = editor.generate(session, "testdef/count/testdef.yml", lenient=True)
    assert result["ok"], result["error"]
    assert len(result["datapack"]["skipped"]) == 2 and result["name"].endswith("_DRAFT")
    inputs[0]["source"] = "files/app.sh"
    inputs[1]["target"] = "conf.txt"

    # a generator script that never ends: its output comes live, and Stop ends it
    editor.write(session, "setup/files/slow.py", content="import signal, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                 "print('working', flush=True)\ntime.sleep(60)\n")
    inputs[1] = {"source": "files/conf.txt", "target": "conf.bin", "method": "generate", "generator": "files/slow.py"}
    editor.write(session, "setup/bench_setup.yml", data=setup)
    job = editor.start_generate(session, "testdef/count/testdef.yml")["job"]
    for _ in range(200):
        if any("| working" in line for line in editor.generation_job(session, job)["lines"]):
            break
        time.sleep(0.1)
    else:
        raise AssertionError(editor.generation_job(session, job)["lines"])
    started = time.monotonic()
    assert editor.stop_generation(session, job) == {"stopping": True}
    state, lines = _follow(editor, session, job)
    assert state["done"] and state["result"]["error"] == "Generation stopped." and time.monotonic() - started < 10
    assert any("[GENERATE]" in line and "conf.txt" in line for line in lines), lines
    assert editor.stop_generation(session, job) == {"stopping": False}


def test_rejected_push_then_rebase(repos):
    editor = repos.editor
    first, second = editor.open("workspace0"), editor.open("workspace0")
    editor.write(first, "setup/globals.yml", data={"duration": "1s", "min_count": 3})
    assert editor.push(first, "Longer", "Ada", "ada@example.com", credentials=CREDS)["ok"]

    editor.write(second, "setup/globals.yml", data={"duration": "0.5s", "min_count": 5})
    rejected = editor.push(second, "More counts", "Bob", "bob@example.com", tag="v9", credentials=CREDS)
    assert not rejected["ok"] and "rebase" in rejected["hint"]
    assert "v9" not in git(editor.get(second.id).root, "tag")         # undone: no tag, no commit
    assert editor.diff(second)["files"]                               # the change is still there

    rebased = editor.rebase(second)
    assert not rebased["ok"] and rebased["conflicts"] == ["datapack/setup/globals.yml"]
    editor.write(second, "setup/globals.yml", content="duration: 1s\nmin_count: 5\n")   # fixed in the YAML view
    assert editor.push(second, "More counts", "Bob", "bob@example.com", credentials=CREDS)["ok"]
    assert yaml.safe_load(repos.upstream_file("datapack/setup/globals.yml")) == {"duration": "1s", "min_count": 5}


def test_pull_keeps_the_changes_on_top(repos):
    """The Editor's Pull (rebase): a session brought to the latest upstream commit keeps its changes not pushed on
    top, and tells whether its revision moved."""
    editor = repos.editor
    first, second = editor.open("workspace0"), editor.open("workspace0")
    assert editor.rebase(second)["updated"] is False                  # nothing new upstream
    editor.write(first, "setup/globals.yml", data={"duration": "1s", "min_count": 3})
    assert editor.push(first, "Longer", "Ada", "ada@example.com", credentials=CREDS)["ok"]

    editor.write(second, "testdef/count/notes.md", content="kept\n")
    pulled = editor.rebase(second)
    assert pulled["ok"] and pulled["updated"] and pulled["base"] == git(repos.root / "upstream.git", "rev-parse", "HEAD").strip()
    assert "duration: 1s" in (editor.get(second.id).root / "datapack/setup/globals.yml").read_text()
    assert [f["path"] for f in editor.diff(second)["files"]] == ["datapack/testdef/count/notes.md"]


def test_push_needs_the_users_credentials(repos):
    editor = repos.editor
    session = editor.open("workspace0")
    editor.write(session, "setup/globals.yml", data={"duration": "1s", "min_count": 3})
    with pytest.raises(SequencerError, match="credentials"):
        editor.push(session, "Longer", "Ada", "ada@example.com", tag="v5")
    assert "v5" not in git(session.root, "tag") and editor.diff(session)["files"]     # nothing committed
    assert editor.push(session, "Longer", "Ada", "ada@example.com", credentials={"passphrase": "secret"})["ok"]


def test_push_ignores_url_rewriting(repos, tmp_path):
    """An insteadOf / pushInsteadOf rule of tsqd's account (one putting a token of its own in the URL) does not
    redirect a push, a pull or a clone made with the user's credentials."""
    editor = repos.editor
    upstream = str(repos.root / "upstream.git")
    session = editor.open("workspace0")
    # rules for the host (here: the folder holding the upstream) would send everything elsewhere
    (tmp_path / "elsewhere").mkdir()
    for key in ("insteadOf", "pushInsteadOf"):
        git(session.root, "config", f"url.{tmp_path}/elsewhere/.{key}", f"{repos.root}/")
    assert "elsewhere" in git(session.root, "remote", "get-url", "--push", "origin")
    editor.write(session, "setup/globals.yml", data={"duration": "1s", "min_count": 3})
    pushed = editor.push(session, "Longer", "Ada", "ada@example.com", credentials=CREDS)
    assert pushed["ok"], pushed
    assert "duration: 1s" in repos.upstream_file("datapack/setup/globals.yml")
    assert editor.rebase(session, CREDS)["ok"]

    # a rule for the whole URL: refused, saying which rules to look at
    git(session.root, "config", f"url.{tmp_path}/elsewhere.git.pushInsteadOf", upstream)
    editor.write(session, "setup/globals.yml", data={"duration": "3s", "min_count": 3})
    with pytest.raises(SequencerError, match="insteadOf"):
        editor.push(session, "Longer still", "Ada", "ada@example.com", credentials=CREDS)
    assert editor.diff(session)["files"] and git(session.root, "log", "-1", "--format=%s").strip() == "Longer"

    # an origin holding a token itself: refused, nothing committed
    git(session.root, "remote", "set-url", "origin", "https://bot:systemtoken@example.com/tests.git")
    editor.write(session, "setup/globals.yml", data={"duration": "2s", "min_count": 3})
    with pytest.raises(SequencerError, match="holds a password or token"):
        editor.push(session, "Even longer", "Ada", "ada@example.com", credentials=CREDS)
    assert editor.diff(session)["files"]


def test_push_of_commits_made_by_hand(repos):
    """Changes already committed in the working copy (by hand) are pushed as they are; the datapack tool's work
    folders are never committed."""
    editor = repos.editor
    folder = repos.root / "tests-clone" / "datapack"
    session = editor.open("workspace0", local=True)
    (folder / ".work" / "datapacks").mkdir(parents=True)
    (folder / ".work" / "datapacks" / "x.zip").write_text("zip")
    (folder / "setup/globals.yml").write_text("duration: 4s\nmin_count: 3\n")
    git(session.root, "commit", "-qam", "By hand")
    assert [f["path"] for f in editor.diff(session)["files"]] == ["datapack/setup/globals.yml"]
    pushed = editor.push(session, "Longer", "Ada", "ada@example.com", tag="hand-1", credentials=CREDS)
    assert pushed["ok"], pushed
    assert git(repos.root / "upstream.git", "log", "-1", "--format=%s", "main").strip() == "By hand"
    assert "duration: 4s" in repos.upstream_file("datapack/setup/globals.yml")
    assert ".work" not in git(repos.root / "upstream.git", "ls-tree", "-r", "--name-only", "main")
    assert git(repos.root / "upstream.git", "rev-parse", "hand-1^{commit}") == git(session.root, "rev-parse", "HEAD")
    with pytest.raises(SequencerError, match="git commit:"):            # the command, not 'git -c'
        from testsuit.sequencer.editor import _git
        _git(session.root, "-c", "user.name=a", "commit", "-m", "nothing")


def test_repository_added_by_url(repos):
    editor = repos.editor
    upstream = str(repos.root / "upstream.git")
    with pytest.raises(SequencerError, match="password or token"):
        editor.add_workspace("https://ada:secret@example.com/tests.git", "main")
    with pytest.raises(SequencerError, match="give the branch"):
        editor.add_workspace(upstream, "", name="Bench tests")
    with pytest.raises(SequencerError, match="not a branch"):
        editor.add_workspace(upstream, "v1", name="Bench tests")
    with pytest.raises(SequencerError, match="no folder"):
        editor.add_workspace(upstream, "main", name="Bench tests", path="nowhere")
    git(repos.root / "work", "push", "-q", str(repos.root / "upstream.git"), "main:other")
    repo = editor.add_workspace(upstream, "main", name="Bench tests", path="datapack", credentials=CREDS, by="Ada")
    assert repo["id"] == "bench-tests" and repo["url"] == upstream and repo["added"]["branch"] == "main"
    assert {r["id"] for r in editor.repositories()} == {"lab", "workspace0", "bench-tests"}
    clone = repos.config.root / "workspaces" / "bench-tests"
    remote = git(clone, "branch", "-r", "--format=%(refname:short)").split()
    assert "origin/main" in remote and "origin/other" not in remote                      # that branch only
    assert Path(repo["folder"]) in editor.workspace_folders()
    assert "secret" not in (repos.config.root / "workspaces.yml").read_text()
    with pytest.raises(SequencerError, match="already listed"):
        editor.add_workspace(upstream, "main", name="bench-tests")

    # its datapack definitions, found and edited in place like those of server.workspaces
    session = editor.open("bench-tests", local=True)
    assert "setup/bench_setup.yml" in {f["path"] for f in editor.tree(session)}
    status = editor.workspace_status("bench-tests")
    assert status["changes"] == [] and status["ahead"] == status["behind"] == 0 and status["git"]["branch"] == "main"

    # a change made meanwhile in its folder (another browser, a hand edit): the stamp changes, the change is listed
    stamp = status["stamp"]
    editor.write(session, "setup/globals.yml", data={"duration": "1s", "min_count": 3})
    status = editor.workspace_status("bench-tests")
    assert status["stamp"] != stamp and status["changes"] == [{"status": "M", "path": "datapack/setup/globals.yml"}]
    # a pull with local changes: they stay (nothing new upstream here)
    pulled = editor.pull_workspace("bench-tests", CREDS)
    assert pulled["ok"] and not pulled["updated"], pulled
    assert editor.workspace_status("bench-tests")["changes"] == [{"status": "M", "path": "datapack/setup/globals.yml"}]
    with pytest.raises(SequencerError, match="not pushed"):
        editor.remove_workspace("bench-tests")
    assert editor.push(session, "Longer", "Ada", "ada@example.com", tag="v3", credentials=CREDS)["ok"]
    assert editor.workspace_status("bench-tests")["changes"] == []

    # pushed from a scratch clone: the folder is behind, the push is shown as newer, a pull brings it
    scratch = editor.open("bench-tests")
    editor.write(scratch, "setup/globals.yml", data={"duration": "2s", "min_count": 3})
    assert editor.push(scratch, "Even longer", "Bob", "bob@example.com", credentials=CREDS)["ok"]
    status = editor.workspace_status("bench-tests")
    assert status["published"]["newer"] and status["published"]["author"] == "Bob <bob@example.com>"
    # a local change to a file upstream changed too: refused by git, nothing changed
    globals_file = Path(repo["folder"]) / "setup/globals.yml"
    kept = globals_file.read_text()
    globals_file.write_text(kept + "# mine\n")
    pulled = editor.pull_workspace("bench-tests", CREDS)
    assert not pulled["ok"] and pulled["conflict"] and "globals.yml" in pulled["error"], pulled
    assert globals_file.read_text() == kept + "# mine\n"
    globals_file.write_text(kept)
    # a local change to another file: the pull brings upstream's commits, the change stays
    setup_file = Path(repo["folder"]) / "setup/bench_setup.yml"
    setup_text = setup_file.read_text()
    setup_file.write_text(setup_text + "# mine\n")
    pulled = editor.pull_workspace("bench-tests", CREDS)
    assert pulled["ok"] and pulled["updated"], pulled
    assert "2s" in globals_file.read_text() and setup_file.read_text() == setup_text + "# mine\n"
    setup_file.write_text(setup_text)
    assert not editor.workspace_status("bench-tests")["published"]["newer"]

    # removed: its clone and its sessions; server.workspaces cannot be removed from here
    with pytest.raises(SequencerError, match="server.workspaces"):
        editor.remove_workspace("workspace0")
    editor.remove_workspace("bench-tests")
    assert {r["id"] for r in editor.repositories()} == {"lab", "workspace0"}
    assert not (repos.config.root / "workspaces" / "bench-tests").exists() and not editor.sessions


def test_personal_repositories(repos):
    """With login on, an editor adds personal tests repositories: seen by them and the admins only, with the editing
    sessions on them; shared ones stay the admins'."""
    from testsuit.auth import User, owner_for, set_current_user, _current
    editor = repos.editor
    upstream = str(repos.root / "upstream.git")
    eddy = User("eddy", "Eddy", ["lab-editor"], "editor")
    emma = User("emma", "Emma", ["lab-editor"], "editor")
    ada = User("ada", "Ada", ["lab-admin"], "admin")

    def as_user(user):
        return set_current_user(user)

    token = as_user(eddy)
    try:
        with pytest.raises(PermissionError, match="admin role"):
            owner_for(False)
        assert owner_for(True) == "eddy"
        repo = editor.add_workspace(upstream, "main", name="mine", path="datapack", by="eddy", owner="eddy")
        assert repo["personal"] and repo["owner"] == "eddy"
        assert "mine" in {r["id"] for r in editor.repositories()}
        session = editor.open("mine", local=True)
        assert editor.get(session.id) is session
    finally:
        _current.reset(token)

    token = as_user(emma)
    try:
        assert "mine" not in {r["id"] for r in editor.repositories()}          # another editor does not see it
        with pytest.raises(SequencerError, match="no editing session"):
            editor.get(session.id)
        with pytest.raises(SequencerError, match="no repository"):
            editor.workspace_status("mine")
        with pytest.raises(SequencerError, match="no repository"):
            editor.open("mine", local=True)
        with pytest.raises(SequencerError):
            editor.remove_workspace("mine")
        with pytest.raises(SequencerError, match="already listed"):             # its name is taken all the same
            editor.add_workspace(upstream, "main", name="mine", owner="emma")
    finally:
        _current.reset(token)

    token = as_user(ada)
    try:
        listed = {r["id"]: r for r in editor.repositories()}
        assert listed["mine"]["owner"] == "eddy"                                # admins see every one
        assert editor.get(session.id) is session
    finally:
        _current.reset(token)

    # with login off there is no user: everything is seen, no personal workspace is added
    assert "mine" in {r["id"] for r in editor.repositories()}
    with pytest.raises(PermissionError, match="login"):
        owner_for(True)
    assert owner_for(False) is None

    # a shared one (added by an admin) is removed by an admin only; a personal one by its owner too
    token = as_user(ada)
    try:
        editor.add_workspace(upstream, "main", name="shared", path="datapack", owner=None)
    finally:
        _current.reset(token)
    token = as_user(eddy)
    try:
        with pytest.raises(PermissionError, match="admin role"):
            editor.remove_workspace("shared")
        editor.remove_workspace("mine")
        assert "mine" not in {r["id"] for r in editor.repositories(everyone=True)} and session.id not in editor.sessions
    finally:
        _current.reset(token)
    token = as_user(ada)
    try:
        editor.remove_workspace("shared")
    finally:
        _current.reset(token)


def test_repository_local_changes(repos, tmp_path):
    """Its local changes: shown as a diff and a patch, reverted (all, or some files), downloaded as a zip; the
    repository removed only once clean."""
    import zipfile
    editor = repos.editor
    repo = editor.add_workspace(str(repos.root / "upstream.git"), "main", name="more", path="datapack")
    folder = Path(repo["folder"])
    clone = repos.config.root / "workspaces" / "more"
    assert editor.workspace_diff("more")["files"] == []
    (folder / "setup/globals.yml").write_text("duration: 3s\nmin_count: 3\n")
    (folder / "setup/extra.yml").write_text("extra: 1\n")
    (folder / "setup/files/check.sh").unlink()

    diff = editor.workspace_diff("more")
    assert {(f["status"], f["path"]) for f in diff["files"]} == {
        ("M", "datapack/setup/globals.yml"), ("A", "datapack/setup/extra.yml"), ("D", "datapack/setup/files/check.sh")}
    assert "+duration: 3s" in diff["patch"] and diff["branch"] == "main" and diff["ahead"] == 0
    assert diff["folder"] == "datapack"
    assert git(clone, "diff", "--cached", "--name-only").strip() == ""      # the index is not touched
    # the patch applies on the last commit
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(repos.root / "upstream.git"), "other")
    (tmp_path / "local.patch").write_text(diff["patch"])
    git(other, "apply", str(tmp_path / "local.patch"))
    assert (other / "datapack/setup/extra.yml").read_text() == "extra: 1\n"

    # the folder as it is, local changes included, without .git
    name = editor.workspace_archive("more", tmp_path / "more.zip")
    assert name.startswith("more-v1") and name.endswith("-modified.zip")
    with zipfile.ZipFile(tmp_path / "more.zip") as z:
        names = z.namelist()
        assert "more/setup/extra.yml" in names and "more/setup/files/check.sh" not in names
        assert not [n for n in names if "/.git/" in n] and z.read("more/setup/globals.yml").startswith(b"duration: 3s")

    with pytest.raises(SequencerError, match="clean"):
        editor.remove_workspace("more")
    with pytest.raises(SequencerError, match="outside"):
        editor.revert_workspace("more", ["../../lab-clone"])
    reverted = editor.revert_workspace("more", ["setup/extra.yml"])                       # one file: a new one, deleted
    assert reverted["reverted"] == ["datapack/setup/extra.yml"] and not (folder / "setup/extra.yml").exists()
    assert len(reverted["left"]) == 2
    reverted = editor.revert_workspace("more")                                             # all the others
    assert sorted(reverted["reverted"]) == ["datapack/setup/files/check.sh", "datapack/setup/globals.yml"]
    assert reverted["left"] == [] and (folder / "setup/files/check.sh").is_file()
    assert "3s" not in (folder / "setup/globals.yml").read_text()
    editor.remove_workspace("more")                                                        # clean: removed
    assert not clone.exists()


def test_in_place_session(repos, tmp_path):
    editor = repos.editor
    folder = repos.root / "tests-clone" / "datapack"
    session = editor.open("workspace0", local=True)
    assert session.local and session.root == (repos.root / "tests-clone").resolve() and session.branch == "main"
    assert editor.open("workspace0", local=True).id == session.id          # one in-place session per repository
    with pytest.raises(SequencerError, match="checked-out branch"):
        editor.open("workspace0", "other", local=True)

    # two browsers on the one in-place session: a save from a version that is no longer the file's is refused
    from testsuit.sequencer.editor import EditConflict
    first = editor.read(session, "setup/globals.yml")
    editor.write(session, "setup/globals.yml", data={**first["data"], "min_count": 7}, base=first["version"])
    with pytest.raises(EditConflict, match="changed elsewhere") as refused:
        editor.write(session, "setup/globals.yml", data={**first["data"], "min_count": 8}, base=first["version"])
    assert refused.value.current["data"]["min_count"] == 7
    (folder / "setup" / "globals.yml").write_text(first["content"])        # by hand, as it was: that version again
    assert editor.version(session, "setup/globals.yml") == first["version"]

    (repos.root / "tests-clone" / "notes.txt").write_text("mine")               # outside the edited folder
    editor.write(session, "setup/globals.yml", data={"duration": "2s", "min_count": 4})
    assert yaml.safe_load((folder / "setup" / "globals.yml").read_text())["duration"] == "2s"   # written in place
    assert editor.describe(session)["changed"] == 1
    assert [f["path"] for f in editor.diff(session)["files"]] == ["datapack/setup/globals.yml"]
    assert editor.push(session, "Longer", "Ada", "ada@example.com", credentials=CREDS)["ok"]
    assert yaml.safe_load(repos.upstream_file("datapack/setup/globals.yml"))["duration"] == "2s"
    assert "notes.txt" in git(repos.root / "tests-clone", "status", "--porcelain")   # not pushed, left as is
    # someone pushed meanwhile: the push is refused, the rebase replays the working copy on top
    other = editor.open("workspace0")
    editor.write(other, "setup/extra.yml", data={"extra": 1})
    assert editor.push(other, "Extra", "Bob", "bob@example.com", credentials=CREDS)["ok"]
    editor.write(session, "setup/globals.yml", data={"duration": "2s", "min_count": 6})
    assert "rebase" in editor.push(session, "More", "Ada", "ada@example.com", credentials=CREDS)["hint"]
    assert editor.rebase(session)["ok"]
    assert (folder / "setup" / "extra.yml").is_file()
    assert editor.push(session, "More", "Ada", "ada@example.com", credentials=CREDS)["ok"]
    assert yaml.safe_load(repos.upstream_file("datapack/setup/globals.yml"))["min_count"] == 6

    editor.close(session.id)
    assert (folder / "setup" / "globals.yml").is_file()                     # closing keeps the folder

    # the lab, checked out on a tag: edited in place, pushed from its detached HEAD to the upstream default branch
    lab = editor.open("lab", local=True)
    assert lab.detached and lab.branch == "main" and editor.kind(lab, "inventory.yml") == "inventory"
    assert editor.open("lab", "other", local=True).id == lab.id            # detached: no branch to contradict
    inventory = repos.root / "lab-clone" / "lab" / "inventory.yml"
    inventory.write_text(inventory.read_text() + "# by hand\n")
    assert editor.diff(lab)["detached"]
    refused = editor.push(lab, "Note", "Ada", "ada@example.com", credentials=CREDS)   # main moved past v1
    assert not refused["ok"] and "rebase" in refused["hint"]
    assert editor.rebase(lab)["ok"]
    pushed = editor.push(lab, "Note", "Ada", "ada@example.com", tag="v2", credentials=CREDS)
    assert pushed["ok"] and pushed["branch"] == "main"
    assert "# by hand" in repos.upstream_file("lab/inventory.yml")
    assert git(repos.root / "upstream.git", "rev-parse", "v2^{commit}").strip() == pushed["commit"]
    clone = repos.root / "lab-clone"
    assert git(clone, "status", "--porcelain") == "" and git(clone, "describe", "--tags", "--exact-match").strip() == "v2"
    assert subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=clone).returncode   # still detached

    # a folder outside git: files only
    plain = tmp_path / "plain"
    shutil.copytree(folder, plain)
    editor.seq.config.server.workspaces.append(str(plain))
    loose = editor.open("workspace1", local=True)
    assert not loose.git and editor.describe(loose)["changed"] is None
    editor.write(loose, "setup/globals.yml", data={"duration": "3s", "min_count": 1})
    assert "3s" in (plain / "setup" / "globals.yml").read_text()
    with pytest.raises(SequencerError, match="not a git work tree"):
        editor.diff(loose)


def test_detached_lab_follows_the_fetch_refspec(repos):
    """A lab cloned on one branch with a renamed tracking ref (lab_pil fetched as origin/lab, no origin/HEAD),
    checked out on a tag: pushed to lab_pil, rebased on origin/lab."""
    upstream, clone = repos.root / "upstream.git", repos.root / "lab-clone"
    git(upstream, "branch", "lab_pil", "main")
    git(clone, "config", "remote.origin.fetch", "+refs/heads/lab_pil:refs/remotes/origin/lab")
    for ref in ("refs/remotes/origin/HEAD", "refs/remotes/origin/main"):
        git(clone, "update-ref", "-d", ref)
    git(clone, "fetch", "-q", "origin")
    lab = repos.editor.open("lab", local=True)
    assert lab.detached and lab.branch == "lab_pil"
    # someone pushed to lab_pil meanwhile: refused, then rebased on origin/lab (what tracks lab_pil here)
    other = repos.root / "other"
    git(repos.root, "clone", "-q", "-b", "lab_pil", "upstream.git", "other")
    (other / "lab" / "notes.md").write_text("meanwhile\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "meanwhile")
    git(other, "push", "-q", "origin", "lab_pil")
    inventory = clone / "lab" / "inventory.yml"
    inventory.write_text(inventory.read_text() + "# by hand\n")
    assert "rebase" in repos.editor.push(lab, "Note", "Ada", "ada@example.com", credentials=CREDS)["hint"]
    assert repos.editor.rebase(lab)["ok"] and (clone / "lab" / "notes.md").is_file()
    assert repos.editor.push(lab, "Note", "Ada", "ada@example.com", credentials=CREDS)["ok"]
    assert "# by hand" in git(upstream, "show", "lab_pil:lab/inventory.yml")
    assert "# by hand" not in repos.upstream_file("lab/inventory.yml")             # main untouched
    # pulled without a revision: already there, then moved to the latest lab_pil, detached still
    from testsuit.sequencer.lab import pull_lab
    pushed = git(clone, "rev-parse", "HEAD").strip()
    assert pull_lab(clone / "lab") == pushed and git(clone, "rev-parse", "HEAD").strip() == pushed
    git(other, "pull", "-q", "origin", "lab_pil")
    (other / "lab" / "notes.md").write_text("later\n")
    git(other, "commit", "-qam", "later")
    git(other, "push", "-q", "origin", "lab_pil")
    pull_lab(clone / "lab")
    assert (clone / "lab" / "notes.md").read_text() == "later\n"
    assert subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=clone).returncode   # still detached


def test_lab_pull_on_a_revision_keeps_the_branch(repos):
    """A lab cloned on its branch, reloaded on a newer tag of that branch: fast-forwarded, still on the branch;
    rolled back (an invalid revision) on the branch too. An older tag detaches it, as asked."""
    from testsuit.sequencer.lab import checkout, pull_lab
    git(repos.root, "clone", "-q", "--single-branch", "-b", "main", "upstream.git", "lab-branch")
    folder, other = repos.root / "lab-branch" / "lab", repos.root / "tests-clone"
    (other / "lab" / "notes.md").write_text("v2\n")
    git(other, "add", "-A")
    git(other, "commit", "-qm", "v2")
    git(other, "tag", "v2")
    git(other, "push", "-q", "origin", "main", "--tags")
    branch = lambda: git(folder, "symbolic-ref", "-q", "--short", "HEAD").strip()
    previous = pull_lab(folder, "v2")
    assert branch() == "main" and (folder / "notes.md").is_file()
    checkout(folder, previous)
    assert branch() == "main" and not (folder / "notes.md").exists()
    pull_lab(folder, "v2")
    pull_lab(folder, "v1")
    assert subprocess.run(["git", "symbolic-ref", "-q", "HEAD"], cwd=folder).returncode   # detached on v1


def test_lab_session(repos):
    editor = repos.editor
    session = editor.open("lab")
    assert session.branch == "main" and session.kind == "lab"          # the lab is on a tag: the default branch
    kinds = {f["path"]: f["kind"] for f in editor.tree(session)}
    assert kinds["inventory.yml"] == "inventory" and kinds["roles/bench.yml"] == "library"

    described = editor.describe_lab(editor.session_lab(session))
    assert described["stage_types"] == {"counter_bench": ["bench_1", "bench_2"]}
    assert described["roles"]["dut"]["commands"]["start"]["from"] == "dut"
    assert described["roles"]["dut"]["commands"]["deploy"]["from"] == "linux_system"
    assert described["roles"]["dut"]["used_by"] == ["counter_1", "counter_2"]
    assert described["library"]["counter_host"]["commands"]["start"]["from"] == "counter_host"
    assert described["library"]["counter_host"]["used_by"] == ["counter_1", "counter_2"]
    host = described["components"]["counter_1"]
    assert host["chain"] == ["component", "linux_system", "counter_host", "counter_1"]
    assert host["commands"]["deploy"]["from"] == "class linux_system" and host["missing"] == []
    assert described["library"]["counter_host"]["roles"] == ["dut"] and described["roles"]["dut"]["implemented_by"] == ["counter_host"]
    assert (host["role"], host["role_given"], host["role_choices"]) == ("dut", "", ["dut"])   # the role of its component

    # the choices of the schemas come from the lab: the roles a host can have, the components it can extend
    ctx = editor.context(session)
    schema = schemas(ctx)["inventory"]
    host_vars = schema["properties"]["all"]["properties"]["hosts"]["additionalProperties"]["properties"]
    assert {"dut", "sequencer", "linux_system"} <= set(host_vars["tsq_role"]["enum"])
    assert "counter_host" not in host_vars["tsq_role"]["enum"]
    assert {"counter_host", "linux_system", "counter_1"} <= set(host_vars["tsq_extends"]["examples"])

    # an inventory naming an unknown role: a problem, and the push is refused
    inventory = editor.read(session, "inventory.yml")["data"]
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_role"] = "nope"
    problems = editor.write(session, "inventory.yml", data=inventory)["problems"]
    assert any("nope" in p["message"] for p in problems)
    with pytest.raises(Exception, match="invalid"):
        editor.push(session, "Break it", "Ada", "ada@example.com", credentials=CREDS)
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_role"] = "dut"
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_label"] = "Counter 1"
    editor.write(session, "inventory.yml", data=inventory)
    pushed = editor.push(session, "Label counter_1", "Ada", "ada@example.com", tag="lab-2", credentials=CREDS)
    assert pushed["ok"]
    assert editor.published["lab"]["tag"] == "lab-2"


def test_lab_session_icons(repos):
    """A component's picture on the Lab view: an image uploaded to the lab repository, named by tsq_icon; an icon
    neither built in nor a file of the lab is a warning."""
    editor = repos.editor
    session = editor.open("lab")
    svg = b"<svg xmlns='http://www.w3.org/2000/svg'/>"
    assert editor.upload(session, "icons/counter.svg", svg) == {"path": "icons/counter.svg", "size": len(svg)}
    assert editor.raw(session, "icons/counter.svg").read_bytes() == svg
    with pytest.raises(SequencerError, match="only images"):
        editor.upload(session, "icons/run.sh", b"rm -rf /")
    with pytest.raises(SequencerError, match="outside the repository"):
        editor.upload(session, "../../evil.png", b"x")
    inventory = editor.read(session, "inventory.yml")["data"]
    hosts = inventory["all"]["children"]["bench_1"]["hosts"]
    hosts["counter_1"]["tsq_icon"] = "icons/counter.svg"
    hosts["counter_1"]["tsq_links"] = {"seq_host": "serial"}
    inventory["all"]["children"]["bench_2"]["hosts"]["counter_2"]["tsq_icon"] = "rocket"
    problems = editor.write(session, "inventory.yml", data=inventory)["problems"]
    assert [p["message"] for p in problems if "tsq_icon" in p["message"]] == [
        "component 'counter_2': tsq_icon 'rocket' is neither one of server, workstation, switch, router, tap, embedded, "
        "board, sensor, instrument, power, simulator, storage, network, camera, generic nor an image file (.png, .jpg, "
        ".jpeg, .gif, .svg, .webp) (the Lab view draws a plain box)"]
    assert not [p for p in problems if p["severity"] == "error"]


def test_renaming_roles_and_components(repos):
    """While the inventory still names a renamed role, the helpers list the session's roles (not the running
    lab's); rename_references then makes the inventory and the deriving roles follow. Same for a component."""
    editor = repos.editor
    session = editor.open("lab")
    roles = editor.read(session, "roles/bench.yml")["data"]
    roles["roles"]["counter_dut"] = roles["roles"].pop("dut")
    roles["roles"]["fast_counter"] = {"extends": "dut", "description": "derived"}
    editor.write(session, "roles/bench.yml", data=roles)
    ctx = editor.context(session)
    assert ctx["lab_error"] and "dut" in ctx["lab_error"]
    assert "counter_dut" in ctx["lab"]["roles"] and "dut" not in ctx["lab"]["roles"]
    assert ctx["lab"]["roles"]["fast_counter"]["chain"] == ["fast_counter"]      # its parent is gone: itself only

    roles["roles"]["fast_counter"]["extends"] = "counter_dut"        # the form renames those of its own file
    editor.write(session, "roles/bench.yml", data=roles)
    # another inventory with its own library, where dut is another role: left alone
    other = "all:\n  vars: {tsq_library: [other_lib/]}\n  hosts:\n    c9: {tsq_role: dut}\n"
    editor.write(session, "other.yml", content=other)
    editor.write(session, "other_lib/t.yml", content="roles:\n  dut: {extends: linux_system}\n")
    assert editor.rename_references(session, "role", "dut", "counter_dut", skip="roles/bench.yml") == \
        ["classes/bench.yml"]                                  # the roles its components list
    assert editor.read(session, "classes/bench.yml")["data"]["component_classes"]["counter_host"]["roles"] == ["counter_dut"]
    ctx = editor.context(session)
    assert ctx["lab_error"] is None
    assert sorted(ctx["lab"]["roles"]["counter_dut"]["used_by"]) == ["counter_1", "counter_2"]
    assert "tsq_role: dut" not in editor.read(session, "inventory.yml")["content"]
    assert editor.read(session, "other.yml")["content"] == other

    components = editor.read(session, "classes/bench.yml")["data"]
    components["component_classes"]["counter_app"] = components["component_classes"].pop("counter_host")
    editor.write(session, "classes/bench.yml", data=components)
    assert editor.context(session)["lab_error"]
    assert editor.rename_references(session, "component", "counter_host", "counter_app",
                                    skip="classes/bench.yml") == ["inventory.yml"]
    ctx = editor.context(session)
    assert ctx["lab_error"] is None and ctx["lab"]["library"]["counter_app"]["used_by"] == ["counter_1", "counter_2"]


def test_sessions_survive_a_restart(repos):
    session = repos.editor.open("workspace0")
    again = Editor(repos.editor.seq)
    assert again.get(session.id).branch == "main"
    again.close(session.id)
    assert not Path(session.dir).exists()


def test_api(repos, tmp_path):
    """The Editor routes and the run pipeline, through tsqd's REST API."""
    import socket
    import threading
    import time

    import requests
    import uvicorn

    from testsuit.sequencer.api import create_app

    seq = repos.editor.seq
    app = create_app(seq)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            requests.get(f"{url}/health", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    try:
        home = requests.get(f"{url}/edit").json()
        assert {r["id"] for r in home["repositories"]} == {"lab", "workspace0"}
        added = requests.post(f"{url}/edit/repositories", json={"url": str(repos.root / "upstream.git"),
                                                                 "branch": "main", "name": "more", "path": "datapack", **CREDS})
        assert added.status_code == 201 and added.json()["id"] == "more", added.text
        assert requests.get(f"{url}/edit/repositories/more/status").json()["changes"] == []
        assert requests.post(f"{url}/edit/repositories/more/pull", json={}).json()["ok"]
        roots = [r["label"] for r in requests.get(f"{url}/exploit").json()["roots"]]
        assert roots == ["workspace0: datapack", "more: datapack", "Runs"], roots         # the Exploit tab, on every workspace
        assert requests.get(f"{url}/exploit/browse", params={"path": "/"}).status_code == 400
        # its Plot subtab: the folders of the Exploit tab only
        runs_folder = repos.config.storage_path("runs")
        runs_folder.mkdir(parents=True, exist_ok=True)
        (runs_folder / "values.csv").write_text("time,speed\n0,1\n1,2\n")
        found = requests.post(f"{url}/plot/sources", json={"paths": [str(runs_folder / "values.csv")]})
        assert found.status_code == 200 and "values.csv::speed" in found.json()["fields"], found.text
        assert requests.post(f"{url}/plot/sources", json={"paths": ["/etc"]}).status_code == 400
        assert requests.get(f"{url}/plot/plotly.js").status_code == 200
        refused = requests.post(f"{url}/edit/repositories", json={"url": "https://a:b@example.com/x.git"})
        assert refused.status_code >= 400 and "b@" not in refused.text
        (repos.config.root / "workspaces/more/datapack/setup/extra.yml").write_text("extra: 1\n")
        assert "+extra: 1" in requests.get(f"{url}/edit/repositories/more/diff").json()["patch"]
        patch = requests.get(f"{url}/edit/repositories/more/diff?download=true")
        assert "attachment" in patch.headers["content-disposition"] and "+extra: 1" in patch.text
        archive = requests.get(f"{url}/edit/repositories/more/archive")
        assert archive.headers["content-type"] == "application/zip" and "-modified.zip" in archive.headers["content-disposition"]
        assert requests.delete(f"{url}/edit/repositories/more").status_code >= 400          # not clean
        assert requests.post(f"{url}/edit/repositories/more/revert", json={}).json()["left"] == []
        assert requests.delete(f"{url}/edit/repositories/more").json() == {"removed": "more"}
        sid = requests.post(f"{url}/edit/sessions", json={"repo": "workspace0"}).json()["id"]
        assert requests.get(f"{url}/edit/sessions/{sid}/schemas").json()["testdef"]["title"] == "Test definition"
        assert "counter_host" in requests.get(f"{url}/edit/sessions/{sid}/context").json()["lab"]["library"]
        put = requests.put(f"{url}/edit/sessions/{sid}/files/setup/globals.yml",
                           json={"data": {"duration": "0.2s", "min_count": 2}})
        assert put.status_code == 200 and put.json()["data"]["min_count"] == 2
        # a save from the version it started from: refused (409) once the file changed elsewhere
        version = put.json()["version"]
        assert requests.get(f"{url}/edit/sessions/{sid}/version/setup/globals.yml").json()["version"] == version
        mine = requests.put(f"{url}/edit/sessions/{sid}/files/setup/globals.yml",
                            json={"data": {"duration": "0.2s", "min_count": 3}, "base": version})
        assert mine.status_code == 200 and mine.json()["version"] != version
        stale = requests.put(f"{url}/edit/sessions/{sid}/files/setup/globals.yml",
                             json={"data": {"duration": "0.2s", "min_count": 9}, "base": version})
        assert stale.status_code == 409 and "changed elsewhere" in stale.json()["detail"]
        assert stale.json()["current"]["data"]["min_count"] == 3
        assert requests.put(f"{url}/edit/sessions/{sid}/files/setup/globals.yml",
                            json={"data": {"duration": "0.2s", "min_count": 2}}).status_code == 200   # no base: written
        assert requests.get(f"{url}/edit/sessions/{sid}/version/setup/none.yml").json()["version"] is None
        assert requests.get(f"{url}/edit/sessions/{sid}/files/../../etc/passwd").status_code in (400, 404)
        assert requests.post(f"{url}/edit/sessions/{sid}/validate", json={}).json()["problems"] == []
        diff = requests.get(f"{url}/edit/sessions/{sid}/diff").json()
        assert diff["files"] == [{"status": "M", "path": "datapack/setup/globals.yml"}]
        assert requests.post(f"{url}/edit/reachability", json={"host": "localhost", "transport": "local"}).json()["ok"]

        # a data file of a datapack generated in the session (the Generate dialog): extracted, then readable
        import zipfile
        generated = Path(app.state.editor.get(sid).dir) / "generated"
        generated.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(generated / "dp_x.zip", "w") as z:
            z.writestr("dp_x/datapack.yml", "slots: {}\n")
            z.writestr("dp_x/data/dut/input/speed.csv", "time,speed\n0,1\n1,2\n")
        readable = requests.get(f"{url}/plot/datapacks/{sid}/dp_x/data/dut/input/speed.csv").json()
        assert readable["format"] == "csv" and readable["fields"] == 2, readable
        assert Path(readable["path"]).read_text().startswith("time,speed")
        assert "speed.csv::speed" in requests.post(f"{url}/plot/sources", json={"paths": [readable["path"]]}).json()["fields"]
        assert requests.get(f"{url}/plot/datapacks/{sid}/dp_x/datapack.yml").status_code == 404
        assert requests.get(f"{url}/plot/datapacks/{sid}/dp_x/data/none.csv").status_code == 404
        assert requests.get(f"{url}/plot/datapacks/{sid}/dp_x/../../x.csv").status_code == 404
        assert requests.get(f"{url}/plot/datapacks/{sid}/nope/data/dut/input/speed.csv").status_code >= 400

        # the pipeline of a queued run, for the run graph
        from sequencer_t import Bench
        zip_path = Bench(tmp_path / "other").build()
        logging.getLogger("testsuit").setLevel(logging.INFO)
        run = seq.submit(zip_path)
        # a data file of the run: the Plot… button of its Files tab, when a data loader reads it
        run_dir = Path(seq.store.get_run(run["id"])["dir"])
        (run_dir / "speed.csv").write_text("time,speed\n0,1\n1,2\n")
        readable = requests.get(f"{url}/plot/runs/{run['id']}/speed.csv").json()
        assert readable == {"path": str((run_dir / "speed.csv").resolve()), "format": "csv", "fields": 2, "label": "speed.csv",
                            "names": ["time", "speed"], "size": 19}, readable
        assert requests.get(f"{url}/plot/runs/{run['id']}/datapack.yml").status_code == 404
        assert requests.get(f"{url}/plot/runs/{run['id']}/../../../etc/passwd").status_code == 404
        assert requests.get(f"{url}/plot/runs/nope/speed.csv").status_code == 404
        # the event, in the log of the sequencer
        logs = requests.get(f"{url}/logs").json()
        assert any(line["message"].startswith(f"run: run={run['id']} state=queued") for line in logs["lines"]), logs
        assert requests.get(f"{url}/logs", params={"since": logs["next"]}).json()["lines"] == []
        # every component probed now; probes are not kept as events
        assert requests.post(f"{url}/lab/probe").json()["probed"] == len(seq.lab.inventory.components)
        assert all(c["probed_at"] for c in requests.get(f"{url}/components").json())
        assert not [e for e in seq.store.events() if e["kind"] == "probe"]
        pipeline = requests.get(f"{url}/runs/{run['id']}/pipeline").json()
        assert [p["id"] for p in pipeline["phases"]] == ["test_run", "exploit"]
        start = next(s for s in pipeline["phases"][0]["steps"] if s["id"] == "start")
        assert start["needs"] == ["deploy"] and start["do"] == "start" and start["part"] == "steps"
        assert pipeline["slots"]["dut"]["role"] == "dut"
        assert pipeline["phases"][0]["comments"] == []                 # the phase's comment cards (none here)

        # tsqd serves no UI: the testsuit app does
        assert requests.get(f"{url}/ui/").status_code == 404
    finally:
        server.should_exit = True
        thread.join(30)


def test_schemas_match_the_datapack_models():
    """Every key the Editor's forms offer in a setup or a test definition is one the datapack tool accepts."""
    from testsuit.datatools.datapack import model
    from testsuit.sequencer import editor_schemas as schemas
    for schema, cls in ((schemas.SLOT_CLASS, model.SlotClass), (schemas.SLOT, model.Slot),
                        (schemas.SETUP_CONFIGURATION, model.SetupConfiguration), (schemas.INPUT, model.InputFile),
                        (schemas.SETUP, model.Setup), (schemas.TESTDEF, model.Testdef)):
        assert set(schema.get("properties") or {}) <= {f.alias or n for n, f in cls.model_fields.items()}, cls.__name__
    model.SlotClass(configurations={}, description="a counter")


def test_setup_type_role_inputs(repos):
    """A slot class bound to a lab role: the inputs the role requires and a configuration lacks are
    errors, and a slot of another role using that class is warned about."""
    editor = repos.editor
    session = editor.open("workspace0", local=True)
    lab, _ = editor.lab_for(session)
    lab.library.roles["dut"].inputs = [
        {"name": "app.sh", "type": "file", "optional": False, "description": ""},
        {"name": "extra/", "type": "folder", "optional": False, "description": "How to make it."},
        {"name": "notes.txt", "type": "file", "optional": True, "description": ""}]
    setup = yaml.safe_load(editor.read(session, "setup/bench_setup.yml")["content"])
    setup["slot_classes"]["dut_app"]["role"] = "dut"
    setup["configurations"]["bench"]["slots"]["analysis"]["slot_class"] = "dut_app"
    editor.write(session, "setup/bench_setup.yml", data=setup)
    messages = [p["message"] for p in editor.check_file(session, "setup/bench_setup.yml")]
    found = {p["message"]: p["severity"] for p in editor.check_file(session, "setup/bench_setup.yml")}
    lacking = "slot class 'dut_app', configuration 'standard': no input 'extra/', which its role dut requires (not optional)"
    assert found.get(lacking) == "error", messages
    assert not any("'app.sh'" in m or "notes.txt" in m for m in messages), messages
    assert any(m.startswith("slot 'analysis': role 'sequencer', but its class 'dut_app' is for role 'dut'") for m in messages), messages
    described = editor.context(session)["lab"]["roles"]["dut"]["inputs"]
    assert [i["name"] for i in described] == ["app.sh", "extra/", "notes.txt"] and described[1]["from"] == "dut"


def test_required_role_input_not_generated(repos):
    """An input the role of a slot requires (not optional) that the configuration of its slot class does not generate:
    an error of the Datapacks overview (and of the checks before generating), and of the test definition."""
    editor = repos.editor
    session = editor.open("workspace0", local=True)
    lab, _ = editor.lab_for(session)
    saved = lab.library.roles["dut"].inputs
    lab.library.roles["dut"].inputs = [
        {"name": "app.sh", "type": "file", "optional": False, "description": ""},
        {"name": "conf/main.yml", "type": "file", "optional": False, "description": ""},
        {"name": "extra/", "type": "folder", "optional": False, "description": "How to make it."},
        {"name": "notes.txt", "type": "file", "optional": True, "description": ""}]
    try:
        setup = yaml.safe_load(editor.read(session, "setup/bench_setup.yml")["content"])
        setup["slot_classes"]["dut_app"]["configurations"]["standard"]["inputs"].append(
            {"source": "files/conf.txt", "target": "conf/", "method": "copy", "optional": True})   # a folder: its files
        editor.write(session, "setup/bench_setup.yml", data=setup)
        editor.write(session, "testdef/count/testdef.yml", data={
            "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
            "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
                {"id": "deploy", "slot": "dut", "do": "deploy"}]}]}})
        expected = ("slot 'dut': no input 'extra/', which its role dut requires (not optional): configuration "
                    "'standard' of slot class 'dut_app' does not generate it")
        found = editor.synthesis(session, "testdef/count/testdef.yml", versions=False, run_checks=False)
        assert expected in found["problems"], found["problems"]
        assert not [p for p in found["problems"] if "'app.sh'" in p or "conf/main.yml" in p or "notes.txt" in p], found["problems"]
        dut = next(c for c in found["slots"] if c["id"] == "dut")
        assert [m["name"] for m in dut["missing_inputs"]] == ["extra/"] and dut["missing_inputs"][0]["description"] == "How to make it."
        problems = editor.check_file(session, "testdef/count/testdef.yml")
        assert any(p["message"] == expected and p["severity"] == "error" for p in problems), problems
    finally:
        lab.library.roles["dut"].inputs = saved


def test_campaign_keys(repos):
    """the keys its test definitions ask, shared by name in a campaign: the choices they have in common, what the
    campaign pins, what is given at generation"""
    editor = repos.editor
    session = editor.open("workspace0", local=True)
    pipeline = {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [{"id": "deploy", "slot": "dut", "do": "deploy"}]}]}
    asks = {"count": {"mode": {"choices": ["quick", "full"], "description": "how long"}, "operator": {}},
            "again": {"mode": {"choices": ["full", "slow"]}}}
    for name, user_keys in asks.items():
        editor.write(session, f"testdef/{name}/testdef.yml", data={
            "id": name, "name": name, "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench", "pipeline": pipeline,
            "user_keys": user_keys})
    campaign = {"id": "nightly", "testdefs": ["../testdef/count/testdef.yml", "../testdef/again/testdef.yml"]}
    editor.write(session, "campaigns/nightly.campaign.yml", content=yaml.safe_dump(campaign, sort_keys=False))
    found = editor.campaign_synthesis(session, "campaigns/nightly.campaign.yml")
    assert not found["problems"], found["problems"]
    keys = {k["key"]: k for k in found["keys"]}
    assert keys["mode"]["choices"] == ["full"] and keys["mode"]["description"] == "how long"
    assert [a["testdef"] for a in keys["mode"]["asked_by"]] == ["../testdef/count/testdef.yml", "../testdef/again/testdef.yml"]
    assert keys["mode"]["given_at_generation"] and keys["operator"]["given_at_generation"] and keys["operator"]["choices"] is None

    asks["again"]["mode"]["choices"] = ["slow"]
    editor.write(session, "testdef/again/testdef.yml", data={
        "id": "again", "name": "again", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench", "pipeline": pipeline,
        "user_keys": asks["again"]})
    found = editor.campaign_synthesis(session, "campaigns/nightly.campaign.yml")
    assert any(p.startswith("key 'mode': its test definitions have no choice in common") for p in found["problems"])

    campaign.update(keys={"operator": "jd", "unused": 1},
                    testdefs=[{"testdef": "../testdef/count/testdef.yml", "keys": {"mode": "full"}},
                              {"testdef": "../testdef/again/testdef.yml", "keys": {"mode": "slow"}}])
    editor.write(session, "campaigns/nightly.campaign.yml", content=yaml.safe_dump(campaign, sort_keys=False))
    found = editor.campaign_synthesis(session, "campaigns/nightly.campaign.yml")
    keys = {k["key"]: k for k in found["keys"]}
    assert not keys["mode"]["given_at_generation"] and not keys["operator"]["given_at_generation"]
    assert keys["operator"]["pinned"] == "jd" and [p["value"] for p in keys["mode"]["pinned_for"]] == ["full", "slow"]
    assert not any("mode" in p for p in found["problems"])
    assert "key 'unused' is pinned by the campaign but no test definition asks it (user_keys): it is set like a key " \
           "set by hand" in found["warnings"]


def test_campaign_synthesis_generation_and_submission(repos, tmp_path):
    """a campaign in the Datapacks page: its test definitions, the datasets they import against the versions it pins
    (every one must be), its routing against the lab; generated whole, then queued as one campaign run"""
    editor = repos.editor
    session = editor.open("workspace0", local=True)
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.txt").write_text("a\n")
    git(data, "init", "-q", "-b", "main")
    git(data, "add", "-A")
    git(data, "commit", "-qm", "data")
    for tag in ("v1.9.0", "v1.10.0"):
        git(data, "tag", tag)
    setup = yaml.safe_load(editor.read(session, "setup/bench_setup.yml")["content"])
    setup["datarepositories"] = [{"id": "repo", "path": str(tmp_path / "datarepo"), "datasources": [
        {"id": "src", "importer": "git", "source": str(data), "datasets": [{"id": "ds", "version": "v1.9.0"}]}]}]
    editor.write(session, "setup/bench_setup.yml", data=setup)
    pipeline = {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [
        {"id": "deploy", "slot": "dut", "do": "deploy"}, {"id": "start", "slot": "dut", "do": "start", "needs": ["deploy"]}]}]}
    for name in ("count", "again"):
        editor.write(session, f"testdef/{name}/testdef.yml", data={
            "id": name, "name": name.title(), "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
            "pipeline": pipeline})
    campaign = {"id": "nightly", "name": "Nightly", "priority": 30,
                "testdefs": ["../testdef/count/testdef.yml", {"testdef": "../testdef/again/testdef.yml", "priority": 60}]}
    editor.write(session, "campaigns/nightly.campaign.yml", content=yaml.safe_dump(campaign, sort_keys=False))
    scanned = editor.scan_workspace(session.folder, session.folder)
    assert scanned["campaigns"] == [{"path": "campaigns/nightly.campaign.yml", "id": "nightly", "name": "Nightly", "testdefs": 2}]
    assert "campaigns/nightly.campaign.yml" not in scanned["dictionaries"]

    found = editor.campaign_synthesis(session, "campaigns/nightly.campaign.yml")
    assert [(t["path"], t["id"], t["priority"]) for t in found["testdefs"]] == [
        ("testdef/count/testdef.yml", "count", 30), ("testdef/again/testdef.yml", "again", 60)]
    (ds,) = found["datasets"]
    assert ds["id"] == "ds" and ds["pinned"] is None and [u["written"] for u in ds["used_by"]] == ["v1.9.0", "v1.9.0"]
    assert found["problems"] == ["dataset 'ds' is imported by ../testdef/count/testdef.yml, ../testdef/again/testdef.yml: "
                                 "the campaign must give its version (datasets:)"]

    campaign.update(datasets={"ds": "v1.10.0", "extra": "v1"}, routing={"stage_tags": ["nope"]})
    editor.write(session, "campaigns/nightly.campaign.yml", content=yaml.safe_dump(campaign, sort_keys=False))
    found = editor.campaign_synthesis(session, "campaigns/nightly.campaign.yml")
    assert found["warnings"] == ["dataset 'extra' is pinned to v1 but no test definition of the campaign imports it"]
    assert found["problems"] == [f"../testdef/{n}/testdef.yml: stage slot 'bench': no 'counter_bench' stage of the lab "
                                 "tagged nope" for n in ("count", "again")]
    campaign.update(datasets={"ds": "v1.10.0"}, routing={"stage_tags": ["bench_2"]})
    editor.write(session, "campaigns/nightly.campaign.yml", content=yaml.safe_dump(campaign, sort_keys=False))
    found = editor.campaign_synthesis(session, "campaigns/nightly.campaign.yml")
    assert found["problems"] == [] and found["warnings"] == [] and found["datasets"][0]["pinned"] == "v1.10.0"

    job = editor.start_generate(session, "campaigns/nightly.campaign.yml", campaign=True)["job"]
    state, lines = _follow(editor, session, job)
    result = state["result"]
    assert result["ok"] and result["campaign"], result.get("error")
    manifest = result["manifest"]
    assert [d["priority"] for d in manifest["datapacks"]] == [30, 60]
    for entry in manifest["datapacks"]:
        assert [s["version"] for s in entry["baseline"]["sources"] if s["role"] == "dataset"] == ["v1.10.0"]
    view = repos.editor.seq.submit_campaign(editor.generated_campaign(session, result["name"]))
    assert view["campaign"] == "nightly" and [r["priority"] for r in view["runs"]] == [30, 60]
    assert all(repos.editor.seq.store.get_run(r["run"])["routing"] == {"stage_tags": ["bench_2"], "component_tags": {}}
               for r in view["runs"])
    with pytest.raises(SequencerError, match="no generated campaign"):
        editor.generated_campaign(session, "nope")


def test_requirements_view_follows_the_source_picked(repos):
    """No source picked: every source, each a top node; one picked: only its requirements and the links to them."""
    editor = repos.editor
    session = editor.open("workspace0")
    editor.write(session, "requirements.yml", content="default: sw\nsources:\n"
                 "  sw: {backend: yaml, label: Software, options: {file: sw.yml}}\n"
                 "  hw: {backend: yaml, options: {file: hw.yml}}\n")
    editor.write(session, "sw.yml", content="nodes: {SW: Software}\nrequirements:\n"
                 "  A-1: {path: SW, title: Linked}\n  A-2: {path: SW, title: Not linked}\n")
    editor.write(session, "hw.yml", content="nodes: {HW: Hardware}\nrequirements:\n  H-1: {path: HW, title: Linked}\n")
    editor.write(session, "testdef/count/testdef.yml", data={
        "id": "count", "name": "Count", "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
        "reqs": ["A-1", "hw:H-1"],
        "pipeline": {"phases": [{"id": "run", "stage_slots": ["bench"], "steps": [{"id": "start", "slot": "dut", "do": "start"}]}]}})

    every = editor.requirements(session)
    assert every["source"] is None and [c["name"] for c in every["source_cards"]] == ["sw", "hw"]
    assert [(n["id"], n["label"], [c["id"] for c in n["children"]]) for n in every["tree"]] == \
        [("sw", "Software (sw)", ["SW"]), ("hw", "hw", ["HW"])]
    rows = {r["key"]: (r["path"], r["coverage"]) for r in every["coverage"]["requirements"]}
    assert rows == {"A-1": ("sw/SW", "not run"), "A-2": ("sw/SW", "uncovered"), "hw:H-1": ("hw/HW", "not run")}

    hw = editor.requirements(session, "hw")
    assert hw["source"] == "hw" and [n["id"] for n in hw["tree"]] == ["HW"]
    assert {r["key"]: r["path"] for r in hw["coverage"]["requirements"]} == {"hw:H-1": "HW"}
    assert [lk["req"] for t in hw["coverage"]["tests"] for lk in t["links"]] == ["hw:H-1"]

    sw = editor.requirements(session, "sw")
    assert sorted(r["key"] for r in sw["coverage"]["requirements"]) == ["A-1", "A-2"]

    # the report: what the page shows, the node picked too, said at its top
    from testsuit.reqs.render import as_html, scope_text
    out, cov = editor.requirements_coverage(session, None, None, "sw/SW", False)
    assert cov.rows() == ["A-1", "A-2"] and [lk.req for t in cov.tests for lk in t.links] == ["A-1"]
    assert scope_text(out["scope"]) == "Covers every source: Software (sw), hw · node sw/SW only · every test definition"
    out, cov = editor.requirements_coverage(session, "hw", "")
    assert scope_text(out["scope"]) == "Covers source hw · every test definition"
    assert "Covers source hw" in as_html(cov, "t", scope=scope_text(out["scope"]))


def test_run_testdef_found_in_a_workspace(repos):
    """The Run page's Edit: where the test definition a run was generated from is now, in a tests repository: by the
    file it was generated from, else by its git repository (same remote) and its path there, else by its id."""
    from testsuit.sequencer.editor import _same_remote
    editor = repos.editor
    folder = Path(repos.config.server.workspaces[0])
    testdef = folder / "testdef" / "count" / "testdef.yml"
    testdef.parent.mkdir(parents=True)
    testdef.write_text("id: count\nname: Count\nsetup_file: ../../setup/bench_setup.yml\n")
    label = editor._repo("workspace0")["label"]
    found = editor.run_testdef({"testdef": {"id": "count", "file": str(testdef)}})
    assert found == {"repo": "workspace0", "file": "testdef/count/testdef.yml", "label": label, "match": "path"}
    # generated in another clone of the same repository: its path in the repository
    remote = git(folder, "remote", "get-url", "origin").strip()
    other = repos.root / "other-clone"
    manifest = {"testdef": {"id": "count", "file": str(other / "datapack" / "testdef" / "count" / "testdef.yml"),
                            "git": {"repo": remote, "root": str(other)}}}
    assert editor.run_testdef(manifest)["match"] == "git"
    # another repository, and its id not found: none; its id only: found when one test definition has it
    manifest["testdef"]["git"]["repo"] = "https://example.org/other/tests.git"
    assert editor.run_testdef(manifest)["match"] == "id"
    assert editor.run_testdef({"testdef": {"id": "gone", "file": "/nowhere/testdef.yml"}}) == {"repo": None}
    copy = folder / "testdef" / "count2" / "testdef.yml"
    copy.parent.mkdir(parents=True)
    copy.write_text(testdef.read_text())
    assert editor.run_testdef({"testdef": {"id": "count"}}) == {"repo": None}            # two have it: which one?
    assert _same_remote("git@gitlab.example.org:qa/tests.git", "https://gitlab.example.org/qa/tests")
    assert _same_remote("ssh://git@gitlab.example.org/qa/tests.git", "git@gitlab.example.org:qa/tests")
    assert not _same_remote("git@gitlab.example.org:qa/tests.git", "git@gitlab.example.org:qa/other.git")
