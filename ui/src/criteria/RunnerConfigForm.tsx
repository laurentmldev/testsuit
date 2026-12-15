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
// scenario (or a folder of scenarios) picked among those of the workspace. It edits the text of the file (the
// YAML library's document, so that its comments and the order of its keys stay as they are).
import { useMemo, useState } from "react";
import { isCollection, isMap, isScalar, parseDocument, type Document, type Pair } from "yaml";
import { Combo, Field, KeyValues, Section, Tags, Text, type Choice } from "../fields";
import { classes } from "../util";
import type { Overview, Problem, RunnerLint } from "./adapter";
import { tr, trx } from "../i18n";

/** What a configuration holds besides its sessions (service.py RUNNER_GLOBALS), and the dates (also of a session). */
export const RUNNER_GLOBALS = ["name", "description", "results_path", "defaultDataPath", "dictionaries", "dico_files", "keys"];
const DATES = ["minDate", "maxDate", "shiftDateSec", "shiftDateRegex"];

/** The help of a field (as the sample of the exploit README says it). */
const help = (field: string): string => ({
  name: tr("The name of the run, in the report."),
  description: tr("What the run is for, in Markdown: shown in the report."),
  results_path: tr("Where the results and the report are written, relative to this file (default: its folder)."),
  defaultDataPath: tr("The data (folders of test runs) of every session that has none of its own. `testrun_path(<session>)/<path>` points into the results of an earlier session."),
  dictionaries: tr("YAML files of keys that render the scenarios (`{{ my.key }}`), each one over the ones before it."),
  dico_files: tr("Another name of `dictionaries`, read after them."),
  keys: tr("Keys set for this run over the dictionaries (dotted names allowed): written in `custom_keys.yml`, listed in the report."),
  minDate: tr("Only the data from this time on (seconds), for every session that does not set its own."),
  maxDate: tr("Only the data up to this time (seconds), for every session that does not set its own."),
  shiftDateSec: tr("A shift of the times of the data: seconds, or a parameter (`/clock_drift`) that holds it."),
  shiftDateRegex: tr("The parameters whose times are shifted (a regular expression)."),
  testruns_path: tr("The scenario the session runs: a folder of `*.mexploit.yml` files, one such file, or a folder of scenarios (each one a test run, run in parallel)."),
  session_data_path: tr("The data of this session, instead of the data of the configuration."),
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
      description: tr("A session: it runs a scenario, or each scenario of a folder, on its data."),
      properties: { testruns_path: { type: "string", description: help("testruns_path") }, data_path: { ...PATHS, description: help("session_data_path") }, ...dates },
    },
  };
}

/** The path from the folder of the file `from` to `to` (a file or a folder), both relative to the same root. */
export function relTo(from: string, to: string): string {
  const a = from.split("/").slice(0, -1);
  const b = to.split("/").filter((p) => p && p !== ".");
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  return [...Array(a.length - i).fill(".."), ...b.slice(i)].join("/") || ".";
}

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

