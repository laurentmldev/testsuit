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

"""The description document of a test definition (SPEC section 5.2.1): a Markdown file, ``description_file``,
that may show pictures, link files and include other documents::

    # Speed regulation test

    The train runs on {{ bench.name }} at {{ speed.target }} km/h.     # keys, rendered at generation

    ![The bench](images/bench.jpg)                                      # a picture of the tests repository
    ![Wiring](https://wiki.example.org/wiring.png)                      # a picture on the web
    See the [procedure](docs/procedure.pdf).                            # a link to a file: shipped with it

    @include{docs/safety.md}                                            # Markdown, included (its keys rendered)
    @include{{{ speed_profiles.path }}/profile.csv}                     # a text file of a dataset of the baseline
    @include{workspace:specs/STS-12.docx}                               # an Office file, root of the repository
    @include{https://example.org/spec.pdf}                              # a PDF on the web

A target is a web address (``http(s)://``), else a local path: relative to the file that names it, absolute
(the file system of the host that generates), ``workspace:<path>`` (relative to the root of the tests repository,
the git work tree of the test definition) or ``file://``. The datasets of the baseline are reached with their key,
``{{ <dataset>.path }}/<path>``. ``@include{...}`` stands alone on its line; it includes Markdown (``.md``,
``.markdown``), text (shown as a code block), a picture, a PDF or an Office document (Word, Excel, PowerPoint,
OpenDocument), any other file being linked.

Two halves, so that the run report and the UI share them:

- **collect** (generation, Editor preview): the main file and every included Markdown file are rendered with the
  datapack keys, and each local target is copied under ``definition/description/`` (``description.md`` and
  ``files/``), its reference rewritten to the copy. Remote targets stay as written. A local target that is missing
  is a problem (it fails the generation).
- **render**: that folder as one HTML fragment, local contents always embedded (``data:`` URIs), remote ones kept
  as links fetched by the page when it is opened, or fetched now and embedded (``inline_remote``), so that the
  document is self-sufficient. PDF pages become pictures (pypdfium2), Office documents are converted by LibreOffice
  when installed, else by mammoth (Word), openpyxl (Excel) or python-pptx (PowerPoint) when installed; else they are
  only linked. Raw HTML in the Markdown is shown as text, never interpreted.
"""
from __future__ import annotations

import base64
import hashlib
import html
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit

DESCRIPTION_DIR = "description"        # under definition/ of a datapack
MAIN = "description.md"
FILES = "files"

INCLUDE_RE = re.compile(r"^[ \t]{0,3}@include\{[ \t]*(?P<target>[^\n]*?)[ \t]*\}[ \t]*$", re.M)
# a target: <with spaces> or without; an optional "title"
_TARGET = r"\(\s*(?:<(?P<angled>[^>\n]+)>|(?P<target>[^)\s<>]+))(?:\s+\"[^\"\n]*\")?\s*\)"
IMAGE_RE = re.compile(r"!\[[^\]\n]*\]" + _TARGET)
LINK_RE = re.compile(r"(?<![!\\])\[[^\]\n]*\]" + _TARGET)
NESTED_RE = re.compile(r"\[!\[[^\]\n]*\]\([^)\n]*\)\]" + _TARGET)
FENCE_RE = re.compile(r"^[ \t]{0,3}(```+|~~~+)[^\n]*\n.*?(?:^[ \t]{0,3}\1[ \t]*$|\Z)", re.M | re.S)
CODE_SPAN_RE = re.compile(r"(`+)[^\n]*?\1")

MARKDOWN_EXT = {".md", ".markdown", ".mdown", ".mkd"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".bmp", ".ico", ".avif"}
PDF_EXT = {".pdf"}
WORD_EXT = {".docx", ".doc", ".odt", ".rtf"}
EXCEL_EXT = {".xlsx", ".xlsm", ".xls", ".ods"}
SLIDES_EXT = {".pptx", ".ppt", ".odp"}
OFFICE_EXT = WORD_EXT | EXCEL_EXT | SLIDES_EXT
TEXT_EXT = {".txt", ".text", ".log", ".csv", ".tsv", ".yml", ".yaml", ".json", ".toml", ".ini", ".cfg", ".conf",
            ".xml", ".py", ".sh", ".bash", ".ps1", ".bat", ".c", ".h", ".cpp", ".hpp", ".js", ".ts", ".java",
            ".sql", ".html", ".htm", ".css", ".rst", ".tex", ".m", ".r", ".jl", ".rs", ".go", ".j2", ".jinja",
            ".properties", ".env", ".diff", ".patch", ".dat"}
LANGUAGE = {".yml": "yaml", ".yaml": "yaml", ".json": "json", ".py": "python", ".sh": "bash", ".bash": "bash",
            ".xml": "xml", ".html": "html", ".htm": "html", ".csv": "csv", ".toml": "toml", ".ini": "ini",
            ".sql": "sql", ".js": "javascript", ".ts": "typescript", ".c": "c", ".cpp": "cpp", ".java": "java"}

