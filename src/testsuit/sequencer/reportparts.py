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


"""The parts of a run report that read more than the run record (SPEC section 11.2): the configuration the run used
(its snapshot, a diagram and a table linked by hovering), its issues, its baseline with local changes, its input and
output files with their checksums; and the style and script of the report."""
from __future__ import annotations

import hashlib
import html
import zipfile
from pathlib import Path

from testsuit.sequencer.campaigns import a

DIFF_SHOWN_MAX = 1_000_000            # a difference longer than this is cut in the report
HASH_MAX = 200 * 10**6                # a file larger than this, not in the BagIt manifest, is not hashed for a report
KIND_ORDER = {"input": 0, "input_modified": 1, "output": 2, "http": 3}
e = html.escape


# ── configuration ──────────────────────────────────────────────────────────

def configuration_snapshot(lab, binding: dict | None) -> dict:
    """The stages and components a binding uses, as the lab describes them now: {stages: [{slot, id, type,
    description}], components: [{slot, id, label, role, role_description, class, description, serial, stages}]}.
    Kept in the run part of the results baseline (``configuration``), so that a report shows them as they were."""
    binding = binding or {}
    inv = lab.inventory
    stages = []
    for slot, sid in (binding.get("stage_slots") or {}).items():
        st = inv.stages.get(sid)
        stages.append({"slot": slot, "id": sid, "type": st.type if st else "", "description": st.description if st else ""})
    components = []
    for slot, cid in (binding.get("slots") or {}).items():
        c = inv.components.get(cid)
        role = c.role if c is not None else ""
        rdef = lab.library.roles.get(role) if role else None
        components.append({
            "slot": slot, "id": cid, "label": c.label if c is not None else cid, "role": role,
            "role_description": rdef.description if rdef is not None else "",
            "class": c.extends if c is not None else "", "description": c.description if c is not None else "",
            "serial": str(getattr(c, "serial", "") or "") if c is not None else "",
            "stages": list(c.stages) if c is not None else []})
    return {"stages": stages, "components": components}


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: n - 1] + "…"


def configuration_svg(conf: dict, apart: tuple[str, str] = ("other components", "not in a stage of the run")) -> str:
    """The stages used, each a frame holding its components (a component of several stages in each), the others
    apart; each component shows its id, slot, role and serial number. No arrow: the sequencer's own links are left
    out. Every component carries data-comp, for the table to highlight it."""
    stages = conf.get("stages") or []
    comps = conf.get("components") or []
    groups = []
    placed = set()
    for st in stages:
        members = [c for c in comps if st["id"] in (c.get("stages") or [])]
        placed |= {c["id"] for c in members}
        groups.append((f'{st["id"]}', f'{st.get("type") or ""} · slot {st["slot"]}', members))
    rest = [c for c in comps if c["id"] not in placed]
    if rest:
        groups.append((apart[0], apart[1], rest))
    if not groups:
        return ""
    col_w, box_h, gap, head, per_row = 250, 62, 10, 44, 4
    rows = [groups[i:i + per_row] for i in range(0, len(groups), per_row)]
    out, y = [], 0
    for row in rows:
        row_h = max(head + len(g[2]) * (box_h + gap) + gap for g in row)
        for i, (title, sub, members) in enumerate(row):
            x = i * (col_w + 20)
            h = head + len(members) * (box_h + gap) + gap
            out.append(f'<g class="cfg-stage"><rect x="{x}" y="{y}" width="{col_w}" height="{h}" rx="10"/>'
                       f'<text x="{x + 12}" y="{y + 20}" class="t1">{e(_clip(title, 30))}</text>'
                       f'<text x="{x + 12}" y="{y + 36}" class="t3">{e(_clip(sub, 40))}</text></g>')
            for j, c in enumerate(members):
                bx, by = x + 10, y + head + j * (box_h + gap)
                lines = [f'{c.get("role") or "no role"}', f'S/N {c["serial"]}' if c.get("serial") else ""]
                tip = "\n".join(filter(None, [c["id"], c.get("description") or "", c.get("role_description") or ""]))
                out.append(f'<g class="cfg-comp" data-comp="{e(c["id"])}"><title>{e(tip)}</title>'
                           f'<rect x="{bx}" y="{by}" width="{col_w - 20}" height="{box_h}" rx="7"/>'
                           f'<text x="{bx + 10}" y="{by + 18}" class="t1">{e(_clip(c["id"], 22))}'
                           f'<tspan class="t3"> ({e(_clip(c["slot"], 14))})</tspan></text>'
                           f'<text x="{bx + 10}" y="{by + 36}" class="t2">{e(_clip(lines[0], 32))}</text>'
                           f'<text x="{bx + 10}" y="{by + 53}" class="t3">{e(_clip(lines[1], 34))}</text></g>')
        y += row_h + 20
    width = min(len(groups), per_row) * (col_w + 20) - 20
    return (f'<svg class="cfg-diagram" viewBox="0 0 {width} {y - 20}" width="{width}" role="img" '
            f'aria-label="stages and components of the run">{"".join(out)}</svg>')


