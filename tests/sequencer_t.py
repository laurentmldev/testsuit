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

"""Sequencer kernel: a small bench of local processes run end to end (queue, locks, phases, abort, results)."""
import asyncio
import copy
import hashlib
import json
import re
import shutil
import socket
import time
import zipfile
from pathlib import Path

import pytest
import yaml

from testsuit.datatools.datapack import datapack_tools
from testsuit.datatools.datapack.datapack_tools import datapack, verify_datapack
from testsuit.sequencer.config import Config
from testsuit.sequencer.inventory import load_inventory
from testsuit.sequencer.lab import load_lab
from testsuit.sequencer.sequencer import EXIT_CODES, Sequencer
from testsuit.sequencer.store import Store

# A counter application: READY in its log, then a count in count.txt every 50 ms until TERM.
APP = """#!/bin/sh
out="$1"
mkdir -p "$out"
trap 'echo stopped >> "$out/app.log"; exit 0' TERM
echo "READY $(cat "$(dirname "$0")/conf.txt")" > "$out/app.log"
n=0
while true; do n=$((n+1)); echo $n > "$out/count.txt"; sleep 0.05; done
"""

# The analysis: succeeded when the dut counted at least {{ min_count }}.
CHECK = """#!/bin/sh
count=$(cat "$1/data/count.txt")
echo "count $count, min {{ min_count }}" | tee "$2/verdict.txt"
[ "$count" -ge {{ min_count }} ]
"""

LAB_ROLES = {                                            # abstract: the commands a role offers
    "roles": {
        "dut": {"extends": "linux_system", "commands": {"start": "Starts the counter.", "stop": "Stops it.",
                                                        "ready": "Waits until it counts.", "version": None}},
        "sequencer": {"extends": "linux_system"},
    },
}

LAB_COMPONENTS = {                                       # concrete: how they are implemented
    "component_classes": {
        "counter_host": {
            "extends": "linux_system",
            "roles": ["dut"],                            # the roles it implements: its hosts are duts
            "commands": {
                "start": {"run": "sh {{ component.input_dir }}/app.sh {{ component.output_dir }}", "detach": True},
                "stop": {"signal": "TERM", "timeout": "5s"},
                "ready": {"wait_for": {"log": {"file": "{{ component.output_dir }}/app.log", "regex": "READY"},
                                       "timeout": "10s"}},
                "version": {"run": "echo counter-1.2.0"},
            },
        },
    },
}

SETUP = {
    "id": "bench_setup",
    "name": "Counter bench",
    "dictionaries": ["globals.yml"],
    "slot_classes": {
        "dut_app": {"configurations": {"standard": {"inputs": [
            {"source": "files/app.sh", "target": "app.sh", "method": "copy"},
            {"source": "files/conf.txt", "target": "conf.txt"}]}}},
        "analysis": {"configurations": {"standard": {"inputs": [
            {"source": "files/check.sh", "target": "check.sh"}]}}},
    },
    "configurations": {"bench": {
        "stage_slots": {"bench": {"type": "counter_bench"}},
        "slots": {
            "dut": {"name": "Device under test", "slot_class": "dut_app", "configuration": "standard", "stage_slot": "bench",
                    "role": "dut"},
            "analysis": {"name": "Analysis", "slot_class": "analysis", "configuration": "standard", "role": "sequencer"},
        }}},
}

PIPELINE = {
    "timeout": "2m",
    "phases": [
        {"id": "test_run", "stage_slots": ["bench"],
         "steps": [
             {"id": "deploy", "for_each": "slots", "do": "deploy"},
             {"id": "start", "slot": "dut", "do": "start", "needs": ["deploy"]},
             {"id": "ready", "slot": "dut", "do": "ready", "needs": ["start"]},
             {"id": "run", "delay": "{{ duration }}", "needs": ["ready"]},
             {"id": "stop", "slot": "dut", "do": "stop", "needs": ["run"]}],
         "finally": [{"id": "collect", "for_each": "slots", "do": "collect"}]},
        {"id": "exploit", "needs": ["test_run"], "slots": ["analysis"],
         "inputs": [{"from": "test_run:dut/output/count.txt", "to": "analysis/input/data/"}],
         "steps": [{"id": "deploy", "slot": "analysis", "do": "deploy"},
                   {"id": "analyse", "slot": "analysis", "needs": ["deploy"],
                    "run": "sh {{ slot.input_dir }}/check.sh {{ slot.input_dir }} {{ slot.output_dir }}"}],
         "finally": [{"id": "collect", "slot": "analysis", "do": "collect"}]},
    ],
}


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


class Bench:
    """A lab of two counter benches and the sequencer host, all local processes, under tmp_path."""

    def __init__(self, root: Path, stages: int = 2):
        self.root = root
        lab = root / "lab"
        inventory = {"all": {
            "vars": {"tsq_transport": "local", "tsq_library": ["roles/", "classes/"]},
            "hosts": {"seq_host": {"tsq_role": "sequencer", "tsq_lock": "none",
                                   "tsq_remote_root": str(root / "remote" / "seq_host")}},
            "children": {f"bench_{i}": {"vars": {"tsq_stage_type": "counter_bench"}, "hosts": {
                f"counter_{i}": {"tsq_extends": "counter_host",
                                 "tsq_remote_root": str(root / "remote" / f"counter_{i}")}}}
                for i in range(1, stages + 1)}}}
        write(lab / "inventory.yml", yaml.safe_dump(inventory))
        write(lab / "roles" / "bench.yml", yaml.safe_dump(LAB_ROLES))
        write(lab / "classes" / "bench.yml", yaml.safe_dump(LAB_COMPONENTS))
        self.config = Config.model_validate({
            "lab": {"folder": str(lab), "inventory": "inventory.yml", "require_tag": False},
            "storage": {"root": str(root / "storage"), "min_free_space": "1MB"},
            "selftest": {"before_each_run": True, "timeout": "20s", "max_attempts": 2},
            "monitor": {"interval": "1h"}})
        dp = root / "datapack"
        write(dp / "setup" / "bench_setup.yml", yaml.safe_dump(SETUP))
        write(dp / "setup" / "globals.yml", yaml.safe_dump({"duration": "0.5s", "min_count": 3}))
        write(dp / "setup" / "files" / "app.sh", APP)
        write(dp / "setup" / "files" / "conf.txt", "{{ testdef.id }}\n")
        write(dp / "setup" / "files" / "check.sh", CHECK)
        self.dp = dp

    def build(self, name: str = "count", pipeline: dict | None = None, **values) -> Path:
        testdef = {"id": name, "name": name, "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench",
                   "dictionaries": ["values.yml"], "pipeline": pipeline or PIPELINE}
        folder = self.dp / "testdef" / name
        write(folder / "values.yml", yaml.safe_dump(values))
        write(folder / "testdef.yml", yaml.safe_dump(testdef))
        return datapack(folder / "testdef.yml", nocheck=True, output_dir=self.root / "zips")

    def sequencer(self) -> Sequencer:
        return Sequencer(self.config)


@pytest.fixture
def no_git(monkeypatch):
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})


@pytest.fixture
def bench(tmp_path, no_git):
    return Bench(tmp_path)


async def run_until_done(seq: Sequencer, run_ids: list[str], timeout: float = 60, during=None):
    loop = asyncio.ensure_future(seq.scheduler_loop())
    try:
        async def wait():
            if during is not None:
                await during(seq)
            while any(seq.store.get_run(r)["state"] not in ("done", "cancelled") for r in run_ids):
                await asyncio.sleep(0.05)
        await asyncio.wait_for(wait(), timeout)
    finally:
        loop.cancel()
        await asyncio.gather(loop, return_exceptions=True)
    return [seq.store.get_run(r) for r in run_ids]


async def running_step(seq: Sequencer, run_id: str, key: str) -> None:
    """Wait until a step of a run is running."""
    while True:
        execution = seq.executions.get(run_id)
        record = execution.ctx.records.get(key) if execution and execution.ctx else None
        if record is not None and record.state == "running":
            return
        await asyncio.sleep(0.05)


def results_of(run: dict) -> dict:
    with zipfile.ZipFile(run["results"]) as z:
        root = z.namelist()[0].split("/")[0]
        return {n[len(root) + 1:]: n for n in z.namelist()}, z, root


def read_member(run: dict, name: str) -> str:
    with zipfile.ZipFile(run["results"]) as z:
        root = z.namelist()[0].split("/")[0]
        return z.read(f"{root}/{name}").decode()


def test_inventory(bench):
    inv = load_inventory(bench.config.inventory_file)
    assert sorted(inv.stages) == ["bench_1", "bench_2"]
    assert inv.components["counter_1"].extends == "counter_host" and inv.components["seq_host"].adhoc


def test_inventory_descriptions(tmp_path):
    """Each level has its own tsq_description: the lab's, a stage's and a component's, none inherited."""
    path = tmp_path / "inv.yml"
    path.write_text(yaml.safe_dump({"all": {
        "vars": {"tsq_description": "the lab", "x": 1},
        "hosts": {"adhoc": {}},
        "children": {"st": {"vars": {"tsq_stage_type": "t", "tsq_description": "the stage"},
                            "hosts": {"a": {"tsq_description": "comp a"}, "b": {}}}}}}))
    inv = load_inventory(path)
    assert inv.description == "the lab" and inv.stages["st"].description == "the stage"
    assert inv.components["a"].description == "comp a"
    assert inv.components["b"].description == "" and inv.components["adhoc"].description == ""
    assert "tsq_description" not in inv.components["b"].vars_in(inv.stages["st"])
    assert inv.components["b"].vars_in(inv.stages["st"])["x"] == 1


def test_inventory_stage_settings(tmp_path):
    """An address or a login given on a stage group applies to its hosts, unless a host gives its own; a shared
    component takes only what its stage groups agree on."""
    from testsuit.sequencer.transports import create_transport
    path = tmp_path / "inv.yml"
    path.write_text(yaml.safe_dump({"all": {"children": {
        "st1": {"vars": {"tsq_stage_type": "t", "ansible_host": "10.0.0.5", "ansible_user": "lab", "ansible_port": 2222},
                "hosts": {"a": {}, "b": {}, "c": {"ansible_host": "10.0.0.9"}, "shared": {}}},
        "st2": {"vars": {"tsq_stage_type": "t", "ansible_host": "10.0.0.6", "ansible_user": "lab"},
                "hosts": {"shared": {}}}}}}))
    inv = load_inventory(path)
    hosts = {c: inv.components[c].host for c in ("a", "b", "c", "shared")}
    assert hosts == {"a": "10.0.0.5", "b": "10.0.0.5", "c": "10.0.0.9", "shared": "shared"}
    transport = create_transport("ssh", inv.components["a"])
    assert (transport.host, transport.vars["ansible_user"], transport.vars["ansible_port"]) == ("10.0.0.5", "lab", 2222)
    assert inv.components["shared"].settings["ansible_user"] == "lab" and "ansible_port" not in inv.components["shared"].settings


def test_inventory_nested_vars(tmp_path):
    """A variable can hold nested keys, written nested or as a dotted name; the lab, its groups, a stage and the
    host merge them key by key (the host winning), and templates read them as component.vars.<group>.<key>."""
    from testsuit.sequencer.util import SequencerError, render
    path = tmp_path / "inv.yml"
    path.write_text(yaml.safe_dump({"all": {
        "vars": {"custom_grp.keyD": "lab", "tsq_hosts": {"bench.pi": "10.0.0.7"}},
        "children": {
            "plain": {"vars": {"custom_grp": {"keyC": "group"}}, "hosts": {"MY_COMP": {}}},
            "st1": {"vars": {"tsq_stage_type": "t", "custom_grp": {"keyA": "stage", "keyB": "stage"}},
                    "hosts": {"MY_COMP": {"custom_grp.keyA": "some value", "deep.a.b": 1}, "shared": {}}},
            "st2": {"vars": {"tsq_stage_type": "t", "custom_grp": {"keyA": "stage", "keyB": "other"}},
                    "hosts": {"shared": {}}}}}}))
    inv = load_inventory(path)
    comp = inv.components["MY_COMP"]
    seen = comp.vars_in(inv.stages["st1"])
    assert seen["custom_grp"] == {"keyA": "some value", "keyB": "stage", "keyC": "group", "keyD": "lab"}
    assert seen["deep"] == {"a": {"b": 1}} and comp.settings["custom_grp"] == seen["custom_grp"]
    assert render("{{ component.vars.custom_grp.keyA }}", {"component": {"vars": seen}}) == "some value"
    assert inv.hosts == {"bench.pi": "10.0.0.7"}                    # tsq_ variables keep their dotted names
    assert inv.components["shared"].settings["custom_grp"] == {"keyA": "stage", "keyD": "lab"}  # what st1, st2 agree on
    for bad in ({"tsq_lock.x": 1}, {"a": 1, "a.b": 2}, {"a..b": 1}):
        path.write_text(yaml.safe_dump({"all": {"hosts": {"h": bad}}}))
        with pytest.raises(SequencerError):
            load_inventory(path)


def test_inventory_host_names(tmp_path):
    """all.vars.tsq_hosts names addresses: a component's ansible_host (or its id) can be one of the names, which the
    sequencer translates wherever it uses the address; the name stays available."""
    from testsuit.sequencer.transports import create_transport
    from testsuit.sequencer.util import SequencerError
    path = tmp_path / "inv.yml"

    def inventory(names, hosts=None, **group_vars):
        path.write_text(yaml.safe_dump({"all": {
            "vars": {"tsq_hosts": names},
            "hosts": hosts or {"direct": {"ansible_host": "10.0.0.9"}, "psu-a": {}, "unnamed": {}},
            "children": {"st": {"vars": {"tsq_stage_type": "t", "ansible_host": "bench-pi", **group_vars},
                                "hosts": {"a": {}, "b": {"ansible_host": "psu-a"}}}}}}))
        return load_inventory(path)

    inv = inventory({"bench-pi": "10.0.1.20", "psu-a": "psu.lab.example"})
    assert inv.hosts == {"bench-pi": "10.0.1.20", "psu-a": "psu.lab.example"}
    seen = {c.id: (c.host, c.host_alias) for c in inv.components.values()}
    assert seen == {"a": ("10.0.1.20", "bench-pi"), "b": ("psu.lab.example", "psu-a"), "direct": ("10.0.0.9", ""),
                    "psu-a": ("psu.lab.example", "psu-a"), "unnamed": ("unnamed", "")}
    assert create_transport("ssh", inv.components["a"]).host == "10.0.1.20"
    a = inv.components["a"]
    assert a.settings["ansible_host"] == "bench-pi" and "tsq_hosts" not in a.vars      # the table is the lab's
    assert inventory(None).components["a"].host == "bench-pi"                          # no table: as before

    for names, why in (({"bench-pi": "psu-a", "psu-a": "10.0.0.1"}, "another name of the table"),
                       ({"bench-pi": ""}, "must have an address"), ({"bench pi": "10.0.0.1"}, "is not a name"),
                       (["bench-pi"], "must be a mapping"), ({"bench-pi": 12}, "must have an address")):
        with pytest.raises(SequencerError, match=why):
            inventory(names)
    with pytest.raises(SequencerError, match="goes in all.vars"):
        inventory({}, tsq_hosts={"x": "10.0.0.1"})
    with pytest.raises(SequencerError, match="goes in all.vars"):
        inventory({}, hosts={"h": {"tsq_hosts": {"x": "10.0.0.1"}}})


def test_role_inputs(tmp_path):
    """A role lists the inputs it expects; a role extending it adds to them or redefines one by name."""
    from testsuit.sequencer.library import Library
    from testsuit.sequencer.util import SequencerError
    folder = tmp_path / "lib"
    write(folder / "roles.yml", yaml.safe_dump({"roles": {
        "app": {"extends": "linux_system", "inputs": [
            {"name": "app", "type": "folder", "description": "The build: `make dist`."},
            {"name": "config.yml", "optional": True}]},
        "pilot": {"extends": "app", "inputs": [{"name": "config.yml", "description": "Required here."},
                                               {"name": "profile.bin"}]}}}))
    lib = Library.load([folder])
    assert [(i["name"], i["type"], i["optional"], i["from"]) for i in lib.role_inputs("pilot")] == [
        ("app/", "folder", False, "app"), ("config.yml", "file", False, "pilot"), ("profile.bin", "file", False, "pilot")]
    assert lib.role_inputs("app")[0]["description"] == "The build: `make dist`."
    write(folder / "roles.yml", yaml.safe_dump({"roles": {"bad": {"inputs": [{"name": "x", "type": "socket"}]}}}))
    with pytest.raises(SequencerError, match="type 'socket' is not file or folder"):
        Library.load([folder])


def test_roles_and_components(bench):
    """A role lists commands, the components implement them: a component, or a host, missing one of its role's
    commands does not load; a host has the role of its component, or picks one of its roles; tsq_type and
    tsq_types, and a datapack type's extends or commands, are refused with what to write instead."""
    from types import SimpleNamespace

    from testsuit.datatools.datapack.datapack_tools import DatapackError
    from testsuit.sequencer.intake import check_against_lab
    from testsuit.sequencer.lab import load_lab
    from testsuit.sequencer.model import needs_from_setup
    from testsuit.sequencer.util import SequencerError

    lab = load_lab(Path(bench.config.lab.folder), bench.config.inventory_file, require_tag=False)
    resolved = lab.resolve(lab.inventory.components["counter_1"])
    assert sorted(resolved.commands) == ["collect", "deploy", "kill", "ready", "start", "stop", "version"]
    assert resolved.chain == ["component", "linux_system", "counter_host", "counter_1"]
    assert sorted(lab.library.role_commands("dut")) == ["collect", "deploy", "kill", "ready", "start", "stop",
                                                        "version"]
    lab_folder = Path(bench.config.lab.folder)
    components = copy.deepcopy(LAB_COMPONENTS)
    del components["component_classes"]["counter_host"]["commands"]["ready"]
    components["component_classes"]["counter_host"]["commands"]["reset"] = {"run": "true"}
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump(components))
    with pytest.raises(SequencerError, match="class 'counter_host' .* does not implement ready, listed by its role 'dut'"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    lab = load_lab(lab_folder, bench.config.inventory_file, require_tag=False, strict=False)
    assert lab.extra_commands["counter_1"] == ["reset"]
    del components["component_classes"]["counter_host"]["roles"]          # a base: its hosts give their role
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump(components))
    with pytest.raises(SequencerError, match="'counter_1': no role: give tsq_role"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    inventory = yaml.safe_load(bench.config.inventory_file.read_text())
    for i in (1, 2):
        inventory["all"]["children"][f"bench_{i}"]["hosts"][f"counter_{i}"]["tsq_role"] = "dut"
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="'counter_1' does not implement ready, listed by its role 'dut'"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)

    # a component supporting several roles: its hosts pick one
    roles = copy.deepcopy(LAB_ROLES)
    roles["roles"]["spare"] = {"extends": "linux_system", "commands": {"start": "Starts it."}}
    write(lab_folder / "roles" / "bench.yml", yaml.safe_dump(roles))
    components = copy.deepcopy(LAB_COMPONENTS)
    components["component_classes"]["counter_host"]["roles"] = ["dut", "spare"]
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump(components))
    del inventory["all"]["children"]["bench_2"]["hosts"]["counter_2"]["tsq_role"]
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match=r"'counter_2': its class 'counter_host' supports several roles "
                                             r"\(dut, spare\): pick one with tsq_role"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    inventory["all"]["children"]["bench_2"]["hosts"]["counter_2"]["tsq_role"] = "spare"
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    lab = load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    assert (lab.inventory.components["counter_1"].role, lab.inventory.components["counter_2"].role) == ("dut", "spare")
    assert lab.extra_commands == {}            # what counter_host implements for 'dut' is no extra on a 'spare'
    inventory["all"]["children"]["bench_2"]["hosts"]["counter_2"]["tsq_role"] = "sequencer"
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="role 'sequencer' \\(tsq_role\\) is not one its class 'counter_host' "
                                             "supports: dut, spare"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    del inventory["all"]["children"]["bench_2"]["hosts"]["counter_2"]["tsq_role"]
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    components["component_classes"]["counter_host"]["roles"] = ["dut", "nope"]
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump(components))
    with pytest.raises(SequencerError, match="component 'counter_host' .*: unknown role 'nope'"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump({"components": LAB_COMPONENTS["component_classes"]}))
    with pytest.raises(SequencerError, match="'components' is now 'component_classes'"):      # the former name
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump({"models": LAB_COMPONENTS["component_classes"]}))
    with pytest.raises(SequencerError, match="'models' is now 'component_classes'"):          # the former name
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump(LAB_COMPONENTS))
    roles = copy.deepcopy(LAB_ROLES)
    roles["roles"]["dut"]["commands"]["start"] = {"run": "x"}
    write(lab_folder / "roles" / "bench.yml", yaml.safe_dump(roles))
    with pytest.raises(SequencerError, match="implementations go in the lab components"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    write(lab_folder / "roles" / "bench.yml", yaml.safe_dump(LAB_ROLES))

    inventory["all"]["vars"]["tsq_types"] = ["types/"]
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="'tsq_types' is gone"):
        load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    del inventory["all"]["vars"]["tsq_types"]
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_type"] = "counter_host"
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="'tsq_type' is gone"):
        load_inventory(bench.config.inventory_file)
    del inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_type"]
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_role"] = "nope"
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="role 'nope' \\(tsq_role\\) is not one its class"):
        load_lab(Path(bench.config.lab.folder), bench.config.inventory_file, require_tag=False)

    setup = copy.deepcopy(SETUP)
    setup["configurations"]["bench"]["slots"]["dut"]["role"] = "counter"
    needs = needs_from_setup(setup, "bench")
    assert "slot 'dut': role 'counter' is not a role of the lab" in check_against_lab(SimpleNamespace(needs=needs), lab)
    setup["slot_classes"]["dut_app"]["extends"] = "counter_host"
    with pytest.raises(SequencerError, match="'extends' is gone"):
        needs_from_setup(setup, "bench")
    write(bench.dp / "setup" / "bench_setup.yml", yaml.safe_dump(setup))
    with pytest.raises(DatapackError, match="'extends' is gone"):
        bench.build()


def test_run_succeeded(bench):
    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build())
        assert run["state"] == "queued" and run["conform"] is False   # built with nocheck
        [run] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return run
    run = asyncio.run(main())
    assert (run["verdict"], run["reason"]) == ("succeeded", "")
    assert EXIT_CODES[run["verdict"]] == 0
    assert run["results"].endswith("_results_NONCONFORM.zip")
    assert verify_datapack(Path(run["results"])) == []
    record = yaml.safe_load(read_member(run, "run.yml"))
    assert record["phases"] == {"test_run": "succeeded", "exploit": "succeeded"}
    assert record["binding"]["stage_slots"]["bench"] in ("bench_1", "bench_2")
    assert int(read_member(run, "data/dut/output/count.txt")) >= 3
    assert read_member(run, "data/dut/output/app.log").splitlines() == ["READY count", "stopped"]
    assert read_member(run, "data/analysis/output/verdict.txt").startswith("count ")
    assert "data/analysis/input/data/count.txt" in results_of(run)[0]
    assert "logs/test_run/start[dut].log" in results_of(run)[0]
    # each step's log is also next to the outputs of its slot
    # under steps/, numbered in execution order: sorted by name, they read as the steps ran
    prefix = "data/dut/output/steps/"
    logged = sorted(n[len(prefix):] for n in results_of(run)[0] if n.startswith(prefix) and n.endswith(".log"))
    ids = [n.split("_", 1)[1][:-4] for n in logged]
    assert [int(n.split("_", 1)[0]) for n in logged] == list(range(1, len(logged) + 1))
    assert all(len(n.split("_", 1)[0]) == 3 for n in logged)
    assert "start" in ids and "collect" in ids and ids.index("start") < ids.index("collect")
    started = {s["id"]: s["started"] for s in record["steps"] if s.get("slot") == "dut" and s.get("log")}
    assert [started[i] for i in ids] == sorted(started[i] for i in ids)
    start_log = logged[ids.index("start")]
    assert read_member(run, prefix + start_log) == read_member(run, "logs/test_run/start[dut].log")
    baseline = yaml.safe_load(read_member(run, "baseline.yml"))
    concrete = record["binding"]["slots"]["dut"]
    assert baseline["run"]["components"][concrete]["version"] == "counter-1.2.0"
    # a 'do:' step says which lab command it ran and where it is defined: the Run page opens the editor there
    start = next(s for s in record["steps"] if s["phase"] == "test_run" and s["id"] == "start")
    assert start["lab_command"] == {"name": "start", "component": concrete, "source": start["lab_command"]["source"]}
    assert start["lab_command"]["source"].startswith("class ")
    # a built-in deploy and collect list, per slot, the files they sent or kept and their size
    deploy = next(s for s in record["steps"] if s["phase"] == "exploit" and s["id"] == "deploy")
    assert deploy["files"]["action"] == "deploy" and deploy["files"]["dir"] == "data/analysis/input"
    count_txt = read_member(run, "data/analysis/input/data/count.txt").encode()
    assert {"path": "data/count.txt", "size": len(count_txt), "sha256": hashlib.sha256(count_txt).hexdigest()} in deploy["files"]["list"]
    collect = next(s for s in record["steps"] if s["phase"] == "test_run" and s["id"] == "collect" and s["slot"] == "dut")
    files = collect["files"]
    assert (files["action"], files["dir"], files["more"]) == ("collect", "data/dut/output", 0)
    assert files["remote"].endswith("/dut/output")
    assert [f["path"] for f in files["list"]] == sorted(f["path"] for f in files["list"])
    app_log = read_member(run, "data/dut/output/app.log").encode()
    assert {"path": "app.log", "size": len(app_log), "sha256": hashlib.sha256(app_log).hexdigest()} in files["list"]
    # the inputs deployed are collected back and found unchanged: the run's inputs are conform
    assert files["inputs"]["checked"] and files["inputs"]["conform"] and files["inputs"]["changed"] == 0
    assert {e["state"] for e in files["inputs"]["list"]} == {"unchanged"} and files["inputs"]["modified_dir"] is None
    assert record["inputs"] == {"conform": True, "checked": ["analysis", "dut"], "modified": []}
    assert not any(n.startswith("inputs of slot") for n in record["nonconform"])
    assert files["count"] == len(files["list"]) and files["bytes"] == sum(f["size"] for f in files["list"])
    assert "files" not in start
    selftest = yaml.safe_load(read_member(run, "selftest.yml"))
    assert all(r["ok"] for r in selftest["attempts"])
    seq_store = Store(bench.config.storage_path("database"))
    assert seq_store.locks() == []                                   # everything released