MAX_DEPTH = 10                         # includes in includes
MAX_FETCH = 50 * 1024 * 1024           # a remote content fetched (inline_remote)
MAX_EMBED = 100 * 1024 * 1024          # a local file embedded as a data: URI (larger: named, not embedded)
MAX_TEXT = 2 * 1024 * 1024             # a text file included (larger: its start)
MAX_PDF_PAGES = 40                     # PDF pages shown as pictures
MAX_SHEET_ROWS, MAX_SHEET_COLS = 500, 60
FETCH_TIMEOUT = 20
CONVERT_TIMEOUT = 180


class DescriptionError(Exception):
    pass


# ── scanning ────────────────────────────────────────────────────────────────

@dataclass
class Ref:
    """A target named by a Markdown text: ``kind`` include, image or link; ``start``/``end``: the span of the target
    in the text; ``line``: 1-based."""
    kind: str
    target: str
    start: int
    end: int
    line: int


def _masked(text: str) -> str:
    """The text with its code blocks and code spans blanked (same length): what they show is not a reference."""
    def blank(m: re.Match) -> str:
        return re.sub(r"[^\n]", " ", m.group(0))
    return CODE_SPAN_RE.sub(blank, FENCE_RE.sub(blank, text))


def scan(text: str) -> list[Ref]:
    """The includes, pictures and links of a Markdown text, in order, outside code blocks and code spans."""
    masked = _masked(text)
    refs: list[Ref] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, m: re.Match) -> None:
        group = "angled" if "angled" in m.groupdict() and m.group("angled") is not None else "target"
        start, end = m.span(group)
        if any(a <= m.start() < b for a, b in taken) or any(r.start == start for r in refs):
            return
        taken.append(m.span())
        refs.append(Ref(kind, text[start:end], start, end, text.count("\n", 0, start) + 1))

    for m in INCLUDE_RE.finditer(masked):
        add("include", m)
    for m in IMAGE_RE.finditer(masked):
        add("image", m)
    for m in LINK_RE.finditer(masked):
        add("link", m)
    # a picture inside a link ([![alt](pic)](target)): both kept
    for m in NESTED_RE.finditer(masked):
        start, end = m.span("angled" if m.group("angled") is not None else "target")
        if not any(r.start == start for r in refs):
            refs.append(Ref("link", text[start:end], start, end, text.count("\n", 0, start) + 1))
    return sorted(refs, key=lambda r: r.start)


def kind_of(target: str) -> str:
    """``remote`` (a web address), ``anchor`` (``#...``), ``other`` (mailto:, data:... left as they are), else
    ``local``."""
    t = target.strip()
    if re.match(r"^https?://", t, re.I):
        return "remote"
    if t.startswith("#"):
        return "anchor"
    if t.lower().startswith(("file:", "workspace:")):
        return "local"
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]+:", t) and not re.match(r"^[a-zA-Z]:[\\/]", t):
        return "other"
    return "local"


def _split_fragment(target: str) -> tuple[str, str]:
    if "#" in target and kind_of(target) == "local":
        path, frag = target.split("#", 1)
        return path, "#" + frag
    return target, ""


def file_type(name: str) -> str:
    """markdown, text, image, pdf, word, excel, slides or other, by the extension of a path or URL."""
    ext = PurePosixPath(urlsplit(name).path if kind_of(name) == "remote" else name).suffix.lower()
    for kind, exts in (("markdown", MARKDOWN_EXT), ("image", IMAGE_EXT), ("pdf", PDF_EXT), ("word", WORD_EXT),
                       ("excel", EXCEL_EXT), ("slides", SLIDES_EXT), ("text", TEXT_EXT)):
        if ext in exts:
            return kind
    return "other"


def resolve_local(target: str, base_dir: Path, root: Path | None) -> Path:
    """The path of a local target named in a file of ``base_dir``."""
    t = unquote(target.strip()) if "%" in target else target.strip()
    if t.lower().startswith("file:"):
        u = urlsplit(t)
        p = unquote(u.path)
        if re.match(r"^/[a-zA-Z]:/", p):           # file:///C:/...
            p = p[1:]
        return Path(p)
    if t.lower().startswith("workspace:"):
        rel = t.split(":", 1)[1].lstrip("/\\")
        return (root or base_dir) / rel
    p = Path(os.path.expanduser(t))
    return p if p.is_absolute() else base_dir / p


# ── collect: into definition/description/ ────────────────────────────────────

@dataclass
class Collected:
    """What :func:`collect` did: the files copied (source -> path in the folder), the remote targets left as they
    are, the problems (missing files, keys that do not render, cycles) and warnings."""
    folder: Path
    files: dict[str, str] = field(default_factory=dict)
    remote: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    refs: list[dict] = field(default_factory=list)


