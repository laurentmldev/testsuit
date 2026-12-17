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

"""The report of one run (SPEC section 11.2), as one self-contained HTML page, as reviewed, made of the sections a
person picks (``reportsections``), each shown folded or not: the review synthesis, the test description, the
configuration (a diagram of the stages and components used, with a table), the issues, the criteria, the pipeline
steps, the baseline (with local changes and their differences), the input and output files (sizes, checksums and
whether the inputs stayed unchanged) and the requirements (both matrices). Links lead to the sequencer, or to the pages
of an exported report (``reportlinks``)."""
from __future__ import annotations

import html
from dataclasses import dataclass, field

from testsuit.sequencer import review as rv
from testsuit.sequencer.campaigns import (_CSS, INTERVENTION, _duration, _seconds, a, badge, report_header,
                                         verdict_html)
from testsuit.sequencer.reportlinks import OnlineLinks
from testsuit.sequencer.reportsections import BY_ID, Selection
from testsuit.sequencer.util import duration_text


@dataclass
class ReportData:
    """What the sections read beside the run record, gathered by the sequencer (``Sequencer.report_data``); each
    part None when not read (its section then says so, or shows what the run record gives)."""
    baseline: dict | None = None             # the run's baseline.yml, its run part included
    configuration: dict | None = None        # configuration_snapshot(): {stages, components, source}
    files: list[dict] | None = None          # run_files(): [{slot, kind, path, size, sha256, expected, state}]
    lab_diff: str | None = None              # the lab's local changes when it ran (data/_sequencer/lab.diff)
    workspace_diff: str | None = None        # the datapack workspace's local changes at generation
    description: str | None = None           # the test description as HTML (None: none)
    component_issues: list[dict] = field(default_factory=list)


def _notes(notes: list[dict] | None) -> str:
    e = html.escape
    return "".join(f'<div class="review-line {e(n.get("status") or "comment")}"><b>{e(n.get("status") or "comment")}</b> '
                   f'{e(str(n.get("by") or ""))}, {e(str(n.get("at") or ""))}'
                   + (f': {e(str(n["reason"]))}' if n.get("reason") else "")
                   + (f' <span class="muted">{e(str(n["comment"]))}</span>' if n.get("comment") else "")
                   + (f' <span class="muted">[{e(str(n["ref"]))}]</span>' if n.get("ref") else "") + "</div>"
                   for n in notes or [])


def journal_html(entries: list[dict]) -> str:
    """Every entry of a review journal, revoked ones and sign-offs included, as a table."""
    e = html.escape
    if not entries:
        return '<p class="muted">Nobody reviewed this run.</p>'
    gone = {x.get("revokes") for x in entries if x.get("action") == "revoke"}
    rows = []
    for x in entries:
        action = x.get("action")
        if action == "review":
            what = (x.get("status") or "comment") + (" (revoked)" if x.get("id") in gone else "")
            on = rv.target_label(x.get("target") or {})
        elif action == "revoke":
            what, on = "revoke", f"entry {x.get('revokes')}"
        else:
            what, on = action.replace("_", " "), ""
        rows.append(f"<tr><td>{e(str(x.get('id')))}</td><td>{e(str(x.get('at') or ''))}</td><td>{e(str(x.get('by') or ''))}</td>"
                    f"<td><b>{e(what)}</b></td><td><code>{e(on)}</code>"
                    + (f'<div class="muted">was {e(str(x["was"]).lower())}</div>' if x.get("was") else "") + "</td>"
                    f"<td>{e(str(x.get('reason') or ''))}"
                    + (f'<div class="muted">{e(str(x["comment"]))}</div>' if x.get("comment") else "")
                    + (f'<div class="muted">{e(str(x["ref"]))}</div>' if x.get("ref") else "")
                    + (f'<div class="muted">reapplied from run {e(str(x["reapplied_from"].get("run")))}</div>'
                       if isinstance(x.get("reapplied_from"), dict) else "") + "</td></tr>")
    return ("<div class=\"scroll\"><table><thead><tr><th>#</th><th>When</th><th>Who</th><th>What</th><th>On</th>"
            f"<th>Why</th></tr></thead><tbody>{''.join(rows)}</tbody></table></div>")


