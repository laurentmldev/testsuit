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

"""The queue of the criteria runs of a machine (testsuit.exploit.mexploit.runslots): at most max_runs at once, across
processes, a slot freed when its process dies, and the memory reserve waited for only while another run runs."""
import subprocess
import sys
import textwrap
import threading
import time

import pytest

from testsuit.exploit.mexploit import runslots
from testsuit.exploit.mexploit.runslots import parse_max_runs, parse_reserve, run_slot


def test_parse_max_runs(monkeypatch):
    monkeypatch.setattr(runslots.os, "cpu_count", lambda: 64)
    assert parse_max_runs("auto") == 32 and parse_max_runs(None) == 32
    monkeypatch.setattr(runslots.os, "cpu_count", lambda: 1)
    assert parse_max_runs("auto") == 1
    assert parse_max_runs(3) == 3 and parse_max_runs("none") is None
    for bad in ("0", "-1", "many", "2000"):
        with pytest.raises(ValueError):
            parse_max_runs(bad)


def test_parse_reserve():
    assert parse_reserve(None) == 2_000_000_000 and parse_reserve("0") == 0
    with pytest.raises(ValueError):
        parse_reserve("lots")


def test_no_queue():
    with run_slot(None) as slot:
        assert slot is None


def test_runs_beyond_max_queued(tmp_path):
    told, order = [], []
    with run_slot(2, folder=tmp_path) as a, run_slot(2, folder=tmp_path) as b:
        assert {a, b} == {0, 1}

        def third():
            with run_slot(2, folder=tmp_path, waiting=told.append, poll=0.05):
                order.append("third")

        t = threading.Thread(target=third)
        t.start()
        time.sleep(0.3)
        assert order == [] and told == ["slot"]     # queued, told once
        order.append("freed")
    t.join(5)
    assert order == ["freed", "third"]


def test_slot_freed_when_its_process_dies(tmp_path):
    """Another process holding the only slot, killed: the system releases its lock (fcntl, msvcrt)."""
    holder = subprocess.Popen([sys.executable, "-c", textwrap.dedent(f"""
        import sys, time
        from pathlib import Path
        from testsuit.exploit.mexploit.runslots import run_slot
        with run_slot(1, folder=Path({str(tmp_path)!r})):
            print("held", flush=True)
            time.sleep(60)
        """)], stdout=subprocess.PIPE, text=True)
    try:
        for line in holder.stdout:      # after what the logger prints
            if line.strip() == "held":
                break
        told = []
        got = []
        t = threading.Thread(target=lambda: got.append(
            run_slot(1, folder=tmp_path, waiting=told.append, poll=0.05).__enter__()))
        t.start()
        time.sleep(0.3)
        assert got == [] and told == ["slot"]
        holder.kill()
        t.join(10)
        assert got == [0]
    finally:
        holder.kill()
        holder.wait()


def test_memory_waited_for_only_while_another_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(runslots, "available_memory", lambda: 100)
    told = []
    # alone: starts at once, waiting would be for nothing
    with run_slot(2, reserve=1000, folder=tmp_path, waiting=told.append, poll=0.05) as slot:
        assert slot == 0 and told == []

    started = []
    with run_slot(2, folder=tmp_path):
        def second():
            with run_slot(2, reserve=1000, folder=tmp_path, waiting=told.append, poll=0.05):
                started.append(True)

        t = threading.Thread(target=second)
        t.start()
        time.sleep(0.3)
        assert started == [] and told == ["memory"]
    t.join(5)
    assert started == [True]