def configuration_html(conf: dict | None) -> str:
    if not conf or not (conf.get("components") or conf.get("stages")):
        return '<p class="muted">The run was not bound to the lab (it did not start).</p>'
    note = ('<p class="muted small">As the lab describes them now: this run was recorded before the configuration was kept '
            "with its results.</p>" if conf.get("source") == "lab" else "")
    rows = "".join(
        f'<tr data-comp="{e(c["id"])}"><td><code>{e(c["id"])}</code>'
        + (f' <span class="muted small">{e(c["label"])}</span>' if c.get("label") and c["label"] != c["id"] else "")
        + f'<div class="muted small">slot {e(c["slot"])}</div></td><td>{e(c.get("role") or "")}</td>'
        f'<td>{e(c.get("role_description") or "")}</td><td>{e(c.get("serial") or "")}</td></tr>'
        for c in conf.get("components") or [])
    return (note + f'<div class="scroll cfg-wrap">{configuration_svg(conf)}</div>'
            '<div class="scroll"><table class="cfg-table"><thead><tr><th>Component</th><th>Assigned role</th>'
            f'<th>Role description</th><th>Serial number</th></tr></thead><tbody>{rows}</tbody></table></div>')


# ── issues ─────────────────────────────────────────────────────────────────

def _issue_link(i: dict) -> str:
    key = e(str(i.get("key") or i.get("id") or ""))
    return f'<a href="{e(str(i["url"]))}">{key}</a>' if i.get("url") else key


def issues_html(known: list[dict] | None, pinned: list[dict] | None) -> str:
    """The issues bound to the run's failures (as last seen), and those pinned to its components while it ran."""
    out = []
    if known:
        rows = "".join(f'<tr class="issue {e(str(i.get("state") or ""))}"><td>{_issue_link(i)}</td>'
                       f'<td>{e(str(i.get("state") or ""))}</td><td>{e(str(i.get("title") or ""))}</td>'
                       f'<td><code>{e(str(i.get("target") or ""))}</code></td></tr>' for i in known)
        out.append('<h3>Of its steps and checks</h3><div class="scroll"><table><thead><tr><th>Issue</th><th>State</th>'
                   f'<th>Title</th><th>Of</th></tr></thead><tbody>{rows}</tbody></table></div>')
    if pinned:
        rows = "".join(f'<tr class="issue {e(str(i.get("state") or ""))}"><td>{_issue_link(i)}</td>'
                       f'<td>{e(str(i.get("state") or ""))}</td><td>{e(str(i.get("title") or ""))}</td>'
                       f'<td>{", ".join("<code>" + e(str(c)) + "</code>" for c in i.get("run_components") or i.get("components") or [])}'
                       + (f'<div class="muted small">{e(str(i["note"]))}</div>' if i.get("note") else "") + "</td></tr>"
                       for i in pinned)
        out.append('<h3>Of its components</h3><div class="scroll"><table><thead><tr><th>Issue</th><th>State</th>'
                   f'<th>Title</th><th>Components</th></tr></thead><tbody>{rows}</tbody></table></div>')
    return "".join(out) or '<p class="muted">No known issue: none is bound to its failures nor pinned to its components.</p>'


