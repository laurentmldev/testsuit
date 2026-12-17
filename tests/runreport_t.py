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


"""Run reports made of sections (sequencer SPEC section 11.2): picking them, folding them, their contents (the
configuration diagram and table, the baseline with the lab's local changes, the files with their checksums), exports
holding only the pages their options ask for, and the SHA-256 of an export, shown beside its download."""
import asyncio
import hashlib
import re
import subprocess
from pathlib import Path

import pytest
import yaml

from sequencer_t import Bench, exploit_bench, run_until_done
from testsuit.datatools.datapack import datapack_tools
from testsuit.sequencer import export as ex
from testsuit.sequencer.inventory import Component
from testsuit.sequencer.reportsections import SECTIONS, Selection
from testsuit.sequencer.util import SequencerError


def test_sections_selection():
    default = Selection.default()
    assert [s.id for s in default.sections] == [s.id for s in SECTIONS]
    assert str(default).startswith("review.journal,description,configuration,issues,criteria,steps.logs,")
    sel = Selection.parse("requirements,steps.logs.collapsed,review")       # the report's order, whatever is given
    assert [s.id for s in sel.sections] == ["review", "steps", "requirements"]
    assert sel.get("steps").collapsed and sel.has("steps", "logs") and "files" not in sel
    assert str(Selection.parse(str(sel))) == str(sel)
    assert str(Selection.parse({"review": {"collapsed": True}, "files": {"include": False}, "criteria": {"options": ["logs"]}})) \
        == "review.collapsed,criteria.logs"
    with pytest.raises(SequencerError, match="unknown report section 'nope'"):
        Selection.parse("nope")
    with pytest.raises(SequencerError, match="has no option 'logs'"):
        Selection.parse("review.logs")
    with pytest.raises(SequencerError, match="given twice"):
        Selection.parse("review,review.journal")
    assert not ex.holds_pages(Selection.parse("review,steps,files")) and ex.holds_pages(Selection.parse("files.contents"))


@pytest.fixture
def run_with_lab_changes(tmp_path, monkeypatch):
    """An exploit run on the bench, its lab a git work tree with a change by hand, its components with serial
    numbers."""
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    if not hasattr(Component, "serial"):                    # until components have their own serial number
        monkeypatch.setattr(Component, "serial", property(lambda self: str(self.vars.get("tsq_serial") or "")), raising=False)
    bench = Bench(tmp_path, stages=1)
    lab = tmp_path / "lab"
    inventory = yaml.safe_load((lab / "inventory.yml").read_text())
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_serial"] = "SN-0042"
    (lab / "inventory.yml").write_text(yaml.safe_dump(inventory))
    git = ["git", "-C", str(lab), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "."], check=True)
    subprocess.run([*git, "commit", "-qm", "lab"], check=True)
    with open(lab / "roles" / "bench.yml", "a") as f:
        f.write("# tuned by hand on the bench\n")
    zip_path = exploit_bench(bench, "xp", {"criteria": ["criteria/count"], "data": ["test_run:dut/output/*.csv"]},
                             min_count=3)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(zip_path)
        [run] = await run_until_done(seq, [run["id"]])
        return seq, run
    seq, run = asyncio.run(main())
    return bench, seq, run


def test_run_report_sections(run_with_lab_changes, tmp_path):
    bench, seq, run = run_with_lab_changes
    # the lab's local changes: kept with the results, the run not conform
    assert any("lab folder has local changes" in n for n in run["nonconform"]), run["nonconform"]
    page = seq.run_report_html(run["id"])
    titles = re.findall(r'<details class="rsec" id="sec-(\w+)" open>', page)
    assert titles == [s.id for s in SECTIONS]
    assert "NON-CONFORM" in page and "tuned by hand on the bench" in page and "Show the differences (lab)" in page
    # the configuration: the diagram and the table, linked by data-comp, the serial number in both
    assert page.count('data-comp="counter_1"') == 2 and "S/N SN-0042" in page and "<td>SN-0042</td>" in page
    conf = seq.report_data(run, Selection.parse("configuration")).configuration
    assert conf["components"][0]["id"] == "counter_1" and conf.get("source") != "lab"       # as kept with the run
    # the files: their checksums are the results' BagIt manifest's, the inputs as generated
    manifest = dict(reversed(line.split("  ", 1)) for line in seq.read_run_file(run, "manifest-sha256.txt").decode().splitlines())
    files = seq.report_data(run, Selection.parse("files")).files
    conf_file = next(f for f in files if f["path"].endswith("input/conf.txt"))
    assert conf_file["sha256"] == manifest[conf_file["path"]] == conf_file["expected"] and conf_file["state"] == "unchanged"
    assert any(f["kind"] == "output" and f["path"].endswith("counts.csv") for f in files)
    assert "<b>conform</b>: no difference found" in page
    # the baseline: testsuit's version at generation and at the run
    assert "<h3>Software</h3>" in page and "At the run" in page
    # sections left out, folded, with their options
    small = seq.run_report_html(run["id"], sections="review,steps.collapsed,files")
    assert re.findall(r'<details class="rsec" id="sec-(\w+)"( open)?>', small) == [("review", " open"), ("steps", ""), ("files", " open")]
    assert "Review journal" not in small and "<h3>Logs</h3>" not in small and "<svg class=\"cfg-diagram\"" not in small
    assert "Review journal" in seq.run_report_html(run["id"], sections="review.journal")
    (Path(__file__).parent / "tmp").mkdir(exist_ok=True)
    (Path(__file__).parent / "tmp" / "runreport.html").write_text(seq.run_report_html(run["id"]))


