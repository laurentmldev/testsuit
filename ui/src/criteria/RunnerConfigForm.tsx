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

// The form of an exploit_runner configuration (exploit README, "exploit_runner configuration"), next to its YAML
// in the criteria editor: its settings, the optional ones offered to add, and its sessions, each running a
// scenario (or a folder of scenarios) picked in the folders of the workspace (PathTree). It edits the text of the file (the
// YAML library's document, so that its comments and the order of its keys stay as they are).
import { useMemo, useState, type ReactNode } from "react";
import { isCollection, isMap, isScalar, parseDocument, type Document, type Pair } from "yaml";
import { Combo, Dialog, Field, KeyValues, Section, Tags, Text, type Choice } from "../fields";
import { classes } from "../util";
import type { Overview, Problem, RunnerLint } from "./adapter";
import { tr, trx } from "../i18n";
import { folderTree, normalize, PathTree, pickableShown, relTo, type FolderNode } from "./PathTree";

/** What a configuration holds besides its sessions (service.py RUNNER_GLOBALS), and the dates (also of a session). */
export const RUNNER_GLOBALS = ["name", "description", "results_path", "defaultDataPath", "dictionaries", "dico_files", "keys"];
const DATES = ["minDate", "maxDate", "shiftDateSec", "shiftDateRegex"];

/** The help of a field (as the sample of the exploit README says it). */
const help = (field: string): string => ({
  name: tr("The name of the run, in the report."),
  description: tr("What the run is for, in Markdown: shown in the report."),
  results_path: tr("Where the results and the report are written, relative to this file (default: its folder)."),
  defaultDataPath: tr("The data (folders of test runs) of every session that has no default data of its own. Optional, and a default: the data picked when running it (the Run page) replaces it. `testrun_path(<session>)/<path>` points into the results of an earlier session."),
  dictionaries: tr("YAML files of keys that render the test runs (`{{ my.key }}`), each one over the ones before it."),
  dico_files: tr("Another name of `dictionaries`, read after them."),
  keys: tr("Keys set for this run over the dictionaries (dotted names allowed): written in `custom_keys.yml`, listed in the report."),
  minDate: tr("Only the data from this time on (seconds), for every session that does not set its own."),
  maxDate: tr("Only the data up to this time (seconds), for every session that does not set its own."),
  shiftDateSec: tr("A shift of the times of the data: seconds, or a parameter (`/clock_drift`) that holds it."),
  shiftDateRegex: tr("The parameters whose times are shifted (a regular expression)."),
  testruns_path: tr("What the session runs: a test run (a folder of `*.mexploit.yml` test suites), one test suite file, or a folder of test runs (run in parallel)."),
  session_data_path: tr("The data of this session, instead of the default data of the configuration. A default too: the data given when running it replaces it."),
} as Record<string, string>)[field] || "";

const PATHS = { anyOf: [{ type: "string" }, { type: "array", items: { type: "string" } }] };
const DATE = { anyOf: [{ type: "number" }, { type: "string" }] };

/** JSON Schema of an exploit_runner configuration, for the completion and hover help of its YAML view. */
export function runnerSchema() {
  const dates = Object.fromEntries(DATES.map((k) => [k, { ...DATE, description: help(k) }]));
  return {
    $schema: "http://json-schema.org/draft-07/schema#",
    type: "object",
    properties: {
      name: { type: "string", description: help("name") },
      description: { type: "string", description: help("description") },
      results_path: { type: "string", description: help("results_path") },
      defaultDataPath: { ...PATHS, description: help("defaultDataPath") },
      dictionaries: { ...PATHS, description: help("dictionaries") },
      dico_files: { ...PATHS, description: help("dico_files") },
      keys: { type: "object", description: help("keys") },
      ...dates,
    },
    additionalProperties: {
      type: "object", additionalProperties: false, required: ["testruns_path"],
      description: tr("A session: one test run, or each test run of a folder, on its data."),
      properties: { testruns_path: { type: "string", description: help("testruns_path") }, defaultDataPath: { ...PATHS, description: help("session_data_path") }, ...dates },
    },
  };
}

export { relTo };

