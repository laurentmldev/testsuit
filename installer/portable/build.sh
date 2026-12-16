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
# two layers, unzipped in the same folder:
#   testsuit-<version>-Windows-x86_64-app.zip   the testsuit code and web UI, the launchers (about 4 MB)
#   testsuit-deps-<id1>-Windows-x86_64-part1-of-2.zip and testsuit-deps-<id2>-Windows-x86_64-part2-of-2.zip
#                           the Python and all the libraries, two zips under 115 MB, each with an id of its own: the hash
#                           of what testsuit requires of the libraries of that part. A new version of testsuit is the small
#                           app zip alone, unzipped over the folder, as long as both ids stay the same, and a change of the
#                           libraries of one part only is that part alone (the app zip says which ids it needs,
#                           app/deps-needed.txt, and the launchers check them)
# Run on Windows (Git Bash) with Python 3.12 (64-bit), from the root of the repository; the .github/workflows/portable.yml
# job runs it (after `npm run build` of ui/, so that the wheel carries the web UI). What it does:
#   1. the wheel of testsuit (its version from the git tags: setuptools-scm)
#   2. the embeddable Python of python.org, with its site-packages turned on (python312._pth)
#   3. the libraries, then the wheel, put in Lib/site-packages of that Python:
#        the wheel with its dependencies (pyproject.toml) and the dwdatareader extra
#   4. the launchers (testsuit.cmd, tsdata.cmd), the license and a README.txt, zipped
set -euo pipefail

EDITION=full
PY_VERSION="${PY_VERSION:-3.12.10}"
PY_EMBED_SHA256="${PY_EMBED_SHA256:-}"     # when given, the download is checked against it
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
BUILD="$ROOT/build/$EDITION"
# the folder the zips hold, testsuit\install: unzipped in %APPDATA% as they are, they give %APPDATA%\testsuit\install,
# the recommended folder, beside the logs of %APPDATA%\testsuit (any other folder still works: unzip there and use install\)
FOLDER="testsuit/install"; NAME="testsuit"
rm -rf "$BUILD" "$ROOT/build/wheel-$EDITION"
mkdir -p "$BUILD" "$ROOT/build/wheel-$EDITION" "$ROOT/installer-out"
cd "$ROOT"

if [ ! -f src/testsuit/app/ui/index.html ]; then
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
python -m pip install --quiet --target "$SITE" --only-binary=:all: --no-compile "$WHEEL[dwdatareader]" pip
find "$SITE" -type d -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$SITE/pyarrow/include" "$SITE/bin"
find "$SITE" -name "*.lib" -delete
# testsuit itself apart in app\ (the small layer), its libraries in Lib\site-packages (the heavy one)
mkdir -p "$BUILD/app"
mv "$SITE/testsuit" "$SITE"/testsuit-*.dist-info "$BUILD/app/"
# the version record under a fixed name: a new app zip unzipped over an old install replaces it, instead of leaving two,
# the old one possibly read for the version. No dash in it: pip (24.1 and later) takes what follows a dash for the version
# and refuses to install anything (a plugin) beside an invalid one; without a dash, it reads the version in METADATA, as
# importlib.metadata does. testsuit.cmd and tsdata.cmd remove the testsuit-app.dist-info of the versions before.
mv "$BUILD"/app/testsuit-*.dist-info "$BUILD/app/testsuit.dist-info"
# the top-level names of Lib/site-packages that go to part 2 of the libraries, the heavy ones of the plots, filters and S3
# (normalized: their dist-info and .libs follow); also, the requirements of testsuit counted in the id of part 2
HEAVY="scipy matplotlib mpl_toolkits plotly pillow pil boto3 botocore s3transfer lxml fonttools contourpy kiwisolver cycler narwhals jmespath pyparsing"
# what each part of the libraries is: the hash of what the wheel requires of it (not of the versions pip found today), and of
# the Python. Part 1 (the Python and the rest): the requirements not in HEAVY, dwdatareader and pip. Part 2: the requirements
# in HEAVY, and numpy, which its compiled libraries are built against (a new numpy may need new ones). One id per part: a
# change of what testsuit requires of one part leaves the other one as it is, nothing new to download for it
read -r DEPS1_ID DEPS2_ID < <(python - "$WHEEL" "$PY_VERSION" "$HEAVY" <<'PY'
import hashlib, re, sys, zipfile
wheel = zipfile.ZipFile(sys.argv[1])
meta = wheel.read(next(n for n in wheel.namelist() if n.endswith(".dist-info/METADATA"))).decode()
heavy = {h.replace("_", "") for h in sys.argv[3].split()}
def name(line):
    return re.sub(r"[-_.]", "", re.match(r"Requires-Dist:\s*([A-Za-z0-9._-]+)", line).group(1).lower())
requires = sorted(line for line in meta.splitlines() if line.startswith("Requires-Dist:"))
part1 = [r for r in requires if name(r) not in heavy]
part2 = [r for r in requires if name(r) in heavy or name(r) == "numpy"]
def digest(*lines):
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:10]
print(digest(sys.argv[2], "dwdatareader", "pip", *part1), digest("part2", sys.argv[2], *part2))
PY
)
DEPS2_ID="${DEPS2_ID%$'\r'}"   # the Python of Windows ends its line with \r\n
[ -n "${DEPS2_ID:-}" ] || { echo "the ids of the libraries could not be computed" >&2; exit 1; }
echo "libraries ids: part 1 $DEPS1_ID, part 2 $DEPS2_ID"
printf '%s %s\n' "$DEPS1_ID" "$DEPS2_ID" > "$BUILD/app/deps-needed.txt"
printf 'The libraries of part 1 (the Python and Lib\\site-packages but those of part 2) of this folder, id %s: see app\\deps-needed.txt.\n' "$DEPS1_ID" > "$BUILD/deps-part1-$DEPS1_ID.txt"
printf 'The libraries of part 2 (scipy, matplotlib, plotly, boto3... in Lib\\site-packages) of this folder, id %s: see app\\deps-needed.txt.\n' "$DEPS2_ID" > "$BUILD/deps-part2-$DEPS2_ID.txt"
cp "$HERE/tsdata.cmd" "$HERE/testsuit.cmd" "$HERE/create-shortcut.cmd" "$HERE/create-shortcut_legacy.ps1" "$HERE/testsuit_legacy.ico" "$BUILD/"
# the settings for a personal local use, copied to %APPDATA%\testsuit\testsuit.toml by testsuit.cmd when there is none
cp "$ROOT/src/testsuit/app/samples/testsuit-local.toml" "$BUILD/testsuit-local.toml"
# the count of Python modules a start of the app loads in its local use (the exploit mode), the total of the progress bar
# that a very first start shows (testsuit --background): measured by starting it once from this folder, its own Python and
# libraries, then the compiled files that start wrote removed (the zips hold none)
COUNT="$(mktemp -d)"
COUNT_W="$(cygpath -w "$COUNT" 2>/dev/null || echo "$COUNT")"
printf 'modes = ["exploit"]\n[ui]\nlisten = "127.0.0.1:8659"\nbrowser = false\n' > "$COUNT/testsuit.toml"
APPDATA="$COUNT_W" TESTSUIT_CONFIG="$COUNT_W\\testsuit.toml" "$BUILD/python.exe" -m testsuit.app --background --no-browser
APPDATA="$COUNT_W" TESTSUIT_CONFIG="$COUNT_W\\testsuit.toml" "$BUILD/python.exe" -m testsuit.app stop
grep -E '^exploit [0-9]+' "$COUNT/testsuit/testsuit-startup.txt" > "$BUILD/app/testsuit/app/startup-modules.txt"
echo "a start loads $(cut -d' ' -f2 "$BUILD/app/testsuit/app/startup-modules.txt") modules"
find "$BUILD" -type d -name __pycache__ -prune -exec rm -rf {} +
rm -rf "$COUNT"
cp "$ROOT/LICENSE" "$BUILD/LICENSE.txt"
cp "$HERE/README.txt" "$BUILD/README.txt"
du -sh "$BUILD"