# ── baseline ───────────────────────────────────────────────────────────────

def diff_html(text: str | None, label: str) -> str:
    """A unified difference, folded, its added and removed lines coloured."""
    if not text:
        return ""
    cut = len(text) > DIFF_SHOWN_MAX
    shown = text[:DIFF_SHOWN_MAX]
    lines = []
    for line in shown.splitlines():
        cls = ("h" if line.startswith(("diff ", "+++", "---", "@@", "index ", "new file", "deleted file"))
               else "p" if line.startswith("+") else "m" if line.startswith("-") else "")
        lines.append(f'<span class="{cls}">{e(line)}</span>')
    return (f'<details class="diff"><summary>Show the differences ({e(label)})</summary><pre class="diff">{"".join(lines)}'
            f'</pre>{"<div class=muted>… cut: the whole difference is in the results.</div>" if cut else ""}</details>')


def _value(v) -> str:
    if v is None:
        return '<span class="muted">-</span>'
    if isinstance(v, bool):
        return "yes" if v else '<span class="warn">no</span>'
    if isinstance(v, (list, dict)):
        import json
        return f"<code>{e(json.dumps(v, ensure_ascii=False))}</code>"
    return e(str(v))


def _table(items: list[dict], columns: list[tuple[str, str]] | None = None) -> str:
    if not items:
        return ""
    if columns is None:
        keys: list[str] = []
        for it in items:
            keys += [k for k in it if k not in keys]
        columns = [(k, k.replace("_", " ")) for k in keys]
    head = "".join(f"<th>{e(t)}</th>" for _, t in columns)
    body = "".join("<tr>" + "".join(f"<td>{_value(it.get(k))}</td>" for k, _ in columns) + "</tr>" for it in items)
    return f'<div class="scroll"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def _git(state: dict) -> str:
    ref = state.get("tag") or (state.get("commit") or "")[:12]
    return (f'{e(str(state.get("repo") or ""))} <code>{e(str(ref))}</code>'
            + ("" if state.get("clean", True) else ' <span class="warn">local changes</span>'))