def collect(main: Path, out_dir: Path, render: Callable[[str, str], str] | None = None, root: Path | None = None,
            shown: Callable[[Path], str] | None = None, unchecked: Callable[[str], bool] | None = None,
            copy: bool = True) -> Collected:
    """Copy the description ``main`` into ``out_dir`` (``description.md``, its local contents under ``files/``),
    each Markdown file rendered by ``render(text, where)`` (the datapack keys) and its local targets rewritten to
    the copies. ``root``: the folder of ``workspace:`` targets. ``shown``: how a path is named in the messages.
    ``unchecked(path)``: a target that cannot be checked yet (a dataset folder before it is imported): a warning,
    not a problem. ``copy=False``: only the Markdown files are written (the checks of the Editor)."""
    shown = shown or (lambda p: p.as_posix())
    out = Collected(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names: dict[str, str] = {}                 # resolved source -> its name under files/
    used: set[str] = set()

    def name_for(source: Path) -> str:
        key = str(source.resolve())
        if key in names:
            return names[key]
        stem, suffix = source.stem or "file", source.suffix
        stem = re.sub(r"[^\w.-]+", "_", stem)[:80] or "file"
        name, n = f"{stem}{suffix}", 2
        while name.lower() in used:
            name, n = f"{stem}_{n}{suffix}", n + 1
        used.add(name.lower())
        names[key] = name
        return name

    def process(source: Path, target_rel: str, stack: list[str], depth: int) -> None:
        where = shown(source)
        try:
            text = source.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            out.problems.append(f"description: '{where}' is not UTF-8 text")
            return
        except OSError as e:
            out.problems.append(f"description: '{where}' cannot be read ({e.strerror or e})")
            return
        if render is not None:
            try:
                text = str(render(text, where))
            except Exception as e:                       # a key missing: said, the text kept as written
                out.problems.append(f"description: {e}")
        here = PurePosixPath(target_rel).parent
        pieces: list[str] = []
        last = 0
        for ref in scan(text):
            kind = kind_of(ref.target)
            entry = {"file": where, "line": ref.line, "kind": ref.kind, "target": ref.target, "type": kind}
            out.refs.append(entry)
            if kind == "remote":
                out.remote.append({"file": where, "line": ref.line, "kind": ref.kind, "url": ref.target})
                continue
            if kind != "local":
                continue
            path_part, frag = _split_fragment(ref.target)
            if not path_part:
                continue
            path = resolve_local(path_part, source.parent, root)
            label = f"description: {ref.kind} '{ref.target}' ({where}, line {ref.line})"
            if unchecked is not None and unchecked(str(path)):
                out.warnings.append(f"{label}: not checked before generation (a dataset folder)")
                continue
            if path.is_dir():
                out.problems.append(f"{label} is a folder: name a file")
                continue
            if not path.is_file():
                out.problems.append(f"{label} not found")
                continue
            name = name_for(path)
            dest_rel = f"{FILES}/{name}"
            entry["copied"] = dest_rel
            if ref.kind == "include" and file_type(name) == "markdown":
                key = str(path.resolve())
                if key in stack:
                    out.problems.append(f"{label}: included in itself ({' > '.join(Path(s).name for s in stack + [key])})")
                    continue
                if depth >= MAX_DEPTH:
                    out.problems.append(f"{label}: more than {MAX_DEPTH} levels of includes")
                    continue
                if dest_rel not in out.files.values():
                    out.files[key] = dest_rel
                    process(path, dest_rel, stack + [key], depth + 1)
            elif dest_rel not in out.files.values():
                if copy:
                    (out_dir / dest_rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, out_dir / dest_rel)
                out.files[str(path.resolve())] = dest_rel
            rel = os.path.relpath(dest_rel, here.as_posix() or ".").replace(os.sep, "/")
            pieces.append(text[last:ref.start])
            pieces.append(rel + frag if " " not in rel else f"{rel}{frag}".replace(" ", "%20"))
            last = ref.end
        pieces.append(text[last:])
        dest = out_dir / target_rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("".join(pieces), encoding="utf-8")

    if not main.is_file():
        out.problems.append(f"description file '{shown(main)}' not found")
        return out
    out.files[str(main.resolve())] = MAIN
    process(main, MAIN, [str(main.resolve())], 0)
    return out


def description_dir(datapack_dir: Path) -> Path:
    return Path(datapack_dir) / "definition" / DESCRIPTION_DIR


# ── render: one HTML fragment ───────────────────────────────────────────────

STYLE = """
.tsd-description{font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;color:inherit;max-width:100%;overflow-wrap:anywhere}
.tsd-description img{max-width:100%;height:auto}
.tsd-description table{border-collapse:collapse;margin:.6em 0}
.tsd-description th,.tsd-description td{border:1px solid rgba(128,128,128,.45);padding:3px 8px;vertical-align:top}
.tsd-description pre{background:rgba(128,128,128,.12);padding:8px 10px;border-radius:4px;overflow:auto;max-height:40em}
.tsd-description code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:.92em}
.tsd-description blockquote{border-left:3px solid rgba(128,128,128,.5);margin:.6em 0;padding:0 .8em;opacity:.9}
.tsd-description .tsd-include{margin:.8em 0}
.tsd-description .tsd-caption{font-size:.85em;opacity:.75;margin:.2em 0}
.tsd-description .tsd-page{display:block;margin:.4em auto;border:1px solid rgba(128,128,128,.4);box-shadow:0 1px 3px rgba(0,0,0,.15);background:#fff}
.tsd-description .tsd-note{font-size:.85em;padding:4px 8px;border-left:3px solid #c80;background:rgba(200,136,0,.08);margin:.4em 0}
.tsd-description .tsd-remote iframe{width:100%;border:0;min-height:3em}
.tsd-description object.tsd-pdf{width:100%;height:80vh;border:1px solid rgba(128,128,128,.4)}
.tsd-description .tsd-office h4{margin:.8em 0 .3em}
.tsd-description .tsd-slide{border:1px solid rgba(128,128,128,.4);border-radius:4px;padding:6px 12px;margin:.6em 0}
""".strip()

REMOTE_SCRIPT = """
(function(){
  function md(t){ try { return new showdown.Converter({tables:true,strikethrough:true,tasklists:true,ghCodeBlocks:true}).makeHtml(t); }
                  catch(e){ var d=document.createElement('pre'); d.textContent=t; return d.outerHTML; } }
  document.querySelectorAll('.tsd-description .tsd-remote[data-src]').forEach(function(box){
    var src=box.getAttribute('data-src'), kind=box.getAttribute('data-kind');
    fetch(src).then(function(r){ if(!r.ok) throw new Error('HTTP '+r.status); return r.text(); }).then(function(t){
      var body=box.querySelector('.tsd-remote-body');
      if(kind==='markdown'){
        var f=document.createElement('iframe'); f.setAttribute('sandbox','allow-same-origin allow-popups');
        f.srcdoc='<!doctype html><base href="'+src.replace(/"/g,'&quot;')+'" target="_blank"><style>body{margin:0;font:15px/1.5 system-ui,sans-serif}img{max-width:100%}</style>'+md(t);
        f.onload=function(){ try { f.style.height=(f.contentDocument.documentElement.scrollHeight+4)+'px'; } catch(e){} };
        body.replaceChildren(f);
      } else { var p=document.createElement('pre'); p.textContent=t; body.replaceChildren(p); }
    }).catch(function(e){ var n=box.querySelector('.tsd-remote-body'); n.textContent='not fetched: '+e.message+' (offline, or the server does not allow it: open the link)'; });
  });
})();
""".strip()


def _esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def _mime(name: str) -> str:
    ext = PurePosixPath(name).suffix.lower()
    return {".svg": "image/svg+xml", ".webp": "image/webp", ".avif": "image/avif", ".md": "text/markdown",
            ".yml": "text/yaml", ".yaml": "text/yaml"}.get(ext) or mimetypes.guess_type(name)[0] or "application/octet-stream"


def _data_uri(data: bytes, name: str) -> str:
    return f"data:{_mime(name)};base64,{base64.b64encode(data).decode('ascii')}"


def _note(text: str) -> str:
    return f'<div class="tsd-note">{_esc(text)}</div>'


@dataclass
class _Source:
    """A content to show: its bytes (None: not fetched, a remote one kept as a link), its name, its URL."""
    name: str
    data: bytes | None = None
    url: str | None = None
    base: Path | None = None              # the folder of a local Markdown file (its own relative targets)


class Renderer:
    """Renders the Markdown files of a description folder as HTML. ``inline_remote``: remote contents fetched now
    and embedded, else linked (pictures loaded by the page, includes fetched by a script when the page opens)."""

    def __init__(self, folder: Path, inline_remote: bool = False, fetch: Callable[[str], bytes] | None = None) -> None:
        self.folder = Path(folder)
        self.inline_remote = inline_remote
        self.fetch = fetch or fetch_url
        self.needs_script = False
        self.notes: list[str] = []
        self._fetched: dict[str, bytes | Exception] = {}

    # contents

    def _get_remote(self, url: str) -> bytes:
        got = self._fetched.get(url)
        if got is None:
            try:
                got = self.fetch(url)
            except Exception as e:
                got = e
            self._fetched[url] = got
        if isinstance(got, Exception):
            raise got
        return got

    def _local(self, target: str, base: Path) -> Path | None:
        path_part, _ = _split_fragment(target)
        path = (base / unquote(path_part)).resolve()
        try:
            path.relative_to(self.folder.resolve())
        except ValueError:                             # outside the folder: not shipped
            return None
        return path if path.is_file() else None

    def _bytes_of(self, target: str, base: Path, remote_base: str | None) -> _Source | None:
        """The content a target names, from the folder or (remote) the web."""
        kind = kind_of(target)
        if kind == "local" and remote_base:              # a relative target of a remote Markdown file
            target, kind = urljoin(remote_base, target), "remote"
        if kind == "remote":
            name = PurePosixPath(urlsplit(target).path).name or target
            if not self.inline_remote:
                return _Source(name, None, target)
            try:
                return _Source(name, self._get_remote(target), target)
            except Exception as e:
                self.notes.append(f"{target}: not fetched ({e})")
                return _Source(name, None, target)
        if kind != "local":
            return None
        path = self._local(target, base)
        if path is None:
            return None
        size = path.stat().st_size
        if size > MAX_EMBED:
            return _Source(path.name, None, None, path.parent)
        return _Source(path.name, path.read_bytes(), None, path.parent)

    # HTML

    def markdown_html(self, text: str, base: Path, remote_base: str | None = None, depth: int = 0) -> str:
        import markdown
        includes: list[str] = []
        masked = _masked(text)
        # the includes, found outside code, replaced by a paragraph of their own
        pieces, last = [], 0
        for m in INCLUDE_RE.finditer(masked):
            pieces.append(text[last:m.start()])
            includes.append(text[m.start("target"):m.end("target")])
            pieces.append(f"\n\nTSDINCLUDE{len(includes) - 1:04d}X\n\n")
            last = m.end()
        pieces.append(text[last:])
        md = markdown.Markdown(extensions=["tables", "fenced_code", "footnotes", "def_list", "abbr", "sane_lists",
                                           "toc"], output_format="html")
        # raw HTML is shown as text: a description never brings scripts nor styles into the page
        md.preprocessors.deregister("html_block")
        md.inlinePatterns.deregister("html")
        md.treeprocessors.register(_Targets(md, self, base, remote_base), "tsd_targets", 1)
        body = md.convert("".join(pieces))
        for index, target in enumerate(includes):
            rendered = self.include_html(target, base, remote_base, depth)
            body = re.sub(rf"<p>\s*TSDINCLUDE{index:04d}X\s*</p>", lambda _m, r=rendered: r, body)
            body = body.replace(f"TSDINCLUDE{index:04d}X", rendered)
        return body

    def include_html(self, target: str, base: Path, remote_base: str | None, depth: int) -> str:
        if depth >= MAX_DEPTH:
            return _note(f"{target}: more than {MAX_DEPTH} levels of includes")
        source = self._bytes_of(target, base, remote_base)
        if source is None:
            return _note(f"{target}: not found in the description")
        ftype = file_type(source.url or source.name)
        caption = f'<div class="tsd-caption">{_esc(source.url or source.name)}</div>'
        if source.data is None and source.url:
            return self.remote_html(source, ftype)
        if source.data is None:
            return _note(f"{source.name}: too large to be embedded ({MAX_EMBED // (1024 * 1024)} MB at most)")
        data = source.data
        if ftype == "markdown":
            text = data.decode("utf-8-sig", errors="replace")
            inner = self.markdown_html(text, source.base or base, source.url if source.url else None, depth + 1)
            return f'<div class="tsd-include tsd-md">{inner}</div>'
        if ftype == "image":
            return f'<figure class="tsd-include"><img src="{_data_uri(data, source.name)}" alt="{_esc(source.name)}">{caption}</figure>'
        if ftype == "pdf":
            return f'<div class="tsd-include">{caption}{pdf_html(data, source.name)}</div>'
        if ftype in ("word", "excel", "slides"):
            return f'<div class="tsd-include">{caption}{office_html(data, source.name)}</div>'
        if ftype == "text" or _looks_text(data):
            return f'<div class="tsd-include">{caption}{text_html(data, source.name)}</div>'
        return f'<div class="tsd-include">{_download(data, source.name)}</div>'

    def remote_html(self, source: _Source, ftype: str) -> str:
        url = _esc(source.url)
        link = f'<a href="{url}" target="_blank" rel="noopener">{url}</a>'
        if ftype == "image":
            return f'<figure class="tsd-include"><img src="{url}" alt="{_esc(source.name)}"><div class="tsd-caption">{link}</div></figure>'
        if ftype == "pdf":
            return (f'<div class="tsd-include"><div class="tsd-caption">{link}</div>'
                    f'<object class="tsd-pdf" data="{url}" type="application/pdf">{link}</object></div>')
        if ftype in ("markdown", "text"):
            self.needs_script = True
            return (f'<div class="tsd-include tsd-remote" data-src="{url}" data-kind="{ftype}">'
                    f'<div class="tsd-caption">{link}</div><div class="tsd-remote-body">{_esc("fetched when the page opens")}</div></div>')
        return f'<div class="tsd-include tsd-caption">{link}</div>'

    def target_url(self, target: str, base: Path, remote_base: str | None, image: bool) -> tuple[str, str | None]:
        """What an ``img`` ``src`` or an ``a`` ``href`` becomes: a data: URI for a local content, the address
        of a remote one (or its data: URI when fetched); with the name to download it as."""
        kind = kind_of(target)
        if kind in ("anchor", "other") and not remote_base:
            return (target if not target.lower().startswith(("javascript:", "vbscript:")) else "#"), None
        if kind == "remote" or remote_base:
            url = urljoin(remote_base, target) if remote_base else target
            if image and self.inline_remote:
                source = self._bytes_of(url, base, None)
                if source is not None and source.data is not None:
                    return _data_uri(source.data, source.name), None
            return url, None
        source = self._bytes_of(target, base, None)
        if source is None:
            self.notes.append(f"{target}: not found in the description")
            return "#", None
        if source.data is None:
            self.notes.append(f"{source.name}: too large to be embedded")
            return "#", None
        return _data_uri(source.data, source.name), source.name

    def render(self, main: str = MAIN) -> str:
        path = self.folder / main
        text = path.read_text(encoding="utf-8-sig")
        body = self.markdown_html(text, path.parent)
        notes = "".join(_note(n) for n in dict.fromkeys(self.notes))
        script = ""
        if self.needs_script:
            script = f"<script>{_showdown()}</script><script>{REMOTE_SCRIPT}</script>"
        return f'<div class="tsd-description"><style>{STYLE}</style>{body}{notes}{script}</div>'


def _markdown_treeprocessor():
    from markdown.treeprocessors import Treeprocessor
    return Treeprocessor


class _Targets(_markdown_treeprocessor()):
    """Rewrites the ``src`` of pictures and the ``href`` of links to what the renderer embeds."""

    def __init__(self, md, renderer: Renderer, base: Path, remote_base: str | None) -> None:
        super().__init__(md)
        self.renderer, self.base, self.remote_base = renderer, base, remote_base

    def run(self, root):
        for el in root.iter():
            if el.tag == "img" and el.get("src"):
                url, _ = self.renderer.target_url(el.get("src"), self.base, self.remote_base, True)
                el.set("src", url)
            elif el.tag == "a" and el.get("href"):
                href = el.get("href")
                url, name = self.renderer.target_url(href, self.base, self.remote_base, False)
                el.set("href", url)
                if name:
                    el.set("download", name)
                elif kind_of(url) == "remote":
                    el.set("target", "_blank")
                    el.set("rel", "noopener")
        return None


def _showdown() -> str:
    from importlib.resources import files
    return (files("testsuit.exploit.runner") / "report_libs" / "showdown.min.js").read_text(encoding="utf-8").replace("</script", "<\\/script")


def _looks_text(data: bytes) -> bool:
    head = data[:4096]
    if b"\x00" in head:
        return False
    try:
        head.decode("utf-8")
        return True
    except UnicodeDecodeError as e:
        return e.start > len(head) - 4               # cut in the middle of a character


def _download(data: bytes, name: str) -> str:
    return f'<a class="tsd-download" href="{_data_uri(data, name)}" download="{_esc(name)}">{_esc(name)}</a> <span class="tsd-caption">({_size(len(data))})</span>'


def _size(n: float) -> str:
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n} B"


