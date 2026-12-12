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
holding only the pages their options ask for, and sealed reports checked for changes."""
import asyncio
import hashlib
import json
import re
import subprocess
import zipfile
from pathlib import Path

import pytest
import yaml

from sequencer_t import Bench, exploit_bench, run_until_done
from testsuit.datatools.datapack import datapack_tools
from testsuit.sequencer import export as ex
from testsuit.sequencer import reportseal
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


def test_seal(tmp_path):
    reports = reportseal.Reports(tmp_path / "key.pem", tmp_path / "issued.jsonl")
    page = reports.seal_page("<html><body>verdict -- succeeded</body></html>", "r1", "review")
    result = reports.verify(page.encode())
    assert result["intact"] and result["signature_ok"] and result["ours"] and result["issued"]["run"] == "r1"
    assert (tmp_path / "key.pem").stat().st_mode & 0o777 == 0o600
    tampered = reports.verify(page.replace("succeeded", "failed  ").encode())
    assert not tampered["intact"] and tampered["problems"] == ["its contents changed after the seal"]
    # a seal forged with another key: intact in itself, but neither this sequencer's nor issued by it
    other = reportseal.Reports(tmp_path / "other.pem", None)
    forged = other.seal_page(page.split(reportseal.MARK)[0].replace("succeeded", "failed"), "r1")
    result = reports.verify(forged.encode())
    assert result["intact"] and result["ours"] is False and result["issued"] is None
    # the signature itself changed
    seal = json.loads(page[page.rfind(reportseal.MARK) + len(reportseal.MARK):].removesuffix("-->\n"))
    seal["run"] = "r2"
    bad = page.split(reportseal.MARK)[0] + reportseal.MARK + json.dumps(seal) + "-->\n"
    assert reports.verify(bad.encode())["problems"] == ["its signature is not valid"]
    # unsigned: the checksum alone, still recorded as issued
    plain = reportseal.Reports(tmp_path / "none.pem", tmp_path / "issued.jsonl", sign=False)
    result = plain.verify(plain.seal_page("<p>x</p>", "r3").encode())
    assert result["intact"] and not result["signed"] and result["issued"]["run"] == "r3"
    assert not (tmp_path / "none.pem").exists()
    # a zip export: each file's checksum, signed
    z = tmp_path / "export.zip"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("index.html", "<p>report</p>")
        f.writestr("logs/a.html", "<p>log</p>")
    reports.seal_file(z, "r1")
    assert reports.verify(z.read_bytes())["intact"]
    with zipfile.ZipFile(z, "a") as f:
        f.writestr("extra.html", "<p>added</p>")
    assert reports.verify(z.read_bytes())["problems"] == ["extra.html: added after the seal"]
    assert reportseal.verify_bytes(b"<html></html>")["problems"][0].startswith("no seal")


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
    # sealed when asked: intact, signed by this sequencer, recorded as issued
    sealed = seq.run_report_html(run["id"], sections="review", seal=True)
    result = seq.reports.verify(sealed.encode())
    assert result["intact"] and result["ours"] and result["issued"]["run"] == run["id"] and "This report is sealed" in sealed
    (Path(__file__).parent / "tmp").mkdir(exist_ok=True)
    (Path(__file__).parent / "tmp" / "runreport.html").write_text(seq.run_report_html(run["id"], seal=True))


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
    assert out.name.endswith("_report.html") and seq.reports.verify(out.read_bytes())["issued"]["kind"] == "export"
    assert hashlib.sha256(out.read_bytes()).hexdigest() != reportseal.verify_bytes(out.read_bytes())["sha256"]
    with pytest.raises(SequencerError, match="for the report of a run only"):
        asyncio.run(seq.start_export("campaign", "x", sections="review"))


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