def _section(sid: str, body: str, selection: Selection, extra_title: str = "") -> str:
    """A section of the report: a heading that folds it (open unless the selection folds it), and its body."""
    s = selection.get(sid)
    if s is None:
        return ""
    title = html.escape(BY_ID[sid].title)
    return (f'<details class="rsec" id="sec-{sid}"{"" if s.collapsed else " open"}><summary><h2>{title}{extra_title}</h2>'
            f"</summary><div class=\"rsec-body\">{body}</div></details>")


def _review_section(run: dict, journal: list[dict] | None, selection: Selection) -> str:
    e = html.escape
    review = run.get("review") or {}
    targets = review.get("targets") or {}
    st = review.get("state", rv.NONE)
    so = review.get("signed_off") or {}
    state = {"none": "none: nobody reviewed it", "open": "open", "signed_off": "signed off"}.get(st, st)
    counts = f" · {review.get('accepted', 0)} accepted, {review.get('rejected', 0)} rejected" if st != rv.NONE else ""
    notes = _notes(targets.get("run"))
    nonconform = "".join(f"<li>{e(n)}</li>" for n in run.get("nonconform") or [])
    warnings = "".join(f'<li class="warn">{e(w)}</li>' for w in review.get("warnings") or [])
    interventions = "".join(
        f'<li>{e(INTERVENTION.get(i.get("action"), str(i.get("action"))))} <code>{e(str(i.get("step") or i.get("target") or ""))}</code>'
        f'{e(" (" + i["by"] + ")" if i.get("by") else "")}{e(": " + i["reason"] if i.get("reason") else "")}</li>'
        for i in run.get("interventions") or [] if i.get("action") != "next")
    body = (f'<dl><dt>Verdict</dt><dd>{verdict_html(run.get("verdict") or run.get("state"), run.get("raw_verdict"))}</dd>'
            f"<dt>Review</dt><dd>{e(state)}{e(counts)}</dd>"
            + (f'<dt>Signed off</dt><dd>by {e(str(so.get("by", "")))} on {e(str(so.get("at", "")))}'
               + (f": {e(str(so['comment']))}" if so.get("comment") else "") + "</dd>" if st == rv.SIGNED_OFF else "")
            + "<dt>Conform</dt><dd>" + ("yes" if run.get("conform") else '<span class="warn">no</span>') + "</dd>"
            + "</dl>"
            + (f"<h3>Comments on the run</h3>{notes}" if notes else "")
            + (f"<ul>{warnings}</ul>" if warnings else "")
            + (f"<h3>Non-conformities</h3><ul>{nonconform}</ul>" if nonconform else "")
            + (f"<h3>Operator interventions</h3><ul>{interventions}</ul>" if interventions else "")
            + ("<h3>Review journal</h3>" + journal_html(journal or []) if selection.has("review", "journal") else ""))
    return _section("review", body, selection)


def _description_section(data: ReportData, selection: Selection) -> str:
    body = data.description or '<p class="muted">The test definition has no description.</p>'
    return _section("description", f'<div class="description">{body}</div>', selection)