def text_html(data: bytes, name: str) -> str:
    cut = len(data) > MAX_TEXT
    text = data[:MAX_TEXT].decode("utf-8-sig", errors="replace")
    lang = LANGUAGE.get(PurePosixPath(name).suffix.lower())
    attr = f' class="language-{lang}"' if lang else ""
    out = f"<pre><code{attr}>{_esc(text)}</code></pre>"
    if cut:
        out += _note(f"{name}: its first {_size(MAX_TEXT)} shown, of {_size(len(data))}") + _download(data, name)
    return out


# ── PDF and Office ──────────────────────────────────────────────────────────

def _cache_get(kind: str, data: bytes) -> str | None:
    try:
        from testsuit.netguard import cache_dir
        f = cache_dir() / "description" / f"{kind}-{hashlib.sha256(data).hexdigest()}.html"
        return f.read_text(encoding="utf-8") if f.is_file() else None
    except Exception:
        return None


def _cache_put(kind: str, data: bytes, text: str) -> None:
    try:
        from testsuit.netguard import cache_dir
        folder = cache_dir() / "description"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{kind}-{hashlib.sha256(data).hexdigest()}.html").write_text(text, encoding="utf-8")
    except Exception:
        pass


def pdf_pages(data: bytes, max_pages: int = MAX_PDF_PAGES, scale: float = 1.5) -> tuple[list[bytes], int] | None:
    """The pages of a PDF as PNG pictures (pypdfium2), with the number of pages; None without pypdfium2."""
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None
    import io
    doc = pdfium.PdfDocument(data)
    try:
        total = len(doc)
        pages = []
        for index in range(min(total, max_pages)):
            page = doc[index]
            try:
                image = page.render(scale=scale).to_pil()
                buf = io.BytesIO()
                image.save(buf, format="PNG", optimize=True)
                pages.append(buf.getvalue())
            finally:
                page.close()
        return pages, total
    finally:
        doc.close()


