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

"""Test campaigns: the campaign file, its datapacks generated with the dataset versions it pins, routing tags."""
"""Manual operations (sequencer SPEC section 6.9): a step that waits for the operator, and campaigns whose datapack
runs again when the bench was not set up right (section 9.6)."""
import asyncio
import copy
import zipfile

import pytest
import yaml
from sequencer_t import PIPELINE, Bench, run_until_done, running_step, write

from testsuit.datatools.datapack import datapack_tools
from testsuit.datatools.datapack.campaign import build_campaign
from testsuit.sequencer import manualstep as ms
from testsuit.sequencer.model import Step
from testsuit.sequencer.util import SequencerError

MANUAL = {"title": "Plug cable A", "text": "Plug **cable A** on pin F of {{ testdef.id }}.\n\n![Pin F](images/pin_f.png)",
          "checks": ["Cable A plugged on pin F", "Power LED green"]}
PNG = bytes.fromhex("89504e470d0a1a0a")


def test_manual_step_checked():
    Step.model_validate({"id": "plug", "manual": MANUAL}).check()
    with pytest.raises(SequencerError, match="takes a mapping"):
        ms.check_manual("plug it", "step 'plug'")
    for spec, problem in (({"text": "x", "steps": []}, "unknown 'manual' key"),
                          ({"title": "nothing to do"}, "needs a 'text' or 'checks'"),
                          ({"checks": "one"}, "list of non-empty texts"), ({"checks": [""]}, "list of non-empty texts"),
                          ({"text": "![x](../pin.png)"}, "inside its folder")):
        with pytest.raises(SequencerError, match=problem):
            Step.model_validate({"id": "plug", "manual": spec}).check()
    with pytest.raises(SequencerError, match="no 'slot' nor 'for_each'"):
        Step.model_validate({"id": "plug", "slot": "dut", "manual": MANUAL}).check()
    Step.model_validate({"id": "plug", "manual": {"text": "![web](https://example.org/a.png)"}}).check()


def test_manual_images_and_answers():
    spec = {"text": '![a](images/a.png) ![b](<images/b.png> "B") ![a](images/a.png) ![w](https://x.org/w.png)'}
    assert ms.images(spec) == ["images/a.png", "images/b.png", "https://x.org/w.png"]
    pipeline = {"phases": [{"id": "p", "steps": [{"id": "s", "manual": spec}],
                            "finally": [{"id": "f", "manual": {"text": "![c](c.jpg)"}}]}],
                "subpipelines": {"sub": {"steps": [{"id": "t", "manual": {"text": "![d](d/d.png)"}}]}}}
    assert ms.pipeline_manual_images(pipeline) == ["images/a.png", "images/b.png", "c.jpg", "d/d.png"]

    record = ms.waiting_record("plug", MANUAL)
    assert record["title"] == "Plug cable A" and [c["done"] for c in record["checks"]] == [False, False]
    with pytest.raises(SequencerError, match="tick or bypass every check before 'done' \\(2 left"):
        ms.acknowledge(record, {"outcome": "done"})
    assert ms.acknowledge(record, {"check": 0, "done": True}, by="ann") is None
    assert record["checks"][0]["by"] == "ann"
    with pytest.raises(SequencerError, match="no check 5"):
        ms.acknowledge(record, {"check": 5})
    assert ms.acknowledge(record, {"check": 1, "outcome": "done"}, by="bob") == "done"
    assert record["outcome"] == "done" and record["by"] == "bob"
    with pytest.raises(SequencerError, match="already done"):
        ms.acknowledge(record, {"outcome": "failed"})
    record = ms.waiting_record("plug", MANUAL)
    with pytest.raises(SequencerError, match="give a comment saying why it is bypassed"):
        ms.acknowledge(record, {"check": 1, "bypass": True})
    ms.acknowledge(record, {"check": 0, "comment": "cable a bit loose"}, by="ann")
    assert record["checks"][0] == {**record["checks"][0], "done": False, "comment": "cable a bit loose", "by": "ann"}
    ms.acknowledge(record, {"check": 0}, by="ann")                   # ticked, its comment kept
    assert record["checks"][0]["done"] and record["checks"][0]["comment"] == "cable a bit loose"
    ms.acknowledge(record, {"check": 1, "bypass": True, "comment": "LED broken, power measured"}, by="bob")
    assert record["checks"][1]["bypassed"] and not record["checks"][1]["done"]
    assert ms.bypassed(record) == [record["checks"][1]] and record["checks"][1]["nonconform"] is False
    ms.acknowledge(record, {"check": 1, "bypass": True, "nonconform": True}, by="bob")    # the operator's call
    assert record["checks"][1]["nonconform"] is True
    ms.acknowledge(record, {"check": 1, "bypass": False})
    assert "nonconform" not in record["checks"][1]
    with pytest.raises(SequencerError, match="1 left: Power LED green"):
        ms.acknowledge(record, {"outcome": "done"})
    ms.acknowledge(record, {"check": 1, "bypass": True})                # its comment is still its reason
    ms.acknowledge(record, {"note": "bench 2 only"})
    assert ms.acknowledge(record, {"outcome": "done"}) == "done" and record["note"] == "bench 2 only"
    steps = [{"phase": "p", "id": "s", "state": "running", "manual": {"title": "T", "since": "now", "outcome": None}},
             {"phase": "p", "id": "u", "state": "running", "manual": {"title": "U", "outcome": "done"}}]
    assert ms.awaiting(steps) == [{"step": "p:s", "title": "T", "since": "now"}]


