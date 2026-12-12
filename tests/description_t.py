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

"""The description document of a test definition (sequencer SPEC section 5.2.1): its pictures, links and includes
collected into the datapack, and rendered as one HTML fragment (the Datapacks and Run pages, the run report)."""
import asyncio
import base64
import io
import re
import zipfile
from pathlib import Path

import pytest
import yaml
from sequencer_t import PIPELINE, Bench, write

from testsuit.datatools.datapack import datapack_tools
from testsuit.sequencer import description as desc

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8DwHwAFBQIAX8jx0gAAAABJRU5ErkJggg==")


def tree(root: Path) -> Path:
    """A test definition folder with a description and what it names."""
    write(root / "repo" / "specs" / "STS-12.md", "Spec **STS-12**: the speed is {{ speed }} km/h.\n")
    td = root / "repo" / "tests" / "speed"
    write(td / "docs" / "safety.md", "## Safety\n\n![wiring](../images/wiring.png)\n\n@include{limits.txt}\n")
    write(td / "docs" / "limits.txt", "max <b>120</b>\n")
    (td / "images").mkdir(parents=True, exist_ok=True)
    (td / "images" / "wiring.png").write_bytes(PNG)
    (td / "images" / "bench.png").write_bytes(PNG)
    write(root / "elsewhere" / "note.txt", "an absolute path\n")
    write(td / "description.md", f"""# Speed test on {{{{ bench }}}}

Raw <script>alert(1)</script> HTML is text. See [the limits](docs/limits.txt#top) and [the web](https://example.org).

![The bench](images/bench.png "Bench")

```
@include{{not/included.md}}
![not a picture](nothere.png)
```

Inline `![code](nothere.png)` too.

@include{{docs/safety.md}}

@include{{workspace:specs/STS-12.md}}

@include{{{root / "elsewhere" / "note.txt"}}}

@include{{https://example.org/remote.md}}

![remote](https://example.org/r.png)
""")
    return td


def keys(text: str, where: str) -> str:
    from jinja2 import StrictUndefined, Template
    return Template(text, undefined=StrictUndefined).render(bench="bench_1", speed=42)


def test_scan_skips_code():
    refs = desc.scan('![a](a.png) [l](<b c.md> "t") `![x](x.png)`\n```\n@include{no.md}\n```\n  @include{yes.md}\n'
                     '[![pic](p.png)](big.png)\n')
    assert [(r.kind, r.target, r.line) for r in refs] == [("image", "a.png", 1), ("link", "b c.md", 1),
                                                          ("include", "yes.md", 5), ("image", "p.png", 6),
                                                          ("link", "big.png", 6)]
    assert [desc.kind_of(t) for t in ("https://x.org/a", "#top", "mailto:a@b", "C:\\x\\y.md", "workspace:a", "a/b")] == \
        ["remote", "anchor", "other", "local", "local", "local"]
    assert [desc.file_type(t) for t in ("a.MD", "b.csv", "c.pdf", "d.docx", "e.xlsx", "f.pptx", "g.png", "h.bin",
                                        "https://x.org/s.pdf?x=1")] == \
        ["markdown", "text", "pdf", "word", "excel", "slides", "image", "other", "pdf"]