def test_failed_verdict(bench):
    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build("too_short", min_count=100000))
        [run] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return run
    run = asyncio.run(main())
    assert run["verdict"] == "failed" and EXIT_CODES["failed"] == 1
    record = yaml.safe_load(read_member(run, "run.yml"))
    assert record["phases"] == {"test_run": "succeeded", "exploit": "failed"}
    assert {s["id"]: s["state"] for s in record["steps"] if s["phase"] == "exploit"} == \
        {"deploy": "succeeded", "analyse": "failed", "collect": "succeeded"}


# A python step's script, deployed with the analysis inputs: the count against min_count, from the keys.
CHECK_PY = """import json, sys
count = int(open(sys.argv[1]).read())
with open(sys.argv[2] + "/py_verdict.json", "w") as f:
    json.dump({"count": count, "min": keys["min_count"], "run": keys["run"]["id"]}, f)
sys.exit(0 if count >= keys["min_count"] else 1)
"""


def python_bench(bench: Bench, exploit_steps: list) -> dict:
    """The bench pipeline whose exploit phase runs the given steps, check.py among the analysis inputs."""
    setup = copy.deepcopy(SETUP)
    setup["slot_classes"]["analysis"]["configurations"]["standard"]["inputs"].append(
        {"source": "files/check.py", "target": "check.py", "method": "copy"})
    write(bench.dp / "setup" / "bench_setup.yml", yaml.safe_dump(setup))
    write(bench.dp / "setup" / "files" / "check.py", CHECK_PY)
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][1]["steps"] = [{"id": "deploy", "slot": "analysis", "do": "deploy"}, *exploit_steps]
    return pipeline


def run_one(bench: Bench, zip_path: Path) -> dict:
    async def main():
        seq = bench.sequencer()
        run = seq.submit(zip_path)
        [run] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return run
    return asyncio.run(main())


def test_inputs_modified_on_target(bench):
    """A collect reads the slot's input folder back: an input changed, added or removed on the target makes the run
    non-conform, its collected version kept in data/<slot>/input_modified, the original unchanged (SPEC 9.3)."""
    pipeline = python_bench(bench, [{"id": "tamper", "slot": "analysis", "needs": ["deploy"],
                                     "run": "echo changed >> {{ slot.input_dir }}/check.sh && rm {{ slot.input_dir }}/check.py "
                                            "&& printf new > {{ slot.input_dir }}/extra.bin"}])
    run = run_one(bench, bench.build("tampered", pipeline=pipeline))
    assert run["verdict"] == "succeeded", run
    record = yaml.safe_load(read_member(run, "run.yml"))
    [collect] = [s for s in record["steps"] if s["phase"] == "exploit" and s["id"] == "collect"]
    inputs = collect["files"]["inputs"]
    assert (inputs["checked"], inputs["conform"], inputs["changed"]) == (True, False, 3)
    assert (inputs["dir"], inputs["modified_dir"]) == ("data/analysis/input", "data/analysis/input_modified")
    states = {e["path"]: e["state"] for e in inputs["list"]}
    assert states == {"check.py": "removed", "check.sh": "modified", "data/count.txt": "unchanged", "extra.bin": "added"}
    assert [e["state"] for e in inputs["list"]][-1] == "unchanged"           # the changed files first
    original = read_member(run, "data/analysis/input/check.sh")
    modified = read_member(run, "data/analysis/input_modified/check.sh")
    assert modified == original + "changed\n"
    assert read_member(run, "data/analysis/input_modified/extra.bin") == "new"
    assert "data/analysis/input/check.py" in results_of(run)[0]
    check_sh = next(e for e in inputs["list"] if e["path"] == "check.sh")
    assert check_sh["sha256"] == hashlib.sha256(original.encode()).hexdigest()
    assert check_sh["collected_sha256"] == hashlib.sha256(modified.encode()).hexdigest()
    assert check_sh["collected_size"] == check_sh["size"] + len("changed\n")
    summary = record["inputs"]
    assert (summary["conform"], summary["checked"]) == (False, ["analysis", "dut"])
    assert {(m["slot"], m["path"], m["state"], m["collected_path"]) for m in summary["modified"]} == {
        ("analysis", "check.sh", "modified", "data/analysis/input_modified/check.sh"),
        ("analysis", "extra.bin", "added", "data/analysis/input_modified/extra.bin"),
        ("analysis", "check.py", "removed", None)}
    assert run["inputs"] == summary and run["conform"] is False
    assert any(n.startswith("inputs of slot analysis modified on the target") for n in run["nonconform"])
    log = read_member(run, "logs/exploit/collect[analysis].log")
    assert "input modified on the target: check.sh" in log and "input removed on the target: check.py" in log

    # collect: {check_inputs: false} on the component: not checked
    inventory = yaml.safe_load((bench.root / "lab" / "inventory.yml").read_text())
    inventory["all"]["hosts"]["seq_host"]["tsq_collect"] = {"check_inputs": False}
    write(bench.root / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    run = run_one(bench, bench.build("tampered_unchecked", pipeline=pipeline))
    record = yaml.safe_load(read_member(run, "run.yml"))
    [collect] = [s for s in record["steps"] if s["phase"] == "exploit" and s["id"] == "collect"]
    assert "inputs" not in collect["files"]
    assert record["inputs"]["checked"] == ["dut"] and record["inputs"]["conform"] is True
    assert not any(n.startswith("inputs of slot") for n in run["nonconform"])


def test_python_steps(bench):
    """SQ-32: a script deployed on a component, and inline code on the sequencer host, with the run's keys."""
    pipeline = python_bench(bench, [
        {"id": "check", "slot": "analysis", "needs": ["deploy"], "python": {
            "script": "{{ slot.input_dir }}/check.py",
            "args": ["{{ slot.input_dir }}/data/count.txt", "{{ slot.output_dir }}"]}},
        {"id": "inline", "needs": ["check"], "python": {"code": (
            "import os, sys\n"
            "print('run', keys['run']['id'], 'in', os.getcwd())\n"
            "sys.exit(0 if os.path.isfile('data/dut/output/count.txt') else 1)\n")}}])
    run = run_one(bench, bench.build("py", pipeline=pipeline))
    assert (run["verdict"], run["reason"]) == ("succeeded", "")
    verdict = yaml.safe_load(read_member(run, "data/analysis/output/py_verdict.json"))
    assert verdict["count"] >= 3 and verdict["min"] == 3 and verdict["run"] == run["id"]
    assert f"run {run['id']} in" in read_member(run, "logs/exploit/inline.log")
    assert not any(".tsq" in n for n in results_of(run)[0])       # keys and wrapper stay out of the results


def test_python_step_results(bench):
    """A script's exit status is judged like a shell command's; an uncaught exception is an error."""
    pipeline = python_bench(bench, [
        {"id": "low", "slot": "analysis", "needs": ["deploy"], "continue_on_error": True, "python": {
            "script": "{{ slot.input_dir }}/check.py",
            "args": ["{{ slot.input_dir }}/data/count.txt", "{{ slot.output_dir }}"]}},
        {"id": "expected", "needs": ["deploy"], "expect": {"exit": [3]}, "python": {"code": "raise SystemExit(3)"}},
        {"id": "crash", "needs": ["low"], "python": {"code": "1 / 0"}}])
    run = run_one(bench, bench.build("py_bad", pipeline=pipeline, min_count=100000))
    record = yaml.safe_load(read_member(run, "run.yml"))
    states = {s["id"]: (s["state"], s["exit_status"]) for s in record["steps"] if s["phase"] == "exploit"}
    assert states["low"] == ("failed", 1)
    assert states["expected"] == ("succeeded", 3)
    assert states["crash"] == ("error", 70)
    assert run["verdict"] == "error"
    assert "ZeroDivisionError" in read_member(run, "logs/exploit/crash.log")


def test_python_step_checked():
    from testsuit.sequencer.library import ComponentDef
    from testsuit.sequencer.model import Step
    from testsuit.sequencer.util import SequencerError
    Step(id="ok", python={"code": "pass"}).check()
    with pytest.raises(SequencerError, match="exactly one of 'script' and 'code'"):
        Step(id="both", python={"script": "a.py", "code": "x"}).check()
    with pytest.raises(SequencerError, match="unknown 'python' key"):
        Step(id="typo", python={"scrpit": "a.py"}).check()
    with pytest.raises(SequencerError, match="command 'start'"):
        ComponentDef.from_dict("t", {"extends": "linux_system", "commands": {"start": {"python": {}}}},
                               "components.yml")


# Criteria of the exploit step tests: the counts the dut wrote (as a CSV, by a python step) reach min_count.
COUNT_CRITERIA = """counted_enough:
  type: assert_compare
  description: The counter reached min_count.
  expression_left: param("count").max()
  expression_right: {{ min_count }}
  compOperator: ">="
"""

TO_CSV = ("import pathlib\n"
          "out = pathlib.Path('data/dut/output')\n"
          "n = int((out / 'count.txt').read_text())\n"
          "(out / 'counts.csv').write_text('date,count\\n' + ''.join(f'{i},{i}\\n' for i in range(1, n + 1)))\n")


def exploit_bench(bench: Bench, name: str, exploit: dict, after: list | None = None, **values) -> Path:
    """The bench whose exploit phase writes the counts as a CSV, then checks them with an exploit step."""
    write(bench.dp / "testdef" / name / "criteria" / "count" / "count.mexploit.yml", COUNT_CRITERIA)
    write(bench.dp / "testdef" / name / "criteria" / "unused" / "unused.mexploit.yml", "x:\n  type: assert\n  expression: 'False'\n")
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][1] = {"id": "exploit", "needs": ["test_run"], "steps": [
        {"id": "to_csv", "python": {"code": TO_CSV}},
        {"id": "criteria", "needs": ["to_csv"], "exploit": exploit}, *(after or [])]}
    return bench.build(name, pipeline=pipeline, **values)


def test_exploit_step(bench):
    """An exploit step: only the criteria it names go in the datapack; exploit_runner runs them on the sequencer
    host with the run's keys, on the files of the run its data names, and each check's status is recorded."""
    zip_path = exploit_bench(bench, "xp", {"criteria": ["criteria/count"], "data": ["test_run:dut/output/*.csv"]},
                             min_count=3)
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
    assert any(n.endswith("definition/criteria/count/count.mexploit.yml") for n in names)
    assert not any("criteria/unused" in n for n in names)
    run = run_one(bench, zip_path)
    assert (run["verdict"], run["reason"]) == ("succeeded", ""), read_member(run, "logs/exploit/criteria.log")
    record = yaml.safe_load(read_member(run, "run.yml"))
    [step] = [s for s in record["steps"] if s["id"] == "criteria"]
    assert step["exploit"]["checks"] == [{"criteria": "criteria/count", "scenario": "count", "check": "counted_enough",
                                          "status": "SUCCESS"}]
    assert step["exploit"]["report"] == "data/_sequencer/exploit/criteria/results/exploit_synthesis.html"
    # how far it went (exploit_runner's progress file, read while it runs too): the Run page's bars
    assert step["exploit"]["sessions"] == ["count"] and step["exploit"]["sessions_status"] == {"count": "SUCCESS"}
    progress = step["exploit"]["progress"]
    assert progress["percent"] == 100 and [s["name"] for s in progress["sessions"]] == ["count"]
    assert [t["name"] for t in progress["sessions"][0]["testruns"]] == ["count"]
    assert step["exploit"]["testruns"] == [{"session": "count", "testrun": "count",
                                            "report": "data/_sequencer/exploit/criteria/results/count_latest/count/pytest_report.html"}]
    files = results_of(run)[0]
    assert step["exploit"]["report"] in files and "data/_sequencer/exploit/criteria/keys.yml" in files
    assert "data: data/dut/output/counts.csv" in read_member(run, "logs/exploit/criteria.log")


def test_exploit_step_results(bench):
    """A check not met fails the step and the run, while the steps that need it still run (unless
    continue_on_error: false); data matching nothing is an error (the outcome is unknown)."""
    run = run_one(bench, exploit_bench(bench, "xp_bad", {"criteria": "criteria/count", "data": "dut/output/counts.csv"},
                                       after=[{"id": "after", "needs": ["criteria"], "run": "true"},
                                              {"id": "stopped", "needs": ["criteria"], "continue_on_error": False,
                                               "exploit": {"criteria": "criteria/count", "data": "dut/output/counts.csv"}},
                                              {"id": "never", "needs": ["stopped"], "run": "true"}],
                                       min_count=100000))
    assert run["verdict"] == "failed"
    record = yaml.safe_load(read_member(run, "run.yml"))
    states = {s["id"]: s["state"] for s in record["steps"] if s["phase"] == "exploit"}
    assert (states["after"], states["stopped"], states["never"]) == ("succeeded", "failed", "skipped")
    [step] = [s for s in record["steps"] if s["id"] == "criteria"]
    assert step["state"] == "failed" and step["reason"] == "1 of 1 check(s) not met"
    assert step["exploit"]["checks"][0]["status"] == "FAILED"
    run = run_one(bench, exploit_bench(bench, "xp_none", {"criteria": "criteria/count", "data": "dut/output/nope/*.csv"},
                                       min_count=3))
    assert run["verdict"] == "error"
    assert "no file of the run matches 'dut/output/nope/*.csv'" in read_member(run, "logs/exploit/criteria.log")


RUNNER_CONFIG = """name: Counts, from the configuration
defaultDataPath: nowhere/*.csv          # replaced by the data of the run
dictionaries: [limits.yml]
keys:
  params.note: given by the configuration
counting:
  testruns_path: count
  defaultDataPath: elsewhere/*.csv
"""


def test_exploit_step_config(bench):
    """An exploit step naming an exploit_runner configuration: the datapack holds it, its dictionaries and the
    criteria of its sessions; it runs with its sessions and dictionaries, on the data of the run, the run's keys
    over the dictionaries'."""
    def config_bench(name: str, **values) -> Path:
        write(bench.dp / "testdef" / name / "criteria" / "speed.runner.yml", RUNNER_CONFIG)
        write(bench.dp / "testdef" / name / "criteria" / "limits.yml", "min_count: 3\n")
        return exploit_bench(bench, name, {"config": "criteria/speed.runner.yml", "data": ["test_run:dut/output/*.csv"]},
                             **values)
    zip_path = config_bench("xp_config")
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
    for kept in ("definition/criteria/speed.runner.yml", "definition/criteria/limits.yml",
                 "definition/criteria/count/count.mexploit.yml"):
        assert any(n.endswith(kept) for n in names), kept
    assert not any("criteria/unused" in n for n in names)
    run = run_one(bench, zip_path)
    log = read_member(run, "logs/exploit/criteria.log")
    assert (run["verdict"], run["reason"]) == ("succeeded", ""), log
    assert "exploit_runner configuration: criteria/speed.runner.yml (sessions counting)" in log
    record = yaml.safe_load(read_member(run, "run.yml"))
    [step] = [s for s in record["steps"] if s["id"] == "criteria"]
    assert step["exploit"]["checks"] == [{"criteria": "criteria/count", "scenario": "count", "check": "counted_enough",
                                          "status": "SUCCESS"}]
    config = yaml.safe_load(read_member(run, "data/_sequencer/exploit/criteria/exploit.yml"))
    assert config["name"] == "Counts, from the configuration"
    assert config["defaultDataPath"][0].endswith("data/dut/output/counts.csv") and "defaultDataPath" not in config["counting"]
    assert config["counting"]["testruns_path"].endswith("definition/criteria/count")
    assert [Path(d).name for d in config["dictionaries"]] == ["limits.yml", "config_keys.yml", "keys.yml"]
    # a key of the test is over the configuration's dictionaries
    run = run_one(bench, config_bench("xp_config_keys", min_count=100000))
    assert run["verdict"] == "failed", read_member(run, "logs/exploit/criteria.log")


def test_exploit_step_config_checked(tmp_path):
    from testsuit.sequencer.exploitstep import pipeline_exploit_steps, pipeline_runner_files
    from testsuit.sequencer.model import Step
    from testsuit.sequencer.util import SequencerError
    Step(id="ok", exploit={"config": "criteria/a.runner.yml", "data": ["run:dut/output/a.csv"]}).check()
    with pytest.raises(SequencerError, match="not both"):
        Step(id="b", exploit={"config": "a.runner.yml", "criteria": ["c"], "data": ["dut/a.csv"]}).check()
    with pytest.raises(SequencerError, match="cannot be a template"):
        Step(id="t", exploit={"config": "{{ x }}.runner.yml", "data": ["dut/a.csv"]}).check()
    with pytest.raises(SequencerError, match="or give 'exploit.config'"):
        Step(id="n", exploit={"data": ["dut/a.csv"]}).check()
    write(tmp_path / "cfg" / "a.runner.yml", "minDate: 2026-01-02 03:04:05\ndictionaries: ../dicos/k.yml\n"
                                             "s1: {testruns_path: ../criteria/one}\ns2: {testruns_path: two/}\n")
    pipeline = {"phases": [{"id": "p", "steps": [{"id": "a", "exploit": {"config": "cfg/a.runner.yml", "data": "x/y"}},
                                                 {"id": "b", "exploit": {"config": "cfg/none.runner.yml", "data": "x/y"}}]}]}
    a, b = pipeline_exploit_steps(pipeline, tmp_path)
    assert (a["config"], a["criteria"], a["dictionaries"]) == ("cfg/a.runner.yml", ["criteria/one", "cfg/two"], ["dicos/k.yml"])
    assert b["criteria"] == [] and "not found" in b["problem"]
    with pytest.raises(SequencerError, match="not found"):
        pipeline_runner_files(pipeline, tmp_path)
    pipeline["phases"][0]["steps"].pop()
    assert pipeline_runner_files(pipeline, tmp_path) == ["cfg/a.runner.yml", "dicos/k.yml"]
    for bad, problem in (("s: {testruns_path: /abs}", "plain path"), ("s: {testruns_path: 'testrun_path(x)/y'}", "plain path"),
                         ("s: {defaultDataPath: a}", "has no testruns_path"), ("name: x", "has no session")):
        write(tmp_path / "cfg" / "a.runner.yml", bad + "\n")
        assert problem in pipeline_exploit_steps(pipeline, tmp_path)[0]["problem"]


def test_exploit_step_checked(bench):
    from testsuit.sequencer.exploitstep import definition_target, pipeline_exploit_steps
    from testsuit.sequencer.model import Step
    from testsuit.sequencer.util import SequencerError
    Step(id="ok", exploit={"criteria": ["criteria/a"], "data": ["run:dut/output/a.csv"]}).check()
    with pytest.raises(SequencerError, match="cannot be a template"):
        Step(id="t", exploit={"criteria": ["{{ x }}"], "data": ["dut/a.csv"]}).check()
    with pytest.raises(SequencerError, match="at least one file"):
        Step(id="d", exploit={"criteria": ["c"]}).check()
    with pytest.raises(SequencerError, match="no 'slot'"):
        Step(id="s", slot="dut", exploit={"criteria": ["c"], "data": ["dut/a.csv"]}).check()
    with pytest.raises(SequencerError, match="unknown 'exploit' key"):
        Step(id="k", exploit={"criteria": ["c"], "data": ["dut/a.csv"], "datas": 1}).check()
    assert definition_target("criteria/a/") == "criteria/a" and definition_target("../shared/b") == "criteria/b"
    pipeline = {"phases": [{"id": "p", "steps": [{"id": "a", "exploit": {"criteria": "c1", "data": "x/y"}}],
                            "finally": [{"id": "b", "exploit": {"criteria": ["c2"], "data": ["x/z"]}}]}],
                "subpipelines": {"g": {"steps": [{"id": "c", "run": "true"}, {"id": "d", "exploit": {"criteria": ["c1"]}}]}}}
    assert [(s.get("phase"), s.get("part"), s.get("subpipeline"), s["id"], s["criteria"])
            for s in pipeline_exploit_steps(pipeline)] == [
        ("p", "steps", None, "a", ["c1"]), ("p", "finally", None, "b", ["c2"]), (None, None, "g", "d", ["c1"])]
    # the data names phases and slots of the pipeline
    from testsuit.sequencer.model import load_pipeline, needs_from_setup, validate_pipeline
    needs = needs_from_setup(SETUP, "bench")
    for data, problem in (("test_run:nope/output/a.csv", "unknown slot 'nope'"), ("other:dut/a.csv", "unknown phase 'other'")):
        pipeline = copy.deepcopy(PIPELINE)
        pipeline["phases"][1]["steps"].append({"id": "x", "exploit": {"criteria": ["c"], "data": [data]}})
        with pytest.raises(SequencerError, match=problem):
            validate_pipeline(load_pipeline(pipeline), needs)


def test_role_outputs_checked_at_collect(bench):
    """The outputs a role foresees: a mandatory one missing after collect fails it, an optional one is noted."""
    roles = copy.deepcopy(LAB_ROLES)
    roles["roles"]["dut"]["outputs"] = [
        {"name": "count.txt"}, {"name": "app.log", "description": "its log"},
        {"name": "trace_*.csv", "optional": True}]
    write(bench.root / "lab" / "roles" / "bench.yml", yaml.safe_dump(roles))
    run = run_one(bench, bench.build("outputs_ok"))
    assert run["verdict"] == "succeeded", run
    log = read_member(run, "logs/test_run/collect[dut].log")
    assert "optional output(s) of role dut not collected: trace_*.csv" in log
    roles["roles"]["dut"]["outputs"].append({"name": "results/", "description": "never written"})
    write(bench.root / "lab" / "roles" / "bench.yml", yaml.safe_dump(roles))
    run = run_one(bench, bench.build("outputs_missing"))
    assert run["verdict"] == "failed"
    record = yaml.safe_load(read_member(run, "run.yml"))
    [collect] = [s for s in record["steps"] if s["phase"] == "test_run" and s["id"] == "collect" and s["slot"] == "dut"]
    assert (collect["state"], collect["reason"]) == ("failed", "expected output(s) not collected: results/")


def test_role_outputs_read():
    from testsuit.sequencer.library import Library, RoleDef, missing_outputs
    from testsuit.sequencer.util import SequencerError
    base = RoleDef.from_dict("app", {"outputs": [{"name": "logs/"}, {"name": "a.csv", "optional": True}]}, "x")
    child = RoleDef.from_dict("app2", {"extends": "app", "outputs": [{"name": "a.csv"}]}, "x")
    assert base.outputs[0] == {"name": "logs/", "type": "folder", "optional": False, "description": ""}
    lib = Library({"app": base, "app2": child}, {}, strict=False)
    assert [(o["name"], o["optional"], o["from"]) for o in lib.role_outputs("app2")] == [("logs/", False, "app"), ("a.csv", False, "app2")]
    with pytest.raises(SequencerError, match="must stay in the output folder"):
        RoleDef.from_dict("bad", {"outputs": [{"name": "../x"}]}, "x")
    with pytest.raises(SequencerError, match="listed twice"):
        RoleDef.from_dict("bad", {"outputs": [{"name": "x"}, {"name": "x"}]}, "x")

def test_queue_and_parallel_stages(tmp_path, no_git):
    """Three runs on two stages: two run at once, the third waits for a stage."""
    bench = Bench(tmp_path, stages=2)

    async def main():
        seq = bench.sequencer()
        zip_path = bench.build(duration="1s")
        runs = [seq.submit(zip_path, priority=p)["id"] for p in (10, 50, 90)]
        seen_waiting = []

        async def watch(seq):
            for _ in range(100):
                states = {r: seq.store.get_run(r)["state"] for r in runs}
                if "waiting_resources" in states.values():
                    seen_waiting.append(states)
                    return
                await asyncio.sleep(0.05)
        done = await run_until_done(seq, runs, during=watch)
        await seq.close()
        return done, seen_waiting
    done, seen_waiting = asyncio.run(main())
    assert [r["verdict"] for r in done] == ["succeeded"] * 3
    # the lowest priority waited; the two others ran at the same time, on both stages
    assert seen_waiting and seen_waiting[0][done[0]["id"]] == "waiting_resources"
    assert {r["binding"]["stage_slots"]["bench"] for r in done[1:]} == {"bench_1", "bench_2"}
    # it started once a stage was released: after the test_run phase of another run (exploit needs no stage)
    assert done[0]["activated_at"] > max(r["activated_at"] for r in done[1:])
    # the analysis host is not locked: each run had its own folders there, never clobbered by another run
    seq_host = tmp_path / "remote" / "seq_host"
    assert not (seq_host / "analysis").exists()
    assert all((seq_host / ".tsq" / r["id"] / "analysis" / "input" / "check.sh").is_file() for r in done)