const empty = (v: any) => v === undefined || v === null || v === "" || (Array.isArray(v) && !v.length)
  || (typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length);
const asList = (v: any): string[] => (empty(v) ? [] : Array.isArray(v) ? v.map(String) : [String(v)]);

/** A date typed in the form: a number of seconds as a number, else the text (a parameter, `/clock_drift`). */
function dateValue(text: string): any {
  const t = text.trim();
  return /^-?\d+(\.\d+)?$/.test(t) ? Number(t) : t;
}

/** The pair of a top-level key of the document, and where the sessions start (the first mapping that is not a
 *  setting): a new setting goes before them. */
function topPairs(doc: Document) {
  const items = (isMap(doc.contents) ? doc.contents.items : []) as Pair[];
  const keyOf = (p: Pair) => (isScalar(p.key) ? String(p.key.value) : String(p.key));
  return { items, keyOf };
}

/** The new value of a node: a list keeps the style of the one it replaces (a string for one item that was a string,
 *  flow or block); a mapping too. */
function nodeFor(doc: Document, value: any, previous: any) {
  if (Array.isArray(value) && value.length === 1 && isScalar(previous)) return doc.createNode(value[0]);
  const node: any = doc.createNode(value);
  if (isCollection(node)) node.flow = isCollection(previous) ? !!(previous as any).flow
    : Array.isArray(value) && JSON.stringify(value).length < 60;
  return node;
}