def test_collect_and_render(tmp_path):
    td = tree(tmp_path)
    out = tmp_path / "out"
    got = desc.collect(td / "description.md", out, keys, root=tmp_path / "repo")
    assert got.problems == [] and got.warnings == []
    assert sorted(got.files.values()) == ["description.md", "files/STS-12.md", "files/bench.png", "files/limits.txt",
                                         "files/note.txt", "files/safety.md", "files/wiring.png"]
    assert [r["url"] for r in got.remote] == ["https://example.org", "https://example.org/remote.md",
                                              "https://example.org/r.png"]
    main = (out / "description.md").read_text()
    assert main.startswith("# Speed test on bench_1") and "[the limits](files/limits.txt#top)" in main
    assert "@include{files/safety.md}" in main and "@include{not/included.md}" in main     # code left as written
    assert "@include{https://example.org/remote.md}" in main
    assert (out / "files" / "safety.md").read_text().startswith("## Safety\n\n![wiring](wiring.png)")
    assert "the speed is 42 km/h" in (out / "files" / "STS-12.md").read_text()      # an included file's keys

    html = desc.render_folder(out)
    body = html.split("</style>", 1)[1]
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body and "<script>alert" not in body
    assert 'download="limits.txt" href="data:text/plain;base64,' in body
    assert '<img alt="The bench" src="data:image/png;base64,' in body
    assert "max &lt;b&gt;120&lt;/b&gt;" in body and "Spec <strong>STS-12</strong>" in body
    assert "an absolute path" in body and "not/included.md" in body
    assert 'class="tsd-include tsd-remote" data-src="https://example.org/remote.md"' in body
    assert '<img alt="remote" src="https://example.org/r.png">' in body
    assert "showdown" in body                               # the remote include fetched by the page

    fetched = []

    def fetch(url: str) -> bytes:
        fetched.append(url)
        if url.endswith(".md"):
            return b"Remote **text** ![rel](pic.png)"
        return PNG
    html = desc.render_folder(out, inline_remote=True, fetch=fetch)
    assert "Remote <strong>text</strong>" in html and "showdown" not in html
    assert sorted(set(fetched)) == ["https://example.org/pic.png", "https://example.org/r.png",
                                    "https://example.org/remote.md"]
    assert "https://example.org/r.png" not in html.replace('href="https://example.org"', "")

    def down(url: str) -> bytes:
        raise OSError("unreachable")
    html = desc.render_folder(out, inline_remote=True, fetch=down)
    assert "not fetched (unreachable)" in html and 'data-src="https://example.org/remote.md"' in html


def test_collect_problems(tmp_path):
    td = tree(tmp_path)
    write(td / "loop.md", "@include{loop2.md}\n![gone](gone.png)\n[folder](docs)\n{{ nokey }}\n")
    write(td / "loop2.md", "@include{loop.md}\n")
    got = desc.collect(td / "loop.md", tmp_path / "out", keys)
    text = "\n".join(got.problems)
    assert "'nokey' is undefined" in text
    assert "included in itself (loop.md > loop2.md > loop.md)" in text
    assert "image 'gone.png' (" in text and "not found" in text
    assert "link 'docs' (" in text and "is a folder" in text
    got = desc.collect(td / "missing.md", tmp_path / "out2")
    assert got.problems == [f"description file '{(td / 'missing.md').as_posix()}' not found"]
    got = desc.collect(td / "description.md", tmp_path / "out3", keys, unchecked=lambda p: "elsewhere" in p)
    assert any("not checked before generation" in w for w in got.warnings)


def test_pdf_and_office(tmp_path, monkeypatch):
    monkeypatch.setattr(desc, "_cache_get", lambda *a: None)
    monkeypatch.setattr(desc, "_cache_put", lambda *a: None)
    monkeypatch.setattr(desc, "soffice", lambda: None)          # the fallbacks, without LibreOffice
    monkeypatch.setattr(desc, "pdf_pages", lambda data: None)
    html = desc.pdf_html(b"%PDF-1.4", "a.pdf")
    assert '<object class="tsd-pdf" data="data:application/pdf;base64,' in html and 'download="a.pdf"' in html
    assert "install LibreOffice" in desc.office_html(b"x", "old.doc")
    openpyxl = pytest.importorskip("openpyxl")
    book = openpyxl.Workbook()
    book.active.title = "Limits"
    book.active.append(["speed", "<max>"])
    book.active.append([10, 120])
    buf = io.BytesIO()
    book.save(buf)
    html = desc.office_html(buf.getvalue(), "limits.xlsx")
    assert "<h4>Limits</h4><table><tr><td>speed</td><td>&lt;max&gt;</td></tr><tr><td>10</td><td>120</td></tr></table>" in html
    assert desc._strip_active('<p onclick="x()">a</p><script>bad()</script><a href="javascript:x">l</a>') == \
        '<p>a</p><a href="#">l</a>'


def test_pdf_pages(tmp_path, monkeypatch):
    pytest.importorskip("pypdfium2")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    monkeypatch.setattr(desc, "_cache_put", lambda *a: None)
    monkeypatch.setattr(desc, "_cache_get", lambda *a: None)
    fig = plt.figure(figsize=(2, 2))
    buf = io.BytesIO()
    fig.savefig(buf, format="pdf")
    plt.close(fig)
    html = desc.pdf_html(buf.getvalue(), "plot.pdf")
    assert html.count('class="tsd-page"') == 1 and "plot.pdf, page 1" in html


