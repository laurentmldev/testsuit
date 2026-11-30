#!/usr/bin/env bash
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

# Builds the small Windows installer of tsdata: testsuit-data-<version>-Windows-x86_64.exe, in installer-out/.
# Run on Windows (Git Bash) with Python 3.12 (64-bit) and Inno Setup 6 (iscc) on the PATH, from the root of the repository;
# the .github/workflows/lite-installer.yml job runs it. What it does:
#   1. the wheel of testsuit (its version from the git tags: setuptools-scm)
#   2. the embeddable Python of python.org, with its site-packages turned on (python312._pth)
#   3. requirements.txt, then the wheel (no dependencies of its own: pyproject.toml's are those of the whole app), put in
#      Lib/site-packages of that Python; what only the web app or the tests use is left out
#   4. Inno Setup: the installer
set -euo pipefail

PY_VERSION="${PY_VERSION:-3.12.10}"
PY_EMBED_SHA256="${PY_EMBED_SHA256:-}"     # when given, the download is checked against it
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
BUILD="$ROOT/build/lite"
rm -rf "$BUILD" "$ROOT/build/wheel"
mkdir -p "$BUILD" "$ROOT/build/wheel" "$ROOT/installer-out"
cd "$ROOT"

python -m pip install --quiet build setuptools-scm
VERSION="$(python -m setuptools_scm)"
python -m build --wheel --outdir build/wheel .
WHEEL="$(ls build/wheel/testsuit-*.whl)"
echo "testsuit $VERSION: $WHEEL"

EMBED="build/python-embed.zip"
curl -sSfL -o "$EMBED" "https://www.python.org/ftp/python/$PY_VERSION/python-$PY_VERSION-embed-amd64.zip"
echo "embeddable Python $PY_VERSION, sha256 $(sha256sum "$EMBED" | cut -d' ' -f1)"
if [ -n "$PY_EMBED_SHA256" ]; then
  echo "$PY_EMBED_SHA256  $EMBED" | sha256sum -c -
fi
python -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$EMBED" "$BUILD"

# the embeddable Python looks nowhere but in this file (no PYTHONPATH, no site-packages) unless it says so
MINOR="$(echo "$PY_VERSION" | cut -d. -f1,2 | tr -d .)"
printf 'python%s.zip\n.\nLib\\site-packages\nimport site\n' "$MINOR" > "$BUILD/python$MINOR._pth"

SITE="$BUILD/Lib/site-packages"
mkdir -p "$SITE"
python -m pip install --quiet --target "$SITE" --only-binary=:all: --no-compile -r "$HERE/requirements.txt"
python -m pip install --quiet --target "$SITE" --no-deps --no-compile "$WHEEL"

# what the small installer does not use: the tests of the libraries, the web UI and the report scripts of testsuit,
# the C++ headers and import libraries of pyarrow and numpy, the scripts pip puts in bin/
find "$SITE" -type d \( -name tests -o -name test -o -name __pycache__ \) -prune -exec rm -rf {} +
rm -rf "$SITE/testsuit/app/ui" "$SITE/testsuit/exploit/runner/report_libs" "$SITE/pyarrow/include" "$SITE/bin"
find "$SITE" -name "*.lib" -delete

cp "$HERE/tsdata.cmd" "$BUILD/tsdata.cmd"
cp "$ROOT/LICENSE" "$BUILD/LICENSE.txt"
du -sh "$BUILD"

export TSDATA_VERSION="${VERSION//+/_}"
# the same folder as a zip: nothing to install, so nothing for Windows to ask (unzip anywhere writable, run tsdata.cmd)
mkdir -p installer-out
python - "$BUILD" "installer-out/testsuit-data-${TSDATA_VERSION}-Windows-x86_64-portable.zip" <<'PY'
import sys, zipfile
from pathlib import Path
src, out = Path(sys.argv[1]), sys.argv[2]
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
    for f in sorted(src.rglob("*")):
        if f.is_file():
            z.write(f, "testsuit-data/" + f.relative_to(src).as_posix())
PY
iscc "$(cygpath -w "$HERE/testsuit-data.iss")"
ls -l installer-out