def test_cancel_runs_finally(tmp_path, no_git):
    bench = Bench(tmp_path, stages=1)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build(duration="30s"))

        async def cancel(seq):
            await running_step(seq, run["id"], "test_run:run")
            await seq.abort(run["id"], "cancel")
        [done] = await run_until_done(seq, [run["id"]], during=cancel)
        alive = await seq.transport_for("counter_1").alive_in(str(tmp_path / "remote" / "counter_1" / ".tsq"))
        await seq.close()
        return done, alive
    run, alive = asyncio.run(main())
    assert run["verdict"] == "error" and run["reason"] == "cancelled"
    record = yaml.safe_load(read_member(run, "run.yml"))
    states = {s["id"]: s["state"] for s in record["steps"] if s["phase"] == "test_run"}
    assert states["collect"] == "succeeded" and states["stop"] == "skipped"
    assert record["phases"]["exploit"] == "skipped"
    assert "stopped" in read_member(run, "data/dut/output/app.log")       # the stop command ran (graceful)
    assert alive == []


def test_cancel_queued_and_priority(bench):
    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build())
        seq.set_priority(run["id"], 80)
        assert seq.store.get_run(run["id"])["priority"] == 80
        done = await seq.abort(run["id"], "cancel")
        await seq.close()
        return done
    run = asyncio.run(main())
    assert run["state"] == "cancelled" and run["verdict"] == "error"


def test_repost(bench):
    """An ended run goes back to the queue under its id, its outputs removed, and runs again."""
    from testsuit.sequencer.util import SequencerError

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build())
        with pytest.raises(SequencerError, match="only an ended run"):
            seq.repost(run["id"])
        [first] = await run_until_done(seq, [run["id"]])
        results = Path(first["results"])
        stray = Path(first["dir"]) / "data" / "stray.txt"
        stray.parent.mkdir(parents=True, exist_ok=True)
        stray.write_text("from the first run")
        again = seq.repost(run["id"])
        queued = dict(again)
        [second] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return first, results, stray, queued, second
    first, results, stray, queued, second = asyncio.run(main())
    assert first["verdict"] == "succeeded"
    assert queued["state"] == "queued" and queued["verdict"] is None and queued["results"] is None
    assert not queued["steps"] and queued["ended_at"] is None and queued["priority"] == first["priority"]
    assert not stray.exists()                                     # the first run's outputs were cleaned
    assert second["id"] == first["id"] and second["verdict"] == "succeeded" and Path(second["results"]).exists()
    assert second["submitted_at"] >= first["ended_at"] and results.exists()      # results made again by the second run


def test_selftest_failure(tmp_path, no_git):
    """A broken component is marked broken, the run requeued, then ends in error after max_attempts."""
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["selftest"] = [{"id": "probe", "run": "test -e /nonexistent/x"}]
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build())
        seq.schedule()                                   # first attempt: self-test fails, requeued
        while run["id"] in seq.executions:
            await asyncio.sleep(0.05)
        after_first = seq.store.get_run(run["id"])
        state = seq.monitor.state("counter_1")
        seq.store.set_state("counter_1", "idle")         # an operator repaired it (it is still broken)
        [done] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return after_first, state, done
    first, state, done = asyncio.run(main())
    assert first["state"] == "queued" and first["attempts"] == 1 and state == "broken"
    assert done["verdict"] == "error" and "self-test failed 2 time(s)" in done["reason"]


def test_bypassed_selftest_check(tmp_path, no_git):
    """A failed self-test check bypassed for some hours: the component is available, a run on it goes on and is
    not conform, its run.yml and selftest.yml saying why; ending the bypass breaks the component again."""
    from testsuit.sequencer.util import SequencerError
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["selftest"] = [{"id": "clock_ok", "run": "test -e /nonexistent/x"}]
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        [failed] = await seq.selftest("counter_1")
        with pytest.raises(SequencerError, match="say why"):
            await seq.bypass_check("counter_1", "clock_ok", 2, "")
        with pytest.raises(SequencerError, match="cannot be bypassed"):
            await seq.bypass_check("counter_1", "login", 2, "x")
        with pytest.raises(SequencerError, match="at most 72 hours"):
            await seq.bypass_check("counter_1", "clock_ok", 100, "x")
        bypassed = await seq.bypass_check("counter_1", "clock_ok", 2, "clock server down", "laurent")
        state = await seq.monitor.probe("counter_1")
        run = seq.submit(bench.build())
        [done] = await run_until_done(seq, [run["id"]])
        ended = await seq.bypass_check("counter_1", "clock_ok", 0)
        await seq.close()
        return failed, bypassed, state, done, ended
    failed, bypassed, state, done, ended = asyncio.run(main())
    assert not failed["ok"] and bypassed["ok"] and bypassed["bypassed"] == ["clock_ok"] and state == "idle"
    check = next(c for c in bypassed["checks"] if c["id"] == "clock_ok")
    assert not check["ok"] and check["bypassed"]["by"] == "laurent" and check["bypassed"]["reason"] == "clock server down"
    assert done["verdict"] == "succeeded" and done["conform"] is False
    assert any("self-test check 'clock_ok' of counter_1 failed" in n and "bypassed until" in n and "clock server down" in n
               for n in done["nonconform"]), done["nonconform"]
    results = Path(done["results"])
    assert "_NONCONFORM" in results.name, results
    record = yaml.safe_load((Path(done["dir"]) / "run.yml").read_text())
    assert record["conform"] is False and any("bypassed" in n for n in record["nonconform"])
    attempts = yaml.safe_load((Path(done["dir"]) / "selftest.yml").read_text())["attempts"]
    assert any(c.get("bypassed") for a in attempts for c in a["checks"])
    assert not ended["ok"] and not ended["bypassed"]


def test_bypassed_passing_selftest_check(tmp_path, no_git):
    """A check that passes now can be bypassed ahead (it fails once in a while): the check carries its bypass, a run
    that sees it pass stays conform; once it fails, the component stays usable and the run is not conform."""
    bench = Bench(tmp_path, stages=1)
    flag = tmp_path / "flaky_ok"
    flag.write_text("")
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["selftest"] = [{"id": "flaky", "run": f"test -e {flag}"}]
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        bypassed = await seq.bypass_check("counter_1", "flaky", 2, "fails once in a while", "laurent")
        [passing] = await run_until_done(seq, [seq.submit(bench.build())["id"]])
        flag.unlink()
        [failing_test] = await seq.selftest("counter_1")
        [failing] = await run_until_done(seq, [seq.submit(bench.build())["id"]])
        await seq.close()
        return bypassed, passing, failing_test, failing
    bypassed, passing, failing_test, failing = asyncio.run(main())
    check = next(c for c in bypassed["checks"] if c["id"] == "flaky")
    assert bypassed["ok"] and check["ok"] and check["bypassed"]["reason"] == "fails once in a while"
    assert bypassed["bypassed"] == []                   # nothing relied on it: it passed
    assert passing["verdict"] == "succeeded" and not any("bypassed" in n for n in passing["nonconform"] or [])
    assert failing_test["ok"] and failing_test["bypassed"] == ["flaky"]
    assert failing["verdict"] == "succeeded" and failing["conform"] is False
    assert any("self-test check 'flaky' of counter_1 failed" in n for n in failing["nonconform"]), failing["nonconform"]


def test_failed_selftest_keeps_broken_until_one_passes(tmp_path, no_git):
    """A failed self-test leaves the component broken while its probe says idle; becoming idle (or being
    probed idle while kept broken) runs a self-test, and the one that passes brings it back."""
    bench = Bench(tmp_path, stages=1)
    flag = tmp_path / "healthy"
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["selftest"] = [{"id": "healthy", "run": f"test -e {flag}"}]
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def until(seq, state):
        for _ in range(200):
            if seq.monitor.state("counter_1") == state and "counter_1" not in seq.monitor._testing:
                return True
            await asyncio.sleep(0.05)
        return False

    async def main():
        seq = bench.sequencer()
        seq.monitor.idle_retest = 0
        [result] = await seq.selftest("counter_1")
        seen = [result["ok"], seq.monitor.state("counter_1")]
        seen.append(await seq.monitor.probe("counter_1"))          # probed idle, kept broken (and tested again: fails)
        seen.append(await until(seq, "broken"))
        detail = seq.store.resources("component")[("component", "counter_1")]["detail"]
        flag.write_text("")                                         # repaired: the next test passes
        await seq.monitor.probe("counter_1")
        seen.append(await until(seq, "idle"))
        flag.unlink()                                               # broken again, then idle: tested, broken
        seq.store.set_state("counter_1", "offline")
        await seq.monitor.probe("counter_1")
        seen.append(await until(seq, "broken"))
        await seq.close()
        return seen, detail
    seen, detail = asyncio.run(main())
    assert seen == [False, "broken", "broken", True, True, True], seen
    assert detail.startswith("self-test failed") and "healthy" in detail, detail


def test_probe_report_while_running(tmp_path, no_git):
    """A probe is shown while it runs: its report so far (GET /components/{id}/probe), the last step being the
    one that runs, without an answer yet; the components list says it is being probed."""
    from testsuit.sequencer.api import create_app
    bench = Bench(tmp_path, stages=1)
    gate = tmp_path / "gate"
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["status"] = {
        "probe": {"run": ["echo first", f"while [ ! -e {gate} ]; do sleep 0.05; done; echo second"]},
        "states": {"idle": {"regex": "second"}}}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        routes = {(r.path, tuple(r.methods)[0]): r.endpoint for r in create_app(seq).routes if hasattr(r, "methods")}
        events = []
        seq.monitor.notify = lambda event, data: events.append(event)
        task = asyncio.ensure_future(seq.monitor.probe("counter_1"))
        for _ in range(200):                                       # until its second command runs
            await asyncio.sleep(0.02)
            if len((seq.monitor.running.get("counter_1") or {}).get("steps", [])) == 3:
                break
        during = await routes[("/components/{name}/probe", "GET")]("counter_1")
        listed = {c["id"]: c["probing"] for c in await routes[("/components", "GET")]()}
        gate.write_text("")
        await task
        after = await routes[("/components/{name}/probe", "GET")]("counter_1")
        await seq.close()
        return during, listed, after, events
    during, listed, after, events = asyncio.run(main())
    steps = during["probe"]["steps"]
    assert during["probe"]["running"] and len(steps) == 3 and steps[1]["output"] == "first\n" and steps[1]["ok"]
    assert "second" in steps[2]["command"] and "output" not in steps[2] and "exit" not in steps[2]
    assert listed["counter_1"] is True and events[0] == "probing" and "probe" in events
    assert "running" not in after["probe"] and after["probe"]["steps"][2]["output"] == "second\n" and after["state"] == "idle"
    assert after["probe"]["duration"] >= 0


def test_probe_report(tmp_path, no_git):
    """Each probe leaves a report for the Lab page: what was tested, the answer, the rule that gave the state
    (or that none did), and why; a component kept broken says so, with its failed self-test checks."""
    bench = Bench(tmp_path, stages=1)
    answer = tmp_path / "answer"
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["status"] = {
        "probe": {"run": f"cat {answer}"},
        "states": {"running": {"regex": "^RUN"}, "idle": {"regex": "^IDLE"}, "offline": {"exit": "nonzero"}}}
    types["component_classes"]["counter_host"]["selftest"] = [{"id": "healthy", "run": f"grep -q OK {answer}"}]
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None                                  # no background self-test
        reports = []
        for text in ("RUNNING\n", "WHAT\n", None):
            if text is None:
                answer.unlink()
            else:
                answer.write_text(text)
            await seq.monitor.probe("counter_1")
            reports.append(seq.monitor.reports["counter_1"])
        answer.write_text("IDLE\n")
        [result] = await seq.selftest("counter_1")                  # fails: no OK in the answer
        await seq.monitor.probe("counter_1")
        reports.append(seq.monitor.reports["counter_1"])
        await seq.close()
        return reports, result
    (running, unknown, offline, kept), result = asyncio.run(main())
    step = running["steps"][-1]
    assert step["command"] == f"cat {answer}" and step["output"] == "RUNNING\n" and step["exit"] == 0 and step["ok"]
    assert offline["steps"][-1]["ok"] is False                     # a single check is OK / FAILED too
    assert running["state"] == "running" and running["matched"] == "running" and "rule of state 'running'" in running["why"]
    assert sorted(running["rules"]) == ["idle", "offline", "running"]
    assert unknown["state"] == "unknown" and "matched" not in unknown and "matches none of the rules" in unknown["why"]
    assert offline["state"] == "offline" and offline["steps"][-1]["exit"] != 0 and "rule of state 'offline'" in offline["why"]
    healthy = next(c for c in result["checks"] if c["id"] == "healthy")
    assert not result["ok"] and not healthy["ok"] and healthy["spec"]["run"] == f"grep -q OK {answer}"
    assert kept["probed"] == "idle" and kept["state"] == "broken" and "stays broken" in kept["why"]
    assert [c["id"] for c in kept["kept_broken"]["checks"] if not c["ok"]] == ["healthy"]


def test_probe_via(tmp_path, no_git):
    """A component in a sub-network is probed through another component of its stage (status.via: its role,
    or a host): the commands run there, never on the component itself; its self-test's run checks too."""
    bench = Bench(tmp_path, stages=1)
    psu = tmp_path / "psu"
    inventory = yaml.safe_load((tmp_path / "lab" / "inventory.yml").read_text())
    inventory["all"]["children"]["bench_1"]["hosts"]["obc_1"] = {
        "tsq_extends": "obc", "tsq_transport": "ssh", "ansible_host": "192.0.2.7", "tsq_lock": "none"}
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    roles = yaml.safe_load((tmp_path / "lab" / "roles" / "bench.yml").read_text())
    roles["roles"]["obc"] = {"extends": "component"}
    write(tmp_path / "lab" / "roles" / "bench.yml", yaml.safe_dump(roles))
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["obc"] = {
        "extends": "component", "roles": ["obc"],
        "status": {"via": "dut", "probe": {"run": f"cat {psu}; echo from {{{{ via.id }}}} to {{{{ component.host }}}}; "
                                           "echo {{ stage.roles.dut.id }} {{ lab.components.seq_host.vars.tsq_role }}"},
                   "states": {"running": {"regex": "^ON"}, "idle": {"regex": "^OFF"}}},
        "selftest": [{"id": "login", "builtin": "login"}, {"id": "psu", "run": f"test -f {psu}"}]}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        reports = []
        for text in ("OFF\n", "ON\n"):
            psu.write_text(text)
            await seq.monitor.probe("obc_1")
            reports.append(seq.monitor.reports["obc_1"])
        [result] = await seq.selftest("obc_1")
        await seq.close()
        return reports, result
    (off, on), result = asyncio.run(main())
    assert off["state"] == "idle" and on["state"] == "running"
    assert on["via"]["id"] == "counter_1" and on["steps"][-1]["output"] == "ON\nfrom counter_1 to 192.0.2.7\ncounter_1 sequencer\n"
    assert "counter_1, for obc_1" in on["steps"][-1]["action"]
    psu_check = next(c for c in result["checks"] if c["id"] == "psu")
    assert result["ok"] and psu_check["ok"] and psu_check["command"] == f"test -f {psu}"
    # the checks of a Linux system are not run on a component probed via another: skipped, not passed
    via_skipped = [c for c in result["checks"] if "probed via counter_1" in c["detail"]]
    assert via_skipped and all(c["ok"] and c["skipped"] for c in via_skipped), result["checks"]
    assert not psu_check.get("skipped")

    from testsuit.sequencer.engine import RunContext
    lab = bench.sequencer().lab
    keys = RunContext(run_id="r", bag=tmp_path, datapack=type("D", (), {"context": {}})(), bound={},
                      stage_slot_binding={}, lab=lab).keys("main")       # run steps get them too
    assert keys["stage"]["id"] == "" and keys["lab"]["components"]["obc_1"]["host"] == "192.0.2.7"
    assert lab.lab_keys(lab.inventory.components["obc_1"], lab.inventory.stages["bench_1"])["stage"]["roles"]["dut"]["id"] \
        == "counter_1"

    # several checks: each runs whatever the others gave, and the rules see all their outputs
    types["component_classes"]["obc"]["status"]["probe"] = {"run": [f"cat {psu}", "echo DOWN; exit 3", "echo UP"]}
    types["component_classes"]["obc"]["status"]["states"] = {"broken": {"regex": "^ON[\\s\\S]*DOWN"}, "idle": {"regex": "^OFF"}}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def checks():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        await seq.monitor.probe("obc_1")
        await seq.close()
        return seq.monitor.reports["obc_1"]
    report = asyncio.run(checks())
    ran = [s for s in report["steps"] if "ok" in s]
    assert [s["ok"] for s in ran] == [True, False, True] and ran[1]["exit"] == 3
    assert report["state"] == "broken" and report["detail"] == "1 of 3 checks failed" and "2 OK, 1 failed" in report["why"]

    types["component_classes"]["obc"]["status"]["via"] = "nobody"
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))
    from testsuit.sequencer.util import SequencerError
    with pytest.raises(SequencerError, match="goes via 'nobody'"):     # tsqd starts, the lab flagged with it
        load_lab(Path(bench.config.lab.folder), bench.config.inventory_file, require_tag=False)
    assert re.search("goes via 'nobody'", bench.sequencer().lab.error)


def test_commands_via(tmp_path, no_git):
    """A command with 'via' runs on another component (a role of the stage, or a host): its process and pid
    file are there, and stop (a signal) and the end of the run reach it there."""
    bench = Bench(tmp_path, stages=1)
    inventory = yaml.safe_load((tmp_path / "lab" / "inventory.yml").read_text())
    start = dict(LAB_COMPONENTS["component_classes"]["counter_host"]["commands"]["start"], via="seq_host")
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_commands"] = {"start": start}
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build())
        [done] = await run_until_done(seq, [run["id"]])
        info = await seq.manual_commands("counter_1")
        await seq.close()
        return done, info
    done, info = asyncio.run(main())
    assert done["verdict"] == "succeeded", done["reason"]
    logs = "\n".join(p.read_text() for p in (tmp_path / "storage").rglob("*.log") if "start" in p.name)
    assert "through seq_host" in logs
    # the steps whose command ran through seq_host say so (the UI shows it with the step), the others not
    vias = {s["id"]: s.get("via") for s in done["steps"]}
    assert "seq_host" in vias.values() and "" in vias.values(), vias
    # so do the commands run by hand from the Lab page
    shown = {c["name"]: c for c in info["commands"]}
    assert shown["start"]["via"]["id"] == "seq_host" and "via" not in shown["stop"]
    # and where each is defined, for its Edit button: the host's override, the others from its class
    assert shown["start"]["source"] == "host counter_1", shown["start"]["source"]
    assert shown["stop"]["source"].startswith("class "), shown["stop"]["source"]
    assert not list((tmp_path / "remote" / "seq_host" / ".tsq").glob(f"{done['id']}/counter_1/*.pid"))

    # a role not in its stage: the ad hoc component of that role (seq_host is the ad hoc 'sequencer')
    start["via"] = "sequencer"
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    seq = bench.sequencer()
    comp = seq.lab.inventory.components["counter_1"]
    assert seq.lab.command_vias(comp, seq.lab.inventory.stages["bench_1"])["start"].id == "seq_host"
    from testsuit.sequencer.util import SequencerError
    inventory["all"]["hosts"]["seq_2"] = {"tsq_role": "sequencer", "tsq_lock": "none", "tsq_transport": "local"}
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="several ad hoc components"):     # tsqd starts, the lab flagged with it
        load_lab(Path(bench.config.lab.folder), bench.config.inventory_file, require_tag=False)
    assert re.search("several ad hoc components", bench.sequencer().lab.error)

    start["via"] = "nobody"
    del inventory["all"]["hosts"]["seq_2"]
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="command 'start' goes via 'nobody'"):     # tsqd starts, the lab flagged with it
        load_lab(Path(bench.config.lab.folder), bench.config.inventory_file, require_tag=False)
    assert re.search("command 'start' goes via 'nobody'", bench.sequencer().lab.error)