def baseline_html(run: dict, data) -> str:
    b = data.baseline
    if not b:
        return '<p class="muted">This run has no baseline.yml (it did not end, or its results are gone).</p>'
    part = b.get("run") or {}
    dp = b.get("datapack") or {}
    lab = part.get("lab") or {}
    out = []
    lab_dirty = bool(lab and lab.get("clean") is False and (data.lab_diff or lab.get("diff")))
    sources = [s for s in b.get("sources") or [] if s.get("role") != "dataset"]
    ws_dirty = [s for s in sources if not s.get("clean")]
    if lab_dirty or ws_dirty:
        what = (["the lab"] if lab_dirty else []) + (["the datapack workspace"] if ws_dirty else [])
        out.append(f'<div class="review-banner draft"><b>Local changes</b> in {" and ".join(what)}: the run is not conform.'
                   "</div>")
    out.append(f'<dl><dt>Datapack</dt><dd><code>{e(str(dp.get("name") or run.get("name") or ""))}</code> '
               f'(format {e(str(dp.get("format") or "?"))}), conform: {_value(dp.get("conform"))}</dd>'
               f'<dt>Run</dt><dd>conform: {_value(part.get("conform", run.get("conform")))}</dd></dl>')
    # versions: testsuit and its plugins, at generation and at the run
    gen = {t.get("name"): t for t in b.get("tools") or []}
    ran = {t.get("name"): t for t in (part.get("sequencer") or {}).get("tools") or []}
    names = list(dict.fromkeys([*ran, *gen]))
    if names:
        rows = "".join(f'<tr><td>{e(str(n))}</td><td>{e(str((ran.get(n) or gen.get(n) or {}).get("kind") or "library"))}</td>'
                       f'<td>{_value((gen.get(n) or {}).get("version"))}</td><td>{_value((ran.get(n) or {}).get("version"))}</td></tr>'
                       for n in names)
        out.append('<h3>Software</h3><div class="scroll"><table><thead><tr><th>Name</th><th>Kind</th><th>At generation</th>'
                   f'<th>At the run</th></tr></thead><tbody>{rows}</tbody></table></div>')
    if lab:
        out.append(f'<h3>Lab</h3><dl><dt>Repository</dt><dd>{_git(lab)}</dd>'
                   f'<dt>Folder</dt><dd><code>{e(str(lab.get("path") or "."))}</code>, inventory <code>{e(str(lab.get("inventory") or ""))}</code></dd>'
                   f'<dt>Commit</dt><dd><code>{e(str(lab.get("commit") or ""))}</code></dd></dl>')
        if lab_dirty:
            out.append(diff_html(data.lab_diff, "lab") or '<p class="muted small">Its differences were not recorded.</p>')
    if sources:
        out.append("<h3>Datapack workspace</h3>" + _table(
            [{"role": s.get("role"), "path": s.get("path"), "repository": s.get("repo"), "commit": (s.get("commit") or "")[:12] or None,
              "tag": s.get("tag"), "clean": s.get("clean")} for s in sources]))
        if ws_dirty:
            out.append(diff_html(data.workspace_diff, "datapack workspace")
                       or '<p class="muted small">Its differences were not recorded at generation.</p>')
    datasets = [s for s in b.get("sources") or [] if s.get("role") == "dataset"]
    if datasets:
        out.append("<h3>Datasets</h3>" + _table([{k: v for k, v in s.items() if k != "role"} for s in datasets]))
    items = []
    for key, title in (("keys_set_by_hand", "Keys set by hand"), ("versions_set_by_hand", "Versions set by hand"),
                       ("versions_pinned_by_campaign", "Versions pinned by the campaign")):
        if b.get(key):
            items.append(f"<h4>{title}</h4>" + _table(b[key]))
    if (b.get("requirements") or {}).get("sources"):
        items.append("<h4>Requirement sources</h4>" + _table(b["requirements"]["sources"]))
    if part.get("mismatches"):
        items.append("<h4>Mismatches with the expected baseline</h4><ul>"
                     + "".join(f'<li class="warn">{e(str(m))}</li>' for m in part["mismatches"]) + "</ul>")
    comps = part.get("components") or {}
    if comps:
        items.append("<h4>Component versions (read before the first phase)</h4>"
                     + _table([{"component": k, **(v or {})} for k, v in comps.items()]))
    files = b.get("files") or {}
    items.append(f'<p class="muted">{len(files)} generated input file(s), their checksums in the Files section.</p>')
    out.append("<h3>Test definition baseline</h3>" + "".join(items))
    return "".join(out)


# ── files ──────────────────────────────────────────────────────────────────