export function RunnerConfigForm({ path, text, onText, ov, lint, open }: {
  /** the configuration, relative to the root of the folder */
  path: string;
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
  const addSession = (name: string, testruns: string) => edit((doc) => {
    const pair: any = doc.createPair(name, { testruns_path: testruns });
    pair.key.spaceBefore = true;      // a blank line before it, as between the sessions of the sample
    (doc.contents as any).items.push(pair);
  });

  const sessions = Object.entries(data).filter(([k, v]) => !RUNNER_GLOBALS.includes(k) && !DATES.includes(k) && v && typeof v === "object" && !Array.isArray(v));
  const sessionNames = sessions.map(([k]) => k);
  const problems = lint?.problems || [];
  const problemOf = (entry: string | null, field: string) => {
    const mine = problems.filter((p) => (p.entry || null) === entry && p.field === field);
    return mine.length ? mine.map((p) => p.message).join("; ") : null;
  };

  // the scenarios of the workspace, for testruns_path: each scenario (a folder), its files, and the folders holding
  // several of them (each one a test run)
  const scenarioChoices: Choice[] = useMemo(() => {
    const list = ov?.scenarios || [];
    const parents = new Map<string, number>();
    for (const s of list) {
      const parent = s.path.split("/").slice(0, -1).join("/");
      parents.set(parent, (parents.get(parent) || 0) + 1);
    }
    return [
      ...list.map((s) => ({ value: relTo(path, s.path), label: relTo(path, s.path), group: tr("scenario"),
        description: tr("{0} file(s){1}", s.files.length, s.testdef ? tr(" · test {0}", s.testdef) : "") })),
      ...[...parents].filter(([, n]) => n > 1).map(([p, n]) => ({ value: relTo(path, p || "."), label: relTo(path, p || "."),
        group: tr("folder of scenarios"), description: tr("{0} scenarios: each one a test run of the session", n) })),
      ...list.filter((s) => s.files.length > 1).flatMap((s) => s.files.map((f) => ({ value: relTo(path, f), label: relTo(path, f),
        group: tr("scenario file"), description: tr("its folder run with this file alone") }))),
    ];
  }, [ov, path]);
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

  const [adding, setAdding] = useState<{ name: string; testruns: string } | null>(null);

  if (!parsed) return <div className="banner warn">{tr("The file does not parse as YAML: fix it in the YAML view first.")}</div>;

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
      {otherProblems.length > 0 && (
        <div className="problems">
          {otherProblems.map((p: Problem, i) => (
            <div key={i} className={classes("problem", p.severity)}>{p.line ? <span className="where">:{p.line}</span> : null} {p.message}</div>
          ))}
        </div>
      )}
      <Section title={tr("Run")} help={tr("What the run is, where it writes its results, and the keys that render its scenarios.")}>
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
      <Section title={tr("Data and dates")} help={tr("The data of every session that has none of its own, and the part of it the checks look at.")}>
        <Field label={tr("Default Data")} help={help("defaultDataPath")} error={problemOf(null, "defaultDataPath") || problemOf(null, "data_path")}
          hint={!asList(data.defaultDataPath).length && sessions.some(([, s]) => s.data_path === undefined) ? tr("A session without data of its own needs this.") : undefined}>
          <Tags value={asList(data.defaultDataPath)} onChange={(v) => setTop("defaultDataPath", v)} choices={dataChoices()} placeholder={tr("a folder of test runs…")} />
        </Field>
        {dateFields(data, setTop, null)}
        {optional(DATES, data, (k) => setTop(k, k === "shiftDateRegex" ? ".*" : 0))}
      </Section>
      <Section title={trx("Sessions {0}", <span className="muted small">({sessions.length})</span>)}
        help={tr("Every other top-level mapping is a session: it runs a scenario, or each scenario of a folder, on its data. The sessions run one after the other.")}
        actions={<button className="small" onClick={(e) => { e.stopPropagation(); setAdding({ name: "", testruns: "" }); }}>{tr("Add a session")}</button>}>
        {!sessions.length && <p className="muted">{tr("No session yet: add one, picking the scenario it runs.")}</p>}
        {sessions.map(([name, s]) => {
          const found = lint?.sessions.find((x) => x.name === name);
          const target = ov?.scenarios.find((x) => found?.testruns.some((t) => t === x.path || x.files.includes(t)));
          return (
            <div key={name} className="runner-session">
              <div className="runner-session-head">
                <SessionName name={name} taken={sessionNames.filter((n) => n !== name)} onRename={(to) => renameSession(name, to)} />
                {found && <span className={classes("badge", found.testruns.length ? "info" : "warn")}
                  title={found.testruns.join("\n") || undefined}>{tr("{0} test run(s)", found.testruns.length)}</span>}
                {target && <button className="link small" onClick={() => open(target.files[0])} title={target.path}>{tr("open the scenario")}</button>}
                <span style={{ flex: 1 }} />
                <button className="icon" onClick={() => window.confirm(tr("Remove the session {0}?", name)) && removeSession(name)} title={tr("Remove this session")}>×</button>
              </div>
              <Field label={tr("Scenario")} help={help("testruns_path")} error={problemOf(name, "testruns_path")}>
                <Combo mono value={s.testruns_path == null ? "" : String(s.testruns_path)} onChange={(v) => setSession(name, "testruns_path", v)} choices={scenarioChoices}
                  placeholder={tr("a scenario of the workspace…")} />
              </Field>
              {s.data_path !== undefined ? (
                <Field label={tr("Its own data")} help={help("session_data_path")} error={problemOf(name, "data_path")}>
                  <span className="runner-optional">
                    <Tags value={asList(s.data_path)} onChange={(v) => setSession(name, "data_path", v)} choices={dataChoices(name)} />
                    <button type="button" className="icon" onClick={() => setSession(name, "data_path", undefined)} title={tr("Use the data of the configuration")}>×</button>
                  </span>
                </Field>
              ) : problemOf(name, "data_path") && <div className="error-text">{problemOf(name, "data_path")}</div>}
              {dateFields(s, (k, v) => setSession(name, k, v), name)}
              {optional(["data_path", ...DATES], s, (k) => setSession(name, k, k === "data_path" ? (asList(data.defaultDataPath).length ? asList(data.defaultDataPath) : ["data"]) : k === "shiftDateRegex" ? ".*" : 0))}
              {Object.keys(s).filter((k) => !["testruns_path", "data_path", ...DATES].includes(k)).map((k) => (
                <div key={k} className="banner warn small">{trx("{0} is not a setting of a session: ignored by exploit_runner.", <code>{k}</code>)}</div>
              ))}
            </div>
          );
        })}
        {adding && (
          <div className="runner-session runner-new">
            <Field label={tr("Scenario")} help={help("testruns_path")}>
              <Combo mono autoFocus value={adding.testruns} choices={scenarioChoices} placeholder={tr("a scenario of the workspace…")}
                onChange={(v) => setAdding({ ...adding, testruns: v })}
                onPick={(v) => setAdding((a) => ({ testruns: v, name: a?.name || sessionName(v, sessionNames) }))} />
            </Field>
            <Field label={tr("Session name")} error={adding.name && (sessionNames.includes(adding.name) || RUNNER_GLOBALS.includes(adding.name) || DATES.includes(adding.name)) ? tr("already taken") : null}>
              <Text mono value={adding.name} onChange={(v) => setAdding({ ...adding, name: v.trim() })} />
            </Field>
            <div className="runner-add">
              <button className="small primary" disabled={!adding.name || !adding.testruns || sessionNames.includes(adding.name) || RUNNER_GLOBALS.includes(adding.name) || DATES.includes(adding.name)}
                onClick={() => { addSession(adding.name, adding.testruns); setAdding(null); }}>{tr("Add")}</button>
              <button className="small" onClick={() => setAdding(null)}>{tr("Cancel")}</button>
            </div>
          </div>
        )}
      </Section>
    </div>
  );
}

/** a/b/../c as a/c */
function normalize(p: string): string {
  const out: string[] = [];
  for (const part of p.split("/")) {
    if (part === "..") out.pop();
    else if (part && part !== ".") out.push(part);
  }
  return out.join("/");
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