def test_lab_view(tmp_path, no_git):
    """The Lab view: links deduced from the lab configuration (via, keys naming another component, tsq_links), the
    pictures of the components (tsq_icon), and the command each component runs now, with its run."""
    from fastapi import HTTPException

    from testsuit.sequencer.api import create_app
    from testsuit.sequencer.labview import lab_activity, lab_links, templates
    from testsuit.sequencer.util import SequencerError
    bench = Bench(tmp_path, stages=1)
    inventory = yaml.safe_load((tmp_path / "lab" / "inventory.yml").read_text())
    hosts = inventory["all"]["children"]["bench_1"]["hosts"]
    start = dict(LAB_COMPONENTS["component_classes"]["counter_host"]["commands"]["start"], via="seq_host")
    hosts["counter_1"].update(tsq_commands={"start": start}, tsq_icon="embedded")
    hosts["obc_1"] = {"tsq_transport": "local", "tsq_role": "sequencer", "tsq_lock": "none", "tsq_icon": "icons/obc.svg",
                      "tsq_status": {"via": "dut", "probe": {"run": "echo {{ lab.components.seq_host.host }}"}},
                      "tsq_links": {"counter_1": "CAN bus"}}
    inventory["all"]["hosts"]["seq_host"].update(tsq_icon="server", tsq_links=["counter_1"])
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    write(tmp_path / "lab" / "icons" / "obc.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>")
    seq = bench.sequencer()
    links = {(lk["source"], lk["target"], lk["kind"]): lk for lk in lab_links(seq.lab)}
    assert set(links) == {("seq_host", "counter_1", "probe"), ("counter_1", "obc_1", "probe"),
                          ("seq_host", "obc_1", "cmd"), ("obc_1", "counter_1", "link"), ("seq_host", "counter_1", "link")}
    def details(link):
        return [(d["title"], d["commands"]) for d in links[link]["details"]]
    assert details(("seq_host", "counter_1", "probe")) == [("command start", [start["run"]])]
    assert links[("counter_1", "obc_1", "probe")]["stages"] == ["bench_1"]
    assert details(("counter_1", "obc_1", "probe")) == [("status probe", ["echo {{ lab.components.seq_host.host }}"])]
    assert details(("seq_host", "obc_1", "cmd")) == [("status probe", ["echo {{ lab.components.seq_host.host }}"])]
    assert details(("obc_1", "counter_1", "link")) == [("tsq_links", ["CAN bus"])]
    assert templates({"run": ["a {{ x }}", "b"]}) == ["a {{ x }}", "b"]
    assert templates({"http": {"method": "post", "url": "http://h/x"}}) == ["POST http://h/x"]
    assert templates([{"id": "s", "builtin": "status"}]) == ["builtin status"]
    assert links[("obc_1", "counter_1", "link")]["label"] == "CAN bus"

    routes = {r.path: r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint")}
    pipeline = {"timeout": "1m", "phases": [{"id": "test_run", "stage_slots": ["bench"], "steps": [
        {"id": "deploy", "slot": "dut", "do": "deploy"},
        {"id": "soak", "slot": "dut", "run": "sleep 1", "needs": ["deploy"]}]}]}

    async def main():
        view = await routes["/lab/view"]()
        shown = {(lk["source"], lk["target"], lk["kind"]): lk["details"] for lk in view["links"]}
        probe = shown[("seq_host", "obc_1", "cmd")][0]["commands"][0]        # as it runs, the key behind each value
        host = seq.lab.inventory.components["seq_host"].host
        assert probe == [{"text": "echo ", "key": None}, {"text": host, "key": "lab.components.seq_host.host"}]
        start_line = shown[("seq_host", "counter_1", "probe")][0]["commands"][0]
        assert "{{" not in "".join(seg["text"] for seg in start_line)
        assert all("_render" not in d for lk in view["links"] for d in lk["details"])
        assert view["icons"] == {"counter_1": {"builtin": "embedded"}, "seq_host": {"builtin": "server"},
                                 "obc_1": {"file": "icons/obc.svg"}}
        icon = await routes["/lab/icons/{name}"]("obc_1")
        assert Path(icon.path) == tmp_path / "lab" / "icons" / "obc.svg" and "default-src 'none'" in icon.headers["content-security-policy"]
        with pytest.raises(HTTPException):
            await routes["/lab/icons/{name}"]("seq_host")
        run = seq.submit(bench.build("soak", pipeline=pipeline))
        seen = {}

        async def during(seq):
            await running_step(seq, run["id"], "test_run:soak[dut]")
            seen.update(lab_activity(seq))
        await run_until_done(seq, [run["id"]], during=during)
        await seq.close()
        return run, seen
    run, seen = asyncio.run(main())
    assert seen["runs"][run["id"]]["name"] and seen["runs"][run["id"]]["stages"] == {"bench": "bench_1"}

    # the arrangement a user saves is everyone's: positions and opacities, checked; empty: the automatic layout
    seq = bench.sequencer()
    by_method = {(r.path, m): r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint") for m in r.methods}
    get_layout, put_layout = by_method[("/lab/layout", "GET")], by_method[("/lab/layout", "PUT")]

    async def arrange():
        assert await get_layout() == {"components": {}}
        saved = await put_layout({"components": {
            "counter_1": {"x": 10, "y": 20.04, "opacity": 0.3}, "seq_host": {"x": "left", "opacity": 7}, "ghost": {"x": 1}}})
        assert saved["components"] == {"counter_1": {"x": 10.0, "y": 20.0, "opacity": 0.3}, "seq_host": {"opacity": 1.0}}
        assert (await get_layout())["components"] == saved["components"]
        with pytest.raises(SequencerError):
            await put_layout({"components": []})
        assert (await put_layout({"components": {}})) == {"components": {}}
        assert not (tmp_path / "storage" / "lab_layout.json").exists()
        await seq.close()
    asyncio.run(arrange())
    [step] = seen["components"]["counter_1"]
    assert step["run"] == run["id"] and step["step"] == "soak" and step["command"] == "run sleep 1"

    inventory["all"]["hosts"]["seq_host"]["tsq_links"] = ["nobody"]
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    with pytest.raises(SequencerError, match="tsq_links: 'nobody' is not another host"):     # tsqd starts, the lab flagged with it
        load_lab(Path(bench.config.lab.folder), bench.config.inventory_file, require_tag=False)
    assert re.search("tsq_links: 'nobody' is not another host", bench.sequencer().lab.error)


def test_lab_file_changes(tmp_path, no_git):
    """The Lab page asks every 2 s whether the files the lab is read from changed since it was read: its
    inventory, the roles and components of its library, the icons; other files of the lab folder do not count."""
    import os

    from testsuit.sequencer.api import create_app
    bench = Bench(tmp_path)
    seq = bench.sequencer()
    routes = {r.path: r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint")}
    lab_folder = tmp_path / "lab"

    async def main():
        assert (await routes["/lab/changes"]())["changed"] is False
        write(lab_folder / "notes.md", "not read by the lab")
        write(lab_folder / "scripts" / "x.yml", "outside the library")
        assert seq.lab.changes()["changed"] is False
        bench_yml = lab_folder / "classes" / "bench.yml"
        later = bench_yml.stat().st_mtime_ns + 10**9
        os.utime(bench_yml, ns=(later, later))
        write(lab_folder / "classes" / "more.yaml", "component_classes: {}")
        assert (await routes["/lab/changes"]())["changed"] is False        # asked again within 1 s: as it was
        changes = seq.lab.changes()
        assert changes["changed"] and changes["modified"] == ["classes/bench.yml"]
        assert changes["added"] == ["classes/more.yaml"] and changes["removed"] == []
        await seq.reload_lab()
        assert (await routes["/lab/changes"]())["changed"] is False        # another lab: looked at again
        (lab_folder / "classes" / "more.yaml").unlink()
        inventory = lab_folder / "inventory.yml"
        inventory.write_text(inventory.read_text() + "\n")
        changes = seq.lab.changes()
        assert changes["removed"] == ["classes/more.yaml"] and changes["modified"] == ["inventory.yml"]
        await seq.close()
    asyncio.run(main())


def test_lab_view_icons_match_the_ui():
    """The built-in pictures of tsq_icon are the drawings of the UI, in the same order."""
    import re

    from testsuit.sequencer.inventory import ICONS
    drawings = (Path(__file__).parent.parent / "ui" / "src" / "labicons.tsx").read_text()
    assert re.findall(r"^  (\w+): \{ label:", drawings, re.M) == list(ICONS)


def test_manual_command_keys_set_by_hand(tmp_path, no_git):
    """A command run by hand can be given keys: one the lab does not define, or one it defines (an override)."""
    from testsuit.sequencer.util import SequencerError
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["commands"]["say"] = {"run": "echo speed={{ params.speed }} host={{ component.host }}"}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        events = []
        notify = seq.notify
        seq.notify = lambda kind, data: (events.append((kind, data)), notify(kind, data))[1]
        seq.set_flag("counter_1", "maintenance", True)
        out = {"plain": await seq.manual_commands("counter_1")}
        out["keyed"] = await seq.manual_commands("counter_1", {"params.speed": "3", "component.host": "elsewhere"})
        out["unset"] = await seq.manual_command("counter_1", "say", keys={"params.speed": "3"})
        out["override"] = await seq.manual_command("counter_1", "say", keys={"params.speed": 4, "component.host": "elsewhere"})
        try:
            await seq.manual_commands("counter_1", {"a..b": 1})
        except SequencerError as e:
            out["bad"] = str(e)
        out["events"] = [d for k, d in events if k == "manual_command"]
        await seq.close()
        return out
    out = asyncio.run(main())
    say = next(c for c in out["plain"]["commands"] if c["name"] == "say")
    assert out["plain"]["missing"] == ["params.speed"] and out["plain"]["keys"] == []
    assert say["segments"][1]["missing"] == ["params.speed"] and "error" in say["segments"][1]
    host = say["segments"][3]["text"]
    say = next(c for c in out["keyed"]["commands"] if c["name"] == "say")
    assert "".join(seg["text"] for seg in say["segments"]) == "echo speed=3 host=elsewhere"
    assert out["keyed"]["missing"] == []
    assert out["keyed"]["keys"] == [{"key": "params.speed", "value": 3, "overrides": False},
                                    {"key": "component.host", "value": "elsewhere", "overrides": True, "was": host, "origin": ""}]
    from testsuit.sequencer.transports import untraced
    assert out["unset"]["ok"] and untraced(out["unset"]["output"]).strip() == f"speed=3 host={host}"
    assert out["unset"]["keys"] == [{"key": "params.speed", "value": 3, "overrides": False}]
    assert out["override"]["ok"] and untraced(out["override"]["output"]).strip() == "speed=4 host=elsewhere"
    assert "not a key name" in out["bad"]
    assert "keys" in out["events"][0] and "overriding" not in out["events"][0]["audit"]
    assert "1 overriding the lab: component.host" in out["events"][1]["audit"]
    assert out["events"][1]["keys"][1]["was"] == host


def test_comments_are_never_run(tmp_path, no_git):
    """A command and a status probe can carry comments (notes for the people): checked as text, kept for the
    Editor and the Lab page, and never run nor rendered (a key they name is not read, a component not linked)."""
    from testsuit.sequencer.editor_schemas import schemas
    from testsuit.sequencer.labview import lab_links, templates
    from testsuit.sequencer.library import ComponentDef, without_comments
    from testsuit.sequencer.transports import untraced
    from testsuit.sequencer.util import SequencerError
    note = "Why: {{ params.nowhere }} would fail here; {{ lab.components.seq_host.host }} is not used. {% if %}"
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["commands"]["say"] = {"run": "echo said", "comments": note}
    types["component_classes"]["counter_host"]["status"] = {"probe": {"run": "echo RUN"}, "states": {"running": {"regex": "^RUN"}},
                                                 "comments": note}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        seq.set_flag("counter_1", "maintenance", True)
        out = {"listed": await seq.manual_commands("counter_1"), "said": await seq.manual_command("counter_1", "say")}
        await seq.monitor.probe("counter_1")
        out["report"] = seq.monitor.reports["counter_1"]
        out["links"] = lab_links(seq.lab)
        await seq.close()
        return out
    out = asyncio.run(main())
    say = next(c for c in out["listed"]["commands"] if c["name"] == "say")
    assert say["spec"]["comments"] == note and out["listed"]["missing"] == []      # shown, not read for keys
    assert out["said"]["ok"] and untraced(out["said"]["output"]).strip() == "said"
    assert out["report"]["state"] == "running" and out["report"]["status"]["comments"] == note
    assert not [lk for lk in out["links"] if lk["source"] == "seq_host" and lk["target"] == "counter_1" and lk["kind"] == "cmd"]
    assert templates({"run": "x", "comments": "y"}) == ["x"] and templates({"myplugin": 1, "comments": "y"}) == ["myplugin 1"]
    assert without_comments({"run": "x", "comments": "y"}) == {"run": "x"} and without_comments(None) is None
    with pytest.raises(SequencerError, match="command 'start': 'comments' must be text"):
        ComponentDef.from_dict("t", {"commands": {"start": {"run": "x", "comments": ["a"]}}}, "classes.yml")
    with pytest.raises(SequencerError, match="status: 'comments' must be text"):
        ComponentDef.from_dict("t", {"status": {"probe": {"run": "x"}, "comments": {"a": 1}}}, "classes.yml")
    library = schemas({})["library"]
    model = library["properties"]["component_classes"]["additionalProperties"]["properties"]
    assert model["commands"]["additionalProperties"]["properties"]["comments"]["type"] == "string"
    assert model["status"]["properties"]["comments"]["type"] == "string"


def test_comment_cards_are_never_run(bench):
    """A phase and a sub-pipeline can carry comment cards (notes on the graph of the Editor): checked, kept with
    their place on the graph, never run nor rendered (a template in them reads no key), and given to the run graph."""
    from testsuit.sequencer.editor_schemas import schemas
    from testsuit.sequencer.model import comment_cards, comment_problems, load_pipeline
    from testsuit.sequencer.util import SequencerError
    note = "Why: {{ params.nowhere }} would fail here. {% if %}"
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["subpipelines"] = {"settle": {"steps": [{"id": "pause", "delay": "0.1s"}],
                                           "comments": [{"text": note, "x": 10, "y": -80, "step": "pause"}]}}
    pipeline["phases"][0]["comments"] = [{"text": note, "x": 40.5, "y": 220, "width": 300}, "just a **line**", {"text": ""},
                                         {"text": "pinned", "step": "collect", "x": 0, "y": -60}]
    pipeline["phases"][0]["steps"].append({"id": "settle", "uses": "settle", "needs": ["stop"]})

    loaded = load_pipeline(pipeline)
    cards = loaded.phases[0].comments
    assert [(c.text, c.step, c.x, c.y, c.width) for c in cards] == [
        (note, None, 40.5, 220, 300), ("just a **line**", None, None, None, None), ("", None, None, None, None),
        ("pinned", "collect", 0, -60, None)]                    # pinned to a finally step of its phase
    assert loaded.subpipelines["settle"].comments[0].step == "pause" and loaded.phases[1].comments == []
    assert comment_problems(loaded) == []
    # pinned to a step its phase or sub-pipeline does not have: a warning, shown free, never an error
    loaded.phases[1].comments = load_pipeline({"phases": [{"id": "p", "comments": [{"text": "a", "step": "gone"}]}]}).phases[0].comments
    loaded.subpipelines["settle"].comments[0].step = "start"           # a step of the phase, not of the sub-pipeline
    assert comment_problems(loaded) == ["phase 'exploit': comment 1 is pinned to unknown step 'gone' (it is shown free)",
                                        "sub-pipeline 'settle': comment 1 is pinned to unknown step 'start' (it is shown free)"]
    # a color by name or '#rrggbb' (none: yellow)
    colored = load_pipeline({"phases": [{"id": "p", "comments": [{"text": "a", "color": "blue"}, {"text": "b", "color": "#A0c"},
                                                                 {"text": "c", "color": "#12ab9f"}]}]})
    assert [c.color for c in colored.phases[0].comments] == ["blue", "#A0c", "#12ab9f"]
    for bad in ("teal", "#12ab9", "blue;"):
        with pytest.raises(SequencerError, match="color"):
            load_pipeline({"phases": [{"id": "p", "comments": [{"text": "a", "color": bad}]}]})
    # every card of a phase for the run graph: its own, then those of the sub-pipelines it uses, at any depth, in
    # the frame of each 'uses' step (steps or finally)
    nested = load_pipeline({"subpipelines": {
        "outer": {"steps": [{"id": "a", "delay": "0s"}, {"id": "in", "uses": "inner", "needs": ["a"]}],
                  "comments": [{"text": "outer note", "step": "a", "color": "green"}, {"text": "  "}]},
        "inner": {"steps": [{"id": "b", "delay": "0s"}], "comments": ["inner note"]}},
        "phases": [{"id": "p", "comments": ["phase note"],
                    "steps": [{"id": "up", "uses": "outer"}, {"id": "again", "uses": "inner", "needs": ["up"]}],
                    "finally": [{"id": "down", "uses": "inner"}]}]})
    assert comment_cards(nested.phases[0], nested) == [
        {"text": "phase note", "step": None, "color": None, "group": "", "part": "steps"},
        {"text": "outer note", "step": "a", "color": "green", "group": "up", "part": "steps"},
        {"text": "inner note", "step": None, "color": None, "group": "up.in", "part": "steps"},
        {"text": "inner note", "step": None, "color": None, "group": "again", "part": "steps"},
        {"text": "inner note", "step": None, "color": None, "group": "down", "part": "finally"}]
    with pytest.raises(SequencerError, match="comments"):
        load_pipeline({"phases": [{"id": "p", "comments": "a note"}]})

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build(pipeline=pipeline))
        [run] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return run
    run = asyncio.run(main())
    assert (run["verdict"], run["reason"]) == ("succeeded", "")
    record = yaml.safe_load(read_member(run, "run.yml"))
    assert {s["id"] for s in record["steps"] if s["phase"] == "test_run"} >= {"settle.pause", "stop"}

    testdef = schemas({})["testdef"]
    phase = testdef["properties"]["pipeline"]["properties"]["phases"]["items"]["properties"]
    card = phase["comments"]["items"]["anyOf"][1]["properties"]
    assert set(card) == {"text", "step", "x", "y", "width", "color"}
    sub = testdef["properties"]["pipeline"]["properties"]["subpipelines"]["additionalProperties"]["properties"]
    assert sub["comments"]["type"] == "array"


def test_manual_commands_do_not_wait_for_a_component_that_does_not_answer(tmp_path, no_git):
    """The Commands dialog lists the commands within a few seconds even when the component's remote root cannot
    be resolved (an ssh login that hangs): the root as configured is used, with a note, and the next call reuses
    the same lookup; an expression that fails (1 + 'a') is shown as an error of its segment, not a failure."""
    import time as clock
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["commands"]["add"] = {"run": "echo {{ 1 + params.speed }}"}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        seq.MANUAL_ROOT_WAIT = 0.2
        transport = seq.transport_for("counter_1")
        lookups = []

        async def hangs():
            lookups.append(1)
            await asyncio.sleep(60)
        transport.resolve_root = hangs
        started = clock.monotonic()
        out = {"first": await seq.manual_commands("counter_1", {"params.speed": "a"}),
               "second": await seq.manual_commands("counter_1")}
        out["took"] = clock.monotonic() - started
        out["lookups"] = len(lookups)
        await seq.close()
        return out
    out = asyncio.run(main())
    assert out["took"] < 2 and out["lookups"] == 1
    assert "does not answer yet" in out["first"]["root_note"]
    add = next(c for c in out["first"]["commands"] if c["name"] == "add")
    assert "error" in add["segments"][1]


def test_manual_commands_through_via_do_not_reach_the_component(tmp_path, no_git):
    """A component whose run commands all go through another component (via) is not reached itself by the
    Commands dialog: no lookup of its remote root, no note, and a signal reaches only what its via runs."""
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    commands = types["component_classes"]["counter_host"]["commands"]
    for spec in commands.values():
        if isinstance(spec, dict) and "run" in spec:
            spec["via"] = "seq_host"
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        transport = seq.transport_for("counter_1")
        lookups = []

        async def unreachable():
            lookups.append(1)
            raise AssertionError("the component itself is reached")
        transport.resolve_root = unreachable
        transport.alive_in = unreachable
        seq.set_flag("counter_1", "maintenance", True)
        info = await seq.manual_commands("counter_1")
        stop = next((c["name"] for c in info["commands"] if c["kind"] in ("signal", "builtin kill")), None)
        stopped = await seq.manual_command("counter_1", stop) if stop else None
        await seq.close()
        return info, stopped, lookups
    info, stopped, lookups = asyncio.run(main())
    assert not lookups and info["root_note"] is None
    assert stopped is None or stopped["ok"], stopped


def test_manual_command(tmp_path, no_git):
    """In maintenance, a component's run and signal commands can be run by hand; not otherwise."""
    from testsuit.sequencer.util import SequencerError
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["commands"]["start"] = {"run": "sleep 30", "detach": True}
    types["component_classes"]["counter_host"]["commands"]["check"] = {"run": "echo host={{ component.host }}; exit 3"}
    types["component_classes"]["counter_host"]["commands"]["lines"] = {"run": "cd /\nexport X=kept\necho \"$PWD $X\"\nfalse\necho after"}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        out = {}
        try:
            await seq.manual_command("counter_1", "version")
        except SequencerError as e:
            out["refused"] = str(e)
        seq.set_flag("counter_1", "maintenance", True)
        listed = await seq.manual_commands("counter_1")
        out["manual"] = {c["name"]: c["manual"] for c in listed["commands"]}
        out["segments"] = next(c["segments"] for c in listed["commands"] if c["name"] == "check")
        out["version"] = await seq.manual_command("counter_1", "version")
        out["check"] = await seq.manual_command("counter_1", "check")
        events: asyncio.Queue = asyncio.Queue()
        seq.subscribers.add(events)
        out["lines"] = await seq.manual_command("counter_1", "lines", token="t1")
        seq.subscribers.discard(events)
        out["live"] = "".join(e["text"] for e in [events.get_nowait() for _ in range(events.qsize())]
                              if e["kind"] == "manual_output" and e["token"] == "t1")
        out["start"] = await seq.manual_command("counter_1", "start")
        out["stop"] = await seq.manual_command("counter_1", "stop")
        try:
            await seq.manual_command("counter_1", "ready")
        except SequencerError as e:
            out["ready"] = str(e)
        await seq.close()
        return out
    out = asyncio.run(main())
    assert "not in maintenance" in out["refused"]
    assert out["manual"]["version"] and out["manual"]["stop"] and not out["manual"]["ready"]
    assert out["version"]["ok"] and "counter-1.2.0" in out["version"]["output"]
    assert out["check"]["ok"] is False and out["check"]["exit"] == 3 and "host=" in out["check"]["output"]
    # the lines of a command share one shell, and it stops at the first one that fails
    assert out["lines"]["ok"] is False and out["lines"]["exit"] == 1
    assert "/ kept" in out["lines"]["output"] and "after" not in out["lines"]["output"]
    # each line it ran, just before what it printed (traced), sent as it comes too (manual_output events)
    traced = [line for line in out["lines"]["output"].splitlines() if line]
    assert traced == ["+tsq$ cd /", "+tsq$ export X=kept", "+tsq$ echo / kept", "/ kept", "+tsq$ false"], traced
    assert out["live"] == out["lines"]["output"]
    assert out["start"]["ok"] and out["start"]["detached"]
    assert out["stop"]["ok"] and "start.pid" in out["stop"]["output"]
    assert "can be run by hand" in out["ready"]
    assert [seg["key"] for seg in out["segments"]] == [None, "component.host", None]
    assert out["segments"][0]["text"] == "echo host=" and out["segments"][1]["text"] == "counter_1"


def test_maintenance_blocks(bench):
    async def main():
        seq = bench.sequencer()
        for stage in ("bench_1", "bench_2"):
            seq.set_flag(stage, "maintenance", True)
        run = seq.submit(bench.build())
        seq.schedule()
        waiting = seq.store.get_run(run["id"])
        seq.set_flag("bench_2", "maintenance", False)
        [done] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return waiting, done
    waiting, done = asyncio.run(main())
    assert waiting["state"] == "waiting_resources" and "maintenance" in waiting["waiting_for"]
    assert done["verdict"] == "succeeded" and done["binding"]["stage_slots"]["bench"] == "bench_2"


def test_unusable_lab_holds_the_runs(bench):
    """A lab that does not load (here a class lacking a command of its role) does not stop tsqd: the lab is read as
    far as it goes and flagged, the runs wait, and they run once the lab is fixed and reloaded."""
    from testsuit.sequencer.util import SequencerError
    lab_folder = Path(bench.config.lab.folder)
    good = (lab_folder / "classes" / "bench.yml").read_text()
    components = copy.deepcopy(LAB_COMPONENTS)
    del components["component_classes"]["counter_host"]["commands"]["ready"]
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump(components))

    async def main():
        seq = bench.sequencer()
        flagged = seq.lab.warnings
        assert "counter_1" in seq.lab.inventory.components          # read as far as it goes
        run = seq.submit(bench.build())
        assert seq.schedule() == []
        waiting = seq.store.get_run(run["id"])
        with pytest.raises(SequencerError):                         # still broken: the lab stays flagged
            await seq.reload_lab()
        assert seq.lab.error
        write(lab_folder / "classes" / "bench.yml", good)
        await seq.reload_lab()
        [done] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return flagged, waiting, done
    flagged, waiting, done = asyncio.run(main())
    assert "the lab cannot be used" in flagged[0] and "does not implement ready" in flagged[0]
    assert waiting["state"] == "waiting_resources" and "does not implement ready" in waiting["waiting_for"]
    assert done["verdict"] == "succeeded"


def test_unusable_lab_without_inventory(tmp_path):
    from testsuit.sequencer.lab import unusable_lab
    lab = unusable_lab(tmp_path, tmp_path / "lab.yml", False, "lab inventory not found")
    assert lab.error and not lab.inventory.components and lab.warnings[0].endswith("lab inventory not found")
    assert lab.describe()["components"] == {}


def test_later_phase_waits_and_retries(bench):
    """A later phase whose component is out of service waits: why, since when, the next check; retry checks now."""
    async def main():
        seq = bench.sequencer()
        seq.set_flag("seq_host", "maintenance", True)
        run = seq.submit(bench.build(duration="0s"))
        seen = {}

        async def during(seq):
            while (wait := seq.wait_info(seq.store.get_run(run["id"]))) is None or wait["phase"] != "exploit":
                await asyncio.sleep(0.05)
            seen["wait"] = wait
            seen["shown"] = seq.store.get_run(run["id"])["waiting_for"]
            execution = seq.executions[run["id"]]
            seq.retry_now(run["id"])
            seen["retry"] = execution.retry.is_set()
            seq.set_flag("seq_host", "maintenance", False)
        [done] = await run_until_done(seq, [run["id"]], during=during)
        after = seq.wait_info(done)
        await seq.close()
        return seen, done, after
    seen, done, after = asyncio.run(main())
    wait = seen["wait"]
    assert wait["cause"] == "resources" and wait["every"] == 2.0 and wait["next_check"] > wait["checked_at"]
    assert any("maintenance" in r for r in wait["reasons"]) and seen["shown"].startswith("phase exploit: ")
    assert seen["retry"] and done["verdict"] == "succeeded" and after is None


def test_later_phase_selftest_failure_retried(bench):
    """A later phase whose new component fails its self-test gives it back, tries again, then gives up."""
    inv = yaml.safe_load((bench.root / "lab" / "inventory.yml").read_text())
    inv["all"]["hosts"]["seq_host"]["tsq_min_free_space"] = "100PB"
    write(bench.root / "lab" / "inventory.yml", yaml.safe_dump(inv))

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build(duration="0s"))
        seen = {}

        async def during(seq):
            while (wait := seq.wait_info(seq.store.get_run(run["id"]))) is None or wait["cause"] != "selftest":
                await asyncio.sleep(0.05)
            seen["wait"] = wait
            seen["locks"] = {l["resource"] for l in seq.store.locks(run["id"])}
            seq.retry_now(run["id"])                     # not 60 s later: now
        [done] = await run_until_done(seq, [run["id"]], during=during, timeout=30)
        await seq.close()
        return seen, done
    seen, done = asyncio.run(main())
    wait = seen["wait"]
    assert wait["phase"] == "exploit" and wait["attempts"] == 1 and wait["max_attempts"] == 2 and wait["every"] == 60.0
    assert "seq_host" in wait["reasons"][0] and "disk" in wait["reasons"][0] and "seq_host" not in seen["locks"]
    assert done["verdict"] == "error" and "phase exploit could not start: self-test failed 2 time(s)" in done["reason"]


def test_resource_overview(bench):
    """Each logical need with the lab's candidates and why they are not available; the bound ones once running."""
    from testsuit.sequencer.intake import load_datapack
    from testsuit.sequencer.scheduler import Binding, resource_overview

    async def main():
        seq = bench.sequencer()
        seq.set_flag("bench_1", "maintenance", True)
        seq.set_flag("bench_2", "maintenance", True)
        seq.set_flag("counter_1", "hold", True)                    # a component of bench_1, on hold
        run = seq.submit(bench.build())
        seq.schedule()
        dp = load_datapack(Path(run["dir"]))
        waiting = resource_overview(seq.lab, dp.needs, dp.pipeline.phases, seq.availability(), run["id"])
        seq.set_flag("counter_1", "hold", False)
        seq.set_flag("bench_2", "maintenance", False)
        [done] = await run_until_done(seq, [run["id"]])
        binding = Binding.from_dict(done["binding"])
        bound = resource_overview(seq.lab, dp.needs, dp.pipeline.phases, seq.availability(), run["id"], binding)
        await seq.close()
        return waiting, bound
    waiting, bound = asyncio.run(main())
    [stage] = waiting["stage_slots"]
    assert stage["logical"] == "bench" and stage["bound"] is None and stage["phases"]
    assert {c["id"]: c["why"] for c in stage["candidates"]} == {
        "bench_1": "bench_1 in maintenance or held", "bench_2": "bench_2 in maintenance or held"}
    assert all(c["maintenance"] and not c["hold"] and c["roles"] for c in stage["candidates"])
    # why a component is red while idle: in maintenance, on hold (the Run page's "idle (hold)")
    components = {k["id"]: k for c in stage["candidates"] for k in c["components"]}
    assert components["counter_1"]["hold"] and not components["counter_1"]["maintenance"]
    assert not any(k["hold"] or k["maintenance"] for i, k in components.items() if i != "counter_1")
    [stage] = bound["stage_slots"]
    assert stage["bound"] == "bench_2"
    assert {c["id"]: (c["bound"], c["why"]) for c in stage["candidates"]} == {
        "bench_1": (False, "bench_1 in maintenance or held"), "bench_2": (True, None)}


def test_delay_countdown_and_collect_progress(bench):
    """A delay running tells its duration and start (the Run page's countdown), a collect the bytes received (its
    progress bar); neither is kept once the step ended."""
    async def main():
        seq = bench.sequencer()
        events = []
        notify = seq.notify
        seq.notify = lambda kind, data: (events.append((kind, copy.deepcopy(data))), notify(kind, data))[1]
        run = seq.submit(bench.build())
        [run] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return run, [d for k, d in events if k == "step"]
    run, steps = asyncio.run(main())
    assert run["verdict"] == "succeeded", run["reason"]
    delays = [s["delay"] for s in steps if s["id"] == "run" and s.get("delay")]
    assert delays and delays[0]["seconds"] == 0.5 and delays[0]["since"]
    received = [s["progress"] for s in steps if s["id"] == "collect" and s.get("progress")]
    assert received and all(set(p) == {"received", "total"} for p in received)
    assert any(p["received"] == p["total"] > 0 for p in received)
    log = read_member(run, "logs/test_run/collect[dut].log")
    assert "received 0 B of" in log and "(100%)" in log
    for s in yaml.safe_load(read_member(run, "run.yml"))["steps"]:
        assert "delay" not in s and "progress" not in s


