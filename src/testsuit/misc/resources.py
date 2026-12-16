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

"""The memory a job of the server may still use: what the machine has available (psutil), or less when the process
runs in a container whose cgroup (v2) caps its memory (Docker, Kubernetes), as testsuit often does on a lab server.
Used by the Extract and Inspect tools to wait between two parameters rather than have the server killed."""
from __future__ import annotations

from pathlib import Path


def _cgroup_left() -> int | None:
    """The bytes the cgroup of this process may still use (memory.max - memory.current), None when not capped or
    not readable (cgroup v1, not Linux)."""
    usage = _cgroup_usage()
    return None if usage is None else max(0, usage[1] - usage[0])


def _cgroup_usage() -> tuple[int, int] | None:
    """(memory.current, memory.max) of the cgroup of this process, None when not capped or not readable (cgroup v1,
    not Linux: Windows, macOS)."""
    try:
        rel = next(line.split(":", 2)[2].strip() for line in Path("/proc/self/cgroup").read_text().splitlines()
                   if line.startswith("0::"))
    except (OSError, StopIteration, IndexError):
        return None
    for base in (Path("/sys/fs/cgroup") / rel.lstrip("/"), Path("/sys/fs/cgroup")):
        try:
            cap = (base / "memory.max").read_text().strip()
            used = int((base / "memory.current").read_text().strip())
        except (OSError, ValueError):
            continue
        return None if cap == "max" else (used, int(cap))
    return None


def available_memory() -> int | None:
    """The bytes of memory still available to this process: the lower of the machine's and its cgroup's. None when
    neither can be read (psutil missing and no cgroup)."""
    left = _cgroup_left()
    try:
        import psutil
        avail = int(psutil.virtual_memory().available)
    except Exception:   # psutil missing, or a platform it cannot read
        avail = None
    if avail is None:
        return left
    return avail if left is None else min(avail, left)


def memory_used_share() -> float:
    """The share (0-1) of the memory in use: the higher of the machine's and its cgroup's (a container's cap)."""
    shares = []
    try:
        import psutil
        shares.append(psutil.virtual_memory().percent / 100)
    except Exception:   # psutil missing, or a platform it cannot read
        pass
    usage = _cgroup_usage()
    if usage is not None and usage[1] > 0:
        shares.append(usage[0] / usage[1])
    return max(shares, default=0.0)