export function RunnerConfigForm({ path, text, onText, ov, lint, open, root, onYaml }: {
  /** switches to the YAML view (to fix a file that does not parse) */
  onYaml?: () => void;
  /** the configuration, relative to the root of the folder */
  path: string;
  /** the folder on the user's disk (the exploit mode), to show the full path of the file */
  root?: string;
  text: string;
  onText: (text: string) => void;
  ov: Overview | null;
  /** its problems and the test runs of its sessions, from the server */
  lint: RunnerLint | null;
  open: (path: string, line?: number) => void;
}) {
  const parsed = useMemo(() => {
    const doc = parseDocument(text);
    return doc.errors.length ? null : doc;
  }, [text]);
  const data: Record<string, any> = useMemo(() => {
    const js = parsed?.toJS();
    return js && typeof js === "object" && !Array.isArray(js) ? js : {};
  }, [parsed]);

  /** Changes the document and writes it back as text. */
  const edit = (change: (doc: Document) => void) => {
    const doc = parseDocument(text);
    if (doc.errors.length) return;
    if (!isMap(doc.contents)) doc.contents = doc.createNode({}) as any;
    change(doc);
    onText(String(doc));
  };
  const setTop = (key: string, value: any) => edit((doc) => {
    const { items, keyOf } = topPairs(doc);
    const at = items.findIndex((p) => keyOf(p) === key);
    if (empty(value)) {
      if (at >= 0) items.splice(at, 1);
      return;
    }
    if (at >= 0) {
      items[at].value = nodeFor(doc, value, items[at].value);
      return;
    }
    // before the sessions, after the other settings
    const firstSession = items.findIndex((p) => !RUNNER_GLOBALS.includes(keyOf(p)) && !DATES.includes(keyOf(p)) && isMap(p.value));
    const pair = doc.createPair(key, nodeFor(doc, value, null));
    items.splice(firstSession >= 0 ? firstSession : items.length, 0, pair as Pair);
  });
  const setSession = (session: string, key: string, value: any) => edit((doc) => {
    const node = doc.get(session, true);
    if (!isMap(node)) return;
    if (empty(value)) node.delete(key);
    else node.set(key, nodeFor(doc, value, node.get(key, true)));
  });
  const renameSession = (from: string, to: string) => edit((doc) => {
    const { items, keyOf } = topPairs(doc);
    const pair = items.find((p) => keyOf(p) === from);
    if (!pair) return;
    if (isScalar(pair.key)) pair.key.value = to;
    else pair.key = doc.createNode(to) as any;
  });
  const removeSession = (name: string) => edit((doc) => { doc.delete(name); });
  // new sessions, [name, testruns_path] each, at the end
  const addSessions = (added: [string, string][]) => edit((doc) => {
    for (const [name, testruns] of added) {
      const pair: any = doc.createPair(name, { testruns_path: testruns });
      pair.key.spaceBefore = true;      // a blank line before it, as between the sessions of the sample
      (doc.contents as any).items.push(pair);
    }
  });

  const sessions = Object.entries(data).filter(([k, v]) => !RUNNER_GLOBALS.includes(k) && !DATES.includes(k) && v && typeof v === "object" && !Array.isArray(v));
  const sessionNames = sessions.map(([k]) => k);
  const problems = lint?.problems || [];
  const problemOf = (entry: string | null, field: string) => {
    const mine = problems.filter((p) => (p.entry || null) === entry && p.field === field);
    return mine.length ? mine.map((p) => p.message).join("; ") : null;
  };

  // the scenarios of the workspace, for testruns_path: the folders holding test runs (exploit_runner runs each test
  // run directly in it), each scenario (a folder), and, when the user asks for them (filesToo), its files
  const [filesToo, setFilesToo] = useState(false);
  const scenarioChoices: Choice[] = useMemo(() => {
    const list = ov?.scenarios || [];
    const parents = new Map<string, number>();
    for (const s of list) {
      const parent = s.path.split("/").slice(0, -1).join("/");
      parents.set(parent, (parents.get(parent) || 0) + 1);
    }
    return [
      ...[...parents].map(([p, n]) => ({ value: relTo(path, p || "."), label: relTo(path, p || "."),
        description: tr("{0} test run(s)", n) })),
      ...list.map((s) => ({ value: relTo(path, s.path), label: relTo(path, s.path), group: tr("test run"),
        description: tr("{0} file(s){1}", s.files.length, s.testdef ? tr(" · test {0}", s.testdef) : "") })),
      ...(filesToo ? list.filter((s) => s.files.length > 1).flatMap((s) => s.files.map((f) => ({ value: relTo(path, f), label: relTo(path, f),
        group: tr("test suite file") }))) : []),
    ];
  }, [ov, path, filesToo]);
  const tree = useMemo(() => folderTree(ov), [ov]);
  // the session whose path is picked in the tree of the workspace (a dialog)
  const [browsing, setBrowsing] = useState<string | null>(null);
  const filesTick = (
    <label className="runner-files-too muted small" title={tr("Also offer each testcase file (*.mexploit.yml) of the test runs: its folder is then run with this file alone.")}>
      <input type="checkbox" checked={filesToo} onChange={(e) => setFilesToo(e.target.checked)} /> {tr("Show testcases")}
    </label>
  );
  // the dictionaries known in the workspace: those of the test definitions and of the unit tests
  const dictChoices: Choice[] = useMemo(() => {
    const all = new Set<string>();
    for (const s of ov?.scenarios || []) for (const d of s.dictionaries) all.add(d);
    for (const u of ov?.utests || []) for (const d of u.dictionaries || []) all.add(u.path.split("/").slice(0, -1).concat(d).join("/"));
    return [...all].map((d) => ({ value: relTo(path, normalize(d)), description: normalize(d) }));
  }, [ov, path]);
  // data: the results of an earlier session
  const dataChoices = (except?: string): Choice[] => sessionNames.filter((s) => s !== except)
    .map((s) => ({ value: `testrun_path(${s})/`, description: tr("the results of session {0}, run before", s) }));

  // sessions being added: the scenarios picked (one session each), and the name of the session when there is one
  const [adding, setAdding] = useState<{ name: string; picked: string[] } | null>(null);
  // the session whose test runs (and their testcases) are listed in a dialog, to pick one to edit
  const [runsOf, setRunsOf] = useState<string | null>(null);
  const reserved = (n: string) => sessionNames.includes(n) || RUNNER_GLOBALS.includes(n) || DATES.includes(n);
  const newSessions = (a: { name: string; picked: string[] }): [string, string][] => {
    if (a.picked.length === 1) return [[a.name || sessionName(a.picked[0], sessionNames), a.picked[0]]];
    const taken = [...sessionNames];
    return a.picked.map((t) => { const n = sessionName(t, taken); taken.push(n); return [n, t]; });
  };

  if (!parsed) return (
    <div className="form pad runner-form">
      <FileLocation path={path} root={root} relative />
      <div className="banner warn">{tr("The file does not parse as YAML: fix it in the YAML view first.")}{" "}
        {onYaml && <button className="small" onClick={onYaml}>{tr("Open the YAML view")}</button>}</div>
    </div>
  );

  const otherProblems = problems.filter((p) => !p.field);
  const dateFields = (values: Record<string, any>, set: (k: string, v: any) => void, entry: string | null) => (
    DATES.filter((k) => values[k] !== undefined).map((k) => (
      <Field key={k} label={k} help={help(k)} error={problemOf(entry, k)}>
        <span className="runner-optional">
          <Text mono value={values[k]} onChange={(v) => set(k, v === "" ? "" : dateValue(v))} />
          <button type="button" className="icon" onClick={() => set(k, undefined)} title={tr("Remove this setting")}>×</button>
        </span>
      </Field>
    ))
  );
  const optional = (keys: string[], values: Record<string, any>, add: (k: string) => void) => {
    const absent = keys.filter((k) => values[k] === undefined);
    return absent.length ? (
      <div className="runner-add">
        <span className="muted small">{tr("Add a setting:")}</span>
        {absent.map((k) => <button key={k} type="button" className="mini" onClick={() => add(k)} title={help(k)}>+ {k}</button>)}
      </div>
    ) : null;
  };

  return (
    <div className="form pad runner-form">
      <FileLocation path={path} root={root} relative />
      {otherProblems.length > 0 && (
        <div className="problems">
          {otherProblems.map((p: Problem, i) => (
            <div key={i} className={classes("problem", p.severity)}>{p.line ? <span className="where">:{p.line}</span> : null} {p.message}</div>
          ))}
        </div>
      )}
      <Section title={tr("Run")} help={tr("What the run is, where it writes its results, and the keys that render its test runs.")}>
        <Field label={tr("Name")} help={help("name")} error={problemOf(null, "name")}><Text value={data.name} onChange={(v) => setTop("name", v)} /></Field>
        {data.description !== undefined && (
          <Field label={tr("Description")} help={help("description")} wide error={problemOf(null, "description")}>
            <Text multiline value={data.description} onChange={(v) => setTop("description", v)} />
          </Field>
        )}
        {data.results_path !== undefined && (
          <Field label={tr("Results folder")} help={help("results_path")} error={problemOf(null, "results_path")}>
            <Text mono value={data.results_path} onChange={(v) => setTop("results_path", v)} />
          </Field>
        )}
        <Field label={tr("Dictionaries")} help={help("dictionaries")} error={problemOf(null, "dictionaries")}>
          <Tags value={asList(data.dictionaries)} onChange={(v) => setTop("dictionaries", v)} choices={dictChoices} placeholder={tr("a YAML file of keys…")} />
        </Field>
        {data.dico_files !== undefined && (
          <Field label="dico_files" help={help("dico_files")} error={problemOf(null, "dico_files")}>
            <Tags value={asList(data.dico_files)} onChange={(v) => setTop("dico_files", v)} choices={dictChoices} />
          </Field>
        )}
        {data.keys !== undefined && (
          <Field label={tr("Keys set by hand")} help={help("keys")} wide error={problemOf(null, "keys")}>
            {data.keys && typeof data.keys === "object" && !Array.isArray(data.keys)
              ? <KeyValues value={data.keys} onChange={(v) => setTop("keys", Object.keys(v).length ? v : null)} keyPlaceholder={tr("new key, limits.max…")} />
              : <span className="muted small">{tr("Not a mapping: fix it in the YAML view.")}</span>}
          </Field>
        )}
        {optional(["description", "results_path", "keys"], data, (k) => setTop(k, k === "keys" ? { "my.key": "" } : k === "results_path" ? "results" : tr("What this run is for.")))}
      </Section>
      <Section title={tr("Data and dates")} help={tr("The data the sessions run on by default (optional: the data given when running it replaces it), and the part of it the checks look at.")}>
        <Field label={tr("Default Data")} help={help("defaultDataPath")} error={problemOf(null, "defaultDataPath") || problemOf(null, "data_path")}
>
          <Tags value={asList(data.defaultDataPath)} onChange={(v) => setTop("defaultDataPath", v)} choices={dataChoices()} placeholder={tr("a folder of test runs…")} />
        </Field>
        {dateFields(data, setTop, null)}
        {optional(DATES, data, (k) => setTop(k, k === "shiftDateRegex" ? ".*" : 0))}
      </Section>
      <Section title={trx("Sessions {0}", <span className="muted small">({sessions.length})</span>)}
        help={tr("Every other top-level mapping is a session: one test run, or each test run of a folder, on its data. The sessions run one after the other.")}
        actions={<button className="small" onClick={(e) => { e.stopPropagation(); setAdding({ name: "", picked: [] }); }}>{tr("Add a session")}</button>}>
        {!sessions.length && <p className="muted">{tr("No session yet: add one, picking its test run.")}</p>}
        {sessions.map(([name, s]) => {
          const found = lint?.sessions.find((x) => x.name === name);
          return (
            <div key={name} className="runner-session">
              <div className="runner-session-head">
                <SessionName name={name} taken={sessionNames.filter((n) => n !== name)} onRename={(to) => renameSession(name, to)} />
                {found && (found.testruns.length
                  ? <button type="button" className="badge info runner-testruns" onClick={() => setRunsOf(name)}
                      title={tr("The test runs of the session and their testcases: pick one to edit")}>{tr("{0} test run(s)", found.testruns.length)}</button>
                  : <span className="badge warn">{tr("{0} test run(s)", 0)}</span>)}
                <span style={{ flex: 1 }} />
                <button className="icon" onClick={() => window.confirm(tr("Remove the session {0}?", name)) && removeSession(name)} title={tr("Remove this session")}>×</button>
              </div>
              <Field label={tr("Path")} help={help("testruns_path")} error={problemOf(name, "testruns_path")} hint={filesTick}>
                <span className="runner-optional">
                  <Combo mono quiet value={s.testruns_path == null ? "" : String(s.testruns_path)} onChange={(v) => setSession(name, "testruns_path", v)} choices={scenarioChoices}
                    placeholder={tr("a test run, a folder of test runs, or a testcase file…")} />
                  <button type="button" className="small" onClick={() => setBrowsing(name)} title={tr("Pick it in the folders of the workspace")}>{tr("Browse…")}</button>
                </span>
              </Field>
              {s.defaultDataPath !== undefined && (
                <Field label={tr("Its default data")} help={help("session_data_path")} error={problemOf(name, "defaultDataPath")}>
                  <span className="runner-optional">
                    <Tags value={asList(s.defaultDataPath)} onChange={(v) => setSession(name, "defaultDataPath", v)} choices={dataChoices(name)} />
                    <button type="button" className="icon" onClick={() => setSession(name, "defaultDataPath", undefined)} title={tr("Use the default data of the configuration")}>×</button>
                  </span>
                </Field>
              )}
              {problemOf(name, "data_path") && <div className="error-text">{problemOf(name, "data_path")}</div>}
              {dateFields(s, (k, v) => setSession(name, k, v), name)}
              {optional(["defaultDataPath", ...DATES], s, (k) => setSession(name, k, k === "defaultDataPath" ? (asList(data.defaultDataPath).length ? asList(data.defaultDataPath) : ["data"]) : k === "shiftDateRegex" ? ".*" : 0))}
              {Object.keys(s).filter((k) => !["testruns_path", "defaultDataPath", "data_path", ...DATES].includes(k)).map((k) => (
                <div key={k} className="banner warn small">{trx("{0} is not a setting of a session: ignored by exploit_runner.", <code>{k}</code>)}</div>
              ))}
            </div>
          );
        })}
        {adding && (
          <div className="runner-session runner-new">
            <Field label={tr("Paths")} help={tr("What the new sessions run, one session each: test runs, folders of test runs (each test run in it, in parallel), or testcase files. Pick as many as needed.")}
>
              <MultiPick value={adding.picked} tree={tree} from={path} filesToo={filesToo} filesTick={filesTick}
                onChange={(v) => setAdding({ ...adding, picked: v, name: v.length === 1 ? adding.name : "" })} />
            </Field>
            {adding.picked.length === 1 ? (
              <Field label={tr("Session name")} error={adding.name && reserved(adding.name) ? tr("already taken") : null}>
                <Text mono value={adding.name} placeholder={sessionName(adding.picked[0], sessionNames)} onChange={(v) => setAdding({ ...adding, name: v.trim() })} />
              </Field>
            ) : adding.picked.length > 1 && (
              <p className="muted small">{tr("Sessions {0}: each named after its test run, renamed in its card.", newSessions(adding).map(([n]) => n).join(", "))}</p>
            )}
            <div className="runner-add">
              <button className="small primary" disabled={!adding.picked.length || (adding.picked.length === 1 && !!adding.name && reserved(adding.name))}
                onClick={() => { addSessions(newSessions(adding)); setAdding(null); }}>{adding.picked.length > 1 ? tr("Add {0} sessions", adding.picked.length) : tr("Add")}</button>
              <button className="small" onClick={() => setAdding(null)}>{tr("Cancel")}</button>
            </div>
          </div>
        )}
      </Section>
      {browsing && (
        <Dialog title={tr("Path of the session {0}", browsing)} onClose={() => setBrowsing(null)} className="path-tree-dialog">
          <p className="muted small">{tr("Open the folders of the workspace: a test run, a folder holding test runs or, when listed, a testcase file can be picked.")}</p>
          {filesTick}
          <PathTree tree={tree} from={path} filesToo={filesToo} value={asList(data[browsing]?.testruns_path)}
            onChange={(v) => { setSession(browsing, "testruns_path", v[v.length - 1]); setBrowsing(null); }} />
        </Dialog>
      )}
      {runsOf && (
        <TestRunsDialog session={runsOf} testruns={lint?.sessions.find((x) => x.name === runsOf)?.testruns || []} ov={ov}
          onPick={(file) => { setRunsOf(null); open(file); }} onClose={() => setRunsOf(null)} />
      )}
    </div>
  );
}

