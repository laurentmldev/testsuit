// Copyright (C) 2026 Laurent Millet-Lacombe
// SPDX-License-Identifier: AGPL-3.0-or-later
//
// This file is part of testsuit.
// testsuit is free software: you can redistribute it and/or modify it under the terms of the GNU Affero
// General Public License as published by the Free Software Foundation, either version 3 of the License,
// or (at your option) any later version.
// testsuit is distributed in the hope that it will be useful, but WITHOUT ANY WARRANTY; without even the
// implied warranty of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU Affero General
// Public License for more details.
// You should have received a copy of the GNU Affero General Public License along with testsuit. If not,
// see <https://www.gnu.org/licenses/>.

// Issues form (sequencer README, section 10.6): issues.yml, where the issues of the tests repository go. Its sources
// (a backend, its options and credentials, labels), the default one, the routes that pick the source of a new issue,
// and how an issue names the requirements it is about.
import { useState } from "react";
import { Combo, Field, IdText, KeyValues, Section, Tags, Text, Toggle, type Choice } from "../fields";
import { send } from "../api";
import { barToggle, classes } from "../util";
import { IssueTypes } from "../pages/Issues";
import { ClassSourceForm, ClassVars, Credentials } from "./RequirementsForm";
import { clone, useSession, type Doc } from "./state";
import { tr, trx } from "../i18n";

type Data = Record<string, any>;
const NAME = /^[A-Za-z_][A-Za-z0-9_-]*$/;
const ROUTE_KEYS: (Choice & { example: string })[] = [
  { value: "testdef", description: tr("the name of the test definition that failed"), example: "speed_*" },
  { value: "step", description: tr("the step that failed, or holds the check: <stage>:<step> (a failed verdict has no step)"), example: "firmware:*" },
  { value: "criteria", description: tr("the criteria file of an unmet check (only checks have one)"), example: "criteria/firmware/*" },
  { value: "check", description: tr("the name of an unmet check (only checks have one)"), example: "speed_*" },
];
const ROUTES_HELP = tr("Why: when this repository's issues go to several projects (several sources), routes pre-select the right one for a new issue from what failed: a firmware step's failure to the firmware project, a bench calibration check to the lab's. Without routes, every new issue is proposed in the default source, to be changed by hand.\n\nHow: when a failure is reported (Issue… on the Run page, or tsq issue --create), the routes are read top to bottom; the first one whose patterns all match the failure picks the source, else the default source. The person reporting can still pick another one.\n\nPatterns are globs (* any text, ? one character, [abc] one of them, the whole value, case counts; left empty: anything) on:\n- testdef: the test definition's name;\n- step: <stage>:<step>, the failed step or the one holding an unmet check (a failed verdict has none);\n- criteria, check: an unmet check's criteria file and name.\n\nExample: step firmware:* to the firmware project, then criteria criteria/bench/* to the bench project. Put the most precise routes first.");
const REQS_HELP = tr("Why: to see which requirements are at risk. A requirement with an open issue is not really met, whatever its last run said: the Requirements subtab shows each requirement's open issues. An issue is about the requirements its failure verifies (from the links of its check, step or test definition, nothing to set), and about those it names itself, as set here.\n\n- Labels (the tracker's tags), both ways, with the pattern req:{id}:\n  · reading: an issue of the tracker with the label req:REQ-12, even one opened by hand, is about REQ-12 (the Requirements subtab shows it under REQ-12);\n  · creating, with \"give such labels\": an issue tsq creates for a failure of a check linked to REQ-12 gets the label req:REQ-12, so that the tracker can list the issues of REQ-12 too.\n  A requirement of another source: req:jama:SYS-4. Redmine has no labels: neither way.\n- Text: the id of a known requirement, as a whole word in the issue's title or text, names it (REQ-12 names REQ-12, not REQ-123).\n- Jira links: a Jira issue linked to the Jira issue of a requirement (its id being the Jira key) names it.\n\nKnown requirements are those the test definitions of this repository link (reqs). The Requirements subtab of Datapacks shows, for each requirement, its open issues and why each is about it. A source can have its own rules (in its card), e.g. labels off for a tool where labels are used otherwise.");
const FILTER_HELP = tr("Which of the issues its tool returns this source keeps (listed, searched, matched to requirements); every condition given must hold. An issue named by its reference is read whatever the filter.\n\n- state: open, closed or all: the issues the source ever lists.\n- labels: every one of them; any labels: at least one; not labels: none of them (case independent).\n- text, not text: a regular expression found (or not) in the title or the text, case independent: speed|counter.\n- title: a regular expression found in the title: ^\\[tsq\\].\n- projects: a group source: globs on the projects' paths (fw/*).\n- authors, assignees: their user names.\n- created / updated after, before: a date (2026-01-31), a date and time, or a time ago (90d, 12w, 6m, 1y).\n\nState and labels are asked of the tool (fewer issues read); the rest is applied to what it returns (at most 5,000 read).");
const FILTER_KEYS: { key: string; label: string; kind: "state" | "list" | "rx" | "date"; placeholder?: string }[] = [
  { key: "state", label: tr("State"), kind: "state" },
  { key: "labels", label: tr("Every label"), kind: "list", placeholder: "bench" },
  { key: "any_labels", label: tr("Any label"), kind: "list", placeholder: "bug" },
  { key: "not_labels", label: tr("No label"), kind: "list", placeholder: "wontfix" },
  { key: "text", label: tr("Text"), kind: "rx", placeholder: "speed|counter" },
  { key: "not_text", label: tr("Not text"), kind: "rx", placeholder: tr("duplicate of") },
  { key: "title", label: tr("Title"), kind: "rx", placeholder: "^\\[tsq\\]" },
  { key: "projects", label: tr("Projects"), kind: "list", placeholder: "fw/*" },
  { key: "authors", label: tr("Authors"), kind: "list", placeholder: "alice" },
  { key: "assignees", label: tr("Assignees"), kind: "list", placeholder: "carol" },
  { key: "created_after", label: tr("Created after"), kind: "date", placeholder: tr("2026-01-01 or 90d") },
  { key: "created_before", label: tr("Created before"), kind: "date", placeholder: "2026-12-31" },
  { key: "updated_after", label: tr("Updated after"), kind: "date", placeholder: "90d" },
  { key: "updated_before", label: tr("Updated before"), kind: "date", placeholder: "1y" },
];
const DATE = /^(\d+\s*[dwmyDWMY]|\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?([.]\d+)?(Z|[+-]\d{2}:?\d{2})?)?)$/;