def _criteria_section(run: dict, to, logs: list[dict] | None, selection: Selection) -> str:
    e = html.escape
    rid = run["id"]
    targets = (run.get("review") or {}).get("targets") or {}
    parts = []
    exploit_keys = set()
    for s in run.get("steps") or []:
        x = s.get("exploit")
        if not x:
            continue
        key = rv.step_key(s)
        exploit_keys.add(key)
        checks = x.get("checks") or []
        rows = []
        for c in sorted(checks, key=lambda c: str(c.get("status") or "").upper() in ("SUCCESS", "ACCEPTED")):
            status = str(c.get("status") or "")
            met = status.upper() in ("SUCCESS", "ACCEPTED")
            raw = (f'<div class="muted small">raw: {e(str(c["raw_status"]).lower())}</div>' if c.get("raw_status") else "")
            folder = c.get("criteria") or ""
            if c.get("scenario") and not str(folder).rstrip("/").endswith(str(c["scenario"])):
                folder = f"{folder} · {c['scenario']}"
            rows.append(f"<tr><td><code>{e(str(folder))}</code></td><td>{e(str(c.get('check') or 'the whole scenario'))}</td>"
                        f'<td><span class="badge {"succeeded" if met else "failed"}">{e(status.lower())}</span>{raw}</td>'
                        f"<td>{_notes(targets.get(rv.target_key(rv.check_target(s, c))))}</td></tr>")
        met = sum(1 for c in checks if str(c.get("status") or "").upper() in ("SUCCESS", "ACCEPTED"))
        report = a(to.exploit(rid, key, x.get("report") or ""), "exploit report") if x.get("report") else ""
        parts.append(
            f'<h3><code>{e(key)}</code> {badge(s.get("state"))} <span class="muted small">{met} of {len(checks)} check(s) met</span> '
            f'{report}</h3>'
            + (f'<div class="scroll"><table><thead><tr><th>Criteria</th><th>Check</th><th>Status</th><th>Review</th></tr></thead>'
               f'<tbody>{"".join(rows)}</tbody></table></div>' if rows else '<p class="muted">No check reported.</p>'))
    if not parts:
        return _section("criteria", '<p class="muted">The run has no exploit step.</p>', selection)
    body = "".join(parts)
    if selection.has("criteria", "logs") and logs:
        body += _logs_html([x for x in logs if x.get("key") in exploit_keys], rid, to,
                           "The logs of the exploit steps, with their error and warning lines.")
    return _section("criteria", body, selection)


def _steps_section(run: dict, to, logs: list[dict] | None, selection: Selection) -> str:
    e = html.escape
    rid = run["id"]
    targets = (run.get("review") or {}).get("targets") or {}
    timed_out = ((run.get("control") or {}).get("timed_out") or {}).get("step")
    step_rows = []
    for s in run.get("steps") or []:
        key = rv.step_key(s)
        log_link = a(to.log(rid, key), "log") if s.get("log") else ""
        state = s.get("state")
        cell = badge(state)
        if s.get("raw_state") and s["raw_state"] != state:
            cell += f' <span class="reviewed-mark" title="as reviewed">✎</span><div class="muted small">raw: {badge(s["raw_state"])}</div>'
        step_rows.append(
            f"<tr><td><code>{e(key)}</code>" + (' <span class="muted small">(does not count)</span>' if s.get("continue_on_error") else "")
            + f"</td><td>{cell}</td><td>{e(_duration(_seconds(s.get('started'), s.get('ended'))))}</td>"
            f"<td>{e(str(s.get('exit_status') if s.get('exit_status') is not None else ''))}</td>"
            f"<td>{e(str(s.get('reason') or ''))}"
            + (' <span class="warn"><b>⏱ breakpoint timed out</b>: nobody pressed Continue in time, the run ended here</span>'
               if timed_out == f"{s.get('phase')}:{s.get('id')}" else "")
            + f"{_notes(targets.get(f'step|{key}'))}</td><td>{log_link}</td></tr>")
    body = ('<div class="scroll"><table><thead><tr><th>Step</th><th>State</th><th>Duration</th><th>Exit</th>'
            '<th>Reason, review</th><th></th></tr></thead><tbody>'
            + ("".join(step_rows) or '<tr><td colspan="6" class="muted">No step ran.</td></tr>') + "</tbody></table></div>")
    if selection.has("steps", "logs"):
        body += _logs_html(logs, rid, to)
    return _section("steps", body, selection)


def _requirements_section(run: dict, requirements, to, selection: Selection) -> str:
    if requirements is None or not requirements.tests:
        return _section("requirements", '<p class="muted">No requirement is linked: the test definition and the checks '
                        "of its criteria list none.</p>", selection)
    from testsuit.reqs.render import by_path_html, matrix_html, tests_matrix_html, tiles_html
    full = to.coverage(run_id=run["id"])
    body = ('<div class="muted">The requirements this test and its checks verify, by this run, as reviewed (✎).'
            + (f' {a(full, "Full coverage report")}.' if full else "") + "</div>" + tiles_html(requirements)
            + "<h3>Requirements × tests</h3>" + matrix_html(requirements, to)
            + "<h3>Tests × requirements</h3>" + tests_matrix_html(requirements, to)
            + "<h3>Coverage by path</h3>" + by_path_html(requirements))
    return _section("requirements", body, selection)