/** A free session name from the scenario it runs. */
function sessionName(testruns: string, taken: string[]): string {
  // the last part of the path that names it (not "scenario" or "criteria", the usual folder of a scenario)
  const parts = testruns.replace(/\.mexploit\.ya?ml$/, "").split("/").filter((p) => p && p !== "." && p !== "..");
  while (parts.length > 1 && /^(scenarios?|criteria)$/i.test(parts[parts.length - 1])) parts.pop();
  const base = (parts.pop() || "session").replace(/[^A-Za-z0-9_-]+/g, "_") || "session";
  const bad = new Set([...taken, ...RUNNER_GLOBALS, ...DATES]);
  if (!bad.has(base)) return base;
  for (let n = 2; ; n++) if (!bad.has(`${base}_${n}`)) return `${base}_${n}`;
}

/** The test runs of a session, each with its testcases (its *.mexploit.yml test suites): a click on one opens it. */
function TestRunsDialog({ session, testruns, ov, onPick, onClose }: {
  session: string; testruns: string[]; ov: Overview | null; onPick: (file: string) => void; onClose: () => void;
}) {
  const runs = testruns.map((t) => {
    const s = ov?.scenarios.find((x) => x.path === t || x.files.includes(t));
    // a single *.mexploit.yml file: its folder run with that file alone
    return { path: t, files: s ? (s.path === t ? s.files : [t]) : /\.mexploit\.ya?ml$/.test(t) ? [t] : [] };
  });
  return (
    <Dialog title={tr("Test runs of the session {0}", session)} onClose={onClose} className="testruns-dialog">
      <p className="muted small">{tr("Pick a testcase to edit it.")}</p>
      <ul className="testruns-list">
        {runs.map((r) => (
          <li key={r.path}>
            <div className="mono testruns-run" title={r.path}>{r.path}</div>
            {r.files.length ? (
              <ul>{r.files.map((f) => (
                <li key={f}><button type="button" className="link mono" onClick={() => onPick(f)} title={f}>{f.split("/").pop()}</button></li>
              ))}</ul>
            ) : <div className="muted small">{tr("No testcase found in the workspace.")}</div>}
          </li>
        ))}
      </ul>
    </Dialog>
  );
}

