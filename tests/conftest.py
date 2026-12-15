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


"""Shared by every test: the last known answers of servers kept in a folder of the test session (not the user's cache),
and no server taken for down from one test to the next. Also the share of the test files run by one CI job, when the
suite is split between jobs: TESTSUIT_SHARD=<i>/<n>."""
import os
from pathlib import Path

import pytest

# about how long each test file takes, in seconds (a file not listed: 1): only to balance the shards, every file is run
# by exactly one of them whatever these are
FILE_SECONDS = {
    "sequencer": 85, "exploit_webui": 31, "issues": 25, "reqs": 24, "editor": 23, "exploit_runner": 23, "review": 20,
    "mexploit_tools": 15, "manualstep": 12, "app": 12, "criteria_editor": 9, "runreport": 8, "remotefiles": 7,
    "mexploit": 7, "exploit_runner_crash": 6, "tsdata": 5, "campaign": 4, "extract_heavy": 4, "extensions": 3,
    "tools": 3, "datapack": 2, "plot_backends": 2, "plot_webui": 2, "auth": 2,
}


def shard_of_files(files: list[str], n: int) -> dict[str, int]:
    """The shard (0 to n-1) of each test file: the longest first, each to the shard with the least time so far."""
    load = [0.0] * n
    shard = {}
    for f in sorted(files, key=lambda f: (-FILE_SECONDS.get(Path(f).name.removesuffix("_t.py"), 1), f)):
        shard[f] = i = load.index(min(load))
        load[i] += FILE_SECONDS.get(Path(f).name.removesuffix("_t.py"), 1)
    return shard


def pytest_collection_modifyitems(config, items):
    spec = os.environ.get("TESTSUIT_SHARD")
    if not spec:
        return
    i, n = (int(x) for x in spec.split("/"))
    if not 1 <= i <= n:
        raise pytest.UsageError(f"TESTSUIT_SHARD={spec}: <i>/<n> with 1 <= i <= n")
    # every test file of tests/, collected or not, so that the shards do not depend on what was selected
    files = sorted(p.name for p in Path(__file__).parent.glob("*_t.py"))
    shard = shard_of_files(files, n)
    here = Path(__file__).parent.resolve()
    kept, other = [], []
    for item in items:
        # only the test files of the suite: not the scenario checks that mexploit runs with pytest under tests/tmp/
        # (this conftest is theirs too, and this variable is in their environment)
        ours = Path(item.path).resolve().parent == here and item.path.name in shard
        (other if ours and shard[item.path.name] != i - 1 else kept).append(item)
    config.hook.pytest_deselected(items=other)
    items[:] = kept


@pytest.fixture(autouse=True)
def _servers(tmp_path_factory, monkeypatch):
    from testsuit import netguard
    monkeypatch.setenv("TSQ_CACHE", str(tmp_path_factory.mktemp("tsq_cache")))
    netguard.reset()
    yield
    netguard.reset()
