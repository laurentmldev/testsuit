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

"""The test plan of a test definition (SPEC section 5.2.2): what the test will do, read from the test definition as
written in its workspace, before any datapack is generated or run. One self-contained HTML page made of sections picked
as those of a run report (``reportsections``), each shown folded or not: the description document, the logical
configuration, the input files, the pipeline (sub-pipelines expanded, comment cards beside their steps), the criteria
with their checks, the requirements covered, the baseline (datasets and their versions, the workspace's git state) and
the dictionaries. The Editor gathers it (``Editor.test_plan``); ``test_plan_html`` writes it."""
from __future__ import annotations

import html
import json
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from testsuit.sequencer.campaigns import _CSS
from testsuit.sequencer.reportsections import SectionDef, Selection

e = html.escape

PLAN_SECTIONS: tuple[SectionDef, ...] = (
    SectionDef("description", "Test description", "the description document of the test definition, rendered with "
               "the keys (empty when it has none)",
               {"inline_remote": "remote contents written in the plan (self-sufficient), not fetched when it opens"}),
    SectionDef("configuration", "Logical configuration", "the stage slots and slots of the setup configuration, with "
               "their role, slot class and configuration: a diagram and a table"),
    SectionDef("inputs", "Input files", "the input files of each slot: its target, how it is made and from what"),
    SectionDef("pipeline", "Pipeline", "every phase and step, sub-pipelines expanded, with their targets, actions, "
               "conditions and comment cards",
               {"commands": "how the lab implements each command now (the components it would bind)"}),
    SectionDef("criteria", "Criteria", "the criteria the exploit steps check: each check with its type, description "
               "and requirements"),
    SectionDef("requirements", "Requirements", "the requirements the test definition and its checks cover, and what "
               "verifies each"),
    SectionDef("baseline", "Baseline", "the datasets and the versions the next generation would take, the git state of "
               "the workspace, the testsuit and plugin versions"),
    SectionDef("keys", "Dictionaries", "the dictionaries and their keys, lowest precedence first", collapsed=True),
)


class PlanSelection(Selection):
    """The sections a test plan holds, in the plan's order."""
    catalog = PLAN_SECTIONS


@dataclass
class PlanData:
    """What a test plan shows, gathered by the Editor; each part None when its section is not asked for."""
    synthesis: dict                              # Editor.synthesis(): testdef, setup, slots, baseline, dictionaries...
    flat: dict | None = None                     # Editor.flatten(): the pipeline as the sequencer runs it
    description: str | None = None               # the description document as HTML (None: none)
    description_problems: list[str] = field(default_factory=list)
    criteria: list[dict] | None = None           # criteria_of(): the exploit steps and the checks of their criteria
    roles: dict[str, str] = field(default_factory=dict)   # role -> its description in the lab library
    git: dict | None = None                      # git_state() of the test definition's folder
    workspace: str = ""                          # the workspace (tests repository) it was read from
    tools: list[dict] = field(default_factory=list)
    issued_at: str = ""
    integrity: str = ""                          # what the plan's seal says, shown at its end


# ── criteria ───────────────────────────────────────────────────────────────