const REQ_DEFAULTS: Data = { labels: "req:{id}", text: true, jira_links: true, add: true };

function pruned(obj: Data): Data {
  const out: Data = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length)
      || (typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length)) continue;
    out[k] = v;
  }
  return out;
}

export function IssuesForm({ doc, api }: { doc: Doc; api: { setData: (d: any) => void } }) {
  const { ctx } = useSession();
  const data: Data = doc.data || {};
  const backends: any[] = ctx.issue_backends || [];
  const sources: Data = data.sources || {};
  const names = Object.keys(sources);
  const defaultName = data.default || names[0];
  const setTop = (k: string, v: any) => {
    const next = clone(data);
    if (v === undefined || v === "" || (typeof v === "object" && v !== null && !Array.isArray(v) && !Object.keys(v).length)) delete next[k];
    else next[k] = v;
    api.setData(next);
  };
  const setSource = (n: string, spec: Data | undefined) => {
    const next = clone(sources);
    if (spec === undefined) delete next[n];
    else next[n] = pruned(spec);
    setTop("sources", next);
  };
  const [name, setName] = useState("");
  const [added, setAdded] = useState<string | null>(null);
  const bad = name && !NAME.test(name) ? tr("letters, digits, _ and - (the prefix of its references: name#42)") : name in sources ? tr("already a source") : null;
  const create = () => {
    if (!name || bad) return;
    setSource(name, { backend: backends[0]?.name || "gitlab" });
    setAdded(name);
    setName("");
  };
  return (
    <div className="form pad issues-form">
      <Section title={tr("Sources")} help={tr("Each source is one project of an issue tracker (or a GitLab group, a GitHub organization): where issues are read, and created. References name it: name#42 (#42 alone: the default source).")}>
        <div className="req-new">
          <strong>{tr("New source")}</strong>
          <input className="mono" placeholder={tr("its name: the prefix of its references (bench, firmware, jira…)")} value={name}
            onChange={(e) => setName(e.target.value.trim())} onKeyDown={(e) => e.key === "Enter" && create()} />
          <button className="primary" disabled={!name || !!bad} onClick={create}>{tr("+ Create source")}</button>
          {bad && <span className="bad-text small">{bad}</span>}
        </div>
        {names.length === 0 && <p className="muted">{tr("No source yet: failures cannot be reported nor bound to issues.")}</p>}
        {names.map((n) => (
          <IssueSource key={n} name={n} spec={sources[n] || {}} data={data} backends={backends} taken={names}
            isDefault={n === defaultName} startOpen={added === n || names.length === 1}
            onChange={(spec) => setSource(n, spec)}
            onRename={(to) => {
              const next = clone(data);
              next.sources = Object.fromEntries(Object.entries(sources).map(([k, v]) => [k === n ? to : k, v]));
              if (next.default === n) next.default = to;
              next.routes = (next.routes || []).map((r: Data) => (r?.source === n ? { ...r, source: to } : r));
              api.setData(next);
            }}
            onDefault={() => setTop("default", n === names[0] ? undefined : n)}
            onRemove={() => {
              const next = clone(data);
              delete next.sources[n];
              if (next.default === n) delete next.default;
              next.routes = (next.routes || []).filter((r: Data) => r?.source !== n);
              if (!next.routes.length) delete next.routes;
              api.setData(next);
            }} />
        ))}
        <p className="muted small">{trx("Backends available here: {0} (a plugin adds one with {1}). Credentials are read on the sequencer host, from an environment variable or a file.", backends.map((b) => b.name).join(", ") || "none", <code>register_issue_backend</code>)}</p>
      </Section>
      <Section title={tr("Classes")} collapsed={!Object.keys(data.classes || {}).length} help={tr("What several sources share (a server, how they sign in, a filter), written once with variables that each source of the class gives: a GitLab server with a project per source, a Jira site with a component per source.")}>
        <Classes data={data} backends={backends} setAll={api.setData} />
      </Section>
      <Section title={tr("Routes")} help={ROUTES_HELP}>
        <Routes value={data.routes || []} names={names} defaultName={defaultName} onChange={(v) => setTop("routes", v.length ? v : undefined)} />
      </Section>
      <Section title={tr("Requirements")} help={REQS_HELP}>
        <ReqRules value={data.requirements} onChange={(v) => setTop("requirements", v)} />
      </Section>
    </div>
  );
}

