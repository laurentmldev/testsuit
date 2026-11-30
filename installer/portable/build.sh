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


# Builds a portable Windows edition of testsuit: a zip to unzip in any folder, with its own Python, nothing to install,
# no admin right, no registry, no installer .exe for Windows to block. In installer-out/:
#   EDITION=lite (default)  testsuit-data-<version>-Windows-x86_64.zip   the tsdata command alone (about 45 MB)
#   EDITION=full            two layers, unzipped in the same folder:
#                           testsuit-<version>-Windows-x86_64-app.zip   the testsuit code and web UI, the launchers (about 4 MB)
#                           testsuit-deps-<id>-Windows-x86_64-part1-of-2.zip and -part2-of-2.zip   the Python and all the
#                           libraries, two zips under 115 MB. <id> is the hash of what testsuit requires: a new version of
#                           testsuit is the small app zip alone, unzipped over the folder, as long as the id stays the same
#                           (the app zip says which one it needs, app/deps-needed.txt, and the launchers check it)
# Run on Windows (Git Bash) with Python 3.12 (64-bit), from the root of the repository; the .github/workflows/portable.yml
# jobs run it (the full one after `npm run build` of ui/, so that the wheel carries the web UI). What it does:
#   1. the wheel of testsuit (its version from the git tags: setuptools-scm)
#   2. the embeddable Python of python.org, with its site-packages turned on (python312._pth)
#   3. the libraries, then the wheel, put in Lib/site-packages of that Python:
#        lite: requirements-lite.txt, and the wheel without its dependencies (what only the web app or the tests use is left out)
#        full: the wheel with its dependencies (pyproject.toml) and the dwdatareader extra
#   4. the launchers (tsdata.cmd, and for the full edition testsuit.cmd), the license and a README.txt, zipped
set -euo pipefail

EDITION="${EDITION:-lite}"
PY_VERSION="${PY_VERSION:-3.12.10}"
PY_EMBED_SHA256="${PY_EMBED_SHA256:-}"     # when given, the download is checked against it
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
BUILD="$ROOT/build/$EDITION"
case "$EDITION" in
  lite) FOLDER="testsuit-data"; NAME="testsuit-data" ;;
  full) FOLDER="testsuit";      NAME="testsuit" ;;
  *) echo "EDITION: lite or full" >&2; exit 2 ;;
esac
rm -rf "$BUILD" "$ROOT/build/wheel-$EDITION"
mkdir -p "$BUILD" "$ROOT/build/wheel-$EDITION" "$ROOT/installer-out"
cd "$ROOT"

if [ "$EDITION" = full ] && [ ! -f src/testsuit/app/ui/index.html ]; then
  echo "the web UI is not built: cd ui && npm ci && npm run build" >&2; exit 1
fi

python -m pip install --quiet build setuptools-scm
VERSION="$(python -m setuptools_scm)"
python -m build --wheel --outdir "build/wheel-$EDITION" .
WHEEL="$(ls build/wheel-$EDITION/testsuit-*.whl)"
echo "testsuit $VERSION: $WHEEL"

EMBED="build/python-embed.zip"
if [ ! -f "$EMBED" ]; then
  curl -sSfL -o "$EMBED" "https://www.python.org/ftp/python/$PY_VERSION/python-$PY_VERSION-embed-amd64.zip"
fi
echo "embeddable Python $PY_VERSION, sha256 $(sha256sum "$EMBED" | cut -d' ' -f1)"
if [ -n "$PY_EMBED_SHA256" ]; then
  echo "$PY_EMBED_SHA256  $EMBED" | sha256sum -c -
fi
python -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$EMBED" "$BUILD"

# the embeddable Python looks nowhere but in this file (no PYTHONPATH, no site-packages) unless it says so; app\ is where
# the full edition has testsuit itself, apart from its libraries
MINOR="$(echo "$PY_VERSION" | cut -d. -f1,2 | tr -d .)"
printf 'python%s.zip\n.\napp\nLib\\site-packages\nimport site\n' "$MINOR" > "$BUILD/python$MINOR._pth"

SITE="$BUILD/Lib/site-packages"
mkdir -p "$SITE"
if [ "$EDITION" = lite ]; then
  python -m pip install --quiet --target "$SITE" --only-binary=:all: --no-compile -r "$HERE/requirements-lite.txt"
  python -m pip install --quiet --target "$SITE" --no-deps --no-compile "$WHEEL"
  # what the small edition does not use: the tests of the libraries, the web UI and the report scripts of testsuit,
  # the C++ headers and import libraries of pyarrow and numpy, the scripts pip puts in bin/
  find "$SITE" -type d \( -name tests -o -name test -o -name __pycache__ \) -prune -exec rm -rf {} +
  rm -rf "$SITE/testsuit/app/ui" "$SITE/testsuit/exploit/runner/report_libs" "$SITE/pyarrow/include" "$SITE/bin"
  find "$SITE" -name "*.lib" -delete
  cp "$HERE/tsdata.cmd" "$BUILD/tsdata.cmd"
