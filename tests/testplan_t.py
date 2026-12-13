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

"""The test plan of a test definition (sequencer SPEC section 5.2.2): what it will do, read from the test definition
as written, before any datapack is generated: its sections picked and folded, its checks, its problems, its seal and its
routes."""
import copy
import re

import pytest
from editor_t import Repos
from sequencer_t import PIPELINE

from testsuit.sequencer import reportseal
from testsuit.sequencer.testplan import PLAN_SECTIONS, PlanSelection, scenario_checks
from testsuit.sequencer.util import SequencerError

TESTDEF = "testdef/count/testdef.yml"


@pytest.fixture
def planned(tmp_path):
    """The bench's count test, with a description, a comment card and an exploit step checking criteria."""
    repos = Repos(tmp_path)
    editor = repos.editor
    session = editor.open("workspace0")
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][0]["comments"] = [{"text": "The counter must reach min_count", "step": "run"}]
    pipeline["phases"][1]["steps"].append({"id": "check", "needs": ["analyse"],
                                           "exploit": {"criteria": ["criteria/count"], "data": ["test_run:dut/output/*"]}})
    editor.write(session, "testdef/count/criteria/count/count.mexploit.yml",
                 content="enough:\n  type: assert\n  description: The counter counted enough.\n  reqs: [CNT-1]\n"
                         "  expression: 1 == 1\n")
    editor.write(session, "testdef/count/description.md", content="# Counting on {{ testdef.id }}\n\nIt counts.\n")
    editor.write(session, TESTDEF, data={"id": "count", "name": "Count", "description": "The counter counts.",
                                         "description_file": "description.md", "setup_file": "../../setup/bench_setup.yml",
                                         "setup_config": "bench", "pipeline": pipeline})
    return repos, editor, session


def test_plan_sections():
    default = PlanSelection.default()
    assert [s.id for s in default.sections] == [s.id for s in PLAN_SECTIONS]
    assert default.get("keys").collapsed and not default.get("pipeline").collapsed
    sel = PlanSelection.parse("keys,pipeline.commands.collapsed,description")      # the plan's order, whatever is given
    assert [s.id for s in sel.sections] == ["description", "pipeline", "keys"]
    assert sel.get("pipeline").collapsed and sel.has("pipeline", "commands")
    assert str(PlanSelection.parse(str(sel))) == str(sel)
    with pytest.raises(SequencerError, match="unknown report section 'review'"):
        PlanSelection.parse("review")                  # a section of the run report only
    with pytest.raises(SequencerError, match="has no option 'logs'"):
        PlanSelection.parse("pipeline.logs")


def test_scenario_checks(tmp_path):
    f = tmp_path / "a.mexploit.yml"
    f.write_text("t0:\n  type: time_origin\n  expression: 0\nmax:\n  type: within_range\n  reqs: R-1\n"
                 "  description: below max\n")
    assert scenario_checks(f) == ([{"name": "t0", "type": "time_origin", "description": "", "reqs": []},
                                   {"name": "max", "type": "within_range", "description": "below max", "reqs": ["R-1"]}], None)
    f.write_text("{% for p in ps %}\n{{ p }}: {type: assert}\n{% endfor %}\n")
    checks, problem = scenario_checks(f)
    assert checks == [] and "not read as written" in problem


def test_editor_test_plan(planned):
    repos, editor, session = planned
    page, selection = editor.test_plan(session, TESTDEF)
    assert str(selection) == str(PlanSelection.default())
    assert "<title>Count · test plan</title>" in page and "TEST PLAN" in page and "nothing run" in page
    assert [m for m in re.findall(r'id="sec-(\w+)"', page)] == [s.id for s in PLAN_SECTIONS]
    assert re.search(r'<details class="rsec" id="sec-keys">', page)                     # collapsed by default
    assert re.search(r"<h1[^>]*>Counting on count</h1>", page)                          # the description, rendered
    assert 'data-comp="dut"' in page and "counter_bench" in page                        # slots and stage slots
    assert "Phase <code>test_run</code>" in page and "command <b>start</b>" in page
    assert "<div class=card>The counter must reach min_count</div>" in page             # its comment card
    assert "<code>enough</code>" in page and "The counter counted enough." in page and "<code>CNT-1</code>" in page
    assert "Datasets" in page and "testsuit" in page                                    # baseline and software
    # a selection: only those sections, the option asked
    page, _ = editor.test_plan(session, TESTDEF, sections="pipeline.commands,criteria.collapsed")
    assert re.findall(r'id="sec-(\w+)"', page) == ["pipeline", "criteria"]
    assert "Commands as the lab implements them now" in page and '<details class="rsec" id="sec-criteria">' in page
    # the problems that would block generation, at its top
    editor.write(session, "testdef/count/description.md", content="![gone](gone.png)\n")
    page, _ = editor.test_plan(session, TESTDEF, sections="description")
    assert "to fix before its datapack can be generated" in page and "gone.png" in page


def test_test_plan_routes(planned, tmp_path):
    from fastapi.testclient import TestClient

    from testsuit.sequencer.api import create_app
    repos, editor, session = planned
    with TestClient(create_app(repos.editor.seq)) as client:
        sections = client.get("/edit/testplan/sections").json()
        assert [s["id"] for s in sections] == [s.id for s in PLAN_SECTIONS]
        sid = session.id                                # the scratch clone the fixture wrote in
        got = client.get(f"/edit/sessions/{sid}/testplan", params={"testdef": TESTDEF, "sections": "criteria",
                                                                     "download": "true"})
        assert got.status_code == 200, got.text
        assert got.headers["content-disposition"] == 'attachment; filename="count_test_plan.html"'
        assert "This report is sealed" in got.text
        checked = client.post("/reports/verify", content=got.content).json()
        assert checked["intact"] and checked["seal"]["plan"] == f"workspace0:{TESTDEF}" and checked["issued"]["kind"] == "plan"
        assert client.get(f"/edit/sessions/{sid}/testplan", params={"testdef": TESTDEF, "sections": "nope"}).status_code == 400
        # the standalone verifier: this sequencer's fingerprint filled in, nothing left to fill
        verifier = client.get("/reports/verifier")
        assert verifier.headers["content-disposition"] == 'attachment; filename="verify.html"'
        assert f'value="{checked["fingerprint"]}"' in verifier.text and "__TSQ_" not in verifier.text.split("<script>")[0]


def test_seal_plan(tmp_path):
    reports = reportseal.Reports(tmp_path / "key.pem", tmp_path / "issued.jsonl")
    page = reports.seal_plan("<html>plan</html>", "workspace0:t/testdef.yml", "criteria")
    result = reports.verify(page.encode())
    assert result["intact"] and result["seal"]["plan"] == "workspace0:t/testdef.yml" and result["issued"]["kind"] == "plan"
    assert not reports.verify(page.replace("plan</html>", "plan!</html>").encode())["intact"]