def manual_pipeline(**step) -> dict:
    pipeline = copy.deepcopy(PIPELINE)
    steps = pipeline["phases"][0]["steps"]
    steps.insert(3, {"id": "plug", "manual": MANUAL, "needs": ["ready"], **step})
    steps[4]["needs"] = ["plug"]                          # run: after the cable is plugged
    return pipeline


def picture(bench: Bench, name: str) -> None:
    write(bench.dp / "testdef" / name / "images" / "pin_f.png", "")
    (bench.dp / "testdef" / name / "images" / "pin_f.png").write_bytes(PNG)


def manual_bench(tmp_path, monkeypatch, name: str = "plugged", **step) -> tuple[Bench, object]:
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    bench = Bench(tmp_path, stages=1)
    picture(bench, name)
    return bench, bench.build(name, manual_pipeline(**step))


async def waiting(seq, run_id: str) -> None:
    await running_step(seq, run_id, "test_run:plug")
    while not seq.executions[run_id].ctx.manual_waits:
        await asyncio.sleep(0.02)


def test_manual_step_waits_for_the_operator(tmp_path, monkeypatch):
    from testsuit.sequencer.api import create_app
    bench, zip_path = manual_bench(tmp_path, monkeypatch)
    with zipfile.ZipFile(zip_path) as z:                  # the picture travels with the datapack
        assert any(n.endswith("/definition/images/pin_f.png") for n in z.namelist())

    async def main():
        seq = bench.sequencer()
        routes = {(r.path, m): r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint") for m in r.methods}
        answer = routes[("/runs/{run_id}/manual/{step:path}", "POST")]
        run = seq.submit(zip_path)

        async def operator(seq):
            await waiting(seq, run["id"])
            listed = seq.store.runs()[0]                      # flagged in the All runs list
            assert listed["awaiting_manual"][0]["step"] == "test_run:plug"
            assert listed["awaiting_manual"][0]["title"] == "Plug cable A"
            shown = await routes[("/runs/{run_id}", "GET")](run["id"])
            record = next(s for s in shown["steps"] if s["id"] == "plug")
            assert record["manual"]["text"].startswith("Plug **cable A** on pin F of plugged.")
            assert record["manual"]["base"] == "definition/"
            with pytest.raises(Exception, match="tick or bypass every check"):
                await answer(run["id"], "test_run:plug", {"outcome": "done"})
            await answer(run["id"], "test_run:pl", {"check": 0, "by": "ann"})
            await answer(run["id"], "test_run:plug", {"check": 1, "bypass": True, "comment": "LED broken", "by": "ann",
                                                      "nonconform": True})
            done = await answer(run["id"], "test_run:plug", {"outcome": "done", "note": "on bench 1", "by": "ann"})
            assert done["manual"]["outcome"] == "done"
        [run] = await run_until_done(seq, [run["id"]], during=operator)
        await seq.close()
        return run
    run = asyncio.run(main())
    assert run["verdict"] == "succeeded" and run["awaiting_manual"] == []
    plug = next(s for s in run["steps"] if s["id"] == "plug")
    assert plug["state"] == "succeeded" and [c["by"] for c in plug["manual"]["checks"]] == ["ann", "ann"]
    assert plug["reason"] == "1 check(s) bypassed: Power LED green (LED broken)"
    log = next((tmp_path / "storage" / "runs" / run["id"]).rglob("plug.log")).read_text()
    assert "manual operation done by ann" in log and "[bypassed, non-conform] Power LED green (ann): LED broken" in log
    assert "comment: on bench 1" in log
    from testsuit.sequencer.campaigns import run_summary
    assert run_summary(run)["bypassed_checks"] == [{"step": "test_run:plug", "check": "Power LED green",
                                                   "comment": "LED broken", "by": "ann", "nonconform": True}]
    # the operator said the run cannot be conform without that check
    assert not run["conform"] and ("check 'Power LED green' of manual step test_run:plug bypassed by ann: LED broken"
                                   in run["nonconform"])
    assert [(i["action"], i["check"]) for i in run["interventions"]] == [("bypass", "Power LED green")]


def test_manual_step_failed_or_not_answered(tmp_path, monkeypatch):
    bench, zip_path = manual_bench(tmp_path, monkeypatch)
    with pytest.raises(datapack_tools.DatapackError, match="picture 'images/pin_f.png' shown by a manual step .* not found"):
        bench.build("unattended", manual_pipeline(timeout="0.3s"))
    picture(bench, "unattended")
    timed_out = bench.build("unattended", manual_pipeline(timeout="0.3s"))

    async def main():
        seq = bench.sequencer()
        run = seq.submit(zip_path)

        async def operator(seq):
            await waiting(seq, run["id"])
            with pytest.raises(SequencerError, match="no single manual operation 'test_run:nope'"):
                seq.answer_manual(run["id"], "test_run:nope", {"outcome": "failed"})
            seq.answer_manual(run["id"], "test_run:plug", {"outcome": "failed", "note": "no cable A on the bench"})
        [failed] = await run_until_done(seq, [run["id"]], during=operator)
        [unattended] = await run_until_done(seq, [seq.submit(timed_out)["id"]])
        with pytest.raises(SequencerError, match="waits for no manual operation"):
            seq.answer_manual(failed["id"], "test_run:plug", {"outcome": "done"})
        await seq.close()
        return failed, unattended
    failed, unattended = asyncio.run(main())
    plug = next(s for s in failed["steps"] if s["id"] == "plug")
    assert failed["verdict"] == "failed" and plug["reason"] == "manual operation failed: no cable A on the bench"
    assert next(s for s in failed["steps"] if s["id"] == "run")["state"] == "skipped"
    plug = next(s for s in unattended["steps"] if s["id"] == "plug")
    assert unattended["verdict"] == "error" and plug["reason"] == "manual operation: no answer in time"


def test_campaign_datapack_runs_again(tmp_path, monkeypatch):
    """the bench was not set up right: the operator fails the manual operation, the datapack runs again, unchanged,
    and the campaign's verdict is that of its last attempt"""
    bench, _ = manual_bench(tmp_path, monkeypatch)
    bench.build("count")
    path = bench.dp / "bench.campaign.yml"
    path.write_text(yaml.safe_dump({"id": "bench", "name": "Bench",
                                    "testdefs": ["testdef/count/testdef.yml", "testdef/plugged/testdef.yml"]}))
    folder = build_campaign(path, nocheck=True, output_dir=tmp_path / "campaigns")

    async def main():
        seq = bench.sequencer()
        view = seq.submit_campaign(folder)
        first = view["runs"][1]["run"]
        with pytest.raises(SequencerError, match="only an ended run"):
            seq.rerun(first)

        async def operator(seq):
            await waiting(seq, first)
            seq.answer_manual(first, "test_run:plug", {"outcome": "failed", "note": "wrong cable"})
        await run_until_done(seq, [r["run"] for r in view["runs"]], during=operator)
        view = seq.campaign_view(view["id"])
        assert view["state"] == "done" and view["verdict"] == "failed" and view["ended_at"]

        again = seq.rerun(first)
        assert again["id"] != first and again["rerun_of"] == first and again["campaign_run"] == view["id"]
        assert again["routing"] == seq.store.get_run(first)["routing"]
        with pytest.raises(SequencerError, match=f"earlier attempt: run {again['id']} took its place"):
            seq.rerun(first)
        view = seq.campaign_view(view["id"])
        assert view["state"] == "running" and view["verdict"] is None and not view["ended_at"]
        assert [r["run"] for r in view["runs"]][1] == again["id"] and view["counts"]["total"] == 2

        async def fixed(seq):
            await waiting(seq, again["id"])
            for i in range(2):
                seq.answer_manual(again["id"], "test_run:plug", {"check": i})
            seq.answer_manual(again["id"], "test_run:plug", {"outcome": "done"})
        await run_until_done(seq, [again["id"]], during=fixed)
        view = seq.campaign_view(view["id"])
        alone = seq.submit(bench.build("alone"))
        with pytest.raises(SequencerError, match="not part of a campaign run"):
            seq.rerun(alone["id"])
        await seq.close()
        return view
    view = asyncio.run(main())
    assert view["state"] == "done" and view["verdict"] == "succeeded"
    entry = view["runs"][1]
    assert entry["attempt"] == 2 and [a["verdict"] for a in entry["earlier"]] == ["failed"]
    assert entry["earlier"][0]["failed_step"]["id"] == "plug"
    from testsuit.sequencer.campaigns import report_html, report_text
    assert f'#/runs/{entry["earlier"][0]["run"]}' in report_html(view)
    assert "attempt 2 (earlier: " in "\n".join(report_text(view))


# ── operator controls (SPEC section 9.7) ──

async def paused(seq, run_id: str, key: str) -> None:
    while key not in (seq.executions.get(run_id).ctx.pauses if seq.executions.get(run_id) and seq.executions[run_id].ctx else {}):
        await asyncio.sleep(0.02)


def record_of(run: dict, step: str) -> dict:
    return next(s for s in run["steps"] if s["id"] == step)


def test_manual_redo_from(tmp_path, monkeypatch):
    """the operator answers 'redo from ready': ready and every step up to the operation run again, then it is asked
    again; the earlier passes are kept"""
    from testsuit.sequencer.api import create_app
    bench, zip_path = manual_bench(tmp_path, monkeypatch, manual={**MANUAL, "redo_from": ["ready"]})

    async def main():
        seq = bench.sequencer()
        routes = {(r.path, m): r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint") for m in r.methods}
        answer = routes[("/runs/{run_id}/manual/{step:path}", "POST")]
        run = seq.submit(zip_path)

        async def operator(seq):
            await waiting(seq, run["id"])
            with pytest.raises(Exception, match="'deploy' is not a step this operation can be redone from"):
                await answer(run["id"], "test_run:plug", {"outcome": "redo", "from": "deploy"})
            await answer(run["id"], "test_run:plug", {"outcome": "redo", "from": "ready", "note": "wrong pin", "by": "ann"})
            ctx = seq.executions[run["id"]].ctx
            while not (ctx.records.get("test_run:plug") and ctx.records["test_run:plug"].passes == 2 and ctx.manual_waits):
                await asyncio.sleep(0.02)
            assert ctx.records["test_run:ready[dut]"].passes == 2
            await answer(run["id"], "test_run:plug", {"check": 0})
            await answer(run["id"], "test_run:plug", {"check": 1})
            await answer(run["id"], "test_run:plug", {"outcome": "done"})
        [run] = await run_until_done(seq, [run["id"]], during=operator)
        await seq.close()
        return run
    run = asyncio.run(main())
    assert run["verdict"] == "succeeded" and run["conform"] is not None
    assert record_of(run, "plug")["passes"] == 2 and record_of(run, "deploy").get("passes", 1) == 1
    [redo] = run["interventions"]
    assert redo["action"] == "redo_from" and redo["target"] == "test_run:ready" and redo["by"] == "ann"
    assert redo["steps"] == ["ready", "plug", "run", "stop"] and redo["reason"] == "wrong pin"
    record = yaml.safe_load((tmp_path / "storage" / "runs" / run["id"]).rglob("run.yml").__next__().read_text())
    replaced = {(s["id"], s["state"]) for s in record["replaced_steps"]}
    assert ("ready", "succeeded") in replaced and ("plug", "cancelled") in replaced
    assert record["interventions"][0]["action"] == "redo_from"


def test_redo_from_checked():
    from testsuit.sequencer.model import Pipeline, flatten_phase, redo_problems  # noqa: F401
    pipeline = manual_pipeline(manual={**MANUAL, "redo_from": ["stop"]})
    flat = flatten_phase(Pipeline.model_validate(pipeline).phases[0], Pipeline.model_validate(pipeline))
    fs = next(f for f in flat.steps if f.id == "plug")
    with pytest.raises(SequencerError, match="redo_from 'stop' is not an earlier step it needs"):
        redo_problems(fs, flat, "test_run")
    with pytest.raises(SequencerError, match="'manual.redo_from' is a list"):
        ms.check_manual({"text": "x", "redo_from": "ready"}, "step 'plug'")


def test_step_mode_run_again_and_continue(tmp_path, monkeypatch):
    """breakpoints pause the run after a step: run it again, then Next; a step waiting for ever is continued
    anyway, which makes the run non-conform"""
    bench, zip_path = manual_bench(tmp_path, monkeypatch)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(zip_path)
        with pytest.raises(SequencerError, match="step mode 'sometimes'"):
            seq.set_control(run["id"], "sometimes")
        assert seq.set_control(run["id"], "breakpoints", ["test_run:ready"])["control"]["mode"] == "breakpoints"

        async def operator(seq):
            await paused(seq, run["id"], "test_run:ready")
            assert seq.store.get_run(run["id"])["paused"][0]["step"] == "test_run:ready"   # flagged in the list
            with pytest.raises(SequencerError, match="step test_run:start is not paused"):
                await seq.step_action(run["id"], "start", "next")
            await seq.step_action(run["id"], "test_run:ready", "run_again", by="ann", reason="LED was off")
            ctx = seq.executions[run["id"]].ctx
            while not ("test_run:ready" in ctx.pauses and ctx.records.get("test_run:ready[dut]") and ctx.records["test_run:ready[dut]"].passes == 2):
                await asyncio.sleep(0.02)
            await seq.step_action(run["id"], "test_run:ready", "next", by="ann")
            await waiting(seq, run["id"])
            with pytest.raises(SequencerError, match="say why"):
                await seq.step_action(run["id"], "plug", "continue")
            await seq.step_action(run["id"], "plug", "continue", by="bob", reason="cable checked by hand")
        [run] = await run_until_done(seq, [run["id"]], during=operator)
        with pytest.raises(SequencerError, match="no step of it runs here now"):
            await seq.step_action(run["id"], "plug", "next")
        await seq.close()
        return run
    run = asyncio.run(main())
    assert run["verdict"] == "succeeded" and run["paused"] == []
    assert [i["action"] for i in run["interventions"]] == ["run_again", "next", "continue"]
    assert record_of(run, "plug")["reason"] == "continued anyway: cable checked by hand"
    assert record_of(run, "ready")["passes"] == 2 and record_of(run, "run")["state"] == "succeeded"
    assert not run["conform"] and any("continued anyway by an operator (bob)" in n for n in run["nonconform"])


def test_continue_past_a_failed_step(tmp_path, monkeypatch):
    """a step failed while the phase still runs (an operation waits): continued anyway, the steps it held back run"""
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    bench = Bench(tmp_path, stages=1)
    pipeline = manual_pipeline(manual={"text": "Plug it", "checks": []})
    steps = pipeline["phases"][0]["steps"]
    steps.insert(4, {"id": "probe", "run": "exit 1", "needs": ["ready"]})
    next(s for s in steps if s["id"] == "run")["needs"] = ["plug", "probe"]
    zip_path = bench.build("probed", pipeline)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(zip_path)

        async def operator(seq):
            await waiting(seq, run["id"])
            ctx = seq.executions[run["id"]].ctx
            while ctx.records.get("test_run:probe") is None or ctx.records["test_run:probe"].state != "failed":
                await asyncio.sleep(0.02)
            await seq.step_action(run["id"], "probe", "continue", reason="probe wired the other way round")
            assert ctx.records["test_run:probe"].state == "succeeded"
            seq.answer_manual(run["id"], "test_run:plug", {"outcome": "done"})
        [run] = await run_until_done(seq, [run["id"]], during=operator)
        await seq.close()
        return run
    run = asyncio.run(main())
    assert run["verdict"] == "succeeded" and record_of(run, "run")["state"] == "succeeded"
    assert record_of(run, "probe")["reason"].startswith("continued anyway: probe wired the other way round (was failed")


def test_written_breakpoints(tmp_path, monkeypatch):
    """a pipeline's 'breakpoint: always' pauses after the step, 'on_error' only when it failed (continue_on_error
    or not); an operator can clear a written breakpoint for the run, and 'off' turns them all off"""
    with pytest.raises(ValueError, match="breakpoint"):
        Step.model_validate({"id": "s", "run": "true", "breakpoint": "sometimes"})
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    bench = Bench(tmp_path, stages=1)
    pipeline = copy.deepcopy(PIPELINE)
    steps = pipeline["phases"][0]["steps"]
    steps[1]["breakpoint"] = "always"                                    # start
    steps[2]["breakpoint"] = "on_error"                                  # ready: succeeds, no pause
    steps.insert(3, {"id": "probe", "run": "exit 1", "needs": ["ready"], "breakpoint": "on_error",
                     "continue_on_error": True})
    steps.insert(4, {"id": "probe2", "run": "exit 1", "needs": ["probe"], "breakpoint": "on_error",
                     "continue_on_error": True})
    steps[5]["needs"] = ["probe2"]                                       # run
    zip_path = bench.build("breaks", pipeline, duration=0)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(zip_path)

        async def operator(seq):
            await paused(seq, run["id"], "test_run:start")
            assert seq.executions[run["id"]].ctx.step_mode["mode"] == "breakpoints"   # written ones: on by default
            await seq.step_action(run["id"], "test_run:start", "next")
            await paused(seq, run["id"], "test_run:probe")
            ctx = seq.executions[run["id"]].ctx
            assert list(ctx.pauses) == ["test_run:probe"] and ctx.pauses["test_run:probe"]["ran"] == "failed"
            assert ctx.records["test_run:ready[dut]"].state == "succeeded"
            seq.set_control(run["id"], "breakpoints", [], ["test_run:probe", "test_run:probe2"])  # cleared: goes on
            while "test_run:probe" in ctx.pauses:
                await asyncio.sleep(0.02)
        [run] = await run_until_done(seq, [run["id"]], during=operator)
        await seq.close()
        return run
    run = asyncio.run(main())
    assert run["verdict"] == "succeeded" and run["paused"] == []
    assert record_of(run, "probe2")["state"] == "failed" and record_of(run, "stop")["state"] == "succeeded"

    async def off():
        seq = bench.sequencer()
        run = seq.submit(zip_path)
        seq.set_control(run["id"], "off")
        [run] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return run
    assert asyncio.run(off())["verdict"] == "succeeded"


def test_breakpoint_timeout(tmp_path, monkeypatch):
    """nobody answers a pause within [sequencer.breakpoints] timeout (default 1h): the phase's steps still to run are
    skipped, its finally steps run, and the run ends in error saying why; a phase timeout reached while paused says so"""
    from testsuit.sequencer.config import BreakpointSettings, Config
    assert Config().breakpoints.timeout == 3600.0
    assert BreakpointSettings(timeout="off").timeout is None and BreakpointSettings(timeout=0).timeout is None
    assert BreakpointSettings(timeout="30min").timeout == 1800.0
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    bench = Bench(tmp_path, stages=1)
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][0]["steps"][1]["breakpoint"] = "always"           # start
    zip_path = bench.build("bp_timeout", pipeline, duration=0)

    async def main(timeout):
        seq = bench.sequencer()
        seq.config.breakpoints.timeout = timeout
        run = seq.submit(zip_path)
        seen = {}

        async def operator(seq):
            await paused(seq, run["id"], "test_run:start")
            seen["until"] = seq.executions[run["id"]].ctx.pauses["test_run:start"].get("until")
        [run] = await run_until_done(seq, [run["id"]], during=operator)
        seen["report"] = seq.run_report_html(run["id"])
        await seq.close()
        return run, seen
    run, seen = asyncio.run(main(0.3))
    assert seen["until"]
    assert "BREAKPOINT TIMEOUT</b>: the run ended in error because nobody pressed Continue within 0.3s" in seen["report"]
    assert "⏱ breakpoint timed out</b>" in seen["report"]
    assert run["verdict"] == "error" and run["reason"].startswith("breakpoint timeout: nobody pressed Continue within 0.3s")
    assert "after step test_run:start" in run["reason"]
    assert run["control"]["timed_out"]["step"] == "test_run:start" and run["control"]["timed_out"]["after"] == 0.3
    assert record_of(run, "start")["state"] == "succeeded"
    assert record_of(run, "ready")["state"] == "skipped"
    assert record_of(run, "ready")["reason"] == "breakpoint timeout after step start"
    assert all(s["state"] == "succeeded" for s in run["steps"] if s["id"] == "collect" and s["phase"] == "test_run")
    assert all(s["phase"] != "exploit" for s in run["steps"])           # the next phase does not run

    phased = copy.deepcopy(pipeline)
    phased["phases"][0]["timeout"] = "1s"
    zip_path = bench.build("bp_phase_timeout", phased, duration=0)
    run, seen = asyncio.run(main(None))
    assert run["verdict"] == "error" and "BREAKPOINT TIMEOUT" not in seen["report"]
    assert run["reason"] == ("timeout: phase test_run did not end within its phase timeout (1s) while paused at the "
                             "breakpoint after step test_run:start (the time paused counts)")
    assert "timed_out" not in (run["control"] or {})