def pdf_html(data: bytes, name: str, original: tuple[bytes, str] | None = None) -> str:
    """A PDF: its pages as pictures, else the PDF embedded (the browser's viewer); with a link to download it (or
    the ``original`` it was converted from)."""
    return _pdf_view(data, name) + _download(*(original or (data, name)))


def _pdf_view(data: bytes, name: str) -> str:
    cached = _cache_get("pdf", data)
    if cached is not None:
        return cached
    error = ""
    try:
        got = pdf_pages(data)
    except Exception as e:                               # a PDF pdfium cannot read: embedded as it is
        got, error = None, str(e)
    if got is None:
        return (f'<object class="tsd-pdf" data="{_data_uri(data, "x.pdf")}" type="application/pdf">'
                f'{_note(f"{name}: this viewer cannot show PDF files" + (f" ({error})" if error else ""))}</object>')
    pages, total = got
    out = "".join(f'<img class="tsd-page" src="data:image/png;base64,{base64.b64encode(p).decode("ascii")}" '
                  f'alt="{_esc(name)}, page {i + 1}">' for i, p in enumerate(pages))
    if total > len(pages):
        out += _note(f"{name}: {len(pages)} of its {total} pages shown, download it for the others")
    out = f'<div class="tsd-pdfpages">{out}</div>'
    _cache_put("pdf", data, out)
    return out


