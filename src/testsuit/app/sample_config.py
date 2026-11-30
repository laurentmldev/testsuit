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

"""The sample ``testsuit.toml`` (samples/testsuit.toml) and its variant for a personal local use (samples/
testsuit-local.toml, the one the portable Windows edition puts in the user's configuration folder).

The sample shows every setting, commented out as ``#key = value`` (no space after the ``#``) under its commented
``#[section]``; explanations are ``# ...`` lines. uncomment_all() turns every setting on (what the tests validate
against the schema of testsuit.app.config, so that the sample keeps up with it). The local variant is the sample
with the settings of LOCAL turned on and a note at the top; after a change of the sample, write it again::

    python -m testsuit.app.sample_config          # rewrites samples/testsuit-local.toml
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent / "samples"
SAMPLE = SAMPLES / "testsuit.toml"
LOCAL = SAMPLES / "testsuit-local.toml"

# a commented setting or section: '#key = ...', '#[section]' (an explanation is '# ...')
_SETTING = re.compile(r"^#(?=[A-Za-z_][\w.-]*\s*=|\[)")
_SECTION = re.compile(r"^#?\[([^\]]+)\]\s*$")
_KEY = re.compile(r"^#?([A-Za-z_][\w.-]*)\s*=")

# the settings turned on for a personal local use: the exploit mode alone, on this machine only
LOCAL_SETTINGS = {
    "ui": ["listen", "browser"],
    "exploit": ["remote"],
    "tools": ["enabled"],
}

LOCAL_NOTE = """\
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────
# Given by the Windows zip of testsuit (testsuit.cmd) for a personal local use: the exploit mode alone, its UI and its
# workspaces for this machine only (127.0.0.1, exploit.remote = false), no login. The other settings are those of
# the sample, commented out. This file is not replaced by a later install: edit it freely.
# ───────────────────────────────────────────────────────────────────────────────────────────────────────────────

"""


def uncomment_all(text: str) -> str:
    """The sample with every commented setting and section turned on."""
    return "\n".join(_SETTING.sub("", line) for line in text.splitlines()) + "\n"


def local_variant(text: str) -> str:
    """The sample with the settings of LOCAL_SETTINGS (and their sections) turned on, and LOCAL_NOTE after the
    license notice."""
    out, section = [], ""
    for line in text.splitlines():
        m = _SECTION.match(line)
        if m:
            section = m[1]
            if section in LOCAL_SETTINGS:
                line = line.lstrip("#")
        else:
            k = _KEY.match(line)
            if k and line.startswith("#") and k[1] in LOCAL_SETTINGS.get(section, ()):
                line = line[1:]
        out.append(line)
    body = "\n".join(out) + "\n"
    head, sep, rest = body.partition("\n\n")          # the license notice, then the rest
    return head + sep + LOCAL_NOTE + rest


def main() -> int:
    LOCAL.write_text(local_variant(SAMPLE.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    print(f"wrote {LOCAL}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