/** The name of a session, renamed when the field is left (not at each letter: the form is keyed by it). */
function SessionName({ name, taken, onRename }: { name: string; taken: string[]; onRename: (to: string) => void }) {
  const [draft, setDraft] = useState(name);
  const [shown, setShown] = useState(name);
  if (shown !== name) { setShown(name); setDraft(name); }
  const bad = !draft.trim() || taken.includes(draft.trim()) || RUNNER_GLOBALS.includes(draft.trim()) || DATES.includes(draft.trim());
  return (
    <input className={classes("mono runner-session-name", bad && "invalid")} value={draft} title={bad ? tr("A session needs a name of its own") : tr("The name of the session: rename it here")}
      onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => e.key === "Enter" && (e.target as HTMLInputElement).blur()}
      onBlur={() => { if (!bad && draft.trim() !== name) onRename(draft.trim()); else setDraft(name); }} />
  );
}

/** Where a file is: its path in the workspace (or repository), its full path on the disk when it is on the user's own
 *  (root), and, for an exploit_runner configuration (relative), the folder its paths are relative to. */
export function FileLocation({ path, root, relative }: { path: string; root?: string; relative?: boolean }) {
  const dir = path.split("/").slice(0, -1).join("/");
  const top = (root || "").replace(/[\\/]+$/, "");
  const sep = top.includes("\\") && !top.includes("/") ? "\\" : "/";
  const full = top ? `${top}${sep}${path.split("/").join(sep)}` : null;
  return (
    <div className="banner info small file-location">
      <div>{full ? trx("File: {0}", <code>{full}</code>) : trx("File: {0}, in the repository of this session", <code>{path}</code>)}</div>
      {relative && <div className="muted">{trx("Its paths (test runs, data, dictionaries, results) are relative to its folder, {0}.",
        dir ? <code>{dir}/</code> : tr("the root of the workspace"))}</div>}
    </div>
  );
}