def soffice() -> str | None:
    """LibreOffice's command line, when installed."""
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    for candidate in (r"C:\Program Files\LibreOffice\program\soffice.exe",
                      r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
                      "/Applications/LibreOffice.app/Contents/MacOS/soffice"):
        if Path(candidate).is_file():
            return candidate
    return None


def office_to_pdf(data: bytes, name: str) -> bytes | None:
    """An Office document converted to PDF by LibreOffice; None when it is not installed or fails."""
    exe = soffice()
    if exe is None:
        return None
    with tempfile.TemporaryDirectory(prefix="tsd-office-") as tmp:
        src = Path(tmp) / ("in" + PurePosixPath(name).suffix.lower())
        src.write_bytes(data)
        profile = Path(tmp) / "profile"
        try:
            subprocess.run([exe, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--norestore",
                            "--convert-to", "pdf", "--outdir", tmp, str(src)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=CONVERT_TIMEOUT, check=False)
        except (OSError, subprocess.SubprocessError):
            return None
        pdf = Path(tmp) / "in.pdf"
        return pdf.read_bytes() if pdf.is_file() else None


def office_html(data: bytes, name: str) -> str:
    """An Office document: converted to PDF by LibreOffice (its pages as pictures), else to HTML by mammoth (Word),
    openpyxl (Excel) or python-pptx (PowerPoint); else linked only."""
    cached = _cache_get("office", data)
    if cached is not None:
        return cached + _download(data, name)
    pdf = office_to_pdf(data, name)
    if pdf is not None:
        out = _pdf_view(pdf, name)
        if "tsd-pdfpages" in out:                         # pictures: kept for the next time
            _cache_put("office", data, out)
        return out + _download(data, name)
    ext = PurePosixPath(name).suffix.lower()
    out = None
    try:
        if ext == ".docx":
            out = _docx_html(data)
        elif ext in (".xlsx", ".xlsm"):
            out = _xlsx_html(data)
        elif ext == ".pptx":
            out = _pptx_html(data)
    except ImportError:
        out = None
    except Exception as e:
        return _note(f"{name}: cannot be shown ({e})") + _download(data, name)
    if out is None:
        return _note(f"{name}: install LibreOffice to show it here (or mammoth, openpyxl, python-pptx for Word, Excel "
                     "and PowerPoint files)") + _download(data, name)
    out = f'<div class="tsd-office">{out}</div>'
    _cache_put("office", data, out)
    return out + _download(data, name)


def _docx_html(data: bytes) -> str:
    import io

    import mammoth
    result = mammoth.convert_to_html(io.BytesIO(data))
    return _strip_active(result.value)


def _strip_active(text: str) -> str:
    """HTML of a converter without anything active (scripts, event handlers, javascript: links)."""
    text = re.sub(r"<\s*(script|style|iframe|object|embed)\b.*?<\s*/\s*\1\s*>", "", text, flags=re.I | re.S)
    text = re.sub(r"\s+on\w+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", text, flags=re.I)
    return re.sub(r"(href|src)\s*=\s*([\"'])\s*(javascript|vbscript):[^\"']*\2", r'\1="#"', text, flags=re.I)


def _xlsx_html(data: bytes) -> str:
    import io

    import openpyxl
    book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out = []
    try:
        for sheet in book.worksheets:
            rows = []
            for r, row in enumerate(sheet.iter_rows(values_only=True)):
                if r >= MAX_SHEET_ROWS:
                    rows.append(f'<tr><td colspan="{MAX_SHEET_COLS}">{_esc(f"… first {MAX_SHEET_ROWS} rows shown")}</td></tr>')
                    break
                cells = ["" if v is None else str(v) for v in row[:MAX_SHEET_COLS]]
                while cells and cells[-1] == "":
                    cells.pop()
                rows.append("<tr>" + "".join(f"<td>{_esc(c)}</td>" for c in cells) + "</tr>")
            while rows and rows[-1] == "<tr></tr>":
                rows.pop()
            out.append(f"<h4>{_esc(sheet.title)}</h4><table>{''.join(rows)}</table>")
    finally:
        book.close()
    return "".join(out)


def _pptx_html(data: bytes) -> str:
    import io

    from pptx import Presentation
    deck = Presentation(io.BytesIO(data))
    out = []
    for number, slide in enumerate(deck.slides, 1):
        parts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                for para in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in para.runs).strip()
                    if text:
                        parts.append(f"<p>{_esc(text)}</p>")
            elif getattr(shape, "shape_type", None) == 13 and hasattr(shape, "image"):     # a picture
                image = shape.image
                parts.append(f'<img src="{_data_uri(image.blob, "x." + image.ext)}" alt="">')
            elif getattr(shape, "has_table", False):
                rows = "".join("<tr>" + "".join(f"<td>{_esc(c.text)}</td>" for c in row.cells) + "</tr>"
                               for row in shape.table.rows)
                parts.append(f"<table>{rows}</table>")
        out.append(f'<div class="tsd-slide"><div class="tsd-caption">{_esc(f"Slide {number}")}</div>{"".join(parts)}</div>')
    return "".join(out)