def test_rejected_datapack(bench):
    pipeline = {"phases": [{"id": "p", "stage_slots": ["bench"], "steps": [{"id": "x", "run": "true", "needs": ["nope"]}]}]}
    seq = bench.sequencer()
    with pytest.raises(Exception, match="nope"):
        seq.submit(bench.build("bad", pipeline=pipeline))
    assert seq.store.runs() == []


def test_restart_recovery(tmp_path, no_git):
    """A run found running at startup is killed, its finally run, its results packed, verdict error."""
    bench = Bench(tmp_path, stages=1)

    async def first():
        seq = bench.sequencer()
        run = seq.submit(bench.build(duration="30s"))
        seq.schedule()
        await running_step(seq, run["id"], "test_run:run")
        # the daemon dies: its tasks vanish without cleaning (no finish)
        task = seq.executions[run["id"]].task
        seq.executions[run["id"]].finish = lambda verdict: asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return run["id"]

    async def second(run_id):
        seq = bench.sequencer()
        assert seq.store.get_run(run_id)["state"] == "running"
        await seq.recover()
        alive = await seq.transport_for("counter_1").alive_in(str(tmp_path / "remote" / "counter_1" / ".tsq"))
        run = seq.store.get_run(run_id)
        await seq.close()
        return run, alive
    run_id = asyncio.run(first())
    run, alive = asyncio.run(second(run_id))
    assert run["state"] == "done" and run["verdict"] == "error" and "restarted" in run["reason"]
    assert alive == []
    assert "data/dut/output/count.txt" in results_of(run)[0]          # the finally collect ran


def test_local_and_daemon_share_locks(tmp_path, no_git):
    """tsq run --local and the daemon use the same store: a stage held by one is not given to the other."""
    bench = Bench(tmp_path, stages=1)
    daemon = Sequencer(bench.config)
    local = Sequencer(bench.config, local=True)
    zip_path = bench.build()
    held = daemon.submit(zip_path)
    daemon.store.try_lock(held["id"], [("stage", "bench_1", "exclusive")])
    mine = local.submit(zip_path)
    assert local.schedule() == []
    assert "held by run" in local.store.get_run(mine["id"])["waiting_for"]
    daemon.store.release(held["id"])


def test_kill(tmp_path, no_git):
    """kill: no stop command, the processes are killed at once, finally still collects."""
    bench = Bench(tmp_path, stages=1)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build(duration="30s"))

        async def kill(seq):
            await running_step(seq, run["id"], "test_run:run")
            await seq.abort(run["id"], "kill")
        [done] = await run_until_done(seq, [run["id"]], during=kill)
        await seq.close()
        return done
    run = asyncio.run(main())
    assert run["verdict"] == "error" and run["reason"] == "killed"
    assert "stopped" not in read_member(run, "data/dut/output/app.log")
    record = yaml.safe_load(read_member(run, "run.yml"))
    assert {s["id"]: s["state"] for s in record["steps"]}["tsq_kill"] == "succeeded"



def _rejecting_api():
    """A REST API that answers every request with 406 Not Acceptable."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            data = json.dumps({"error": "not acceptable"}).encode()
            self.send_response(406)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_POST = do_GET

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def hanging_finally(url: str) -> dict:
    """The bench pipeline whose REST step gets a 406, and whose finally has a step that never ends."""
    pipeline = copy.deepcopy(PIPELINE)
    steps = pipeline["phases"][0]["steps"]
    steps.insert(3, {"id": "api", "http": {"url": f"{url}/jobs", "method": "POST", "json": {"mode": "run"}},
                     "needs": ["ready"]})
    steps[4]["needs"] = ["api"]
    pipeline["phases"][0]["finally"].append({"id": "hang", "run": "sleep 600"})
    return pipeline


def test_kill_stops_hanging_finally(tmp_path, no_git):
    """A failed REST step (406) ends its phase; a finally step that hangs then keeps the run running: a cancel
    lets it run, a kill stops it and the run ends (it stayed 'running' for ever, cancel and kill did nothing)."""
    server, url = _rejecting_api()
    bench = Bench(tmp_path, stages=1)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build(pipeline=hanging_finally(url), duration="1s"))

        async def abort(seq):
            await running_step(seq, run["id"], "test_run:hang")
            assert (await seq.abort(run["id"], "cancel"))["state"] == "running"   # answers at once
            await asyncio.sleep(1)
            assert seq.store.get_run(run["id"])["state"] == "running"            # the finally goes on
            started = time.monotonic()
            await seq.abort(run["id"], "kill")
            while seq.store.get_run(run["id"])["state"] != "done":
                await asyncio.sleep(0.05)
            assert time.monotonic() - started < 10
        [done] = await run_until_done(seq, [run["id"]], timeout=40, during=abort)
        await seq.close()
        return done
    try:
        run = asyncio.run(main())
    finally:
        server.shutdown()
    assert run["verdict"] == "error" and run["reason"] == "killed"
    record = yaml.safe_load(read_member(run, "run.yml"))
    steps = {s["id"]: s for s in record["steps"] if s["phase"] == "test_run"}
    assert (steps["api"]["state"], steps["api"]["reason"]) == ("failed", "status 406")
    assert (steps["hang"]["state"], steps["hang"]["reason"]) == ("error", "killed")
    assert steps["collect"]["state"] == "succeeded"                            # the finally before it ran
    assert record["phases"]["exploit"] == "skipped"


def test_failed_http_via_runs_finally(tmp_path, no_git):
    """A lab command sent through another component (via, curl there) that gets a 406 fails its step; the steps
    after it are skipped, the phase's finally steps run and the run ends."""
    server, url = _rejecting_api()
    bench = Bench(tmp_path, stages=1)
    inventory = yaml.safe_load((tmp_path / "lab" / "inventory.yml").read_text())
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_commands"] = {"api": {
        "http": {"url": f"{url}/jobs", "method": "POST", "json": {"mode": "run"}}, "via": "seq_host"}}
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    pipeline = copy.deepcopy(PIPELINE)
    steps = pipeline["phases"][0]["steps"]
    steps.insert(3, {"id": "api", "slot": "dut", "do": "api", "needs": ["ready"]})
    steps[4]["needs"] = ["api"]
    try:
        run = run_one(bench, bench.build("via_406", pipeline=pipeline))
    finally:
        server.shutdown()
    assert run["state"] == "done" and run["verdict"] == "failed"
    record = yaml.safe_load(read_member(run, "run.yml"))
    steps = {s["id"]: s for s in record["steps"] if s["phase"] == "test_run"}
    assert (steps["api"]["state"], steps["api"]["reason"], steps["api"]["via"]) == ("failed", "status 406", "seq_host")
    assert steps["run"]["state"] == "skipped" and steps["collect"]["state"] == "succeeded"
    # the run's own log, in its folder: where the run went, step by step
    runlog = read_member(run, "logs/sequencer.log")
    assert "step test_run:api[dut] state=failed reason=status 406 via=seq_host" in runlog
    assert "step test_run:collect[dut] state=succeeded" in runlog
    assert runlog.index("state=failed reason=status 406") < runlog.index("step test_run:collect[dut] state=running")
    assert "phase phase=test_run state=done verdict=failed" in runlog


def test_finally_order_never_waits_for_itself(tmp_path, no_git):
    """A finally step without needs runs after the one written before it, unless that one already waits for it:
    'collect' (no needs) after 'kill_leftovers', which needs 'turn_off' which needs 'collect', waited for ever
    (the run stayed 'running', no step started, until the phase timeout). It now runs first."""
    from testsuit.sequencer.model import FlatStep, Step, finally_order
    flat = [FlatStep(id=i, step=Step(id=i, delay="0s"), needs=n, params={}) for i, n in
            (("kill_leftovers", ["turn_off"]), ("collect", []), ("turn_off", ["collect"]), ("report", []))]
    assert {fs.id: fs.needs for fs in finally_order(flat)} == {
        "kill_leftovers": ["turn_off"], "collect": [], "turn_off": ["collect"], "report": ["turn_off"]}
    bench = Bench(tmp_path, stages=1)
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][0]["finally"] = [
        {"id": "kill_leftovers", "for_each": "slots", "do": "kill", "needs": ["turn_off"]},
        {"id": "collect", "for_each": "slots", "do": "collect"},
        {"id": "turn_off", "slot": "dut", "do": "stop", "needs": ["collect"]}]
    run = run_one(bench, bench.build("finally_loop", pipeline=pipeline))
    record = yaml.safe_load(read_member(run, "run.yml"))
    finals = [s for s in record["steps"] if s["phase"] == "test_run" and s["id"] in ("kill_leftovers", "collect", "turn_off")]
    runlog = read_member(run, "logs/sequencer.log")
    started = [runlog.index(f"step test_run:{i}[dut] state=running") for i in ("collect", "turn_off", "kill_leftovers")]
    assert started == sorted(started), runlog
    assert all(s["state"] == "succeeded" for s in finals), finals


def test_kill_ends_a_run_nothing_runs(tmp_path, no_git):
    """A run left 'running' with no live execution behind it (its task died without ending it, or it is not
    known to this sequencer at all) is ended by a kill, its locks released."""
    bench = Bench(tmp_path, stages=1)

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build(duration="30s"))
        seq.schedule()
        await running_step(seq, run["id"], "test_run:run")
        execution = seq.executions[run["id"]]
        execution.finish = lambda verdict: asyncio.sleep(0)     # dies without ending the run
        execution.task.cancel()
        await asyncio.gather(execution.task, return_exceptions=True)
        assert seq.store.get_run(run["id"])["state"] == "running"
        dead = await seq.abort(run["id"], "kill")

        other = seq.submit(bench.build(duration="30s"))           # in the store only, as after a lost execution
        seq.store.update_run(other["id"], state="running")
        seq.store.try_lock(other["id"], [("stage", "bench_1", "exclusive")])
        lost = await seq.abort(other["id"], "kill")
        locks = seq.store.locks()
        await seq.transport_for("counter_1").signal_dir(str(tmp_path / "remote" / "counter_1" / ".tsq"), "KILL")
        await seq.close()
        return dead, lost, locks
    dead, lost, locks = asyncio.run(main())
    assert (dead["state"], dead["verdict"]) == ("done", "error") and "killed" in dead["reason"]
    assert (lost["state"], lost["verdict"]) == ("done", "error") and "lost" in lost["reason"]
    assert locks == []


def test_restart_recovery_does_not_block(tmp_path, no_git):
    """At startup, a run left running is recovered in the background: tsqd serves while its finally steps run,
    and a kill ends it even when a finally step hangs (tsqd did not start, the UI did not load)."""
    server, url = _rejecting_api()
    bench = Bench(tmp_path, stages=1)

    async def first():
        seq = bench.sequencer()
        run = seq.submit(bench.build(pipeline=hanging_finally(url), duration="1s"))
        seq.schedule()
        await running_step(seq, run["id"], "test_run:hang")
        task = seq.executions[run["id"]].task                    # the daemon dies
        seq.executions[run["id"]].finish = lambda verdict: asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return run["id"]

    async def second(run_id):
        seq = bench.sequencer()
        await asyncio.wait_for(seq.recover(background=True), 5)
        await running_step(seq, run_id, "test_run:hang")
        assert seq.store.get_run(run_id)["state"] == "running"
        await seq.abort(run_id, "kill")
        await asyncio.wait_for(seq.executions[run_id].task, 10) if run_id in seq.executions else None
        run = seq.store.get_run(run_id)
        await seq.close()
        return run
    try:
        run_id = asyncio.run(first())
        run = asyncio.run(second(run_id))
    finally:
        server.shutdown()
    assert run["state"] == "done" and run["verdict"] == "error" and "restarted" in run["reason"]
    record = yaml.safe_load(read_member(run, "run.yml"))
    assert {s["id"]: s["state"] for s in record["steps"]}["collect"] == "succeeded"


def toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    return json.dumps(str(v))


def write_toml_config(path: Path, config: Config) -> Path:
    """A testsuit.toml holding the sequencer settings of a Config, as the [sequencer] table."""
    data = config.model_dump(exclude={"file", "given"})
    data["listen"] = data["server"].pop("listen")
    lines = ["[sequencer]"]
    tables: list[tuple[str, dict]] = []

    def walk(prefix: str, table: dict, out: list[str]):
        for key, value in table.items():
            if isinstance(value, dict):
                tables.append((f"{prefix}.{key}", value))
            elif value is not None:
                out.append(f"{key} = {toml_value(value)}")

    walk("sequencer", data, lines)
    while tables:
        name, table = tables.pop(0)
        lines.append(f"[{name}]")
        walk(name, table, lines)
    return write(path, "\n".join(lines) + "\n")


# ── daemon, REST API and tsq ─────────────────────────────────────────────────

@pytest.fixture
def daemon(tmp_path, no_git):
    """tsqd on a free port, in a thread, for the bench."""
    import socket
    import threading


    from testsuit.sequencer.daemon import build, server as tsqd_server

    bench = Bench(tmp_path, stages=1)
    config_file = write_toml_config(tmp_path / "testsuit.toml", bench.config)
    seq, app = build(str(config_file))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = tsqd_server(seq, app, "127.0.0.1", port, "warning")
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    import requests
    for _ in range(100):
        try:
            requests.get(f"http://127.0.0.1:{port}/health", timeout=1)
            break
        except requests.ConnectionError:
            time.sleep(0.1)
    yield bench, f"http://127.0.0.1:{port}", config_file, server, thread
    server.should_exit = True
    thread.join(30)


def test_local_process_closed_when_the_loop_stops(tmp_path, monkeypatch):
    """A command still running when its event loop stops has its transport closed with the loop,
    not later by the garbage collector (which failed with 'Event loop is closed')."""
    import types

    from testsuit.sequencer.transports.local import LocalTransport
    started = []
    spawn = asyncio.create_subprocess_shell

    async def tracked(*args, **kwargs):
        started.append(await spawn(*args, **kwargs))
        return started[-1]
    monkeypatch.setattr(asyncio, "create_subprocess_shell", tracked)

    async def main():
        transport = LocalTransport(types.SimpleNamespace(host="localhost", vars={}), str(tmp_path))
        await transport.start("sleep 30")
        await asyncio.sleep(0.1)
    asyncio.run(main())
    assert started and started[0]._transport.is_closing()


def test_zip_entry_ranges(tmp_path):
    """A file of a zip, whole or a byte range of it (HTTP Range: the file viewer reads a big file in parts)."""
    import asyncio
    import zipfile

    from fastapi import HTTPException

    from testsuit.sequencer.api import zip_entry
    data = bytes(range(256)) * 4000
    archive = tmp_path / "pack.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("pack/data/big.csv", data)

    def get(path, asked=None):
        answer = zip_entry(archive, path, asked)

        async def body():
            return b"".join([chunk async for chunk in answer.body_iterator])
        return answer, asyncio.run(body())

    whole, content = get("data/big.csv")
    assert whole.status_code == 200 and content == data and whole.headers["Accept-Ranges"] == "bytes"
    for asked, start, end in (("bytes=1000-1999", 1000, 1999), ("bytes=900000-", 900000, len(data) - 1),
                              ("bytes=-10", len(data) - 10, len(data) - 1), ("bytes=5-99999999", 5, len(data) - 1)):
        r, content = get("data/big.csv", asked)
        assert r.status_code == 206 and content == data[start:end + 1], asked
        assert r.headers["Content-Range"] == f"bytes {start}-{end}/{len(data)}"
        assert r.headers["Content-Length"] == str(end - start + 1)
    with pytest.raises(HTTPException) as outside:
        zip_entry(archive, "data/big.csv", f"bytes={len(data)}-")
    assert outside.value.status_code == 416 and outside.value.headers["Content-Range"] == f"bytes */{len(data)}"
    # several ranges: the whole file
    assert get("data/big.csv", "bytes=0-1,5-6")[1] == data
    assert [e["name"] for e in zip_entry(archive, "data", "bytes=0-1")] == ["big.csv"]

def test_results_unpacked_again(tmp_path):
    """A run folder gone (retention) comes back from its results zip, the files the zip leaves out
    (large_files.mode: external) linked from <name>.data/; it is then kept another retention period."""
    import os

    from testsuit.sequencer.results import RESTORED, external_files, pack_results, unpack_results
    bag = tmp_path / "runs" / "r1" / "pack"
    write(bag / "data" / "dut" / "output" / "big.bin", "x" * 2000)
    write(bag / "data" / "dut" / "output" / "small.txt", "hello")
    write(bag / "run.yml", "verdict: succeeded\n")
    zip_path = pack_results(bag, tmp_path / "results" / "r1", "pack_results", threshold=1000, mode="external")
    with zipfile.ZipFile(zip_path) as z:
        assert "pack_results/data/dut/output/big.bin" not in z.namelist()
    import shutil
    shutil.rmtree(bag.parent)
    with pytest.raises(OSError):                       # not enough room left: nothing unpacked
        unpack_results(zip_path, bag, min_free=1 << 62)
    assert not bag.parent.exists() or not any(bag.parent.iterdir())
    unpack_results(zip_path, bag)
    assert (bag / "run.yml").read_text() == "verdict: succeeded\n"
    assert (bag / "data" / "dut" / "output" / "small.txt").read_text() == "hello"
    big = bag / "data" / "dut" / "output" / "big.bin"
    assert big.read_text() == "x" * 2000
    assert os.path.samefile(big, tmp_path / "results" / "r1" / "pack_results.data" / "data" / "dut" / "output" / "big.bin")
    assert external_files(bag) == {"data/dut/output/big.bin"}
    assert (bag.parent / RESTORED).is_file()


def test_unpacked_run_folder_kept_another_retention_period(bench):
    """cleanup removes a run folder past retention.runs, but one unpacked again from its zip only that long after."""
    import os
    from datetime import datetime, timezone

    from testsuit.sequencer.results import RESTORED

    async def main():
        seq = bench.sequencer()
        [run] = await run_until_done(seq, [seq.submit(bench.build())["id"]])
        return seq, run
    seq, run = asyncio.run(main())
    folder = Path(run["dir"])
    seq.config.storage.retention.runs = 3600
    old = time.time() - 7200
    seq.store.update_run(run["id"], ended_at=datetime.fromtimestamp(old, timezone.utc).isoformat())
    seq.cleanup()
    assert not folder.exists()
    assert seq.restore_run_folder(seq.store.get_run(run["id"])) and (folder / "run.yml").is_file()
    seq.cleanup()                                   # unpacked just now: kept
    assert folder.is_dir()
    os.utime(folder.parent / RESTORED, (old, old))  # unpacked over an hour ago: removed again
    seq.cleanup()
    assert not folder.exists()
    Path(run["results"]).unlink()                   # no zip: nothing to unpack
    assert not seq.restore_run_folder(seq.store.get_run(run["id"]))
    asyncio.run(seq.close())


def test_daemon_api_and_cli(daemon, capsys):
    import requests

    from testsuit.cli.tsq import main as tsq
    bench, url, config_file, _, _ = daemon
    zip_path = bench.build()

    # submit --follow: steps and logs streamed, the verdict as exit code
    assert tsq(["--server", url, "submit", str(zip_path), "--priority", "70", "--follow"]) == 0
    out = capsys.readouterr().out
    assert "succeeded test_run:start[dut]" in out and "[test_run:ready[dut]]" in out
    run = requests.get(f"{url}/runs").json()[0]
    assert run["verdict"] == "succeeded" and run["priority"] == 70

    files = requests.get(f"{url}/runs/{run['id']}/files/data/dut/output").json()
    assert {f["name"] for f in files} == {"app.log", "count.txt", "steps"}
    steps = [f["name"] for f in requests.get(f"{url}/runs/{run['id']}/files/data/dut/output/steps").json()]
    assert steps and all(n[:3].isdigit() and n[3] == "_" for n in steps)    # the step logs of the slot, numbered
    assert any(n.endswith("_start.log") for n in steps)
    log = requests.get(f"{url}/runs/{run['id']}/files/data/dut/output/app.log", headers={"Range": "bytes=0-4"})
    assert log.status_code == 206 and log.text == "READY"
    in_zip = requests.get(f"{url}/runs/{run['id']}/files/run.yml", params={"results": "true"})
    listed = requests.get(f"{url}/runs/{run['id']}/files/", params={"results": "true", "list": "true"}).json()
    assert "run.yml" in {f["name"] for f in listed}
    assert yaml.safe_load(in_zip.text)["verdict"] == "succeeded"
    # a range of a file of the results zip: those bytes only (the file viewer reads a big file part by part)
    part = requests.get(f"{url}/runs/{run['id']}/files/run.yml", params={"results": "true"}, headers={"Range": "bytes=2-9"})
    assert part.status_code == 206 and part.content == in_zip.content[2:10]
    assert part.headers["Content-Range"] == f"bytes 2-9/{len(in_zip.content)}"
    assert requests.get(f"{url}/runs/{run['id']}/logs/test_run:start").text.startswith("[tsq ")

    # the run folder gone (retention): the Files tab unpacks it again from the results zip, kept another period
    import shutil

    from testsuit.sequencer.results import RESTORED
    shown = requests.get(f"{url}/runs/{run['id']}").json()
    run_dir = Path(shown["dir"])
    shutil.rmtree(run_dir.parent)
    listed = requests.get(f"{url}/runs/{run['id']}/files/data/dut/output").json()
    assert {f["name"] for f in listed} == {"app.log", "count.txt", "steps"} and run_dir.is_dir()
    assert (run_dir.parent / RESTORED).is_file()
    assert requests.get(f"{url}/runs/{run['id']}/pipeline").status_code == 200

    resources = requests.get(f"{url}/runs/{run['id']}/resources").json()
    assert resources["stage_slots"][0]["bound"] == "bench_1" and resources["problems"] == []
    # what a step runs, as written: the lab command on the component bound to its slot
    start = requests.get(f"{url}/runs/{run['id']}/steps/test_run:start/command").json()
    assert [(c["slot"], c["bound"], c["kind"]) for c in start["commands"]] == [("dut", True, "run")], start
    assert start["commands"][0]["component"] and start["commands"][0]["text"]
    shown = "".join(seg["text"] for seg in start["commands"][0]["segments"])    # its keys evaluated
    assert "{{" not in shown and shown.startswith("sh /") and "/dut/input/app.sh " in shown, start
    collect = requests.get(f"{url}/runs/{run['id']}/steps/test_run:collect/command").json()
    assert collect["commands"][0]["text"] == "built-in collect", collect
    assert requests.get(f"{url}/runs/{run['id']}/steps/test_run:nope/command").status_code == 404

    assert tsq(["--server", url, "stages"]) == 0
    assert "bench_1" in capsys.readouterr().out
    assert tsq(["--server", url, "maintenance", "bench_1", "--note", "rewiring"]) == 0
    stage = requests.get(f"{url}/stages").json()[0]
    assert stage["maintenance"] and stage["note"] == "rewiring"
    assert tsq(["--server", url, "resume", "bench_1"]) == 0
    assert tsq(["--server", url, "selftest", "counter_1"]) == 0
    assert "ok     counter_1" in capsys.readouterr().out
    assert tsq(["--server", url, "show", run["id"][:12]]) == 0
    assert "test_run:collect[dut]" in capsys.readouterr().out
    assert tsq(["--server", url, "submit", str(zip_path), "--wait"]) == 0
    assert tsq(["--server", url, "lab", "reload"]) == 0
    assert tsq(["--server", url, "kill", "nope"]) == 2


def test_health_and_plugins_routes(tmp_path, no_git):
    """/health (the testsuit app probes tsqd with it) and the plugins of the Configuration tab."""
    from testsuit.sequencer.api import create_app
    bench = Bench(tmp_path, stages=1)
    seq = bench.sequencer()
    routes = {r.path: r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint")}

    async def main():
        health = await routes["/health"]()
        assert health["ok"] is True and "title" not in health
        assert "/ui" not in routes and "/logo{suffix}" not in routes
        assert isinstance(await routes["/plugins"](), list)
        await seq.close()
    asyncio.run(main())


def test_daemon_stops_with_an_event_stream_open(tmp_path, no_git):
    """Ctrl+C stops tsqd at once even while a browser follows its events (a response that never ends)."""
    import signal
    import subprocess
    import sys

    bench = Bench(tmp_path, stages=1)
    config_file = write_toml_config(tmp_path / "testsuit.toml", bench.config)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-m", "testsuit.sequencer.daemon", "--config", str(config_file),
                             "--listen", f"127.0.0.1:{port}", "--log-level", "warning"])
    try:
        for _ in range(100):
            try:
                stream = socket.create_connection(("127.0.0.1", port), timeout=10)
                break
            except OSError:
                time.sleep(0.1)
        stream.sendall(b"GET /events HTTP/1.1\r\nHost: tsqd\r\n\r\n")
        received = b""
        while b": connected" not in received:          # the headers and the first chunk may come apart
            chunk = stream.recv(4096)
            assert chunk, received
            received += chunk
        proc.send_signal(signal.SIGINT)
        proc.wait(8)                                   # uvicorn exits by re-raising the SIGINT
        stream.close()
    finally:
        proc.kill()


def test_cli_without_daemon(tmp_path, no_git, capsys):
    from testsuit.cli.tsq import main as tsq
    bench = Bench(tmp_path, stages=1)
    config_file = write_toml_config(tmp_path / "testsuit.toml", bench.config)
    zip_path = bench.build()
    assert tsq(["--config", str(config_file), "validate", str(zip_path)]) == 0
    out = capsys.readouterr().out
    assert "binding (locks ignored): bench=bench_1" in out and "valid" in out
    assert "start: do start on dut, needs deploy" in out
    assert tsq(["--config", str(config_file), "run", str(zip_path), "--local"]) == 0
    assert "succeeded" in capsys.readouterr().out
    assert tsq(["--config", str(config_file), "config"]) == 0
    assert "selftest.max_attempts" in capsys.readouterr().out
    assert tsq(["--config", str(config_file), "lab", "status"]) == 0
    assert tsq(["files", str(zip_path), "data/dut/input"]) == 0
    assert "data/dut/input/app.sh" in capsys.readouterr().out