else
  python -m pip install --quiet --target "$SITE" --only-binary=:all: --no-compile "$WHEEL[dwdatareader]" pip
  find "$SITE" -type d -name __pycache__ -prune -exec rm -rf {} +
  rm -rf "$SITE/pyarrow/include" "$SITE/bin"
  find "$SITE" -name "*.lib" -delete
  # testsuit itself apart in app\ (the small layer), its libraries in Lib\site-packages (the heavy one)
  mkdir -p "$BUILD/app"
  mv "$SITE/testsuit" "$SITE"/testsuit-*.dist-info "$BUILD/app/"
  # what the libraries are: the hash of what the wheel requires (not of the versions pip found today), and of the Python
  DEPS_ID="$(python - "$WHEEL" "$PY_VERSION" <<'PY'
import hashlib, sys, zipfile
wheel = zipfile.ZipFile(sys.argv[1])
meta = wheel.read(next(n for n in wheel.namelist() if n.endswith(".dist-info/METADATA"))).decode()
requires = sorted(line for line in meta.splitlines() if line.startswith("Requires-Dist:"))
print(hashlib.sha256("\n".join([sys.argv[2], "dwdatareader", "pip", *requires]).encode()).hexdigest()[:10])
PY
)"
  echo "libraries id: $DEPS_ID"
  printf '%s\n' "$DEPS_ID" > "$BUILD/app/deps-needed.txt"
  printf 'The libraries (Python and Lib\\site-packages) of this folder, id %s: see app\\deps-needed.txt.\n' "$DEPS_ID" > "$BUILD/deps-$DEPS_ID.txt"
  cp "$HERE/tsdata.cmd" "$HERE/testsuit.cmd" "$BUILD/"
  # the settings for a personal local use, copied to %APPDATA%\testsuit\testsuit.toml by testsuit.cmd when there is none
  cp "$ROOT/src/testsuit/app/samples/testsuit-local.toml" "$BUILD/testsuit-local.toml"
fi
cp "$ROOT/LICENSE" "$BUILD/LICENSE.txt"
cp "$HERE/README-$EDITION.txt" "$BUILD/README.txt"
du -sh "$BUILD"

# one folder in the zip: nothing to install, so nothing for Windows to ask (unzip anywhere writable). The full edition is
# layered, all zips of that same folder: the app zip (testsuit, its web UI, the launchers: a few MB, the only one to download
# for a new version of testsuit) and the libraries in two zips, each under MAX_PART_MB (a download limit: companies' proxies
# cap what a file may weigh): part 1 is the Python and the libraries of the data formats (tsdata alone runs with them),
# part 2 the heavy libraries of the plots, filters and S3 (scipy, matplotlib, plotly, boto3...).
TSVERSION="${VERSION//+/_}"
MAX_PART_MB="${MAX_PART_MB:-115}"
rm -f installer-out/"$NAME"-*.zip
if [ "$EDITION" = full ]; then STEM="installer-out/$NAME-deps-$DEPS_ID-Windows-x86_64"; else STEM="installer-out/$NAME-$TSVERSION-Windows-x86_64"; fi
python - "$BUILD" "$STEM" "installer-out/$NAME-$TSVERSION-Windows-x86_64-app.zip" "$FOLDER" "$EDITION" "$MAX_PART_MB" <<'PY'
import re, sys, zipfile
from pathlib import Path
src, stem, app_zip, folder, edition, limit = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5], int(sys.argv[6])
# the top-level names of Lib/site-packages that go to part 2 (normalized: their dist-info and .libs follow)
HEAVY = {"scipy", "matplotlib", "mpl_toolkits", "plotly", "pillow", "pil", "boto3", "botocore", "s3transfer", "lxml",
         "fonttools", "contourpy", "kiwisolver", "cycler", "narwhals", "jmespath", "pyparsing"}
APP_FILES = {"tsdata.cmd", "testsuit.cmd", "README.txt", "LICENSE.txt", "testsuit-local.toml"}


def part_of(rel: Path) -> int:
    """0: the app zip, 1 and 2: the libraries."""
    parts = rel.parts
    if edition != "full":
        return 1
    if parts[0] == "app" or rel.as_posix() in APP_FILES:
        return 0
    if parts[:2] != ("Lib", "site-packages") or len(parts) < 3:
        return 1
    name = re.split(r"[-.]", parts[2], maxsplit=1)[0].lower().replace("_", "")
    return 2 if name in {h.replace("_", "") for h in HEAVY} else 1


names = [f"{stem}.zip"] if edition != "full" else [app_zip, f"{stem}-part1-of-2.zip", f"{stem}-part2-of-2.zip"]
zips = [zipfile.ZipFile(n, "w", zipfile.ZIP_DEFLATED, compresslevel=9) for n in names]
for f in sorted(src.rglob("*")):
    if f.is_file():
        rel = f.relative_to(src)
        zips[part_of(rel) if edition == "full" else 0].write(f, folder + "/" + rel.as_posix())
for z, n in zip(zips, names):
    z.close()
    size = Path(n).stat().st_size / 1e6
    print(f"{n}: {size:.1f} MB")
    if size > limit:
        sys.exit(f"{n} is {size:.0f} MB, over {limit} MB: move a library to the other part (HEAVY in build.sh)")
PY
ls -l installer-out