def bench_testdef(bench: Bench, name: str, description: str, **extra_files) -> Path:
    folder = bench.dp / "testdef" / name
    write(folder / "values.yml", yaml.safe_dump({"speed": 42}))
    write(folder / "description.md", description)
    for rel, content in extra_files.items():
        path = folder / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content) if isinstance(content, bytes) else path.write_text(content)
    testdef = {"id": name, "name": name, "description_file": "description.md", "setup_file": "../../setup/bench_setup.yml",
               "setup_config": "bench", "dictionaries": ["values.yml"], "pipeline": PIPELINE}
    write(folder / "testdef.yml", yaml.safe_dump(testdef))
    return folder / "testdef.yml"


def test_generation_ships_the_description(tmp_path, monkeypatch):
    monkeypatch.setattr(datapack_tools, "git_state", lambda folder: {"commit": "0" * 40, "tag": None, "clean": False})
    bench = Bench(tmp_path, stages=1)
    testdef = bench_testdef(bench, "described", "# {{ testdef.id }} at {{ speed }}\n\n![b](img/b.png)\n",
                            **{"img/b.png": PNG})
    zip_path = datapack_tools.datapack(testdef, nocheck=True, output_dir=tmp_path / "zips")
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        main = next(n for n in names if n.endswith("/definition/description/description.md"))
        assert z.read(main).decode() == "# described at 42\n\n![b](files/b.png)\n"
        assert any(n.endswith("/definition/description/files/b.png") for n in names)
        record = yaml.safe_load(z.read(next(n for n in names if n.count("/") == 1 and n.endswith("/datapack.yml"))))
    assert record["description"]["file"].endswith("testdef/described/description.md")
    assert [f["path"] for f in record["description"]["files"]] == ["definition/description/description.md",
                                                                   "definition/description/files/b.png"]

    async def main():
        from testsuit.sequencer.api import create_app
        seq = bench.sequencer()
        routes = {(r.path, m): r.endpoint for r in create_app(seq).routes if hasattr(r, "endpoint") for m in r.methods}
        run = seq.submit(zip_path)
        shown = await routes[("/runs/{run_id}", "GET")](run["id"])
        page = await routes[("/runs/{run_id}/description", "GET")](run["id"])
        await seq.close()
        return shown, page.body.decode()
    shown, page = asyncio.run(main())
    assert shown["has_description"] is True
    assert "<h1" in page and "described at 42" in page and 'src="data:image/png;base64,' in page

    bench_testdef(bench, "broken", "![gone](gone.png)\n")
    with pytest.raises(datapack_tools.DatapackError, match="image 'gone.png' .* not found"):
        datapack_tools.datapack(bench.dp / "testdef" / "broken" / "testdef.yml", nocheck=True, output_dir=tmp_path / "zips")


def test_editor_description(tmp_path):
    from editor_t import Repos
    repos = Repos(tmp_path)
    editor = repos.editor
    session = editor.open("workspace0")
    editor.write(session, "testdef/count/description.md",
                 content="# {{ testdef.id }}\n\n![gone](gone.png)\n\n@include{workspace:datapack/setup/files/conf.txt}\n")
    testdef = {"id": "count", "name": "Count", "description_file": "description.md",
               "setup_file": "../../setup/bench_setup.yml", "setup_config": "bench", "pipeline": PIPELINE}
    problems = editor.write(session, "testdef/count/testdef.yml", data=testdef)["problems"]
    found = [p for p in problems if "description" in p["message"]]
    assert len(found) == 1 and found[0]["severity"] == "error" and "image 'gone.png'" in found[0]["message"]
    text = (session.folder / "testdef/count/testdef.yml").read_text()
    assert text.splitlines()[found[0]["line"] - 1].startswith("description_file:")
    got = editor.description(session, "testdef/count/testdef.yml")
    assert got["file"] == "testdef/count/description.md"
    assert re.search(r"<h1[^>]*>count</h1>", got["html"]) and "{{ testdef.id }}" in got["html"]   # conf.txt as written
    synthesis = editor.synthesis(session, "testdef/count/testdef.yml", versions=False, run_checks=False)
    assert synthesis["testdef"]["description_doc"]["file"] == "testdef/count/description.md"
    assert any("gone.png" in p for p in synthesis["problems"])