/** Several paths picked at once, in the tree of the folders of the workspace: a filter (which opens every folder
 *  holding a match), the paths shown all picked at once (the tickbox showing the testcases beside that button); a
 *  path typed that the tree has not can be added too. */
function MultiPick({ value, tree, from, filesToo, filesTick, onChange }: {
  value: string[]; tree: FolderNode; from: string; filesToo: boolean; filesTick: ReactNode; onChange: (v: string[]) => void;
}) {
  const [filter, setFilter] = useState("");
  const shown = pickableShown(tree, from, filesToo, filter);
  const all = pickableShown(tree, from, filesToo, "");
  const extra = value.filter((v) => !all.includes(v));
  const allShown = shown.length > 0 && shown.every((v) => value.includes(v));
  return (
    <div className="multi-pick">
      <div className="multi-pick-bar">
        <input className="mono" value={filter} onChange={(e) => setFilter(e.target.value)} autoFocus
          placeholder={tr("filter the folders of the workspace, or type a path…")} />
        <button type="button" className="small" disabled={!shown.length} title={tr("{0} path(s) visible", shown.length)}
          onClick={() => onChange(allShown ? value.filter((v) => !shown.includes(v)) : [...value, ...shown.filter((v) => !value.includes(v))])}>
          {allShown ? tr("Unpick all visible") : tr("Pick all visible")}</button>
        {filesTick}
        {filter.trim() && !all.includes(filter.trim()) && !value.includes(filter.trim()) && (
          <button type="button" className="small" onClick={() => { onChange([...value, filter.trim()]); setFilter(""); }}>{tr("add this path")}</button>
        )}
      </div>
      {extra.length > 0 && (
        <div className="multi-pick-extra">
          {extra.map((v) => (
            <label key={v} className="multi-pick-row picked">
              <input type="checkbox" checked onChange={() => onChange(value.filter((x) => x !== v))} />
              <code>{v}</code><span className="muted small">{tr("typed")}</span>
            </label>
          ))}
        </div>
      )}
      <div className="multi-pick-list">
        <PathTree tree={tree} from={from} filesToo={filesToo} value={value} multi filter={filter} onChange={onChange} />
      </div>
      <div className="muted small">{tr("{0} picked", value.length)}</div>
    </div>
  );
}