def scenario_checks(path: Path) -> tuple[list[dict], str | None]:
    """The checks of a scenario file (``*.mexploit.yml``) as written: ``[{name, type, description, reqs}]``, and why
    it could not be read (a template that is not YAML before it is rendered, a syntax error), else None."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as ex:
        first = str(ex).strip().splitlines()[0] if str(ex).strip() else type(ex).__name__
        return [], f"not read as written ({first}); it may need the keys to be rendered"
    if not isinstance(raw, dict):
        return [], "not a mapping of checks"
    checks = []
    for name, spec in raw.items():
        if isinstance(spec, dict) and spec.get("type"):
            reqs = spec.get("reqs") or []
            checks.append({"name": str(name), "type": str(spec["type"]), "description": str(spec.get("description") or ""),
                           "reqs": [str(r) for r in (reqs if isinstance(reqs, list) else [reqs])]})
    return checks, None


def criteria_of(pipeline: dict | None, definition_dir: Path, shown) -> list[dict]:
    """The exploit steps of a pipeline and what their criteria check: ``[{id, phase, part, subpipeline, name, data,
    criteria: [{path, exists, scenarios: [{file, checks, problem}]}]}]``; shown(path) gives a path as the plan shows
    it."""
    from testsuit.sequencer.exploitstep import pipeline_exploit_steps
    out = []
    for step in pipeline_exploit_steps(pipeline, definition_dir):
        criteria = []
        for name in step["criteria"]:
            folder = (definition_dir / name).resolve()
            files = ([folder] if folder.is_file() else sorted(folder.rglob("*.mexploit.yml")) if folder.is_dir() else [])
            scenarios = []
            for f in files:
                checks, problem = scenario_checks(f)
                scenarios.append({"file": shown(f), "checks": checks, "problem": problem})
            criteria.append({"path": name, "exists": folder.exists(), "scenarios": scenarios})
        out.append({**step, "criteria": criteria})
    return out


# ── sections ───────────────────────────────────────────────────────────────

def _section(sid: str, body: str, selection: Selection, extra_title: str = "") -> str:
    s = selection.get(sid)
    if s is None:
        return ""
    return (f'<details class="rsec" id="sec-{sid}"{"" if s.collapsed else " open"}><summary><h2>'
            f'{e(selection.title(sid))}{extra_title}</h2></summary><div class="rsec-body">{body}</div></details>')


def _codes(items) -> str:
    return ", ".join(f"<code>{e(str(i))}</code>" for i in items or []) or '<span class="muted">-</span>'


def _table(head: list[str], rows: list[str], empty: str = "") -> str:
    if not rows:
        return f'<p class="muted">{e(empty)}</p>' if empty else ""
    return ('<div class="scroll"><table><thead><tr>' + "".join(f"<th>{e(h)}</th>" for h in head)
            + f'</tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


def configuration_html(syn: dict, roles: dict[str, str]) -> str:
    """The stage slots and slots of the setup configuration: a diagram (as the run report's, slots for components)
    and a table, linked by hovering."""
    from testsuit.sequencer.reportparts import configuration_svg
    slots = syn.get("slots") or []
    if not slots and not syn.get("stage_slots"):
        return '<p class="muted">The setup configuration has no slot.</p>'
    conf = {"stages": [{"slot": s, "id": s, "type": t or ""} for s, t in (syn.get("stage_slots") or {}).items()],
            "components": [{"slot": c.get("slot_class") or "", "id": c["id"], "label": c.get("name") or "",
                            "role": c.get("role") or "", "role_description": roles.get(c.get("role") or "", ""),
                            "description": c.get("name") or "",
                            "stages": [c["stage_slot"]] if c.get("stage_slot") else []} for c in slots]}
    td = syn.get("testdef") or {}
    setup = syn.get("setup") or {}
    rows = [f'<tr data-comp="{e(c["id"])}"><td><code>{e(c["id"])}</code>'
            + (f'<div class="muted small">{e(c["name"])}</div>' if c.get("name") else "")
            + f'</td><td>{e(c.get("role") or "")}<div class="muted small">{e(roles.get(c.get("role") or "", ""))}</div></td>'
            f'<td><code>{e(c.get("slot_class") or "")}</code></td><td>{e(c.get("configuration") or "")}</td>'
            f'<td>{e(c.get("stage_slot") or "") or "<span class=muted>ad hoc</span>"}</td><td>{_codes(c.get("needs"))}</td></tr>'
            for c in slots]
    stage_slots = "".join(f"<li><code>{e(s)}</code>: a stage of type <code>{e(str(t or ''))}</code></li>"
                          for s, t in (syn.get("stage_slots") or {}).items())
    return (f'<p>Setup <code>{e(str(td.get("setup_file") or ""))}</code>'
            + (f' ({e(str(setup.get("name") or setup.get("id")))})' if setup.get("name") or setup.get("id") else "")
            + f', configuration <b>{e(str(td.get("setup_config") or ""))}</b>. The slots are bound to lab components '
            "when the run starts: a stage slot to a whole stage of its type, locked as one.</p>"
            + (f"<h3>Stage slots</h3><ul>{stage_slots}</ul>" if stage_slots else "")
            + f'<div class="scroll cfg-wrap">{configuration_svg(conf, ("ad hoc slots", "in no stage slot"))}</div>'
            + _table(["Slot", "Role", "Slot class", "Configuration", "Stage slot", "Needs"], rows).replace(
                "<table>", '<table class="cfg-table">', 1))


def inputs_html(syn: dict) -> str:
    rows = []
    for c in syn.get("slots") or []:
        items = [(i.get("target") or "", f'<span class="badge info">{e(str(i.get("method") or ""))}'
                  + (f': {e(str(i["generator"]))}' if i.get("generator") else "") + "</span>"
                  + (' <span class="muted small">optional</span>' if i.get("optional") else ""),
                  (f'dataset <b>{e(str(i["dataset"]))}</b> <code>{e(str(i.get("source") or ""))}</code>' if i.get("dataset")
                   else "<br>".join(f"<code>{e(f)}</code>" for f in i.get("files") or [])
                   or f'<code>{e(str(i.get("source") or ""))}</code> <span class="warn">not found</span>'))
                 for i in c.get("inputs") or []]
        items += [(m.get("name") or "", '<span class="badge failed">missing</span>',
                   e(f"required by its role {c.get('role') or ''}, not generated by this configuration"))
                  for m in c.get("missing_inputs") or []]
        for n, (target, how, source) in enumerate(items):
            rows.append("<tr>" + (f'<td rowspan="{len(items)}"><code>{e(c["id"])}</code></td>' if n == 0 else "")
                        + f"<td><code>{e(str(target))}</code></td><td>{how}</td><td>{source}</td></tr>")
    return ('<p class="muted">Each slot receives these files in its input folder; a template is rendered with the keys '
            "(Dictionaries section) at generation.</p>"
            + _table(["Slot", "Target", "Made by", "From"], rows, "No slot has an input file."))


def _action(step: dict) -> str:
    """What a step does, in a line."""
    raw = step.get("step") or {}
    action = step.get("action") or ""
    if action == "do":
        params = raw.get("with") or {}
        return (f"command <b>{e(str(step.get('do') or raw.get('do') or ''))}</b>"
                + (f' <span class="muted small">with {e(json.dumps(params, ensure_ascii=False))}</span>' if params else ""))
    if action == "delay":
        return f"wait {e(str(raw.get('delay')))}"
    if action == "exploit":
        x = raw.get("exploit") or {}
        return f"check criteria {_codes(x.get('criteria'))}"
    if action == "manual":
        m = raw.get("manual") or {}
        text = m.get("instructions") or m.get("prompt") or m.get("text") or ""
        return "manual step" + (f': <span class="small">{e(str(text)[:400])}</span>' if text else "")
    if action == "wait_for":
        w = raw.get("wait_for") or {}
        text = ", ".join(f"{k} {v}" for k, v in w.items()) if isinstance(w, dict) else str(w)
        return "wait for " + e(text)
    if action in raw:
        value = raw[action]
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return f"{e(action)} <code>{e(str(text)[:300])}</code>"
    return e(action)


def _target(step: dict) -> str:
    raw = step.get("step") or {}
    if raw.get("slot"):
        return f"<code>{e(str(raw['slot']))}</code>"
    if raw.get("for_each") is not None:
        each = raw["for_each"]
        slots = [t.get("slot") for t in step.get("targets") or [] if t.get("slot")]
        written = each if isinstance(each, str) else ", ".join(map(str, each))
        return (f'each of <code>{e(str(written))}</code>'
                + (f'<div class="muted small">{e(", ".join(slots))}</div>' if slots and written != ", ".join(slots) else ""))
    return '<span class="muted">sequencer host</span>'


def _options(raw: dict) -> str:
    out = []
    if raw.get("if"):
        out.append(f"if <code>{e(str(raw['if']))}</code>")
    for k in ("timeout", "retries", "breakpoint"):
        if raw.get(k) not in (None, ""):
            out.append(f"{k} {e(str(raw[k]))}")
    if raw.get("continue_on_error"):
        out.append("does not count (continue_on_error)")
    if raw.get("detach"):
        out.append("detached")
    if raw.get("expect"):
        out.append(f"expects <code>{e(json.dumps(raw['expect'], ensure_ascii=False))}</code>")
    return "<br>".join(out)


def _commands(step: dict) -> str:
    rows = []
    for t in step.get("targets") or []:
        cmd = t.get("command") or {}
        if not cmd or not t.get("concrete"):
            continue
        text = cmd.get("run") or (f"built-in {cmd['builtin']}" if cmd.get("builtin") else json.dumps(cmd, ensure_ascii=False))
        rows.append(f'<div class="small"><code>{e(str(t.get("slot") or ""))}</code> → <code>{e(str(t.get("concrete") or ""))}</code>: '
                    f'<code>{e(str(text)[:400])}</code> <span class="muted">({e(str(t.get("source") or ""))})</span></div>')
    return "".join(rows)


def _after(needs: list[str] | None, groups: dict[str, set[str]]) -> list[str]:
    """The steps a step waits for, a whole sub-pipeline by its name."""
    out, left = [], list(needs or [])
    for g, ids in groups.items():
        if ids <= set(left):
            out.append(g)
            left = [n for n in left if n not in ids]
    return out + left


def pipeline_html(flat: dict | None, raw_pipeline: dict | None, selection: Selection) -> str:
    if not flat:
        return '<p class="muted">The pipeline could not be read.</p>'
    phases_raw = {str(p.get("id")): p for p in (raw_pipeline or {}).get("phases") or [] if isinstance(p, dict)}
    commands = selection.has("pipeline", "commands")
    out = []
    if (raw_pipeline or {}).get("timeout"):
        out.append(f'<p>The whole run times out after {e(str(raw_pipeline["timeout"]))}.</p>')
    for ph in flat.get("phases") or []:
        raw = phases_raw.get(str(ph["id"]), {})
        facts = [f"after {_codes(ph.get('needs'))}" if ph.get("needs") else "",
                 f"stage slots {_codes(ph.get('stage_slots'))}" if ph.get("stage_slots") else "",
                 f"slots {_codes(ph.get('slots'))}" if ph.get("slots") else "",
                 f"timeout {e(str(raw['timeout']))}" if raw.get("timeout") else ""]
        inputs = "".join(f"<li><code>{e(str(i.get('from')))}</code> → <code>{e(str(i.get('to')))}</code></li>"
                         for i in raw.get("inputs") or [] if isinstance(i, dict))
        cards: dict[str, list[str]] = {}
        free = []
        for c in ph.get("comments") or []:
            text = c.get("text") if isinstance(c, dict) else str(c)
            step = c.get("step") if isinstance(c, dict) else None
            group = c.get("group") if isinstance(c, dict) else ""
            key = f"{group}.{step}" if group and step else step
            (cards.setdefault(key, []) if key else free).append(str(text or ""))
        groups = {g: set(ids) for g, ids in (ph.get("groups") or {}).items() if ids}
        rows = []
        for s in ph.get("steps") or []:
            notes = cards.get(s["id"]) or cards.get((s.get("step") or {}).get("id")) or []
            rows.append(f'<tr class="{"finally" if s.get("part") == "finally" else ""}"><td><code>{e(s["id"])}</code>'
                        + (' <span class="muted small">finally</span>' if s.get("part") == "finally" else "")
                        + f'</td><td>{_target(s)}</td><td>{_action(s)}{_commands(s) if commands else ""}</td>'
                        f'<td>{_codes(_after(s.get("needs"), groups)) if s.get("needs") else ""}</td><td class="small">{_options(s.get("step") or {})}</td>'
                        f'<td class="small">{"".join(f"<div class=card>{e(n)}</div>" for n in notes)}</td></tr>')
        out.append(f'<h3>Phase <code>{e(str(ph["id"]))}</code></h3>'
                   + (f'<div class="muted small">{" · ".join(f for f in facts if f)}</div>' if any(facts) else "")
                   + (f"<div class=small>Inputs from earlier phases:<ul>{inputs}</ul></div>" if inputs else "")
                   + "".join(f"<div class=card>{e(t)}</div>" for t in free)
                   + _table(["Step", "On", "Does", "After", "Conditions, options", "Comments"], rows, "No step."))
    if commands and flat.get("binding"):
        bound = ", ".join(f"{k} → {v}" for k, v in {**(flat["binding"].get("stage_slots") or {}),
                                                      **(flat["binding"].get("slots") or {})}.items())
        out.insert(0, f'<p class="muted small">Commands as the lab implements them now, on the components it would '
                      f"bind now ({e(bound)}); a run binds free components when it starts.</p>")
    problems = [*(flat.get("problems") or []), *(flat.get("key_problems") or [])]
    if problems:
        out.append("<h3>Problems</h3><ul>" + "".join(f'<li class="warn">{e(str(p))}</li>' for p in problems) + "</ul>")
    return "".join(out)


def criteria_html(criteria: list[dict] | None) -> str:
    if not criteria:
        return '<p class="muted">No step of the pipeline checks criteria.</p>'
    out = []
    for st in criteria:
        where = f"sub-pipeline {st['subpipeline']}" if st.get("subpipeline") else \
            f"phase {st.get('phase')}" + (" (finally)" if st.get("part") == "finally" else "")
        out.append(f'<h3>Step <code>{e(st["id"])}</code> <span class="muted small">{e(where)}</span></h3>'
                   + (f'<div class="small">On the data {_codes(st.get("data"))}</div>' if st.get("data") else ""))
        for c in st["criteria"]:
            if not c["exists"]:
                out.append(f'<p class="warn">Criteria <code>{e(c["path"])}</code>: not found next to the test definition.</p>')
                continue
            for scn in c["scenarios"] or [{"file": c["path"], "checks": [], "problem": "no *.mexploit.yml file there"}]:
                rows = [f"<tr><td><code>{e(k['name'])}</code></td><td><code>{e(k['type'])}</code></td>"
                        f"<td>{e(k['description'])}</td><td>{_codes(k['reqs']) if k['reqs'] else ''}</td></tr>"
                        for k in scn["checks"]]
                out.append(f'<h4><code>{e(scn["file"])}</code> <span class="muted small">{len(scn["checks"])} check(s)</span></h4>'
                           + (f'<p class="muted small">{e(scn["problem"])}</p>' if scn.get("problem") else "")
                           + _table(["Check", "Type", "Description", "Requirements"], rows))
    return "".join(out)


def requirements_html(reqs: dict | None) -> str:
    if not reqs or not (reqs.get("items") or reqs.get("problems") or reqs.get("warnings")):
        return '<p class="muted">No requirement is linked: the test definition and the checks of its criteria list none.</p>'
    rows = [f'<tr><td>{"<a href=" + chr(34) + e(str(r["url"])) + chr(34) + ">" if r.get("url") else ""}'
            f'<code>{e(str(r["key"]))}</code>{"</a>" if r.get("url") else ""}</td>'
            f'<td>{e(str(r.get("title") or "")) if r.get("found") else "<span class=warn>not found in its source</span>"}</td>'
            f'<td><code>{e(str(r.get("path") or ""))}</code></td><td>{e(str(r.get("status") or ""))}</td>'
            f'<td class="small">{"<br>".join(e(str(b)) for b in r.get("by") or [])}</td></tr>' for r in reqs.get("items") or []]
    return (_table(["Requirement", "Title", "Path", "Status", "Verified by"], rows)
            + "".join(f'<div class="warn small">{e(str(p))}</div>' for p in [*(reqs.get("problems") or []),
                                                                           *(reqs.get("warnings") or [])]))


def baseline_html(data: PlanData) -> str:
    syn = data.synthesis
    out = []
    git = data.git
    if git:
        ref = git.get("tag") or (git.get("commit") or "")[:12]
        out.append(f'<h3>Workspace</h3><dl><dt>Workspace</dt><dd><code>{e(data.workspace)}</code></dd>'
                   f'<dt>Repository</dt><dd>{e(str(git.get("repo") or ""))} <code>{e(str(ref))}</code></dd>'
                   f'<dt>Commit</dt><dd><code>{e(str(git.get("commit") or ""))}</code></dd>'
                   f'<dt>Local changes</dt><dd>{"none" if git.get("clean") else "<span class=warn>yes: this plan shows them, they are not committed</span>"}</dd></dl>')
    rows = []
    for d in syn.get("baseline") or []:
        version = d.get("version")
        written = d.get("written")
        rows.append(f'<tr><td><code>{e(str(d.get("id")))}</code><div class="muted small">{e(str(d.get("name") or ""))}</div></td>'
                    f'<td>{e(str(d.get("importer") or ""))}</td>'
                    f'<td><b>{e(str(version or ""))}</b>'
                    + (f'<div class="muted small">written <code>{e(str(written))}</code>'
                       + (f' in <code>{e(str(d.get("defined_in")))}</code>' if d.get("defined_in") else "") + "</div>"
                       if written and written != version else "") + "</td>"
                    f'<td class="small"><code>{e(str(d.get("source") or ""))}</code></td></tr>')
    out.append("<h3>Datasets</h3>" + _table(["Dataset", "Importer", "Version", "Source"], rows,
                                             "The test definition imports no dataset."))
    out.append('<p class="muted small">The versions the next generation would take, unless set otherwise then (by hand, '
               "or pinned by a campaign); a generated datapack records them in its baseline.</p>")
    if data.tools:
        out.append("<h3>Software</h3>" + _table(["Name", "Kind", "Version"], [
            f'<tr><td>{e(str(t.get("name")))}</td><td>{e(str(t.get("kind") or "library"))}</td>'
            f'<td>{e(str(t.get("version") or ""))}</td></tr>' for t in data.tools]))
    return "".join(out)


def keys_html(syn: dict) -> str:
    out = []
    for d in syn.get("dictionaries") or []:
        rows = [f'<tr class="{"muted" if k.get("overridden_by") else ""}"><td><code>{e(str(k["key"]))}</code></td>'
                f'<td><code>{e(str(k.get("value") or ""))}</code></td>'
                f'<td class="small">{"overridden by <code>" + e(str(k["overridden_by"])) + "</code>" if k.get("overridden_by") else ""}</td></tr>'
                for k in d.get("keys") or []]
        layer = "test definition" if d.get("layer") == "testdef" else d.get("layer")
        out.append(f'<h3><code>{e(str(d.get("path")))}</code> <span class="muted small">{e(str(layer))}, '
                   f'{len(d.get("keys") or [])} key(s)</span></h3>' + _table(["Key", "Value", ""], rows))
    return ('<p class="muted">The keys templates and commands read, lowest precedence first: a later dictionary '
            "overrides an earlier one.</p>" + "".join(out)) if out else '<p class="muted">No dictionary.</p>'


PLAN_CSS = """
.plan-banner { margin:0 0 14px; padding:8px 14px; border-radius:8px; border:1px solid var(--line); background:var(--runbg); color:var(--run); }
.badge.info { background:var(--runbg); color:var(--run); font-weight:500; }
.card { background:#fef7c3; color:#3d3000; border-radius:4px; padding:3px 7px; margin:2px 0; font-size:12px; white-space:pre-wrap; }
@media (prefers-color-scheme: dark) { .card { background:#4a3f0a; color:#fef7c3; } }
tr.finally td { background:var(--card); } tr.muted td { color:var(--muted); }
"""


def test_plan_html(data: PlanData, raw_pipeline: dict | None = None, sections=None) -> str:
    """The test plan of a test definition, a self-contained HTML page with the sections asked (``PlanSelection`` or
    its text; None: the default ones)."""
    from testsuit.sequencer import reportparts as parts
    selection = PlanSelection.parse(sections)
    syn = data.synthesis
    td = syn.get("testdef") or {}
    problems = syn.get("problems") or []
    banner = ('<div class="plan-banner"><b>TEST PLAN</b>: what the test will do, read from its test definition as '
              "written; no datapack generated, nothing run.</div>")
    if problems:
        banner += ('<div class="review-banner draft"><b>' + e(f"{len(problems)} problem(s)") + "</b> to fix before its "
                   "datapack can be generated:<ul>" + "".join(f"<li><code>{e(str(p))}</code></li>" for p in problems)
                   + "</ul></div>")
    if data.git and not data.git.get("clean"):
        banner += ('<div class="review-banner draft"><b>Local changes</b>: the workspace has changes not committed; '
                   "this plan shows them.</div>")
    description = data.description or '<p class="muted">The test definition has no description document.</p>'
    if data.description_problems:
        description = "".join(f'<div class="warn small">{e(p)}</div>' for p in data.description_problems) + description
    body = "".join([
        _section("description", f'<div class="description">{description}</div>', selection),
        _section("configuration", configuration_html(syn, data.roles), selection),
        _section("inputs", inputs_html(syn), selection),
        _section("pipeline", pipeline_html(data.flat, raw_pipeline, selection), selection),
        _section("criteria", criteria_html(data.criteria), selection),
        _section("requirements", requirements_html(syn.get("requirements")), selection),
        _section("baseline", baseline_html(data), selection),
        _section("keys", keys_html(syn), selection),
    ])
    toc = "".join(f'<a href="#sec-{s.id}">{e(selection.title(s.id))}</a>' for s in selection.sections)
    title = td.get("name") or td.get("id") or td.get("path") or "test definition"
    git = data.git or {}
    ref = git.get("tag") or (git.get("commit") or "")[:12]
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(str(title))} · test plan</title><style>{_CSS}{parts.CSS}{PLAN_CSS}</style></head>
<body><main>
{banner}
<h1>{e(str(title))} <span class="muted" style="font-weight:400">· test plan</span></h1>
<div class="muted">test definition <code>{e(str(td.get("id") or ""))}</code> · <code>{e(str(td.get("path") or ""))}</code>
 · configuration <b>{e(str(td.get("setup_config") or ""))}</b>
 {(" · " + e(data.workspace) + (" <code>" + e(str(ref)) + "</code>" if ref else "")) if data.workspace else ""}
 {" · issued " + e(data.issued_at) if data.issued_at else ""}</div>
{f'<p>{e(str(td["description"]))}</p>' if td.get("description") else ""}
<nav class="rtoc">{toc}<span class="spacer"></span><button type="button" data-fold="open">Expand all</button><button type="button" data-fold="close">Collapse all</button></nav>
{body}
{data.integrity}
</main><script>{parts.SCRIPT}</script></body></html>
"""