function IssueSource({ name, spec, data, backends, taken, isDefault, startOpen, onChange, onRename, onDefault, onRemove }: {
  name: string; spec: Data; data: Data; backends: any[]; taken: string[]; isDefault: boolean; startOpen?: boolean;
  onChange: (spec: Data) => void; onRename: (to: string) => void; onDefault: () => void; onRemove: () => void;
}) {
  const { sid } = useSession();
  const [open, setOpen] = useState(!!startOpen);
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<any>(null);
  const options: Data = spec.options || {};
  const set = (k: string, v: any) => onChange({ ...spec, [k]: v });
  const ofClass = spec.class ? String(spec.class) : null;
  const classDefs: Data = data.classes || {};
  const classChoices: Choice[] = Object.entries<any>(classDefs).map(([c, d]) => ({
    value: `class:${c}`, description: [tr("class (backend {0})", d?.backend || "?"), d?.description || d?.label].filter(Boolean).join(": "),
  }));
  const pickBackend = (v: string) => {
    if (v.startsWith("class:")) {                  // a class: the source keeps only its label and the values
      const c = v.slice(6);
      onChange(pruned({ class: c, label: spec.label, vars: ofClass === c ? spec.vars : undefined }));
    } else onChange(ofClass ? pruned({ backend: v, label: spec.label }) : { ...spec, backend: v });
  };
  const where = ["project", "repo", "group", "org"].map((k) => options[k]).find(Boolean);
  const test = async () => {
    setOpen(true);
    setTesting(true);
    setResult(null);
    try {
      setResult(await send("POST", `edit/sessions/${sid}/issues/test`, { source: name, data }));
    } catch (e: any) {
      setResult({ error: String(e?.message || e) });
    } finally {
      setTesting(false);
    }
  };
  return (
    <div className={classes("req-source", isDefault && "default", !open && "folded")}>
      <div className="req-source-head bar-toggle" onClick={barToggle(() => setOpen(!open))}>
        <button className="fold" onClick={() => setOpen(!open)} title={open ? tr("Fold it") : tr("Edit it")}>{open ? "▾" : "▸"}</button>
        <IdText value={name} taken={taken} onChange={onRename} />
        {!open && <span className="req-source-sum small muted">
          <code>{spec.backend || "?"}</code>{where ? ` · ${where}` : ""}{spec.label ? ` · ${spec.label}` : ""}</span>}
        <label className="toggle" title={tr("The source of references without a prefix (#42), and of new issues no route picks")}>
          <input type="radio" checked={isDefault} onChange={onDefault} />{" "}{tr("default")}
        </label>
        <span className="grow" />
        <button className="small" disabled={testing} onClick={test}
          title={tr("Read its open issues as in this form (saved or not): the credentials are read on the sequencer host")}>
          {testing ? tr("Testing…") : tr("Test connection")}</button>
        <button className="icon" title={tr("Remove this source (and its routes)")} onClick={onRemove}>×</button>
      </div>
      {open && <>
        {result && (
          <div className={classes("req-test", result.error ? "bad" : "ok")}>
            {result.error ? <div>{result.error}</div> : (
              <div>✓ {result.count}{" "}{tr("open issue(s) read in")}{" "}{result.seconds} s{result.issues?.length ? ":" : ""}
                {result.issues?.length > 0 && <ul className="small">{result.issues.map((i: any) => <li key={i.id}><code>{name}#{i.id}</code> {i.title}</li>)}</ul>}
                {result.projects?.length > 0 && <div className="small muted">{trx("Projects: {0}", result.projects.join(", "))}</div>}
                <IssueTypes types={result.types} />
              </div>
            )}
            {result.calls?.length > 0 && (
              <details className="small"><summary>{trx("{0} call(s) to the server", result.calls.length)}</summary>
                {result.calls.map((x: any, i: number) => <div key={i} className="mono">{x.method} {x.url} → {x.status ?? x.error}</div>)}
              </details>
            )}
          </div>
        )}
        <Field label={tr("Backend")} help={tr("The issue tracker (gitlab, github, jira, redmine, or a plugin's), or a class of this file (class:<name>): a source of a class gives only its label and the values of the class variables.")}
          error={ofClass ? (classDefs[ofClass] ? null : tr("no class '{0}' in this file (Classes, below)", ofClass)) : spec.backend && !backends.some((b) => b.name === String(spec.backend).toLowerCase()) ? tr("no backend '{0}' here: a plugin registers it", spec.backend) : null}>
          <Combo mono value={ofClass ? `class:${ofClass}` : spec.backend} onChange={pickBackend} choices={[...classChoices, ...backendChoices(backends)]} />
        </Field>
        {ofClass ? <ClassSourceForm name={name} cls={ofClass} def={classDefs[ofClass]} spec={spec} help={() => undefined} onChange={onChange} /> : <>
          <SpecFields name={name} spec={spec} backends={backends} onChange={onChange} />
          <Field label={tr("Variables")} wide help={tr("Values put in its label, options, credentials, labels and filter: {{ name }} (Jinja2). A source of a class gives the values of the class variables instead.")}>
            <KeyValues value={spec.vars} keyPlaceholder={tr("new variable (team, project…)")} placeholder={tr("its value")}
              onChange={(v) => set("vars", Object.keys(v).length ? v : undefined)} />
          </Field>
        </>}
      </>}
    </div>
  );
}

/** A glob of a route (fnmatch, case counts) as a regular expression. */
function globRx(glob: string): RegExp {
  let rx = "";
  for (let i = 0; i < glob.length; i++) {
    const c = glob[i];
    if (c === "*") rx += ".*";
    else if (c === "?") rx += ".";
    else if (c === "[") {
      const end = glob.indexOf("]", i + 2);
      if (end < 0) rx += "\\[";
      else { const set = glob.slice(i + 1, end); rx += `[${set.startsWith("!") ? "^" + set.slice(1) : set}]`; i = end; }
    } else rx += c.replace(/[.+^${}()|\\\/]/g, "\\$&");
  }
  return new RegExp(`^${rx}$`, "s");
}

/** The backend part of a source or of a class: label, options, TLS, how it signs in, labels, filter, requirements. */
function SpecFields({ name, spec, backends, onChange }: { name: string; spec: Data; backends: any[]; onChange: (spec: Data) => void }) {
  const backend = backends.find((b) => b.name === String(spec.backend || "").toLowerCase());
  const options: Data = spec.options || {};
  const credentials: Data = spec.credentials || {};
  const set = (k: string, v: any) => onChange({ ...spec, [k]: v });
  const optionChoices: Choice[] = Object.entries<string>(backend?.options || {}).filter(([k]) => k !== "verify")
    .map(([k, d]) => ({ value: k, description: d }));
  // one way to sign in: the method whose credentials are those given (else the first); only its credentials shown
  const methods: any[] = backend?.auth || [];
  const given = Object.keys(credentials).filter((k) => credentials[k]);
  const method = methodOf(methods, given);
  const credRows = method ? [...new Set([...method.credentials, ...given.filter((k) => !method.credentials.includes(k))])]
    : [...new Set([...Object.keys(credentials), ...Object.keys(backend?.credentials || {})])];
  const mixed = !!method && given.some((k) => !method.credentials.includes(k));
  const pickMethod = (name: string) => {
    const m = methods.find((x) => x.name === name);
    if (!m) return;
    const kept = Object.fromEntries(Object.entries(credentials).filter(([k]) => m.credentials.includes(k)));
    set("credentials", Object.keys(kept).length ? kept : undefined);
    setPicked(name);
  };
  const [picked, setPicked] = useState<string | null>(null);
  const shown = picked && !given.length ? methods.find((x) => x.name === picked) || method : method;
  const rows = shown && shown !== method ? shown.credentials : credRows;
  return (
    <>
        <Field label={tr("Label")} help={tr("Its name in the UI and the reports (default: the source's name).")}><Text value={spec.label} onChange={(v) => set("label", v)} placeholder={name} /></Field>
        <Field label={tr("Options")} wide help={tr("Where the project is, and how to reach it. ") + Object.entries<string>(backend?.options || {}).map(([k, d]) => `${k}: ${d}`).join(" ")}
          hint={optionChoices.length > 0 && optionChoices.some((c) => !(c.value in options)) && <span className="small muted">{optionChoices.filter((c) => !(c.value in options)).map((c) => c.value).join(", ")}{optionChoices.some((c) => !(c.value in options)) ? tr(": other options of this backend") : ""}</span>}>
          <KeyValues value={options} known={optionChoices} exclude={["verify"]} keyPlaceholder={tr("new option (url, project…)")} onChange={(v) => set("options", v)} />
        </Field>
        <Field label="TLS" help={tr("How the server's certificate is checked:\n\n- against the usual authorities;\n- against a CA bundle: a file on the sequencer host, relative to testsuit.toml's folder (your company's CA);\n- not at all: a self-signed certificate, but anyone on the way could read the token.")}>
          <Tls value={options.verify} onChange={(v) => set("options", pruned({ ...options, verify: v }))} />
        </Field>
        {methods.length > 1 && (
          <Field label={tr("Sign in with")} help={tr("The way this source signs in to the server: ") + methods.map((m) => `${m.label} (${m.credentials.join(", ")})`).join("; ") + "."}>
            <select value={shown?.name || ""} onChange={(e) => pickMethod(e.target.value)}>
              {methods.map((m) => <option key={m.name} value={m.name}>{m.label}</option>)}
            </select>
          </Field>
        )}
        <Field label={tr("Credentials")} wide help={tr("Never written here: an environment variable (env:) or a file (file:) on the sequencer host. ") + Object.entries<string>(backend?.credentials || {}).filter(([k]) => rows.includes(k)).map(([k, d]) => `${k}: ${d}`).join(" ")}>
          <Credentials value={credentials} rows={rows} help={backend?.credentials} onChange={(v) => set("credentials", v)} />
          {mixed && <div className="bad-text small">{trx("{0}: not used to sign in this way (remove it)", given.filter((k) => !shown?.credentials.includes(k)).join(", "))}</div>}
        </Field>
        <Field label={tr("Labels")} help={tr("The tracker's labels (tags) given to every issue tsq creates in this source, e.g. tsq, automated-test.\n\n- To find them in the tracker (a filter, a board), apart from those people open by hand.\n- Besides one label per requirement (Requirements, below).") + (backend?.name === "redmine" ? tr(" Redmine has no labels: not sent.") : "")}>
          <Tags value={spec.labels} onChange={(v) => set("labels", v.length ? v : undefined)} placeholder={spec.labels?.length ? "" : "tsq"} />
        </Field>
        <Field label={tr("Filter")} wide help={FILTER_HELP}>
          <FilterEditor value={spec.filter} onChange={(v) => set("filter", v)} />
        </Field>
        <Field label={tr("Requirements")} help={tr("How the issues of this source name requirements, when not as the file says (its Requirements section, below).\n\n") + REQS_HELP}>
          <ReqRules value={spec.requirements} onChange={(v) => set("requirements", v)} inherit />
        </Field>
    </>
  );
}

function backendChoices(backends: any[]): Choice[] {
  return backends.map((b) => ({ value: b.name, description: [b.description, b.capabilities?.length ? tr("can: {0}", b.capabilities.join(", ")) : ""].filter(Boolean).join(" · ") }));
}

/** The filter of a source or a class: the conditions given, one row each, and Add condition. */
function FilterEditor({ value, onChange }: { value?: Data | null; onChange: (v: Data | undefined) => void }) {
  const f: Data = value && typeof value === "object" ? value : {};
  const given = FILTER_KEYS.filter((k) => f[k.key] !== undefined);
  const missing = FILTER_KEYS.filter((k) => f[k.key] === undefined);
  const put = (k: string, v: any) => {
    const next = { ...f, [k]: v };
    if (v === undefined) delete next[k];
    onChange(Object.keys(next).length ? next : undefined);
  };
  const templ = (x: any) => String(x ?? "").includes("{{");        // a class variable: checked once rendered
  const badDate = (x: any) => !!x && !templ(x) && !DATE.test(String(x).trim());
  const badRx = (x: any) => { if (templ(x)) return null; try { new RegExp(String(x || "")); return null; } catch (e: any) { return String(e.message || e); } };
  return (
    <div className="issues-filter">
      {given.length === 0 && <span className="muted small">{tr("none: every issue of the tool.")}{" "}</span>}
      {given.length > 0 && (
        <table className="grid compact"><tbody>{given.map((k) => (
          <tr key={k.key}>
            <td className="nowrap small">{k.label}</td>
            <td>
              {k.kind === "state" && (
                <select value={String(f.state)} onChange={(e) => put("state", e.target.value)}>
                  <option value="open">{tr("open")}</option><option value="closed">{tr("closed")}</option><option value="all">{tr("all")}</option>
                </select>
              )}
              {k.kind === "list" && <Tags value={Array.isArray(f[k.key]) ? f[k.key] : [String(f[k.key])]} placeholder={tr("add… ({0})", k.placeholder)}
                onChange={(v) => put(k.key, v.length ? v : [])} />}
              {k.kind === "rx" && <Text mono value={f[k.key]} placeholder={k.placeholder} invalid={!!badRx(f[k.key])} onChange={(v) => put(k.key, v)} />}
              {k.kind === "rx" && badRx(f[k.key]) && <div className="bad-text small">{trx("not a regular expression: {0}", badRx(f[k.key]))}</div>}
              {k.kind === "date" && <Text mono value={f[k.key]} placeholder={k.placeholder} invalid={badDate(f[k.key])}
                onChange={(v) => put(k.key, v)} />}
              {k.kind === "date" && badDate(f[k.key]) && <div className="bad-text small">{tr("a date (2026-01-31) or a time ago (90d, 12w, 6m, 1y)")}</div>}
            </td>
            <td><button className="icon" title={tr("Remove this condition")} onClick={() => put(k.key, undefined)}>×</button></td>
          </tr>
        ))}</tbody></table>
      )}
      {missing.length > 0 && (
        <select value="" onChange={(e) => {
          const k = FILTER_KEYS.find((x) => x.key === e.target.value);
          if (k) put(k.key, k.kind === "state" ? "open" : k.kind === "list" ? [] : "");
        }}>
          <option value="">{tr("+ Add a condition…")}</option>
          {missing.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}
        </select>
      )}
    </div>
  );
}

/** The classes of the file: a backend, its options and credentials, labels, filter, written once, with variables;
 *  each source of a class gives only its label and the values of the variables. */
function Classes({ data, backends, setAll }: { data: Data; backends: any[]; setAll: (d: Data) => void }) {
  const defs: Data = data.classes || {};
  const names = Object.keys(defs);
  const [name, setName] = useState("");
  const [added, setAdded] = useState<string | null>(null);
  const bad = name && !NAME.test(name) ? tr("letters, digits, _ and -") : name in defs ? tr("already a class") : null;
  const setClass = (n: string, spec: Data | undefined) => {
    const next = clone(data);
    next.classes = { ...(next.classes || {}) };
    if (spec === undefined) delete next.classes[n];
    else next.classes[n] = pruned(spec);
    if (!Object.keys(next.classes).length) delete next.classes;
    setAll(next);
  };
  const create = () => {
    if (!name || bad) return;
    setClass(name, { backend: backends[0]?.name || "gitlab", vars: { project: { mandatory: true, help: tr("the project of each source") } },
      options: { project: "{{ project }}" } });
    setAdded(name);
    setName("");
  };
  const users = (c: string) => Object.entries<any>(data.sources || {}).filter(([, s]) => String(s?.class || "") === c).map(([n]) => n);
  return (
    <div className="req-sources">
      <div className="req-new">
        <strong>{tr("New class")}</strong>
        <input className="mono" placeholder={tr("its name (company_gitlab…)")} value={name} onChange={(e) => setName(e.target.value.trim())}
          onKeyDown={(e) => e.key === "Enter" && create()} />
        <button disabled={!name || !!bad} onClick={create}>{tr("+ Create class")}</button>
        {bad && <span className="bad-text small">{bad}</span>}
      </div>
      {names.map((n) => {
        const def: Data = defs[n] || {};
        const used = users(n);
        return (
          <ClassCard key={n} name={n} def={def} used={used} taken={names} backends={backends} startOpen={added === n}
            onChange={(spec) => setClass(n, spec)}
            onRename={(to) => {
              const next = clone(data);
              next.classes = Object.fromEntries(Object.entries<any>(defs).map(([k, v]) => [k === n ? to : k, v]));
              for (const s of Object.values<any>(next.sources || {})) if (s && s.class === n) s.class = to;
              setAll(next);
            }}
            onRemove={() => setClass(n, undefined)} />
        );
      })}
      {names.length === 0 && <p className="muted small">{trx("A class holds what several sources share (the server, how it signs in, a filter), with variables each source gives (its project, its team): {0}. A source then picks {1} as its backend.", <code>{"project: \"{{ team }}/bench\""}</code>, <code>class:&lt;name&gt;</code>)}</p>}
    </div>
  );
}

function ClassCard({ name, def, used, taken, backends, startOpen, onChange, onRename, onRemove }: {
  name: string; def: Data; used: string[]; taken: string[]; backends: any[]; startOpen?: boolean;
  onChange: (spec: Data) => void; onRename: (to: string) => void; onRemove: () => void;
}) {
  const [open, setOpen] = useState(!!startOpen);
  const vars = Object.keys(def.vars || {});
  return (
    <div className={classes("req-source", !open && "folded")}>
      <div className="req-source-head bar-toggle" onClick={barToggle(() => setOpen(!open))}>
        <button className="fold" onClick={() => setOpen(!open)} title={open ? tr("Fold it") : tr("Edit it")}>{open ? "▾" : "▸"}</button>
        <IdText value={name} taken={taken} onChange={onRename} />
        {!open && <span className="req-source-sum small muted">
          <code>{def.backend || "?"}</code>{vars.length ? tr(" · variables {0}", vars.join(", ")) : ""}</span>}
        <span className="grow" />
        <span className="muted small">{used.length ? tr("used by {0}", used.join(", ")) : tr("no source uses it")}</span>
        <button className="icon" disabled={used.length > 0} title={used.length ? tr("Its sources use it: give them another backend first") : tr("Remove this class")} onClick={onRemove}>×</button>
      </div>
      {open && <>
        <Field label={tr("Backend")} help={tr("The issue tracker of its sources.")}>
          <Combo mono value={def.backend} onChange={(v) => onChange({ ...def, backend: v })} choices={backendChoices(backends)} />
        </Field>
        <Field label={tr("Description")} help={tr("What it is for (shown when picking a class).")}><Text value={def.description} onChange={(v) => onChange({ ...def, description: v || undefined })} /></Field>
        <SpecFields name={name} spec={def} backends={backends} onChange={onChange} />
        <Field label={tr("Class variables")} wide help={tr("Declared here, given by each source of the class.\n\n- Used as {{ name }} in its label, options, credentials, labels and filter.\n- Mandatory: every source must give a value.\n- A default is used when it gives none.")}>
          <ClassVars value={def.vars || {}} onChange={(v) => onChange({ ...def, vars: Object.keys(v).length ? v : undefined })}
            hint="{{ name }} in the label, options, credentials (env:GITLAB_TOKEN_{{ team }}), labels and filter of the class; each source of it gives the values." />
        </Field>
      </>}
    </div>
  );
}

function Routes({ value, names, defaultName, onChange }: { value: Data[]; names: string[]; defaultName?: string; onChange: (v: Data[]) => void }) {
  const rows = Array.isArray(value) ? value : [];
  const put = (i: number, r: Data) => onChange(rows.map((x, j) => (j === i ? pruned(r) : x)));
  const move = (i: number, d: number) => {
    const next = [...rows];
    [next[i], next[i + d]] = [next[i + d], next[i]];
    onChange(next);
  };
  const sourceChoices: Choice[] = names.map((n) => ({ value: n }));
  // a failure to try the routes on: which source would a new issue about it go to?
  const [sample, setSample] = useState<Data>({ testdef: "", step: "", criteria: "", check: "" });
  const tried = ROUTE_KEYS.some((k) => sample[k.value]);
  const hit = rows.findIndex((r) => ROUTE_KEYS.some((k) => r[k.value])
    && ROUTE_KEYS.every((k) => !r[k.value] || globRx(String(r[k.value])).test(String(sample[k.value] || ""))));
  return (
    <div>
      {rows.length > 0 && (
        <table className="grid compact issues-routes">
          <thead><tr><th>#</th><th title={tr("Where a new issue about a failure this route matches goes")}>{tr("Source")}</th>
            {ROUTE_KEYS.map((k) => <th key={k.value} title={`${k.description}; e.g. ${k.example}`}>{k.value}</th>)}<th /></tr></thead>
          <tbody>{rows.map((r, i) => (
            <tr key={i} className={classes(tried && hit === i && "issues-route-hit")}>
              <td className="muted">{i + 1}</td>
              <td><Combo mono value={r.source} choices={sourceChoices} onChange={(v) => put(i, { ...r, source: v })} /></td>
              {ROUTE_KEYS.map((k) => (
                <td key={k.value} title={tr("{0}: a glob, e.g. {1}; empty: anything", k.description, k.example)}><Text mono value={r[k.value]} placeholder="*" onChange={(v) => put(i, { ...r, [k.value]: v.trim() || undefined })} /></td>
              ))}
              <td className="nowrap">
                <button className="icon" disabled={i === 0} title={tr("Before")} onClick={() => move(i, -1)}>↑</button>
                <button className="icon" disabled={i === rows.length - 1} title={tr("After")} onClick={() => move(i, 1)}>↓</button>
                <button className="icon" title={tr("Remove this route")} onClick={() => onChange(rows.filter((_, j) => j !== i))}>×</button>
              </td>
            </tr>
          ))}</tbody>
        </table>
      )}
      {rows.some((r) => r.source && !names.includes(r.source)) && <div className="bad-text small">{tr("A route names a source that is not in this file.")}</div>}
      {rows.some((r) => !ROUTE_KEYS.some((k) => r[k.value])) && <div className="bad-text small">{tr("A route needs at least one pattern.")}</div>}
      <button className="small" disabled={!names.length} onClick={() => onChange([...rows, { source: names[0], step: "" }])}>{tr("+ Add route")}</button>
      <div className="hint">{tr("Read top to bottom: the first route whose patterns all match a failure picks the source of a new issue about it; none: the default source")}{defaultName ? <> (<code>{defaultName}</code>)</> : null}{tr(". Patterns are globs (")}<code>*</code>{" "}{tr("any text,")}{" "}<code>?</code>{" "}{tr("one character,")}{" "}<code>[ab]</code>{" "}{tr("one of them) on the whole value; empty matches anything. E.g.")}{" "}<code>step firmware:*</code>{" "}{tr("sends the failures of the firmware stage to its project;")}{" "}<code>criteria criteria/bench/*</code>{" "}{tr("the unmet checks of those criteria. A failed verdict has no step, criteria nor check: only a")}{" "}<code>testdef</code>{" "}{tr("pattern takes it. Whoever reports can still pick another source.")}</div>
      {names.length > 0 && (
        <div className="issues-route-try">
          <span className="small">{trx("{0} a failure", <strong>{tr("Try:")}</strong>)}</span>
          {ROUTE_KEYS.map((k) => (
            <input key={k.value} className="mono small" placeholder={k.value} title={k.description} value={sample[k.value]}
              onChange={(e) => setSample({ ...sample, [k.value]: e.target.value })} />
          ))}
          {tried && <span className="small">→ <code>{hit >= 0 ? rows[hit].source : defaultName}</code>
            {hit >= 0 ? tr(" (route {0})", hit + 1) : tr(" (no route matches: the default source)")}</span>}
        </div>
      )}
    </div>
  );
}

function ReqRules({ value, onChange, inherit }: { value?: Data | null; onChange: (v: Data | undefined) => void; inherit?: boolean }) {
  const given: Data = value && typeof value === "object" ? value : {};
  if (inherit && !value) {
    return <span className="small muted">{tr("as the file says")}{" "}<button className="link small" onClick={() => onChange({ ...REQ_DEFAULTS })}>{tr("set them for this source…")}</button></span>;
  }
  const v = { ...REQ_DEFAULTS, ...given };
  // written as given: the keys left at their default are left out
  const put = (k: string, x: any) => {
    const next: Data = { ...given, [k]: x };
    for (const [d, dv] of Object.entries(REQ_DEFAULTS)) if (next[d] === dv) delete next[d];
    onChange(Object.keys(next).length || inherit ? next : undefined);
  };
  const labelsOff = v.labels === false;
  const pattern = labelsOff ? "" : String(v.labels);
  return (
    <div className="issues-req-rules">
      <div className="row">
        <Toggle value={!labelsOff} label={tr("Labels:")} onChange={(on) => put("labels", on ? REQ_DEFAULTS.labels : false)} />
        {!labelsOff && <Text mono value={pattern} invalid={!pattern.includes("{id}")} onChange={(x) => put("labels", x)} placeholder="req:{id}" />}
        {!labelsOff && !pattern.includes("{id}") && <span className="bad-text small">{tr("a pattern with")}{" "}{"{id}"}</span>}
      </div>
      <div className="hint">{labelsOff ? tr("Labels name no requirement.") : <>{trx("An issue labelled {0} is about REQ-12 ({1}: jama:SYS-4 of another source; spaces become _).", <code>{pattern.replace("{id}", "REQ-12")}</code>, <code>{pattern.replace("{id}", "jama:SYS-4")}</code>)}</>}</div>
      {!labelsOff && <Toggle value={v.add} label={tr("Give such labels to the issues tsq creates")} onChange={(x) => put("add", x)} />}
      {!labelsOff && <div className="hint">{tr("A failure of a check linked to REQ-12 gives its new issue the label above, so that the tracker lists the issues of REQ-12 too; editable before the issue is created. Redmine has no labels: none sent.")}</div>}
      <Toggle value={v.text} label={tr("A known requirement's id in an issue's title or text names it")} onChange={(x) => put("text", x)} />
      <div className="hint">{trx("As a whole word: “REQ-12 drifts” names REQ-12, “REQ-123” does not. Known requirements: those the test definitions of this repository link ({0}).", <code>reqs</code>)}</div>
      <Toggle value={v.jira_links} label={tr("Jira: an issue link to the requirement's own issue names it")} onChange={(x) => put("jira_links", x)} />
      <div className="hint">{tr("For requirements kept as Jira issues (their id is the Jira key): an issue linked to one of them (relates to, blocks…) is about it.")}</div>
      {inherit && <button className="link small" onClick={() => onChange(undefined)}>{tr("as the file says")}</button>}
    </div>
  );
}

/** The sign-in method of the credentials given: the one that has them all (else most of them); the first when none. */
function methodOf(methods: any[], given: string[]): any | null {
  if (!methods.length) return null;
  let best = methods[0];
  let score = -1;
  for (const m of methods) {
    const has = given.filter((k) => m.credentials.includes(k)).length;
    const s = has * 10 - (m.credentials.length - has) - (given.length - has) * 10;
    if (has > 0 && s > score) { best = m; score = s; }
  }
  return best;
}

/** The TLS check of a server: the usual authorities (true, left out), a CA bundle (a file), or none (false). */
function Tls({ value, onChange }: { value: any; onChange: (v: any) => void }) {
  const off = value === false || ["false", "no", "off", "0"].includes(String(value).toLowerCase());
  const bundle = !off && typeof value === "string" && !["true", "yes", "on", "1", ""].includes(value.toLowerCase());
  const [file, setFile] = useState(bundle ? String(value) : "");
  const [choice, setChoice] = useState<"on" | "bundle" | "off" | null>(null);   // a CA bundle picked, its file not given yet
  const mode = off ? "off" : bundle ? "bundle" : choice === "bundle" ? "bundle" : "on";
  return (
    <div className="issues-tls">
      <select value={mode} onChange={(e) => {
        const m = e.target.value as "on" | "bundle" | "off";
        setChoice(m);
        onChange(m === "off" ? false : m === "bundle" ? (file || undefined) : undefined);
      }}>
        <option value="on">{tr("Check the certificate")}</option>
        <option value="bundle">{tr("Check it with a CA bundle…")}</option>
        <option value="off">{tr("Don't check it (self-signed)")}</option>
      </select>
      {mode === "bundle" && <Text mono value={bundle ? String(value) : file} placeholder="certs/company-ca.pem"
        onChange={(v) => { setFile(v); onChange(v.trim() || undefined); }} />}
      {off && <span className="bad-text small">{tr("the server is not authenticated: use it only on a network you trust")}</span>}
    </div>
  );
}