# ── ssh transport, against an in-process AsyncSSH server running commands on this host ──

@pytest.fixture
def ssh_server(tmp_path):
    asyncssh = pytest.importorskip("asyncssh")
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    client_key = asyncssh.generate_private_key("ssh-ed25519")
    key_file = tmp_path / "id_ed25519"
    client_key.write_private_key(str(key_file))
    authorized = asyncssh.import_authorized_keys(client_key.export_public_key().decode())

    async def handle(process):
        if (process.command or "").startswith("scp "):  # scp -t / -f: a dialogue on stdin and stdout
            proc = await asyncio.create_subprocess_shell(process.command, stdin=asyncio.subprocess.PIPE,
                                                         stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)

            async def feed():
                try:
                    while chunk := await process.stdin.read(65536):
                        proc.stdin.write(chunk)
                        await proc.stdin.drain()
                except Exception:
                    pass
                finally:
                    proc.stdin.close()
            feeding = asyncio.ensure_future(feed())
            while chunk := await proc.stdout.read(65536):
                process.stdout.write(chunk)
            code = await proc.wait()
            feeding.cancel()
            process.exit(code)
            return
        # output forwarded until EOF before the exit status: no data lost when the command exits at once
        proc = await asyncio.create_subprocess_shell(process.command or "true", stdin=asyncio.subprocess.DEVNULL,
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
        while chunk := await proc.stdout.read(65536):
            process.stdout.write(chunk)
        process.exit(await proc.wait())

    class Forwarding(asyncssh.SSHServer):          # a jump host: opens the tunnels a client asks for
        def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
            return True

    async def start(forwarding: bool = False, sftp: bool = True):
        return await asyncssh.create_server(Forwarding if forwarding else asyncssh.SSHServer, "127.0.0.1", 0, server_host_keys=[host_key],
                                            authorized_client_keys=authorized, process_factory=handle,
                                            sftp_factory=sftp, encoding=None)
    return start, key_file


def test_ssh_login_failures_say_why(tmp_path):
    """A refused or silent port gives a reason (a timeout has no message of its own), and a component on
    localhost is told about the local transport."""
    pytest.importorskip("asyncssh")
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport

    async def main():
        with socket.socket() as s:                   # a free port: nothing listens
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        held = []

        async def never_answer(reader, writer):
            held.append(writer)
            await asyncio.sleep(30)
        silent = await asyncio.start_server(never_answer, "127.0.0.1", 0)   # accepts, never answers
        quiet = silent.sockets[0].getsockname()[1]
        errors = []
        for port in (closed, quiet):
            comp = Component("box", {"ansible_host": "127.0.0.1", "ansible_port": port,
                                     "tsq_ssh_options": {"known_hosts": None, "connect_timeout": 1}})
            result = await create_transport("ssh", comp, str(tmp_path)).shell("true")
            errors.append(result.error)
        for writer in held:
            writer.close()
        silent.close()
        return errors
    refused, timeout = asyncio.run(main())
    assert "connection refused on port" in refused and "tsq_transport: local" in refused, refused
    assert "no answer on port" in timeout and "within 1 s" in timeout, timeout


def test_ssh_transport(tmp_path, ssh_server):
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport
    start, key_file = ssh_server

    async def main():
        server = await start()
        port = server.sockets[0].getsockname()[1]
        comp = Component("box", {"ansible_host": "127.0.0.1", "ansible_port": port, "ansible_user": "tsq",
                                 "ansible_ssh_private_key_file": str(key_file),
                                 "tsq_ssh_options": {"known_hosts": None}})
        transport = create_transport("ssh", comp, str(tmp_path / "remote"))
        try:
            root = await transport.resolve_root()
            result = await transport.run("echo hello; exit 3")
            assert (result.exit_status, result.output) == (3, "hello\n")

            (tmp_path / "local" / "sub").mkdir(parents=True)
            (tmp_path / "local" / "sub" / "a.txt").write_text("A")
            await transport.put(tmp_path / "local", f"{root}/box/input")
            assert (tmp_path / "remote" / "box" / "input" / "sub" / "a.txt").read_text() == "A"
            size = await transport.get(f"{root}/box/input", tmp_path / "back")
            assert size == 1 and (tmp_path / "back" / "sub" / "a.txt").read_text() == "A"
            told = []                                     # its progress: the total listed first (a collect's bar)
            (tmp_path / "local" / "b.bin").write_bytes(b"x" * 300_000)
            await transport.put(tmp_path / "local", f"{root}/box/input")
            size = await transport.get(f"{root}/box/input", tmp_path / "again", progress=lambda n, t: told.append((n, t)))
            assert size == 300_001 and told[0] == (0, 300_001) and told[-1] == (300_001, 300_001)
            assert all(a[0] <= b[0] for a, b in zip(told, told[1:]))

            # a detached process tree, then a timeout: the whole group is killed through its pid file
            pid_dir = f"{root}/.tsq/r1/box"
            process = await transport.start("sleep 30 & sleep 30", pidfile=f"{pid_dir}/s.pid")
            await asyncio.sleep(0.5)
            assert len(await transport.alive_in(pid_dir)) == 1
            await transport.signal_dir(pid_dir, "KILL")
            await asyncio.wait_for(process.wait(), 10)
            for _ in range(20):
                if not await transport.alive_in(pid_dir):
                    break
                await asyncio.sleep(0.1)
            assert await transport.alive_in(pid_dir) == []
            result = await transport.run("sleep 30", timeout=0.5, pidfile=f"{pid_dir}/t.pid")
            assert result.error == "timeout"
            assert await transport.has_setsid() is True

            # a host without setsid -w (BusyBox, embedded images): the pid file holds t<pid>, the tree is signalled
            transport._setsid = False
            tree_dir = f"{root}/.tsq/r2/box"
            process = await transport.start("sleep 37.13 & (sleep 37.14; true) & wait", pidfile=f"{tree_dir}/s.pid")
            await asyncio.sleep(0.5)
            assert (tmp_path / "remote" / ".tsq" / "r2" / "box" / "s.pid").read_text().startswith("t")
            assert len(await transport.alive_in(tree_dir)) == 1
            await transport.signal_dir(tree_dir, "KILL")
            await asyncio.wait_for(process.wait(), 10)
            assert await transport.alive_in(tree_dir) == []
            import subprocess
            assert subprocess.run(["pgrep", "-f", "sleep 37.1[34]"], capture_output=True).stdout == b""   # the whole tree
            result = await transport.run("sleep 30", timeout=0.5, pidfile=f"{tree_dir}/t.pid")
            assert result.error == "timeout"
        finally:
            await transport.close()
            server.close()
    asyncio.run(main())


def test_ssh_jump_tunnels_everything(tmp_path, ssh_server):
    """tsq_ssh_jump: the login to a component goes through another host's SSH connection (ProxyJump), so that
    commands and the built-in transfers (deploy, collect) work for a component the sequencer does not reach; a
    jump host refusing tunnels, or one that does not answer, says so."""
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport
    start, key_file = ssh_server

    async def main():
        jump_server = await start(forwarding=True)
        closed_server = await start()                 # sshd with AllowTcpForwarding no
        target_server = await start()
        jump_port, closed_port, target_port = (s.sockets[0].getsockname()[1] for s in (jump_server, closed_server, target_server))
        login = {"ansible_user": "tsq", "ansible_ssh_private_key_file": str(key_file), "tsq_ssh_options": {"known_hosts": None}}
        jump = create_transport("ssh", Component("bastion", {"ansible_host": "127.0.0.1", "ansible_port": jump_port, **login}))
        refusing = create_transport("ssh", Component("closed", {"ansible_host": "127.0.0.1", "ansible_port": closed_port, **login}))
        target_comp = Component("dut", {"ansible_host": "127.0.0.1", "ansible_port": target_port, "tsq_ssh_jump": "bastion", **login})
        target = create_transport("ssh", target_comp, str(tmp_path / "remote"))
        target.jump = jump
        try:
            result = await target.run("echo through")
            assert (result.exit_status, result.output) == (0, "through\n"), result
            assert jump._conn is not None and not jump._conn.is_closed()     # the tunnel's own connection
            (tmp_path / "local").mkdir()
            (tmp_path / "local" / "app.yml").write_text("x: 1")
            await target.put(tmp_path / "local", str(tmp_path / "remote" / "dut" / "input"))
            size = await target.get(str(tmp_path / "remote" / "dut" / "input"), tmp_path / "back")
            assert size == 4 and (tmp_path / "back" / "app.yml").read_text() == "x: 1"

            blocked = create_transport("ssh", target_comp, str(tmp_path / "remote"))
            blocked.jump = refusing
            refused = await blocked.shell("true")
            assert "through closed (127.0.0.1)" in refused.error and "TCP forwarding" in refused.error, refused.error
            down = create_transport("ssh", target_comp, str(tmp_path / "remote"))
            down.jump = create_transport("ssh", Component("gone", {"ansible_host": "127.0.0.1", "ansible_port": 1, **login}))
            unreached = await down.shell("true")
            assert "through gone (127.0.0.1): ssh to 127.0.0.1: connection refused" in unreached.error, unreached.error
            for t in (blocked, down, down.jump):
                await t.close()
        finally:
            for t in (target, jump, refusing):
                await t.close()
            for s in (jump_server, closed_server, target_server):
                s.close()
    asyncio.run(main())


def test_ssh_connection_diagnosis(tmp_path, ssh_server):
    """The connection test (ssh.diagnose): every step of each hop passes on a good path; a jump host refusing
    tunnels, a wrong key or an unwritable remote root stops at that step, with the usual fixes."""
    asyncssh = pytest.importorskip("asyncssh")
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport
    from testsuit.sequencer.transports.ssh import diagnose
    start, key_file = ssh_server
    other_key = tmp_path / "other_key"
    asyncssh.generate_private_key("ssh-ed25519").write_private_key(str(other_key))

    async def main():
        jump_server, closed_server, target_server = await start(forwarding=True), await start(), await start()
        ports = [s.sockets[0].getsockname()[1] for s in (jump_server, closed_server, target_server)]
        login = {"ansible_host": "127.0.0.1", "ansible_user": "tsq", "ansible_ssh_private_key_file": str(key_file),
                 "tsq_ssh_options": {"known_hosts": None}}

        def hop(name, port, root=str(tmp_path / "r"), **extra):
            return create_transport("ssh", Component(name, {**login, "ansible_port": port, **extra}), root)
        try:
            good = await diagnose([hop("bastion", ports[0]), hop("dut", ports[2])])
            # the host keys pinned: the commands by hand check them as the sequencer does (a known_hosts of their own)
            public = (await asyncssh.get_server_host_key("127.0.0.1", ports[0])).export_public_key().decode().strip()
            pinned = await diagnose([hop("bastion", ports[0], tsq_ssh_host_key=public, tsq_ssh_options={}),
                                     hop("dut", ports[2], tsq_ssh_host_key=public, tsq_ssh_options={})])
            assert all(s["ok"] for s in pinned) and "UserKnownHostsFile=/tmp/tsq_known_hosts" in pinned[-1]["command"]
            if shutil.which("ssh") and shutil.which("sftp"):     # each step's command does the same by hand
                key_file.chmod(0o600)                            # as OpenSSH requires
                for step in good + pinned:
                    if step["step"] == "address":                # names the inventory file: not run
                        continue
                    command = step["command"]
                    proc = await asyncio.create_subprocess_shell(command, stdout=asyncio.subprocess.PIPE,
                                                                 stderr=asyncio.subprocess.STDOUT)
                    out = (await asyncio.wait_for(proc.communicate(), 20))[0].decode()
                    assert proc.returncode == 0, (step["step"], command, out)
            refused = await diagnose([hop("closed", ports[1]), hop("dut", ports[2])])
            with socket.socket() as free:
                free.bind(("127.0.0.1", 0))
                nothing = free.getsockname()[1]
            unreachable = await diagnose([hop("bastion", ports[0]), hop("dut", nothing)])
            other_host_key = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode().strip()
            wrong_host_key = await diagnose([hop("dut", ports[2], tsq_ssh_host_key=other_host_key, tsq_ssh_options={})])
            wrong_key = await diagnose([hop("bastion", ports[0]), hop("dut", ports[2], ansible_ssh_private_key_file=str(other_key))])
            (tmp_path / "file").write_text("")
            no_root = await diagnose([hop("dut", ports[2], root=str(tmp_path / "file" / "sub"))])
        finally:
            for s in (jump_server, closed_server, target_server):
                s.close()
        return good, refused, wrong_key, no_root, unreachable, wrong_host_key
    good, refused, wrong_key, no_root, unreachable, wrong_host_key = asyncio.run(main())
    last = unreachable[-1]
    assert "bastion itself cannot reach 127.0.0.1" in last["detail"] and "Start sshd" in last["fixes"][0], last
    last = wrong_host_key[-1]
    assert last["step"] == "host key" and "is not the one pinned" in last["detail"] and "ed25519 SHA256:" in last["detail"], last
    assert "ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub" in last["fixes"][0]
    assert last["copy"][1]["text"].startswith("tsq_ssh_host_key: ssh-ed25519 AAAA"), last["copy"]
    assert [(s["host"], s["step"], s["ok"]) for s in good] == [
        ("bastion", "address", True), ("bastion", "key file", True), ("bastion", "reach", True),
        ("bastion", "host key", True), ("bastion", "login", True),
        ("dut", "address", True), ("dut", "key file", True), ("dut", "reach", True), ("dut", "host key", True),
        ("dut", "login", True), ("dut", "shell", True), ("dut", "remote root", True), ("dut", "sftp", True)], good
    reach = [s for s in good if s["step"] == "reach"]
    assert "opened a tunnel" in reach[1]["detail"] and "SSH-2.0-" in reach[1]["detail"] and all(not s["fixes"] for s in good)
    assert reach[0]["command"].startswith("nc -zv 127.0.0.1 ") and " -W 127.0.0.1:" in reach[1]["command"]
    assert "ssh-ed25519 SHA256:" in good[1]["detail"] and "ansible_port, from" in good[0]["detail"]
    assert all(s["command"] for s in good + refused + wrong_key + no_root)
    last = refused[-1]
    assert (last["host"], last["step"], last["ok"]) == ("dut", "reach", False), refused
    # a server refusing tunnels yet reaching the target itself (checked from there): its sshd is the cause
    assert "closed itself reaches 127.0.0.1" in last["detail"] and "AllowTcpForwarding yes" in last["fixes"][0], last
    assert "Host key verification failed" in last["fixes"][-1]
    last = wrong_key[-1]
    assert (last["host"], last["step"], last["ok"]) == ("dut", "login", False), wrong_key
    assert "Authorize the sequencer's key for tsq" in last["fixes"][0], last
    public = asyncssh.read_private_key(str(other_key)).export_public_key().decode().strip()
    install = next(c["text"] for c in last["copy"] if c["label"].startswith("install"))
    assert [c["text"] for c in last["copy"]][0] == public and "authorized_keys" in install and "ProxyCommand=" in install
    last = no_root[-1]
    assert (last["step"], last["ok"]) == ("remote root", False) and "tsq_remote_root" in last["fixes"][1], no_root


def test_ssh_scp_fallback(tmp_path, ssh_server):
    """A host without an SFTP server (Dropbear without one): deploy and collect go with scp (tsq_file_transfer: auto),
    with the collect's progress; the connection test says so; tsq_file_transfer: sftp refuses the fallback."""
    if not shutil.which("scp"):
        pytest.skip("the scp command plays the server side (scp -t, scp -f)")
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport
    from testsuit.sequencer.transports.ssh import diagnose
    start, key_file = ssh_server

    async def main():
        server = await start(sftp=False)
        port = server.sockets[0].getsockname()[1]
        login = {"ansible_host": "127.0.0.1", "ansible_port": port, "ansible_user": "tsq",
                 "ansible_ssh_private_key_file": str(key_file), "tsq_ssh_options": {"known_hosts": None}}
        transport = create_transport("ssh", Component("dut", login), str(tmp_path / "remote"))
        strict = create_transport("ssh", Component("dut", {**login, "tsq_file_transfer": "sftp"}), str(tmp_path / "remote"))
        try:
            (tmp_path / "local" / "sub").mkdir(parents=True)
            (tmp_path / "local" / "sub" / "a.txt").write_text("AAAA")
            (tmp_path / "local" / ".hidden").write_text("H")
            await transport.put(tmp_path / "local", str(tmp_path / "remote" / "dut" / "input"))
            assert (tmp_path / "remote" / "dut" / "input" / "sub" / "a.txt").read_text() == "AAAA"
            assert await transport.use_scp()
            # the remote folder there before the copy (a host where it could not be removed first): scp must not
            # put the local folder inside it (input/input/myfile.txt), only what it holds
            (tmp_path / "data" / "input").mkdir(parents=True)
            (tmp_path / "data" / "input" / "myfile.txt").write_text("M")
            shell = transport.shell
            transport.shell = lambda command, **kw: shell("true" if command.startswith("rmdir ") else command, **kw)
            for _ in range(2):
                await transport.put(tmp_path / "data" / "input", str(tmp_path / "remote" / "dut" / "input"))
            transport.shell = shell
            assert sorted(p.name for p in (tmp_path / "remote" / "dut" / "input").iterdir()) == ["myfile.txt"]
            await transport.put(tmp_path / "local", str(tmp_path / "remote" / "dut" / "input"))
            seen = []
            size = await transport.get(str(tmp_path / "remote" / "dut" / "input"), tmp_path / "back",
                                       lambda done, total: seen.append((done, total)))
            missing = await transport.get(str(tmp_path / "remote" / "nothing"), tmp_path / "none")
            steps = await diagnose([transport])
            with pytest.raises(Exception):
                await strict.get(str(tmp_path / "remote" / "dut" / "input"), tmp_path / "strict")
            strict_steps = await diagnose([strict])
        finally:
            for t in (transport, strict):
                await t.close()
            server.close()
        return size, seen, missing, steps, strict_steps
    size, seen, missing, steps, strict_steps = asyncio.run(main())
    assert size == 5 and (tmp_path / "back" / "sub" / "a.txt").read_text() == "AAAA"
    assert (tmp_path / "back" / ".hidden").read_text() == "H" and missing == 0
    assert seen[0] == (0, 5) and seen[-1] == (5, 5), seen
    assert steps[-1]["step"] == "sftp" and steps[-1]["ok"] and "use scp" in steps[-1]["detail"], steps[-1]
    assert " || " in steps[-1]["command"] and "command -v scp" in steps[-1]["command"]
    assert not strict_steps[-1]["ok"] and "tsq_file_transfer: auto" in strict_steps[-1]["fixes"][-1]


def test_ssh_jump_in_the_inventory(tmp_path):
    """tsq_ssh_jump names another host: on a stage group it applies to all but the jump host itself; an unknown host
    or a loop stops the inventory; the Lab view gives the ssh -J and scp -J commands to log in and collect by hand,
    draws the link, and the sequencer tunnels the component's transport in its jump host's."""
    from testsuit.sequencer.inventory import ssh_by_hand, ssh_jumps
    from testsuit.sequencer.util import SequencerError
    path = tmp_path / "inv.yml"

    def inventory(hosts, **group_vars):
        path.write_text(yaml.safe_dump({"all": {
            "hosts": {"bastion": {"ansible_host": "gw.lab.example", "ansible_user": "ops", "ansible_port": 2200}},
            "children": {"st": {"vars": {"tsq_stage_type": "t", "ansible_user": "tsq", **group_vars}, "hosts": hosts}}}}))
        return load_inventory(path)

    inv = inventory({"server": {"ansible_host": "10.0.0.1", "tsq_ssh_jump": "bastion"},
                     "dut": {"ansible_host": "192.168.7.2", "tsq_remote_root": "/opt/run"}}, tsq_ssh_jump="server")
    assert [inv.components[c].ssh_jump for c in ("bastion", "server", "dut")] == ["", "bastion", "server"]
    assert ssh_jumps(inv.components, "dut") == ["bastion", "server"]
    assert ssh_by_hand(inv.components, "dut") == {
        "jumps": ["bastion", "server"],
        "login": "ssh -J ops@gw.lab.example:2200,tsq@10.0.0.1 tsq@192.168.7.2",
        "collect": "scp -r -J ops@gw.lab.example:2200,tsq@10.0.0.1 'tsq@192.168.7.2:/opt/run/<slot>/output' ."}
    assert ssh_by_hand(inv.components, "bastion")["login"] == "ssh -p 2200 ops@gw.lab.example"
    for hosts, why in (({"dut": {"tsq_ssh_jump": "nowhere"}}, "'nowhere' is not a host"),
                       ({"a": {"tsq_ssh_jump": "b"}, "b": {"tsq_ssh_jump": "a"}}, "a loop (a -> b -> a)"),
                       ({"dut": {"tsq_ssh_jump": ["bastion"]}}, "the inventory name of one host")):
        with pytest.raises(SequencerError, match=re.escape(why)):
            inventory(hosts)


def test_ssh_jump_lab_view_and_transport(tmp_path, no_git):
    """With a bench, a component given tsq_ssh_jump: its transport goes through its jump host's, the Lab view
    draws the link with the ssh command, and /lab gives the commands by hand."""
    from testsuit.sequencer.labview import lab_view
    bench = Bench(tmp_path, stages=1)
    inv = yaml.safe_load(bench.config.inventory_file.read_text())
    stage = next(iter(inv["all"]["children"].values()))
    first, other = "seq_host", next(iter(stage["hosts"]))
    inv["all"]["hosts"][first]["tsq_transport"] = "ssh"
    inv["all"]["hosts"]["loc"] = {"tsq_transport": "local", "tsq_role": "sequencer", "tsq_lock": "none"}
    stage["hosts"][other] = {**(stage["hosts"][other] or {}), "tsq_ssh_jump": first, "tsq_transport": "ssh"}
    bench.config.inventory_file.write_text(yaml.safe_dump(inv))
    seq = Sequencer(bench.config)
    transport = seq.transport_for(other)
    assert transport.jump is seq.transport_for(first)
    links = [link for link in lab_view(seq)["links"] if link["label"] == "ssh"]
    assert [(link["source"], link["target"], link["kind"]) for link in links] == [(first, other, "probe")]
    described = seq.lab.describe()["components"]
    assert described[other]["ssh"]["jumps"] == [first]
    from testsuit.sequencer.util import SequencerError
    with pytest.raises(SequencerError, match="not reached with the ssh transport"):
        asyncio.run(seq.check_connection("loc"))
    assert links[0]["details"][0]["commands"][0][0]["text"] == described[other]["ssh"]["login"]


def test_ssh_host_key_pinned(tmp_path, ssh_server):
    """tsq_ssh_host_key: the declared key or fingerprint is trusted without any known_hosts file, another key is
    refused, and a host without one keeps checking known_hosts."""
    asyncssh = pytest.importorskip("asyncssh")
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport
    start, key_file = ssh_server
    other = asyncssh.generate_private_key("ssh-ed25519").export_public_key().decode().strip()

    async def main():
        server = await start()
        port = server.sockets[0].getsockname()[1]
        conn_key = await asyncssh.get_server_host_key("127.0.0.1", port)      # what the server presents
        public = conn_key.export_public_key().decode().strip()
        fingerprint = conn_key.get_fingerprint("sha256")
        base = {"ansible_host": "127.0.0.1", "ansible_port": port, "ansible_user": "tsq",
                "ansible_ssh_private_key_file": str(key_file)}
        outcome = {}
        (tmp_path / "host_key.pub").write_text(f"Public key portion is:\n{public} root@box\nFingerprint: {fingerprint}\n")
        (tmp_path / "private").write_text(asyncssh.generate_private_key("ssh-ed25519").export_private_key().decode())
        try:
            for name, extra in (("key", {"tsq_ssh_host_key": public}),
                                ("file", {"tsq_ssh_host_key": f"file:{tmp_path / 'host_key.pub'}"}),
                                ("private file", {"tsq_ssh_host_key": f"file:{tmp_path / 'private'}"}),
                                ("fingerprint", {"tsq_ssh_host_key": fingerprint}),
                                ("list", {"tsq_ssh_host_key": [other, public + " root@box"]}),
                                ("wrong", {"tsq_ssh_host_key": other}),
                                ("wrong over options", {"tsq_ssh_host_key": other, "tsq_ssh_options": {"known_hosts": None}}),
                                ("unpinned", {"tsq_ssh_options": {"known_hosts": str(tmp_path / "empty_known_hosts")}})):
                (tmp_path / "empty_known_hosts").write_text("")
                transport = create_transport("ssh", Component("box", {**base, **extra}), str(tmp_path / "r"))
                result = await transport.shell("echo pinned")
                outcome[name] = result.output.strip() if result.completed else result.error
                await transport.close()
        finally:
            server.close()
        return outcome
    outcome = asyncio.run(main())
    assert outcome["key"] == outcome["fingerprint"] == outcome["list"] == outcome["file"] == "pinned", outcome
    assert "holds a private key" in outcome["private file"], outcome
    for name in ("wrong", "wrong over options"):
        assert "not the one declared in tsq_ssh_host_key" in outcome[name], outcome
    assert "declare it in tsq_ssh_host_key" in outcome["unpinned"], outcome


@pytest.mark.parametrize("value, problem", [
    ("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ1w", None),
    (["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ1w root@box", "SHA256:" + "a" * 43], None),
    ("box.lab ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJ1w", "starts with a host name"),
    ("SHA256:short", "not a SHA256 fingerprint"),
    ("hello", "neither a public key"),
    ("/run/secrets/rsa_host_key", "is a file path"),
    ("file:relative.pub", "absolute path"),
    ("file:/nonexistent/key.pub", "cannot read it"),
    ("ssh-ed25519 not*base64", "not base64"),
])
def test_ssh_host_key_checked_at_load(tmp_path, value, problem):
    """A malformed tsq_ssh_host_key stops the inventory from loading, with what is wrong."""
    import yaml
    from testsuit.sequencer.inventory import load_inventory
    from testsuit.sequencer.util import SequencerError
    inventory = tmp_path / "lab.yml"
    inventory.write_text(yaml.safe_dump({"all": {"hosts": {"box": {"ansible_host": "10.0.0.1",
                                                                     "tsq_ssh_host_key": value}}}}))
    if problem is None:
        assert load_inventory(inventory).components["box"].vars["tsq_ssh_host_key"] == value
    else:
        with pytest.raises(SequencerError, match=problem):
            load_inventory(inventory)


def test_tsq_shell(tmp_path, ssh_server):
    """tsq_shell: steps (pid file) and short checks run under the shell named, not /bin/sh."""
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport
    from testsuit.sequencer.util import SequencerError
    start, key_file = ssh_server
    probe = 'echo "[${BASH_VERSION:+bash}]"'

    async def main():
        server = await start()
        port = server.sockets[0].getsockname()[1]
        ssh = {"ansible_host": "127.0.0.1", "ansible_port": port, "ansible_user": "tsq",
               "ansible_ssh_private_key_file": str(key_file), "tsq_ssh_options": {"known_hosts": None}}
        seen = {}
        try:
            for kind, base in (("local", {"ansible_host": "localhost"}), ("ssh", ssh)):
                for shell in ("", "bash", "/bin/bash -l"):
                    transport = create_transport(kind, Component("box", {**base, "tsq_shell": shell}), str(tmp_path / "r"))
                    step = await transport.run(probe, pidfile=f"{tmp_path}/r/.tsq/r1/box/{kind}{len(shell)}.pid")
                    check = await transport.shell(probe)
                    seen[(kind, shell)] = (step.output.strip(), check.output.strip())
                    await transport.close()
        finally:
            server.close()
        return seen
    seen = asyncio.run(main())
    for kind in ("local", "ssh"):
        assert seen[(kind, "")][0] == "[]"                                  # /bin/sh by default for steps
        assert seen[(kind, "bash")] == seen[(kind, "/bin/bash -l")] == ("[bash]", "[bash]")
    with pytest.raises(SequencerError, match="is not a shell"):
        create_transport("local", Component("box", {"ansible_host": "localhost", "tsq_shell": "bash; rm -rf /"}))


def test_strict_commands(tmp_path, ssh_server):
    """A user's command stops at its first failing line, locally and over ssh, under sh and tsq_shell; the
    lines share one shell (cd, export)."""
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport, strict
    start, key_file = ssh_server
    script = strict('cd /\nexport X=kept\necho "$PWD $X"\nfalse\necho after')

    async def main():
        server = await start()
        port = server.sockets[0].getsockname()[1]
        ssh = {"ansible_host": "127.0.0.1", "ansible_port": port, "ansible_user": "tsq",
               "ansible_ssh_private_key_file": str(key_file), "tsq_ssh_options": {"known_hosts": None}}
        seen = {}
        try:
            for kind, base in (("local", {"ansible_host": "localhost"}), ("ssh", ssh)):
                for shell in ("", "bash"):
                    transport = create_transport(kind, Component("box", {**base, "tsq_shell": shell}), str(tmp_path / "r"))
                    step = await transport.run(script, env={"Y": "1"},
                                               pidfile=f"{tmp_path}/r/.tsq/r1/box/{kind}{len(shell)}.pid")
                    check = await transport.shell(script)
                    seen[(kind, shell)] = [(r.exit_status, r.output) for r in (step, check)]
                    await transport.close()
        finally:
            server.close()
        return seen
    for results in asyncio.run(main()).values():
        for exit_status, output in results:
            assert exit_status == 1 and "/ kept" in output and "after" not in output


def test_dead_local_run_recovered(tmp_path, no_git):
    """A tsq run --local that died: the daemon cancels its queued run and releases its locks."""
    from testsuit.sequencer import sequencer as sequencer_module
    bench = Bench(tmp_path, stages=1)
    local = Sequencer(bench.config, local=True)
    run = local.submit(bench.build())
    dead = f"{socket.gethostname()}:999999999"
    assert not sequencer_module.owner_alive(dead) and sequencer_module.owner_alive("elsewhere:1")
    local.store.update_run(run["id"], owner=dead)
    local.store.try_lock(run["id"], [("stage", "bench_1", "exclusive")])

    async def main():
        daemon = Sequencer(bench.config)
        assert daemon.schedule() == []                   # the daemon never runs a local run
        await daemon.recover()
        result = daemon.store.get_run(run["id"])
        locks = daemon.store.locks()
        await daemon.close()
        return result, locks
    result, locks = asyncio.run(main())
    assert result["state"] == "cancelled" and locks == []



def test_same_role_and_tags(bench):
    """Several components of a stage can have the same role, each slot getting its own; a slot binds a component
    whose role is its role or extends it, the only one with the specific role going to the slot needing it; tags
    (the id being one) route a slot or a stage slot to given components or stages."""
    from types import SimpleNamespace

    from testsuit.sequencer.intake import check_against_lab
    from testsuit.sequencer.lab import load_lab
    from testsuit.sequencer.model import Phase, needs_from_setup
    from testsuit.sequencer.scheduler import Availability, find_binding

    lab_folder = Path(bench.config.lab.folder)
    roles = copy.deepcopy(LAB_ROLES)
    roles["roles"]["fast_dut"] = {"extends": "dut"}
    write(lab_folder / "roles" / "bench.yml", yaml.safe_dump(roles))
    components = copy.deepcopy(LAB_COMPONENTS)
    components["component_classes"]["counter_host"]["roles"] = ["dut", "fast_dut"]
    write(lab_folder / "classes" / "bench.yml", yaml.safe_dump(components))
    inventory = yaml.safe_load(bench.config.inventory_file.read_text())
    stage_1, stage_2 = inventory["all"]["children"]["bench_1"], inventory["all"]["children"]["bench_2"]
    # the fast one first: the slot of role dut, listed first, must still leave it to the fast_dut slot
    stage_1["hosts"] = {"counter_0": {"tsq_extends": "counter_host", "tsq_role": "fast_dut"},
                        "counter_1": {"tsq_extends": "counter_host", "tsq_role": "dut"},
                        "counter_1c": {"tsq_extends": "counter_host", "tsq_role": "dut", "tsq_tags": ["calibrated"]}}
    stage_2["hosts"]["counter_2"]["tsq_role"] = "dut"
    stage_2["vars"]["tsq_tags"] = ["rev_b"]
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    lab = load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    assert lab.inventory.components["counter_1c"].tags == ["counter_1c", "calibrated"]
    assert lab.inventory.stages["bench_2"].tags == ["bench_2", "rev_b"]
    assert lab.lab_keys(stage=lab.inventory.stages["bench_1"])["stage"]["roles"]["dut"]["id"] == "counter_1"

    def bind(slots: dict, stage_slot: dict | None = None):
        setup = copy.deepcopy(SETUP)
        config = setup["configurations"]["bench"]
        config["stage_slots"]["bench"] = {"type": "counter_bench", **(stage_slot or {})}
        config["slots"] = {k: {"slot_class": "dut_app", "configuration": "standard", "stage_slot": "bench", **v}
                           for k, v in slots.items()}
        needs = needs_from_setup(setup, "bench")
        binding, why = find_binding(lab, needs, [Phase(id="p", stage_slots=["bench"])], Availability(), "run")
        return (binding.stage_slots["bench"], binding.slots) if binding else why, \
            check_against_lab(SimpleNamespace(needs=needs), lab)

    # two slots of role dut and one of fast_dut: bench_2 has one component only
    assert bind({"a": {"role": "dut"}, "b": {"role": "dut"}, "f": {"role": "fast_dut"}}) == (
        ("bench_1", {"a": "counter_1", "b": "counter_1c", "f": "counter_0"}), [])
    # a dut slot takes a fast_dut when it is the one left (plain duts first)
    assert bind({"a": {"role": "dut"}, "b": {"role": "dut"}, "c": {"role": "dut"}})[0] == (
        "bench_1", {"a": "counter_1", "b": "counter_1c", "c": "counter_0"})
    result, problems = bind({"a": {"role": "dut"}, "b": {"role": "dut"}, "c": {"role": "dut"}, "d": {"role": "dut"}})
    assert result == ["bench_1 has too few components for the slots of role(s) dut", "bench_2 has too few "
                      "components for the slots of role(s) dut"]
    assert problems == ["stage slot 'bench': no 'counter_bench' stage has a distinct component for each of its "
                        "slots (a, b, c, d)"]
    # the slot with a single possible component first: the calibrated one goes to the slot asking for it
    comps = lab.inventory.components
    slots = [SimpleNamespace(id="a", role="dut", tags=[]), SimpleNamespace(id="b", role="dut", tags=["calibrated"])]
    assigned = lab.assign(slots, [comps["counter_1c"], comps["counter_0"]])
    assert {k: c.id for k, c in assigned.items()} == {"a": "counter_0", "b": "counter_1c"}
    # tags: on the slot (the id is one), on the stage slot
    assert bind({"a": {"role": "dut", "tags": ["calibrated"]}})[0] == ("bench_1", {"a": "counter_1c"})
    assert bind({"a": {"role": "dut", "tags": ["counter_2"]}})[0] == ("bench_2", {"a": "counter_2"})
    assert bind({"a": {"role": "dut"}}, {"tags": ["rev_b"]})[0] == ("bench_2", {"a": "counter_2"})
    result, problems = bind({"a": {"role": "dut", "tags": ["calibrated"]}}, {"tags": ["rev_b"]})
    assert result == ["bench_1 is not tagged rev_b", "bench_2 has no 'dut' tagged calibrated"]
    assert problems == ["slot 'a': no component with role 'dut' tagged calibrated in the 'counter_bench' stages "
                        "(bench_2)"]
    assert bind({"a": {"role": "dut"}}, {"tags": ["rev_c"]})[1] == [
        "stage slot 'bench': no 'counter_bench' stage tagged rev_c"]


class _Api:
    """A small REST API on a free local port: GET /status, POST /jobs (echoes its JSON, 201), POST /upload (any
    bytes, answers their size, 201), GET /fail (500). It records the requests it got."""

    def __init__(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        api = self
        self.requests: list[tuple[str, str, dict, str]] = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, code: int, body: dict):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                api.requests.append(("GET", self.path, dict(self.headers), ""))
                if self.path.startswith("/status"):
                    self.answer(200, {"state": api.state, "version": "1.2"})
                else:
                    self.answer(500, {"error": "boom"})

            def do_POST(self):
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if self.path.startswith("/upload"):          # any bytes: kept as they came
                    api.requests.append(("POST", self.path, dict(self.headers), data))
                    self.answer(201, {"size": len(data)})
                    return
                body = data.decode()
                api.requests.append(("POST", self.path, dict(self.headers), body))
                self.answer(201, {"job": 7, **json.loads(body or "{}")})

        self.state = "ready"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()


@pytest.fixture
def api():
    server = _Api()
    yield server
    server.close()


def test_http_steps(bench, api):
    """An http step or command calls a REST API: method, headers, JSON body and query, the answer checked (status,
    regex, a JSON subset) and saved with the results; secret headers stay out of the logs; a wait_for http polls."""
    pipeline = python_bench(bench, [
        {"id": "post", "slot": "analysis", "needs": ["deploy"], "http": {
            "url": f"{api.url}/jobs", "method": "POST", "params": {"run": "{{ run.id }}"},
            "headers": {"Authorization": "Bearer s3cret"}, "json": {"min": "{{ min_count }}"},
            "expect": {"status": [201], "json": {"min": "3"}}, "save": "job.json"}},
        {"id": "job", "slot": "analysis", "needs": ["post"], "http": {
            "url": f"{api.url}/jobs", "method": "POST", "json": {"min": 4}, "extract": ".job",
            "expect": {"regex": "^7$"}, "save": "job2.json"}},
        {"id": "ready", "needs": ["post"], "wait_for": {"http": {"url": f"{api.url}/status",
                                                                 "expect": {"json": {"state": "ready"}}}}},
        {"id": "get", "needs": ["ready"], "http": f"{api.url}/status"},
        {"id": "wrong", "needs": ["get"], "continue_on_error": True,
         "http": {"url": f"{api.url}/status", "expect": {"regex": "busy"}}},
        {"id": "boom", "needs": ["get"], "continue_on_error": True, "http": f"{api.url}/fail"},
        {"id": "down", "needs": ["get"], "continue_on_error": True, "http": {"url": "http://127.0.0.1:9/x",
                                                                            "timeout": "2s"}}])
    run = run_one(bench, bench.build("http", pipeline=pipeline))
    record = yaml.safe_load(read_member(run, "run.yml"))
    states = {s["id"]: s["state"] for s in record["steps"] if s["phase"] == "exploit"}
    assert states == {"deploy": "succeeded", "collect": "succeeded", "post": "succeeded", "job": "succeeded",
                      "ready": "succeeded", "get": "succeeded",
                      "wrong": "failed", "boom": "failed", "down": "error"}
    method, path, headers, body = api.requests[0]
    assert (method, path, headers["Authorization"], body) == ("POST", f"/jobs?run={run['id']}", "Bearer s3cret",
                                                              '{"min": 3}')
    assert yaml.safe_load(read_member(run, "data/analysis/http/job.json")) == {"job": 7, "min": 3}
    log = read_member(run, "logs/exploit/post[analysis].log")
    assert "POST " in log and "Authorization: ***" in log and "s3cret" not in log
    assert "status 500" in read_member(run, "logs/exploit/boom.log")
    assert yaml.safe_load(read_member(run, "data/analysis/http/job2.json")) == {"job": 7, "min": 4}   # the whole answer
    assert "extract .job\n7\n" in read_member(run, "logs/exploit/job[analysis].log").replace("\r", "")


def test_http_checked():
    """An http request is checked when the pipeline or the lab loads: former keys, unknown ones, json and body."""
    from testsuit.sequencer.httpcall import Answer, judge, normalize, parse_curl
    from testsuit.sequencer.util import SequencerError, render
    for spec, message in ((7, "takes a URL or a mapping"), ({"method": "GET"}, "needs a 'url'"),
                          ({"url": "x", "status": 200}, r"'http' status is now 'expect: \{status\}'"),
                          ({"url": "x", "data": 1}, "unknown 'http' key"),
                          ({"url": "x", "json": {}, "body": ""}, "one of 'json', 'body' or 'body_file', not json and body"),
                          ({"url": "x", "body": "", "body_file": "f"}, "not body and body_file"),
                          ({"url": "x", "body_file": ""}, "'http.body_file' takes the path"),
                          ({"url": "x", "body_file": ["f"]}, r'takes the path of the file to send, not a list \["f"\]'),
                          ({"url": "x", "body_file": None}, "not an empty value"),
                          (render({"url": "x", "body_file": "{{ params.f }}"}, {"params": {}}, "x"),
                           r"not an undefined key \(f is not defined\)"),
                          ({"url": "x", "method": "FETCH"}, "not one of"),
                          ({"url": "x", "expect": {"code": 1}}, "unknown 'http.expect' key")):
        with pytest.raises(SequencerError, match=message):
            normalize(spec, "here")
    assert parse_curl('{"a": 1}\n__tsq_http_status__ 200', 0) == Answer(200, '{"a": 1}')
    assert parse_curl("curl: (7) refused\n__tsq_http_status__ 000", 7).status is None
    assert judge({}, Answer(404, "")) == (False, "status 404")
    assert judge({"expect": {"status": 404}}, Answer(404, ""))[0]
    assert judge({"expect": {"json": {"a": [1, 2]}}}, Answer(200, '{"a": [1, 2], "b": 0}'))[0]
    assert not judge({"expect": {"json": {"a": 1}}}, Answer(200, "<html>"))[0]


def test_http_body_file(tmp_path, api):
    """'body_file' sends a file's bytes as they are (curl --data-binary @file): read on the sequencer host, a
    relative path in the run folder; through a component, curl reads it there."""
    from testsuit.sequencer.httpcall import curl_command, describe, normalize, send
    data = bytes(range(256)) * 3
    write_bytes = (tmp_path / "in" / "payload.bin")
    write_bytes.parent.mkdir()
    write_bytes.write_bytes(data)
    spec = normalize({"url": f"{api.url}/upload", "method": "POST", "body_file": "in/payload.bin"}, "here")
    assert normalize({"url": "x", "body_file": tmp_path / "f"}, "here")["body_file"] == str(tmp_path / "f")
    answer = send(spec, 5, tmp_path)                                   # relative: in the run folder
    assert answer.status == 201 and answer.body == '{"size": 768}'
    _, _, headers, sent = api.requests[-1]
    assert sent == data and headers["Content-Type"] == "application/octet-stream"
    typed = {**spec, "body_file": str(write_bytes), "headers": {"content-type": "image/png"}}
    assert send(typed, 5).status == 201 and api.requests[-1][2]["Content-Type"] == "image/png"   # absolute, header kept
    outside = send(spec, 5)                                            # no run folder: a relative path is refused
    assert outside.status is None and "only read in a run" in outside.error
    missing = send({**spec, "body_file": str(tmp_path / "nope.bin")}, 5)
    assert missing.status is None and "cannot read the body file" in missing.error and len(api.requests) == 2
    assert describe(spec).endswith("-H 'Content-Type: application/octet-stream' --data-binary @in/payload.bin")
    command = curl_command({**spec, "body_file": "/data/my file.bin"}, 5)
    assert "--data-binary '@/data/my file.bin'" in command and "Content-Type: application/octet-stream" in command
    import subprocess
    from testsuit.sequencer.httpcall import parse_curl
    for target, why in ((tmp_path / "nope.bin", "no such file"), (tmp_path / "in", "not a readable file")):
        done = subprocess.run(["sh", "-c", curl_command({**spec, "body_file": str(target)}, 5)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        failed = parse_curl(done.stdout, done.returncode)
        assert failed.status is None and failed.error == f"cannot read the body file '{target}' on this component: {why}"
    sent = subprocess.run(["sh", "-c", curl_command({**spec, "body_file": str(write_bytes)}, 5)],
                          stdout=subprocess.PIPE, text=True)
    assert parse_curl(sent.stdout, sent.returncode).status == 201 and api.requests[-1][3] == data


def test_http_upload_progress(tmp_path, api):
    """An upload tells its progress: from the sequencer host as the file is read and sent, through via from
    curl's progress meter; the answer is not mixed with the meter."""
    from testsuit.sequencer.httpcall import UploadMeter, parse_curl, request
    path = tmp_path / "big.bin"
    path.write_bytes(b"x" * (3 << 20))
    told = []

    async def main():
        return await request({"url": f"{api.url}/upload", "method": "POST", "body_file": str(path)}, None, 10,
                             None, lambda sent, total: told.append((sent, total)))
    answer = asyncio.run(main())
    assert answer.status == 201 and answer.body == '{"size": 3145728}' and len(api.requests[-1][3]) == 3 << 20
    assert told[0] == (0, 3 << 20) and told[-1] == (3 << 20, 3 << 20)

    seen = []
    meter = UploadMeter(lambda sent, total: seen.append((sent, total)))
    output = ("__tsq_upload_size__ 52428800\n  % Total    % Received % Xferd  Average Speed   Time    Time     Time  Current\n"
              "                                 Dload  Upload   Total   Spent    Left  Speed\n"
              "\r  0 50.0M    0     0    0     0      0      0 --:--:-- --:--:-- --:--:--     0"
              "\r 25 50.0M    0     0   25 12.5M      0  12.4M  0:00:04  0:00:01  0:00:03 12.4M"
              "\r100 50.0M  100    11  100 50.0M      5  12.4M  0:00:04  0:00:04 --:--:-- 12.4M"
              "\n__tsq_http_status__ 201\n__tsq_http_body__\n{\"ok\": 1}")
    for i in range(0, len(output), 7):                       # in pieces, as a transport gives it
        meter.feed(output[i:i + 7].encode())
    assert seen == [(0, 50 << 20), (0, 50 << 20), (int(12.5 * (1 << 20)), 50 << 20), (50 << 20, 50 << 20)]
    assert parse_curl(output, 0).body == '{"ok": 1}' and parse_curl(output, 0).status == 201
    refused = output.replace("__tsq_http_status__ 201", "curl: (7) Failed to connect\n__tsq_http_status__ 000")
    assert parse_curl(refused, 7).error == "curl: (7) Failed to connect"


def test_http_extract():
    """'extract' takes a part of the JSON answer with a jq expression; the expectations see that part."""
    from testsuit.sequencer.httpcall import Answer, apply_extract, extract, judge, normalize
    from testsuit.sequencer.util import SequencerError
    data = {"jobs": [{"id": 1, "state": "run"}, {"id": 2, "state": "idle"}], "a b": {"x": 3}}
    assert extract(data, ".jobs[0].state") == "run" and extract(data, ".jobs[-1].id") == 2
    assert extract(data, ".jobs[].state") == ["run", "idle"] and extract(data, ".") == data
    assert extract(data, '."a b".x') == 3 == extract(data, '.["a b"].x')
    assert extract(data, ".missing.x") is None and extract(data, ".jobs[9]") is None
    with pytest.raises(ValueError, match="cannot take"):
        extract(data, ".jobs.state")
    for bad in (".jobs[", ".a..b", ".jobs |", "map("):
        with pytest.raises(SequencerError, match="is not a jq expression"):
            normalize({"url": "x", "extract": bad}, "here")
    # any jq expression, over several lines: one value is that value, none null, several the list of them
    assert extract(data, '.jobs | map(select(.state == "run")) | length') == 1
    assert extract(data, ".jobs[]\n| select(.id > 1)\n| .state") == "idle"
    assert extract(data, ".jobs[] | .id") == [1, 2] and extract(data, ".jobs[] | select(.id > 5)") is None
    assert extract(data, "[.jobs[] | .id] | add") == 3 and extract(data, "length") == 2
    normalize({"url": "x", "extract": ".jobs[]\n| select(.id > 1)"}, "here")
    with pytest.raises(ValueError, match="Cannot index array"):
        extract(data, ".jobs | .state")
    normalize({"url": "x", "extract": "{{ component.vars.path }}"}, "here")       # rendered first
    body = '{"jobs": [{"id": 1, "state": "run"}]}'
    spec = {"extract": ".jobs[0].state", "expect": {"regex": "^run$", "json": "run"}}
    answer = apply_extract(spec, Answer(200, body))
    assert answer.body == "run" and answer.raw == body and judge(spec, answer) == (True, "status 200")
    assert apply_extract({"extract": ".jobs[0]"}, Answer(200, body)).body == '{"id": 1, "state": "run"}'
    wrong = apply_extract(spec, Answer(200, "<html>"))
    assert judge(spec, wrong) == (False, "cannot extract '.jobs[0].state': the answer is not JSON")
    assert judge(spec, apply_extract(spec, Answer(500, "<html>"))) == (False, "status 500")
    upper = apply_extract({"extract": ".jobs[0].state\n| ascii_upcase"}, Answer(200, body))
    assert upper.body == "RUN" and upper.raw == body
    failed = apply_extract({"extract": ".jobs\n| .state"}, Answer(200, body))
    assert failed.extract_error.startswith("cannot extract '.jobs | .state': Cannot index array")


def test_http_probe(tmp_path, no_git, api):
    """A status probe can be an HTTP request: its states match the answer, exit 0 when it is the expected one."""
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["status"] = {
        "probe": {"http": {"url": f"{api.url}/status", "expect": {"json": {"state": "ready"}}}},
        "states": {"idle": {"exit": 0}, "running": {"regex": "busy"}, "offline": {"regex": "odd"}}}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        states = []
        for state in ("ready", "busy", "odd"):
            api.state = state
            states.append(await seq.monitor.probe("counter_1"))
        report = seq.monitor.reports["counter_1"]
        await seq.close()
        return states, report
    states, report = asyncio.run(main())
    assert states == ["idle", "running", "offline"]
    assert report["kind"] == "http" and report["steps"][-1]["command"] == f"GET {api.url}/status"


def test_http_probe_extract(tmp_path, no_git, api):
    """A probe's states can match a part of the JSON answer ('extract')."""
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["status"] = {
        "probe": {"http": {"url": f"{api.url}/status", "extract": ".state"}},
        "states": {"idle": {"regex": "^ready$"}, "running": {"regex": "^busy$"}, "offline": {"regex": "^odd$"}}}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        states = []
        for state in ("ready", "busy", "odd"):
            api.state = state
            states.append(await seq.monitor.probe("counter_1"))
        report = seq.monitor.reports["counter_1"]
        await seq.close()
        return states, report
    states, report = asyncio.run(main())
    assert states == ["idle", "running", "offline"]            # the regexes see the state alone, not the JSON
    assert report["steps"][-1]["output"] == "odd"


def test_http_command_via(tmp_path, no_git, api):
    """A lab component's command can be an HTTP request, sent through another component with curl (via)."""
    bench = Bench(tmp_path, stages=1)
    inventory = yaml.safe_load((tmp_path / "lab" / "inventory.yml").read_text())
    (tmp_path / "upload.bin").write_bytes(b"\x00\xffbin\n")
    inventory["all"].setdefault("vars", {})["payload"] = str(tmp_path / "upload.bin")
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_commands"] = {"version": {
        "http": {"url": f"{api.url}/status", "headers": {"X-Api-Key": "k3y"}, "expect": {"json": {"version": "1.2"}},
                 "save": "version.json"}, "via": "seq_host"},
        "upload": {"http": {"url": f"{api.url}/upload", "method": "POST", "body_file": "{{ component.vars.payload }}",
                            "expect": {"json": {"size": 6}}, "timeout": "300s"}, "via": "seq_host",   # curl reads the file there
                   "timeout": "30s"}}                       # the request's own timeout wins
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][0]["steps"].append({"id": "version", "slot": "dut", "do": "version", "needs": ["ready"]})
    pipeline["phases"][0]["steps"].append({"id": "upload", "slot": "dut", "do": "upload", "needs": ["version"]})
    run = run_one(bench, bench.build("via_http", pipeline=pipeline))
    assert run["verdict"] == "succeeded", run["reason"]
    log = read_member(run, "logs/test_run/version[dut].log")
    assert "through seq_host" in log and "X-Api-Key: ***" in log and "k3y" not in log
    assert yaml.safe_load(read_member(run, "data/dut/http/version.json"))["version"] == "1.2"
    assert api.requests[-2][2]["X-Api-Key"] == "k3y"
    assert api.requests[-1][3] == b"\x00\xffbin\n" and api.requests[-1][2]["Content-Type"] == "application/octet-stream"
    upload_log = read_member(run, "logs/test_run/upload[dut].log")
    assert f"--data-binary @{tmp_path / 'upload.bin'}" in upload_log
    assert "sent 0 B of 6 B (0%)" in upload_log and "sent 6 B of 6 B (100%)" in upload_log     # curl's meter, read live
    upload = next(s for s in yaml.safe_load(read_member(run, "run.yml"))["steps"] if s["id"] == "upload")
    assert "progress" not in upload                                                        # only while it runs
    assert "(timeout 300 s)" in upload_log
    version = next(s for s in yaml.safe_load(read_member(run, "run.yml"))["steps"] if s["id"] == "version")
    assert version["lab_command"] == {"name": "version", "component": "counter_1", "source": "host counter_1"}


