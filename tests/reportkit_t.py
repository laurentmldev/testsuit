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

"""What the HTML reports have in common (testsuit.misc.reportkit): checksums, links to files, key values."""
import hashlib
import shutil
from pathlib import Path

import pytest

from testsuit.datatools.datapack.templating import Keys
from testsuit.misc import reportkit

TMP_ROOT = Path("tests/tmp/reportkit")


@pytest.fixture
def tmp_folder(request):
    folder = TMP_ROOT / request.node.name
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    return folder.resolve()


def test_sha256_file_and_checksum_file(tmp_folder):
    report = tmp_folder / "report.html"
    report.write_bytes(b"<html>\xc3\xa9</html>")
    sha, sha_file = reportkit.write_sha256_file(report)
    assert sha == hashlib.sha256(report.read_bytes()).hexdigest() == reportkit.file_sha256(report)
    assert sha_file.name == "report.html.sha256"
    assert sha_file.read_text() == f"{sha}  report.html\n"   # sha256sum -c reads it


def test_file_href(tmp_folder):
    (tmp_folder / "run 1").mkdir()
    log = tmp_folder / "run 1" / "pytest.log"
    log.write_text("x")
    # in the report's folder: relative, so that it still leads to it once the folder is moved or zipped
    assert reportkit.file_href(log, tmp_folder) == "run%201/pytest.log"
    assert reportkit.file_href(tmp_folder / "run 1", tmp_folder) == "run%201/"
    # elsewhere: on the file server when under its root, else a file:// URL
    other = tmp_folder.parent / "elsewhere" / "data.csv"
    assert reportkit.file_href(other, tmp_folder / "run 1", "http://files/x/", tmp_folder.parent) == "http://files/x/elsewhere/data.csv"
    assert reportkit.file_href(other, tmp_folder / "run 1") == other.as_uri()
    assert reportkit.file_href("relative/path", tmp_folder) is None
    assert reportkit.file_href("", tmp_folder) is None
    link = reportkit.file_link_html(log, tmp_folder, "<log>")
    assert 'href="run%201/pytest.log"' in link and "&lt;log&gt;" in link


def test_highlight_values(tmp_folder):
    (tmp_folder / "keys.yml").write_text("bench:\n  max: 2.5\n  name: 'b𝄞 <1>'\n", encoding="utf-8")
    (tmp_folder / "scn.yml").write_text("a: 𝄞 {{ bench.name }}\nb: x > {{ bench.max * 2 }}\n", encoding="utf-8")
    keys = Keys()
    keys.add_file(tmp_folder / "keys.yml")
    values = {}
    text, _ = keys.render_file(tmp_folder / "scn.yml", values=values)
    html = reportkit.highlight_values_html(text, values, keys.origins)
    # UTF-16 offsets (a character out of the BMP counts twice) mapped back to the text
    assert '𝄞 <span class="key-value" title="{{ bench.name }}\nbench.name  ← keys.yml">b𝄞 &lt;1&gt;</span>' in html
    assert 'x &gt; <span class="key-value" title="{{ bench.max * 2 }}\nbench.max  ← keys.yml">5.0</span>' in html
    # a part of the text only
    start = text.index("b:")
    assert reportkit.highlight_values_html(text, values, None, start).startswith("b: x &gt; <span")
    assert reportkit.highlight_values_html(text, None) == text.replace(">", "&gt;").replace("<", "&lt;")