def test_run_export_sections(run_with_lab_changes, tmp_path):
    bench, seq, run = run_with_lab_changes
    # without logs, exploit reports nor previews: the report alone
    alone = ex.run_export(seq, run["id"], sections="review,configuration,files")
    assert alone.single and list(alone.pages) == ["index.html"]
    # the logs of the exploit steps and their reports only, no other step's log
    export = ex.run_export(seq, run["id"], sections="criteria.logs,steps")
    assert any(p.startswith("exploit/") for p in export.pages) and "logs/exploit_criteria.html" in export.pages
    assert "logs/sequencer.html" not in export.pages and not any(p.startswith("inputs/") for p in export.pages)
    # previews of the inputs and of the outputs
    export = ex.run_export(seq, run["id"], sections="files.contents")
    assert any(p.endswith("output/counts.csv.html") for p in export.pages) and any("/input/" in p for p in export.pages)

    async def job(sections):
        j = await seq.start_export("run", run["id"], sections=sections)
        while seq.export_job(j["id"])["state"] == "running":
            await asyncio.sleep(0.05)
        return seq.export_job(j["id"])
    done = asyncio.run(job("review,steps"))
    assert done["state"] == "done", done
    out = Path(done["file"])
    assert out.name.endswith("_report.html") and "tsq-seal" not in out.read_text()
    assert done["sha256"] == hashlib.sha256(out.read_bytes()).hexdigest()          # shown beside its download
    with pytest.raises(SequencerError, match="for the report of a run only"):
        asyncio.run(seq.start_export("campaign", "x", sections="review"))


def test_report_header_matches_the_exploit_report(tmp_path):
    """A run report, a campaign report and a test plan start as the exploit_runner report: the title and logo of
    testsuit.toml (as the UI's top bar), the report's title in a frame, a table of what the report is about; a DRAFT
    watermark while the review is open. When testsuit.toml sets neither, a logo set by a plugin comes first."""
    from testsuit.app.config import load_config as load_app_config
    from testsuit.exploit.runner import report_html as rh
    from testsuit.sequencer import campaigns
    from testsuit.sequencer.config import config_of
    from testsuit.sequencer.runreport import run_report_html
    run = {"id": "r1", "testdef": "count", "state": "done", "verdict": "failed", "name": "count_dp",
           "submitted_at": "2026-12-17T10:00:00+00:00", "conform": True, "review": {"state": "open"},
           "binding": {"slots": {"dut": "counter_1"}}}
    try:
        campaigns.set_report_brand()                                    # no testsuit.toml: testsuit's icon and title
        page = run_report_html(run)
        assert re.search(r'<div class="report-logo"><img class="brand-logo" src="data:image/svg\+xml;base64,[^"]+" alt="">'
                         r'<span class="brand-title">testsuit</span></div>', page)
        assert re.search(r'<h1 class="main-title">count <span class="badge failed">', page)
        assert re.search(r'<table class="main-info">.*<th>datapack</th><td><code>count_dp</code>.*<th>ran on</th><td>dut=counter_1', page)
        assert '<div class="watermark">- DRAFT -</div>' in page
        assert '<div class="watermark">' not in run_report_html({**run, "review": {"state": "signed_off"}})

        (tmp_path / "lab.png").write_bytes(b"\x89PNG fake")
        (tmp_path / "testsuit.toml").write_text('title = "Rail lab"\nlogo = "lab.png"\n')
        config = config_of(load_app_config(tmp_path / "testsuit.toml"))
        assert config.brand == {"title": "Rail lab", "logo": str(tmp_path / "lab.png"), "given": True}
        campaigns.set_report_brand(**config.brand)
        rh.set_default_report_logo(title="Toy Train")                     # a plugin's logo: testsuit.toml comes first
        page = campaigns.report_html({"id": "c1", "campaign": "nightly", "state": "done", "conform": True})
        assert 'src="data:image/png;base64,' in page and '<span class="brand-title">Rail lab</span>' in page
        assert "Toy Train" not in page
        campaigns.set_report_brand("Rail lab", "https://example.com/logo.svg", True)
        assert '<img class="brand-logo" src="https://example.com/logo.svg"' in run_report_html(run)

        campaigns.set_report_brand()                                    # testsuit.toml sets neither: the plugin's
        assert ">Toy Train<" in run_report_html(run) and "brand-title" not in run_report_html(run).split("</style>")[1]
        rh.set_default_report_logo(svg="")
        assert '<div class="report-logo">' not in run_report_html(run)
    finally:
        rh.set_default_report_logo()
        campaigns.set_report_brand()


def test_files_section_shows_modified_inputs():
    """An input found modified on the target (run.inputs): flagged, the run's inputs not conform."""
    from testsuit.sequencer.reportlinks import OnlineLinks
    from testsuit.sequencer.reportparts import files_html
    run = {"id": "r1", "inputs": {"conform": False, "checked": ["dut"], "modified": [
        {"slot": "dut", "path": "conf.txt", "state": "modified", "sha256": "a" * 64, "collected_sha256": "b" * 64}]}}
    files = [{"slot": "dut", "kind": "input", "path": "data/dut/input/conf.txt", "size": 3, "sha256": "a" * 64,
              "expected": "a" * 64, "state": "modified"},
             {"slot": "dut", "kind": "input_modified", "path": "data/dut/input_modified/conf.txt", "size": 4, "sha256": "b" * 64}]
    page = files_html(run, files, OnlineLinks(None), {})
    assert "<b>not conform</b>: 1 input file(s) modified" in page and '<tr class="warn">' in page and "input modified" in page