def test_http_manual_command(tmp_path, no_git, api):
    """In maintenance, an http command can be run by hand from the Lab page: its answer comes back."""
    bench = Bench(tmp_path, stages=1)
    inventory = yaml.safe_load((tmp_path / "lab" / "inventory.yml").read_text())
    inventory["all"].setdefault("vars", {})["api"] = api.url           # a lab default (all.vars)
    inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]["tsq_commands"] = {
        "version": {"http": {"url": "{{ component.vars.api }}/status", "expect": {"json": {"version": "1.2"}}}}}
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))

    async def main():
        seq = bench.sequencer()
        seq.set_flag("counter_1", "maintenance", True)
        info = await seq.manual_commands("counter_1")
        result = await seq.manual_command("counter_1", "version")
        await seq.close()
        return info, result
    info, result = asyncio.run(main())
    assert result["ok"] and result["exit"] == 200 and '"version": "1.2"' in result["output"]
    assert result["run"] == f"GET {api.url}/status"
    shown = next(c for c in info["commands"] if c["name"] == "version")["segments"]   # the Lab page shows it rendered
    assert "".join(s["text"] for s in shown) == f"GET {api.url}/status"
    assert {"text": api.url, "key": "component.vars.api"} in shown


def test_traced_command():
    """A traced command writes each line it runs before what it prints; untraced() gives back what it printed
    (what a step's expect stdout is matched against)."""
    import subprocess

    from testsuit.sequencer.transports import strict, traced, untraced
    script = strict(traced('echo "GREP READY"\nfor i in 1 2; do echo $i; done', before="cd /"))
    output = subprocess.run(["sh", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
    assert output.splitlines() == ['+tsq$ echo GREP READY', "GREP READY", "+tsq$ echo 1", "1", "+tsq$ echo 2", "2"]
    assert "+tsq$ cd /" not in output
    assert untraced(output) == "GREP READY\n1\n2\n"
    assert untraced("++tsq$ nested\nkept\n") == "kept\n"


def test_traced_comments():
    """The comment lines of a traced command show in its output where they are, as no-op commands; not in a
    here-document, a case, nor after a line that goes on (where a command cannot start)."""
    import subprocess

    from testsuit.sequencer.transports import strict, traced, untraced, with_comments
    command = ("# first\necho hi\nfor i in 1; do\n  # in a loop, it's fine\n  echo $i\ndone\ncat <<END\n# kept as text\nEND\n"
               "case a in\n  # in a case\n  a) echo A;;\nesac\necho a &&\n  # after a line that goes on\n  echo b")
    shown = with_comments(command)
    assert shown.startswith(": '# first'\n") and "  : '# in a loop, it'\"'\"'s fine'" in shown
    assert "\n# kept as text\n" in shown and "\n  # in a case\n" in shown and "\n  # after a line that goes on\n" in shown
    for shell in ("sh", "bash"):
        output = subprocess.run([shell, "-c", strict(traced(command))], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True).stdout
        assert "first" in output.splitlines()[0] and "in a loop" in output
        assert untraced(output) == "hi\n1\n# kept as text\nA\na\nb\n", (shell, output)


def test_manual_command_via_unreachable(tmp_path, no_git):
    """In maintenance, a command run through another component runs even when its own component does not answer:
    its keys use its remote root as configured, with no ssh lookup and no warning (its host may not even be an
    address). A command run on it still needs it."""
    bench = Bench(tmp_path, stages=1)
    inventory = yaml.safe_load((tmp_path / "lab" / "inventory.yml").read_text())
    counter = inventory["all"]["children"]["bench_1"]["hosts"]["counter_1"]
    counter.update(tsq_transport="ssh", ansible_host="device0.invalid", tsq_remote_root="~/device0",
                   tsq_commands={"build": {"run": "echo built for {{ component.host }} in {{ component.remote_root }}",
                                           "via": "sequencer"}})
    write(tmp_path / "lab" / "inventory.yml", yaml.safe_dump(inventory))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        seq.set_flag("counter_1", "maintenance", True)
        out = {"build": await seq.manual_command("counter_1", "build")}
        out["looked_up"] = "counter_1" in seq._root_lookups     # no ssh attempt to it for a command via another
        out["version"] = await seq.manual_command("counter_1", "version")
        await seq.close()
        return out
    out = asyncio.run(main())
    build = out["build"]
    assert build["ok"], build
    assert "built for device0.invalid in " in build["output"] and build["via"] == "seq_host"
    assert "warning" not in build, build
    assert not out["looked_up"]
    assert out["version"]["ok"] is False and "cannot reach device0.invalid" in out["version"]["error"]


def test_stage_bound_with_components_out_of_service(bench):
    """A component of a stage in maintenance, held, broken or offline does not keep the stage from a run, when
    the slots can be given to the others: it is left out (not locked, given to no slot)."""
    from testsuit.sequencer.lab import load_lab
    from testsuit.sequencer.model import Phase, needs_from_setup
    from testsuit.sequencer.scheduler import Availability, Binding, find_binding, stage_problem

    lab_folder = Path(bench.config.lab.folder)
    inventory = yaml.safe_load(bench.config.inventory_file.read_text())
    inventory["all"]["children"]["bench_1"]["hosts"] = {
        "counter_0": {"tsq_extends": "counter_host", "tsq_role": "dut"},
        "counter_1": {"tsq_extends": "counter_host", "tsq_role": "dut"}}
    write(bench.config.inventory_file, yaml.safe_dump(inventory))
    lab = load_lab(lab_folder, bench.config.inventory_file, require_tag=False)
    setup = copy.deepcopy(SETUP)
    config = setup["configurations"]["bench"]
    config["slots"] = {"a": {"slot_class": "dut_app", "configuration": "standard", "stage_slot": "bench", "role": "dut"}}
    needs = needs_from_setup(setup, "bench")
    phases = [Phase(id="p", stage_slots=["bench"])]

    def bind(avail):
        binding, why = find_binding(lab, needs, phases, avail, "run")
        return binding or why

    binding = bind(Availability(maintenance={("component", "counter_0")}))
    assert binding.stage_slots == {"bench": "bench_1"} and binding.slots == {"a": "counter_1"}
    assert binding.left_out == ["counter_0"]
    locks = {(k, r) for k, r, _ in binding.locks(lab)}
    assert ("component", "counter_1") in locks and ("component", "counter_0") not in locks
    assert Binding.from_dict(binding.as_dict()) == binding
    # broken or offline: the same
    assert bind(Availability(states={"counter_1": "broken"})).left_out == ["counter_1"]
    # both out of service: bench_1 cannot take the slot, bench_2 does
    avail = Availability(maintenance={("component", "counter_0")}, states={"counter_1": "offline"})
    assert "counter_0 in maintenance" in stage_problem(lab, needs, "bench", lab.inventory.stages["bench_1"], avail, "run")
    binding = bind(avail)
    assert binding.stage_slots == {"bench": "bench_2"} and binding.left_out == []
    # a stage in maintenance (or held) as a whole still cannot be bound
    assert "bench_1 in maintenance or held" in bind(Availability(maintenance={("stage", "bench_1"), ("stage", "bench_2")}))


def test_run_on_a_stage_with_a_component_in_maintenance(bench):
    """A run takes a stage one of whose components (not needed by its slots) is in maintenance: that one is left
    out, and stays free for its maintenance."""
    inventory = yaml.safe_load(bench.config.inventory_file.read_text())
    hosts = inventory["all"]["children"]["bench_1"]["hosts"]
    hosts["spare"] = {**hosts["counter_1"]}
    write(bench.config.inventory_file, yaml.safe_dump(inventory))

    async def main():
        seq = bench.sequencer()
        seq.set_flag("bench_2", "maintenance", True)
        seq.set_flag("spare", "maintenance", True)
        run = seq.submit(bench.build())
        [done] = await run_until_done(seq, [run["id"]])
        await seq.close()
        return done
    done = asyncio.run(main())
    assert done["verdict"] == "succeeded", done
    assert done["binding"]["stage_slots"]["bench"] == "bench_1" and done["binding"]["left_out"] == ["spare"]


def params_bench(tmp_path) -> "Bench":
    """The bench whose dut role offers 'say', with two parameters: 'word' (no default) and 'times' (2 in the class)."""
    bench = Bench(tmp_path, stages=1)
    roles = copy.deepcopy(LAB_ROLES)
    roles["roles"]["dut"]["commands"]["say"] = {"description": "Says a word.",
                                                "params": {"word": "What to say", "times": "How many times"}}
    write(tmp_path / "lab" / "roles" / "bench.yml", yaml.safe_dump(roles))
    classes = copy.deepcopy(LAB_COMPONENTS)
    classes["component_classes"]["counter_host"]["commands"]["say"] = {
        "run": "for i in $(seq {{ params.times }}); do echo said {{ params.word }}; done", "params": {"times": 2}}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(classes))
    return bench


def test_command_params(tmp_path, no_git):
    """The same lab command run twice with other parameters (with:, run-time keys allowed), its class's default
    for those a step does not give; an exploit step gives its criteria a key they read as params.*."""
    bench = params_bench(tmp_path)
    write(bench.dp / "testdef" / "said" / "criteria" / "count" / "count.mexploit.yml",
          COUNT_CRITERIA.replace("{{ min_count }}", "{{ params.least }}"))
    pipeline = copy.deepcopy(PIPELINE)
    pipeline["phases"][0]["steps"][4:4] = [
        {"id": "say_a", "slot": "dut", "do": "say", "needs": ["ready"], "with": {"word": "alpha"}},
        {"id": "say_b", "slot": "dut", "do": "say", "needs": ["ready"],
         "with": {"word": "{{ slot.id }}-{{ min_count }}", "times": 1}}]
    pipeline["phases"][1] = {"id": "exploit", "needs": ["test_run"], "steps": [
        {"id": "to_csv", "python": {"code": TO_CSV}},
        {"id": "criteria", "needs": ["to_csv"], "with": {"params.least": "{{ min_count }}"},
         "exploit": {"criteria": "criteria/count", "data": "test_run:dut/output/*.csv"}}]}
    run = run_one(bench, bench.build("said", pipeline=pipeline, min_count=3))
    assert (run["verdict"], run["reason"]) == ("succeeded", ""), read_member(run, "logs/exploit/criteria.log")
    log_a = read_member(run, "logs/test_run/say_a[dut].log")
    assert log_a.splitlines().count("said alpha") == 2 and "parameters: times=2, word=alpha" in log_a
    assert read_member(run, "logs/test_run/say_b[dut].log").splitlines().count("said dut-3") == 1
    record = yaml.safe_load(read_member(run, "run.yml"))
    say_b = next(s for s in record["steps"] if s["id"] == "say_b")
    assert say_b["lab_command"]["params"] == {"word": "dut-3", "times": 1}
    keys = yaml.safe_load(read_member(run, "data/_sequencer/exploit/criteria/keys.yml"))
    assert keys["params"]["least"] == 3


def test_command_params_refused(tmp_path, no_git):
    """A parameter the role does not declare refuses the datapack; one with no value, or criteria reading a key
    nothing defines, make the step an error; an exploit step never overrides a key of the test."""
    bench = params_bench(tmp_path)
    seq = bench.sequencer()
    unknown = copy.deepcopy(PIPELINE)
    unknown["phases"][0]["steps"].append({"id": "say", "slot": "dut", "do": "say", "needs": ["ready"],
                                          "with": {"word": "a", "loud": True}})
    with pytest.raises(Exception, match="command 'say' has no parameter 'loud'"):
        seq.submit(bench.build("loud", pipeline=unknown))
    override = copy.deepcopy(PIPELINE)
    override["phases"][1]["steps"].append({"id": "x", "with": {"min_count": 1},
                                           "exploit": {"criteria": "criteria/count", "data": "dut/output/x.csv"}})
    write(bench.dp / "testdef" / "override" / "criteria" / "count" / "count.mexploit.yml", COUNT_CRITERIA)
    with pytest.raises(Exception, match="'min_count' is a key of the test"):
        seq.submit(bench.build("override", pipeline=override))
    asyncio.run(seq.close())
    missing = copy.deepcopy(PIPELINE)
    missing["phases"][0]["steps"][4:4] = [{"id": "say", "slot": "dut", "do": "say", "needs": ["ready"]}]
    run = run_one(bench, bench.build("no_word", pipeline=missing, min_count=3))
    record = yaml.safe_load(read_member(run, "run.yml"))
    say = next(s for s in record["steps"] if s["id"] == "say")
    assert say["state"] == "error" and "needs a value for 'word'" in say["reason"]
    missing = copy.deepcopy(PIPELINE)
    missing["phases"][1] = {"id": "exploit", "needs": ["test_run"], "steps": [
        {"id": "to_csv", "python": {"code": TO_CSV}},
        {"id": "criteria", "needs": ["to_csv"], "exploit": {"criteria": "criteria/count", "data": "test_run:dut/output/*.csv"}}]}
    write(bench.dp / "testdef" / "missing" / "criteria" / "count" / "count.mexploit.yml",
          COUNT_CRITERIA.replace("{{ min_count }}", "{{ params.least }}"))
    run = run_one(bench, bench.build("missing", pipeline=missing, min_count=3))
    record = yaml.safe_load(read_member(run, "run.yml"))
    states = {s["id"]: (s["state"], s["reason"]) for s in record["steps"]}
    assert states["criteria"][0] == "error" and "params.least" in states["criteria"][1]


def test_mixed_probe_checks(tmp_path, no_git, api):
    """A probe's checks can mix kinds: a shell command and an HTTP request run one after the other, each OK or
    FAILED; the rules see their outputs (the HTTP body) in order, exit the first non-zero status (an HTTP check
    not answering as expected: its HTTP status)."""
    bench = Bench(tmp_path, stages=1)
    types = yaml.safe_load((tmp_path / "lab" / "classes" / "bench.yml").read_text())
    types["component_classes"]["counter_host"]["status"] = {
        "probe": {"run": ["echo POWER ON", {"http": {"url": f"{api.url}/status", "extract": ".state",
                                                      "expect": {"regex": "^(ready|busy)$"}}, "timeout": "3s"}]},
        "states": {"running": {"regex": "ON\\nbusy"}, "idle": {"regex": "ON\\nready"}, "broken": {"exit": "nonzero"}}}
    write(tmp_path / "lab" / "classes" / "bench.yml", yaml.safe_dump(types))

    async def main():
        seq = bench.sequencer()
        seq.monitor.on_idle = None
        states = []
        for state in ("ready", "busy", "odd"):
            api.state = state
            states.append((await seq.monitor.probe("counter_1"), dict(seq.monitor.reports["counter_1"])))
        await seq.close()
        return states
    (idle, r1), (running, _), (broken, r3) = asyncio.run(main())
    assert (idle, running, broken) == ("idle", "running", "broken")
    ran = [s for s in r1["steps"] if "ok" in s]
    assert r1["kind"] == "checks" and [s["ok"] for s in ran] == [True, True]
    assert ran[0]["command"] == "echo POWER ON" and ran[1]["command"] == f"GET {api.url}/status"
    assert "HTTP request" in ran[1]["action"] and "timeout 3 s" in ran[1]["action"]
    assert r1["detail"] == "all checks OK"
    ran = [s for s in r3["steps"] if "ok" in s]
    assert [s["ok"] for s in ran] == [True, False] and r3["detail"] == "1 of 2 checks failed"
    assert "first non-zero exit status 200" in r3["why"]          # the expected answer is not there: its status


def test_probe_check_kinds():
    """Each check of a probe's list is a shell command, an HTTP request or a plugin probe."""
    from testsuit.sequencer.monitor import _check_of
    assert _check_of("echo x") == ("run", "echo x") and _check_of({"run": "echo x", "timeout": "2s"}) == ("run", "echo x")
    assert _check_of({"http": "http://h/x"}) == ("http", "http://h/x")
    assert _check_of({"bogus": 1})[0] == "" and "unsupported check" in _check_of({"bogus": 1})[1]
    assert _check_of(["a"])[0] == ""


def test_ssh_login_help_dropbear(tmp_path):
    """A key refused by Dropbear: its own files and options, the image fix for a component reset from scratch, an
    install command writing where Dropbear reads (OpenWrt's /etc/dropbear/authorized_keys for root too)."""
    from testsuit.sequencer.inventory import Component
    from testsuit.sequencer.transports import create_transport
    from testsuit.sequencer.transports.ssh import _login_help
    t = create_transport("ssh", Component("AU", {"ansible_host": "192.168.1.10", "ansible_user": "root"}), str(tmp_path))
    detail, fixes, copy = _login_help([t], 0, "root", "/run/secrets/ssh_key_file", "ssh-rsa AAAAB3Nza seq",
                                      "SSH-2.0-dropbear_2022.83", "Permission denied")
    assert "Dropbear 2022.83 does not accept" in detail
    text = "\n".join(fixes)
    assert "/root/.ssh/authorized_keys" in text and "/etc/dropbear/authorized_keys" in text
    assert "image" in text and "-w (no root login" in text and "host key in /etc/dropbear/" in text
    assert "sshd -T" not in text
    install = [c["text"] for c in copy if c["label"].startswith("install")][0]
    assert "/etc/dropbear/authorized_keys" in install and install.startswith("echo 'ssh-rsa AAAAB3Nza seq' | ssh ")
    _, fixes, copy = _login_help([t], 0, "root", "k", "ssh-rsa AAAA seq", "SSH-2.0-OpenSSH_8.9p1", "Permission denied")
    assert "sshd -T" in "\n".join(fixes) and "/etc/dropbear" not in copy[-1]["text"]


def test_step_command_before_binding(bench):
    """A run not bound yet: each slot's lab command as the first component that could take it runs it."""
    from testsuit.sequencer.intake import load_datapack
    from testsuit.sequencer.scheduler import Binding

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build())
        dp = load_datapack(Path(run["dir"]))
        steps = [(f.phase.id, s.id, s.step.do) for f in dp.phases for s in [*f.steps, *f.finally_] if s.step.do]
        phase, step, name = next(x for x in steps if x[2] == "start")
        out = seq.step_command(dp, Binding(), phase, step, run)
        script = seq.step_command(dp, Binding(), "exploit", "analyse", run)
        await seq.close()
        return out, name, script, run
    out, name, script, run = asyncio.run(main())
    [command] = out["commands"]
    assert command["name"] == name and command["bound"] is False and command["component"], out
    assert command["kind"] == "run" and command["text"], out
    # its keys evaluated, with the remote root as configured of the component that would take the slot
    assert out["live"] is False
    shown = "".join(seg["text"] for seg in command["segments"])
    root = str(bench.root / "remote" / command["component"])
    assert "{{" not in shown and shown == f"sh {root}/.tsq/{run['id']}/dut/input/app.sh {root}/.tsq/{run['id']}/dut/output" \
        or shown == f"sh {root}/dut/input/app.sh {root}/dut/output", shown
    assert [seg["key"] for seg in command["segments"] if seg["key"]] == ["component.input_dir", "component.output_dir"]
    # a step's own script: evaluated too, on the component that would take its slot
    assert script["script"]["text"].startswith("sh {{ slot.input_dir }}")
    seq_root = str(bench.root / "remote" / "seq_host")
    assert "".join(seg["text"] for seg in script["script"]["segments"]).startswith(f"sh {seq_root}/.tsq/{run['id']}/analysis/input/check.sh "), script
    # a key nothing defines before it runs: kept as written, with why
    assert Sequencer._segments("echo {{ nope.x }}", {}, "w")[1]["missing"] == ["nope.x"]