# ── fetching ────────────────────────────────────────────────────────────────

def fetch_url(url: str) -> bytes:
    """A remote content, at most MAX_FETCH bytes; a server down is not called again for a while (netguard)."""
    import requests

    from testsuit import netguard
    netguard.check(url)
    try:
        with requests.get(url, timeout=FETCH_TIMEOUT, stream=True, headers={"User-Agent": "testsuit"}) as r:
            if r.status_code in netguard.DOWN_STATUSES:
                netguard.failed(url, f"HTTP {r.status_code}")
            r.raise_for_status()
            chunks, size = [], 0
            for chunk in r.iter_content(65536):
                size += len(chunk)
                if size > MAX_FETCH:
                    raise DescriptionError(f"larger than {MAX_FETCH // (1024 * 1024)} MB")
                chunks.append(chunk)
    except requests.RequestException as e:
        if netguard.is_down_error(e):
            netguard.failed(url, str(e))
        raise
    netguard.answered(url)
    return b"".join(chunks)


# ── entry points ────────────────────────────────────────────────────────────

def render_folder(folder: Path, inline_remote: bool = False, fetch: Callable[[str], bytes] | None = None) -> str | None:
    """The HTML fragment of a description folder (``description.md`` and ``files/``); None without one."""
    folder = Path(folder)
    if not (folder / MAIN).is_file():
        return None
    return Renderer(folder, inline_remote, fetch).render()