def _manifest(text: bytes | None) -> dict[str, str]:
    out = {}
    for line in (text or b"").decode("utf-8", "replace").splitlines():
        sha, _, path = line.partition("  ")
        if sha and path:
            out[path.strip()] = sha.strip()
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def run_files(seq, run: dict, baseline: dict | None) -> list[dict]:
    """Every file of the run's slots (inputs, collected outputs, inputs found modified, HTTP answers): {slot, kind,
    path, size, sha256, expected (the input's checksum at generation), state (inputs: unchanged | modified |
    added | removed | changed, the last when it differs from the datapack itself)}. Checksums come from the BagIt
    manifest of the results, else are computed (files up to HASH_MAX)."""
    manifest = _manifest(seq.read_run_file(run, "manifest-sha256.txt"))
    folder = Path(run["dir"]) if run.get("dir") else None
    found: list[tuple[str, int, Path | None]] = []
    if folder is not None and (folder / "data").is_dir():
        for p in sorted((folder / "data").rglob("*")):
            if p.is_file():
                found.append((p.relative_to(folder).as_posix(), p.stat().st_size, p))
    elif run.get("results") and Path(run["results"]).is_file():
        with zipfile.ZipFile(run["results"]) as z:
            for info in z.infolist():
                rel = info.filename.split("/", 1)[1] if "/" in info.filename else ""
                if rel.startswith("data/") and not info.is_dir():
                    found.append((rel, info.file_size, None))
    expected = {k: (v or {}).get("sha256") for k, v in ((baseline or {}).get("files") or {}).items()}
    inputs = run.get("inputs") if isinstance(run.get("inputs"), dict) else {}
    modified = {f"data/{m.get('slot')}/input/{m.get('path')}": m for m in inputs.get("modified") or []}
    out = []
    for rel, size, path in found:
        parts = rel.split("/")
        if len(parts) < 4 or parts[1].startswith("_"):
            continue
        slot, kind = parts[1], parts[2]
        sha = manifest.get(rel)
        if sha is None and path is not None and size <= HASH_MAX:
            sha = _sha256(path)
        entry = {"slot": slot, "kind": kind, "path": rel, "size": size, "sha256": sha}
        if kind == "input":
            exp = expected.get(rel)
            entry["expected"] = exp
            m = modified.get(rel)
            entry["state"] = (m.get("state") or "modified") if m else (
                "changed" if exp and sha and exp != sha else "unchanged" if exp else "")
        out.append(entry)
    for key, m in modified.items():           # removed on the target: no file of its own in the run
        if not any(f["path"] == key for f in out):
            out.append({"slot": m.get("slot"), "kind": "input", "path": key, "size": m.get("size"),
                        "sha256": m.get("sha256"), "expected": m.get("sha256"), "state": m.get("state") or "modified"})
    out.sort(key=lambda f: (str(f["slot"]), KIND_ORDER.get(f["kind"], 9), f["path"]))
    return out


def _size(n) -> str:
    from testsuit.sequencer.runreport import _size as size
    return size(n)