def run_report_html(run: dict, journal: list[dict] | None = None, links=None, requirements=None,
                    inputs: list[dict] | None = None, title_suffix: str = "", issues: list[dict] | None = None,
                    logs: list[dict] | None = None, sections=None, data: ReportData | None = None) -> str:
    """The report of a run as reviewed (``review.apply_review``). journal: its review's entries; links: where links
    lead (default: none); requirements: its coverage; inputs: previews written by an export ``[{path, note}]``;
    issues: the known issues of its failures (SPEC §11.3), as last seen; logs: its logs in figures
    (``export.log_summaries``); sections: the sections it holds (``reportsections.Selection`` or its text; None:
    the default ones); data: what the sections read beside the run (``ReportData``)."""
    from testsuit.sequencer import reportparts as parts
    e = html.escape
    to = links or OnlineLinks(None)
    selection = Selection.parse(sections)
    data = data or ReportData()
    review = run.get("review") or {}
    rid = run["id"]
    st = review.get("state", rv.NONE)
    banner = ""
    if st == rv.SIGNED_OFF:
        so = review.get("signed_off") or {}
        banner = (f'<div class="review-banner final">Final: review signed off by {e(str(so.get("by", "")))} on '
                  f'{e(str(so.get("at", "")))}{": " + e(str(so["comment"])) if so.get("comment") else ""}</div>')
    elif st == rv.OPEN:
        banner = '<div class="review-banner draft"><b>DRAFT</b>: the review of this run is open.</div>'
    if not run.get("conform"):
        banner += ('<div class="review-banner draft"><b>NON-CONFORM</b>: '
                   + e("; ".join(run.get("nonconform") or []) or "see the review synthesis") + "</div>")
    binding = run.get("binding") or {}
    bound = ", ".join(f"{k}={v}" for k, v in {**(binding.get("stage_slots") or {}), **(binding.get("slots") or {})}.items())
    previews = {f["path"]: f.get("note") or "" for f in inputs or []}
    body = "".join([
        _review_section(run, journal, selection),
        _description_section(data, selection),
        _section("configuration", parts.configuration_html(data.configuration), selection),
        _section("issues", parts.issues_html(issues, data.component_issues), selection),
        _criteria_section(run, to, logs, selection),
        _steps_section(run, to, logs, selection),
        _section("baseline", parts.baseline_html(run, data), selection),
        _section("files", parts.files_html(run, data.files, to, previews), selection),
        _requirements_section(run, requirements, to, selection),
    ])
    toc = "".join(f'<a href="#sec-{s.id}">{e(BY_ID[s.id].title)}</a>' for s in selection.sections)
    title = run.get("testdef") or rid
    campaign = run.get("campaign_run")
    banner += _reason_html(run)
    results = (a(to.results(rid), "results zip") if run.get("results") and to.results(rid) else
               '<span class="muted">' + ("in the sequencer" if run.get("results") else "none") + "</span>")
    header = report_header(f'{e(str(title))} {verdict_html(run.get("verdict") or run.get("state"), run.get("raw_verdict"))}', [
        ("run", a(to.run(rid), f"<code>{e(rid)}</code>")),
        ("datapack", f'<code>{e(str(run.get("name") or ""))}</code>'),
        ("submitted", e(str(run.get("submitted_at") or ""))),
        ("ran", e(_duration(_seconds(run.get("activated_at"), run.get("ended_at")))) if run.get("ended_at") else ""),
        ("campaign run", a(to.campaign(campaign), f"<code>{e(campaign)}</code>") if campaign else ""),
        ("runs again", a(to.run(run["rerun_of"]), f'<code>{e(run["rerun_of"])}</code>') if run.get("rerun_of") else ""),
        ("ran on", e(bound) or '<span class="muted">not bound</span>'),
        ("results", results),
    ], banner=banner, draft=st == rv.OPEN)
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(str(title))} · run report{e(title_suffix)}</title><style>{_CSS}{_LOG_CSS}{parts.CSS}</style></head>
<body><main>
{header}
<nav class="rtoc">{toc}<span class="spacer"></span><button type="button" data-fold="open">Expand all</button><button type="button" data-fold="close">Collapse all</button></nav>
{body}
</main><script>{parts.SCRIPT}</script></body></html>
"""


def _reason_html(run: dict) -> str:
    """Why the run ended as it did; a breakpoint timeout stands out: nobody answered a pause in time."""
    e = html.escape
    timed_out = (run.get("control") or {}).get("timed_out")
    if timed_out:
        return ('<div class="review-banner draft"><b>BREAKPOINT TIMEOUT</b>: the run ended in error because nobody pressed '
                f'Continue within {e(duration_text(timed_out.get("after") or 0))} at the breakpoint after step '
                f'<code>{e(str(timed_out.get("step")))}</code> (paused at {e(str(timed_out.get("since") or ""))}, ended at '
                f'{e(str(timed_out.get("at") or ""))}). The steps of that phase still to run were skipped, its finally '
                "steps ran, and the later phases did not run.</div>")
    return f'<div class="warn" style="margin:0 0 14px">{e(str(run["reason"]))}</div>' if run.get("reason") else ""


def _logs_html(logs: list[dict] | None, rid: str, to, intro: str = "") -> str:
    """Every log of the run in figures (size, lines, error and warning lines), each with a link to it in full and its
    error and warning lines, the first ones."""
    if not logs:
        return ""
    e = html.escape
    rows, details = [], []
    for x in logs:
        href = to.log(rid, x["key"]) if x["key"] else to.run_log(rid)
        name = a(href, f"<code>{e(x['label'])}</code>")
        if x.get("gone"):
            rows.append(f'<tr><td>{name}</td><td>{badge(x.get("state")) if x.get("state") else ""}</td>'
                        f'<td colspan="4" class="muted">gone (its run folder was removed, and its results zip does not hold it)</td></tr>')
            continue
        errors = f'<span class="warn">{x["errors"]}</span>' if x["errors"] else "0"
        rows.append(f'<tr><td>{name}</td><td>{badge(x.get("state")) if x.get("state") else ""}</td><td>{e(_size(x["size"]))}</td>'
                    f'<td>{x["lines"]}</td><td>{errors}</td>'
                    f'<td>{x["warnings"]}</td></tr>')
        if x["notable"]:
            more = x["errors"] + x["warnings"] - len(x["notable"])
            lines = "".join(f'<span class="l {cls}"><span class="n">{n}</span>{e(text)}</span>' for n, text, cls in x["notable"])
            details.append(f'<details><summary><code>{e(x["label"])}</code>: {x["errors"]} error line(s), {x["warnings"]} '
                           f'warning line(s)</summary><pre class="log-lines">{lines}</pre>'
                           + (f'<div class="muted">… and {more} more: {a(href, "the whole log")}</div>' if more > 0 else "")
                           + "</details>")
    intro = intro or ("Every log of the run: its own (what the sequencer did), then each step's (what its command "
                      "printed). The lines that look like errors or warnings are listed below each.")
    return (f'<h3>Logs</h3><div class="muted">{html.escape(intro)}</div>'
            '<div class="scroll"><table><thead><tr><th>Log</th><th>State</th><th>Size</th><th>Lines</th><th>Errors</th>'
            f'<th>Warnings</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>{"".join(details)}')


_LOG_CSS = """pre.log-lines { background:var(--card); border:1px solid var(--line); border-radius:6px; padding:6px 8px;
  overflow-x:auto; font:12px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; margin:6px 0; }
pre.log-lines .l { display:block; white-space:pre-wrap; word-break:break-all; }
pre.log-lines .l.e { color:var(--bad); } pre.log-lines .l.w { color:var(--err); }
pre.log-lines .n { display:inline-block; min-width:5ch; margin-right:8px; color:var(--muted); text-align:right; }
details { margin:4px 0; } summary { cursor:pointer; }"""


def _size(n) -> str:
    if n is None:
        return ""
    for unit in ("B", "kB", "MB", "GB"):
        if n < 1000 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return ""