def render_description(datapack_dir: Path, inline_remote: bool = False,
                       fetch: Callable[[str], bytes] | None = None) -> str | None:
    """The description of the test definition of a datapack (its folder, unpacked: a run folder) as one HTML
    fragment (a ``<div class="tsd-description">`` with its own style), every local content embedded; remote ones
    linked, or fetched and embedded with ``inline_remote``. None when the test definition has none."""
    return render_folder(description_dir(Path(datapack_dir)), inline_remote, fetch)


def page(fragment: str, title: str = "Description") -> str:
    """A whole HTML page around a fragment (the UI's frame, a download)."""
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>{_esc(title)}</title>'
            '<base target="_blank"><style>body{margin:8px 12px;background:transparent}'
            '@media (prefers-color-scheme: dark){body{color:#ddd}a{color:#8ab4f8}}</style></head>'
            f"<body>{fragment}</body></html>")


def summary(collected: Collected) -> dict[str, Any]:
    """What a collect found, for the API: files copied, remote targets, problems, warnings, references."""
    return {"files": sorted(set(collected.files.values())), "remote": collected.remote, "problems": collected.problems,
            "warnings": collected.warnings, "refs": collected.refs}


def preview(main: Path, render: Callable[[str, str], str] | None = None, root: Path | None = None,
            shown: Callable[[Path], str] | None = None, unchecked: Callable[[str], bool] | None = None,
            inline_remote: bool = False) -> dict[str, Any]:
    """The description as generation would ship it, rendered: ``{html, problems, warnings, files, remote, refs}``
    (the Editor and the Datapacks page)."""
    with tempfile.TemporaryDirectory(prefix="tsd-desc-") as tmp:
        got = collect(main, Path(tmp), render, root, shown, unchecked)
        fragment = render_folder(Path(tmp), inline_remote) if (Path(tmp) / MAIN).is_file() else None
    return {"html": page(fragment) if fragment else None, **summary(got)}