# one folder in the zip (testsuit/install, see FOLDER): nothing to install, so nothing for Windows to ask (unzip anywhere
# writable). The full edition is layered, all zips of that same folder: the app zip (testsuit, its web UI, the launchers: a few MB, the only one to download
# for a new version of testsuit) and the libraries in two zips, each under MAX_PART_MB (a download limit: companies' proxies
# cap what a file may weigh): part 1 is the Python and the libraries of the data formats (tsdata alone runs with them),
# part 2 the heavy libraries of the plots, filters and S3 (scipy, matplotlib, plotly, boto3...).
TSVERSION="${VERSION//+/_}"
MAX_PART_MB="${MAX_PART_MB:-115}"
rm -f installer-out/"$NAME"-*.zip
python - "$BUILD" "installer-out/$NAME-deps-$DEPS1_ID-Windows-x86_64" "installer-out/$NAME-deps-$DEPS2_ID-Windows-x86_64" \
    "installer-out/$NAME-$TSVERSION-Windows-x86_64-app.zip" "$FOLDER" "$EDITION" "$MAX_PART_MB" "$HEAVY" <<'PY'
import re, sys, zipfile
from pathlib import Path
src, stem1, stem2, app_zip, folder, edition, limit = (Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5],
                                                       sys.argv[6], int(sys.argv[7]))
HEAVY = set(sys.argv[8].split())
APP_FILES = {"tsdata.cmd", "testsuit.cmd", "create-shortcut.cmd", "create-shortcut_legacy.ps1", "testsuit_legacy.ico", "README.txt", "LICENSE.txt",
             "testsuit-local.toml"}


def part_of(rel: Path) -> int:
    """0: the app zip, 1 and 2: the libraries."""
    parts = rel.parts
    if edition != "full":
        return 1
    if parts[0] == "app" or rel.as_posix() in APP_FILES:
        return 0
    if len(parts) == 1 and parts[0].startswith("deps-part2-"):
        return 2
    if parts[:2] != ("Lib", "site-packages") or len(parts) < 3:
        return 1
    name = re.split(r"[-.]", parts[2], maxsplit=1)[0].lower().replace("_", "")
    return 2 if name in {h.replace("_", "") for h in HEAVY} else 1


names = [f"{stem1}.zip"] if edition != "full" else [app_zip, f"{stem1}-part1-of-2.zip", f"{stem2}-part2-of-2.zip"]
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