def test_step_command_live_keys(bench):
    """A run executing: a step not run yet shows its command with the keys it will run with (remote roots resolved)."""
    from testsuit.sequencer.intake import load_datapack
    from testsuit.sequencer.scheduler import Binding
    seen = {}

    async def main():
        seq = bench.sequencer()
        run = seq.submit(bench.build(duration="1s"))

        async def during(seq):
            await running_step(seq, run["id"], "test_run:run")
            now = seq.store.get_run(run["id"])
            dp = load_datapack(Path(now["dir"]))
            seen["start"] = seq.step_command(dp, Binding.from_dict(now.get("binding")), "test_run", "start", now)
            seen["bound"] = seq.executions[run["id"]].ctx.bound["dut"].root
        await run_until_done(seq, [run["id"]], during=during)
        await seq.close()
    asyncio.run(main())
    out = seen["start"]
    [command] = out["commands"]
    assert out["live"] is True and command["bound"] is True, out
    shown = "".join(seg["text"] for seg in command["segments"])
    assert shown.startswith(f"sh {seen['bound']}/") and "{{" not in shown, shown


def test_copy_step_logs_names(tmp_path):
    import os
    from testsuit.sequencer.results import copy_step_logs
    for rel in ("logs/a/up[dut].log", "logs/b/up[dut].log", "logs/a/go[dut].log", "logs/a/x.log", "logs/a/up[aux].log",
                "logs/a/tie[dut].log"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(rel)
    # records in the order they were reached; the execution order is that of their start
    records = [{"phase": "a", "id": "up", "slot": "dut", "log": "logs/a/up[dut].log", "started": "2026-01-01T10:00:00+00:00"},
               {"phase": "b", "id": "up", "slot": "dut", "log": "logs/b/up[dut].log", "started": "2026-01-01T10:05:00+00:00"},
               {"phase": "a", "id": "go", "slot": "dut", "log": "logs/a/go[dut].log", "started": "2026-01-01T10:01:00+00:00"},
               {"phase": "a", "id": "x", "slot": "", "log": "logs/a/x.log", "started": "2026-01-01T10:00:00+00:00"},  # no slot: logs/ only
               {"phase": "a", "id": "up", "slot": "aux", "log": "logs/a/up[aux].log", "started": "2026-01-01T10:00:00+00:00"},
               {"phase": "a", "id": "gone", "slot": "dut", "log": "logs/a/gone[dut].log", "started": "2026-01-01T10:00:00+00:00"},
               # started in the same second as go: after it, in the order reached
               {"phase": "a", "id": "tie", "slot": "dut", "log": "logs/a/tie[dut].log", "started": "2026-01-01T10:01:00+00:00"}]
    written = copy_step_logs(tmp_path, records)
    assert written == ["data/aux/output/steps/001_up.log",
                       "data/dut/output/steps/001_a.up.log", "data/dut/output/steps/002_go.log",
                       "data/dut/output/steps/003_tie.log", "data/dut/output/steps/004_b.up.log"]
    assert (tmp_path / "data/dut/output/steps/004_b.up.log").read_text() == "logs/b/up[dut].log"
    link = tmp_path / "logs/b/up[dut].log"
    assert link.is_symlink() and link.read_text() == "logs/b/up[dut].log"
    assert os.readlink(link) == "../../data/dut/output/steps/004_b.up.log"
    assert not (tmp_path / "logs/a/x.log").is_symlink()
    # called again (a run finished twice): nothing moved, the links stay
    assert copy_step_logs(tmp_path, records) == [] and link.read_text() == "logs/b/up[dut].log"


def test_copy_step_logs_index_width(tmp_path):
    from testsuit.sequencer.results import copy_step_logs, step_log_name
    assert step_log_name("loop.i2/run", None, 7) == "007_loop.i2_run.log"
    assert step_log_name("s", "p", 12, 4) == "0012_p.s.log" and step_log_name("s") == "s.log"
    records = []
    for i in range(1000):                         # over 999 steps on a slot: wider, still sorting as they ran
        rel = f"logs/p/s{i}[dut].log"
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(str(i))
        records.append({"phase": "p", "id": f"s{i}", "slot": "dut", "log": rel, "started": f"2026-01-01T10:{i // 60:02d}:{i % 60:02d}+00:00"})
    written = copy_step_logs(tmp_path, records)
    assert written[0] == "data/dut/output/steps/0001_s0.log" and written[-1] == "data/dut/output/steps/1000_s999.log"
    names = sorted(p.name for p in (tmp_path / "data/dut/output/steps").iterdir())
    assert [int(n.split("_")[0]) for n in names] == list(range(1, 1001))
