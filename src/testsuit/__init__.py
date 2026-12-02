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

"""Toolbox for preparing and analysing test data.

Subpackages:
    datatools     load data files into pandas, convert to HDF5, push to a DB, datapacks
    exploit       mexploit YAML scenario checks and the exploit runner
    misc          logging, progress reporting, file helpers
    cli           command-line entry points (see [project.scripts] in pyproject.toml)
"""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("testsuit")
except PackageNotFoundError:  # running from a source tree without install
    __version__ = "0+unknown"

# Two third-party warnings that testsuit can do nothing about, shown at each start of the sequencer (asyncssh
# still builds its DSA key classes on `cryptography`, which deprecates DSA; `requests` complains about a newer
# urllib3 or charset_normalizer than it knows). Silenced by their text, so that any other warning still shows.
import warnings as _warnings

_warnings.filterwarnings("ignore", message=r"DSA is deprecated", module=r"asyncssh(\.|$)")
_warnings.filterwarnings("ignore", message=r"urllib3 \(.*\) or chardet \(.*\)/charset_normalizer \(.*\) doesn't match a supported version")