def files_html(run: dict, files: list[dict] | None, to, previews: dict[str, str]) -> str:
    if files is None:
        return '<p class="muted">The files of this run are gone (its run folder and results zip).</p>'
    if not files:
        return '<p class="muted">The run has no input nor output file.</p>'
    rid = run["id"]
    inputs = [f for f in files if f["kind"] == "input"]
    bad = [f for f in inputs if f.get("state") not in ("unchanged", "")]
    rec = run.get("inputs") if isinstance(run.get("inputs"), dict) else {}
    if bad:
        verdict = f'<span class="warn"><b>not conform</b>: {len(bad)} input file(s) modified</span>'
    elif rec.get("conform") is None and rec:
        verdict = '<span class="muted">not checked on the targets</span>'
    else:
        verdict = "<b>conform</b>: no difference found" + ("" if rec else " with the datapack")
    rows = []
    for f in files:
        state = f.get("state") or ""
        cls = "warn" if state not in ("", "unchanged") else ""
        link = to.input_preview(rid, f["path"]) or to.run_file(rid, f["path"])
        note = previews.get(f["path"], "")
        sha = f.get("sha256") or ""
        exp = f.get("expected")
        rows.append(f'<tr class="{cls}"><td><code>{e(str(f["slot"]))}</code></td><td>{e(f["kind"].replace("_", " "))}</td>'
                    f'<td>{a(link, "<code>" + e(f["path"].split("/", 3)[-1]) + "</code>")}'
                    + (f'<div class="muted small">{e(note)}</div>' if note else "") + "</td>"
                    f'<td>{e(_size(f.get("size")))}</td><td><code class="sha" title="{e(sha)}">{e(sha[:16])}</code>'
                    + (f'<div class="small warn">expected <code title="{e(exp)}">{e(exp[:16])}</code></div>'
                       if exp and sha and exp != sha else "") + f"</td><td>{e(state)}</td></tr>")
    return (f"<p>Inputs: {verdict}.</p>"
            '<div class="scroll"><table class="files"><thead><tr><th>Slot</th><th>Kind</th><th>File</th><th>Size</th>'
            f'<th>SHA-256</th><th>Inputs</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


CSS = """
details.rsec { border-top:1px solid var(--line); margin-top:18px; }
details.rsec > summary { list-style:none; cursor:pointer; } details.rsec > summary::-webkit-details-marker { display:none; }
details.rsec > summary h2 { display:inline-block; margin:14px 0 6px; } details.rsec > summary h2::before { content:"▸ "; color:var(--muted); }
details.rsec[open] > summary h2::before { content:"▾ "; }
h3 { font-size:14px; margin:16px 0 6px; } h4 { font-size:13px; margin:12px 0 4px; }
.rtoc { display:flex; flex-wrap:wrap; gap:4px 12px; margin:16px 0 0; font-size:13px; align-items:center; }
.rtoc .spacer { flex:1; } .rtoc button { font:inherit; font-size:12px; padding:1px 8px; border:1px solid var(--line);
  border-radius:6px; background:var(--card); color:var(--fg); cursor:pointer; }
svg.cfg-diagram { max-width:100%; height:auto; font:12px system-ui,-apple-system,Segoe UI,Roboto,sans-serif; margin:8px 0; }
svg.cfg-diagram .cfg-stage rect { fill:var(--card); stroke:var(--line); }
svg.cfg-diagram .cfg-comp rect { fill:var(--bg); stroke:var(--muted); stroke-width:1; }
svg.cfg-diagram .cfg-comp.hl rect { stroke:var(--run); stroke-width:3; fill:var(--runbg); }
svg.cfg-diagram text { fill:var(--fg); } svg.cfg-diagram .t1 { font-weight:600; } svg.cfg-diagram .t3 { fill:var(--muted); font-size:11px; }
table.cfg-table tr.hl td { background:var(--runbg); } table.cfg-table tr[data-comp] { cursor:default; }
pre.diff { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:6px 8px; overflow:auto;
  max-height:600px; font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; }
pre.diff span { display:block; white-space:pre; } pre.diff .p { color:var(--ok); background:var(--okbg); }
pre.diff .m { color:var(--bad); background:var(--badbg); } pre.diff .h { color:var(--muted); font-weight:600; }
code.sha { font-size:11.5px; } table.files tr.warn td { background:var(--errbg); }
.description img { max-width:100%; }
.integrity { margin-top:28px; padding-top:10px; border-top:1px solid var(--line); font-size:12px; color:var(--muted); }
@media print { .rtoc button { display:none; } }
"""

SCRIPT = """(function(){
function all(open){document.querySelectorAll('details.rsec').forEach(function(d){d.open=open;});}
document.querySelectorAll('[data-fold]').forEach(function(b){b.addEventListener('click',function(){all(b.getAttribute('data-fold')==='open');});});
window.addEventListener('beforeprint',function(){all(true);});
function hl(id,on){document.querySelectorAll('[data-comp]').forEach(function(el){if(el.getAttribute('data-comp')===id)el.classList.toggle('hl',on);});}
document.querySelectorAll('[data-comp]').forEach(function(el){var id=el.getAttribute('data-comp');
el.addEventListener('mouseenter',function(){hl(id,true);});el.addEventListener('mouseleave',function(){hl(id,false);});});
})();"""
