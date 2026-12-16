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

// The criteria editor: the scenarios of a folder and their unit tests. Scenario files with completion
// (criteria, their fields, helpers, computed parameters, parameters of the data, keys), problems as
// markers, the help of the criterion under the cursor and a palette of checks to add; the unit tests
// with their coverage; the data of the cases as a table and a plot. Shared by tsqd (on an editing
// session) and the exploit mode of the testsuit app (on a folder): everything goes through the adapter.
import { type MouseEvent, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiError } from "../api";
import { Dialog } from "../fields";
import { CodeEditor, type Marker } from "../monaco";
import { attempt, classes, Markdown, MenuButton, notify, relPath, Spinner } from "../util";
import type { CriteriaAdapter, CriterionInfo, Description, DictionaryInfo, FileDoc, Overview, Problem, RequirementsList, RunEntry, RunnerConfigInfo, RunnerLint, ScenarioInfo, SearchMatch, UtestsInfo } from "./adapter";
import { currentUsername, needs } from "../auth";
import { lastPath, rememberPath } from "../secrets";
import { DataView } from "./DataView";
import { setCriteriaContext } from "./expressions";
import { entries, entryAt, fieldsOf, freeEntryName, templateEntryName, templateNamed, type Entry } from "./scenario";
import { UnitTests } from "./UnitTests";
import { UTESTS_SCHEMA } from "./utestsSchema";
import { FileLocation, relTo, RunnerConfigForm, runnerSchema } from "./RunnerConfigForm";
import { WORKSPACE_FILES_CHANGED } from "./WorkspaceGit";
import { tr, trx } from "../i18n";

type SaveState = "saved" | "pending" | "saving" | "error" | "conflict";
const SAVE_LABEL: Record<SaveState, string> = { saved: "saved", pending: "editing…", saving: "saving…", error: tr("not saved"), conflict: tr("not saved: changed elsewhere") };

const isScenarioFile = (p: string) => /\.mexploit\.ya?ml$/.test(p);
const isUtestsFile = (p: string) => /(^|\/)(utests|[^/]+\.utests)\.ya?ml$/.test(p);
const isTable = (p: string) => /\.(csv|tsv|txt)$/i.test(p);
const base = (p: string) => p.split("/").pop() || p;
const dirOf = (p: string) => p.split("/").slice(0, -1).join("/");

/** Every file of a scenario's card: its scenario files, libraries, included files, unit tests and their data. */
function cardFiles(s: ScenarioInfo, utests: UtestsInfo[]): string[] {
  return [...s.files, ...s.critlibs, ...(s.included || []), ...utests.flatMap((u) => [u.path, ...(u.cases || []).flatMap((c) => c.data_files)])];
}

const WIDE_KEY = "testsuit.criteria.wideTree";

// the file last opened in each card, per user and workspace, in this browser
const lastKey = (label: string) => `testsuit.criteria.last:${currentUsername() || ""}:${label}`;
function lastFiles(label: string): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(lastKey(label)) || "{}") || {};
  } catch {
    return {};
  }
}
function rememberLast(label: string, scenario: string, file: string) {
  try {
    localStorage.setItem(lastKey(label), JSON.stringify({ ...lastFiles(label), [scenario]: file }));
  } catch { /* private window: not remembered */ }
}

/** A folder of the left panel: its exploit_runner configurations, scenario cards, dictionaries and subfolders (a
 *  chain of folders with nothing else is one). */
interface FolderNode { path: string; label: string; folders: FolderNode[]; scenarios: ScenarioInfo[]; runners: RunnerConfigInfo[]; dicts: DictionaryInfo[] }
const emptyNode = (path: string, label: string): FolderNode => ({ path, label, folders: [], scenarios: [], runners: [], dicts: [] });
const holdsItems = (n: FolderNode) => n.scenarios.length + n.runners.length + n.dicts.length > 0;
function folderTree(scenarios: ScenarioInfo[], runners: RunnerConfigInfo[], dicts: DictionaryInfo[]): FolderNode {
  const root = emptyNode("", "");
  const nodeOf = (dir: string): FolderNode => {
    let node = root;
    for (const part of dir.split("/").filter(Boolean)) {
      const path = node.path ? `${node.path}/${part}` : part;
      let next = node.folders.find((f) => f.path === path);
      if (!next) node.folders.push(next = emptyNode(path, part));
      node = next;
    }
    return node;
  };
  for (const s of scenarios) nodeOf(dirOf(s.path)).scenarios.push(s);
  for (const r of runners) nodeOf(dirOf(r.path)).runners.push(r);
  for (const d of dicts) nodeOf(dirOf(d.path)).dicts.push(d);
  // a scenario whose own folder holds other things too (a configuration, a dictionary, subfolders): its card goes in
  // that folder, so that the folder is listed once
  const adopt = (n: FolderNode) => {
    n.folders.forEach(adopt);
    n.scenarios = n.scenarios.filter((s) => {
      const own = n.folders.find((f) => f.path === s.path);
      if (own) own.scenarios.unshift(s);
      return !own;
    });
  };
  adopt(root);
  const compress = (n: FolderNode): FolderNode => {
    n.folders = n.folders.map(compress).sort((a, b) => a.label.localeCompare(b.label));
    while (n.path && n.folders.length === 1 && !holdsItems(n)) {
      const only = n.folders[0];
      n = { ...only, label: `${n.label}/${only.label}` };
    }
    return n;
  };
  const top = compress(root);
  // one folder holding everything: shown as it is, not as a folder of the root
  return holdsItems(top) || top.folders.length !== 1 ? top : { ...top, folders: [compress(top.folders[0])] };
}

function scenarioOf(ov: Overview | null, path: string | null): ScenarioInfo | null {
  if (!ov || !path) return null;
  const direct = ov.scenarios.find((s) => s.files.includes(path) || s.critlibs.includes(path) || s.included?.includes(path));
  if (direct) return direct;
  const u = ov.utests.find((x) => x.path === path || x.cases?.some((c) => c.data_files.includes(path)));
  if (u?.scenario) return ov.scenarios.find((s) => s.path === u.scenario || s.files.includes(u.scenario!)) || null;
  return null;
}

export function CriteriaEditor({ adapter, scope, file, onFile, bar, memory, onDisk }: {
  adapter: CriteriaAdapter;
  /** shown above the editor: what it edits, and the host's own actions */
  bar?: (ov: Overview | null) => ReactNode;
  /** only the scenarios under this folder (a test definition) */
  scope?: string | null;
  file: string | null;
  onFile: (path: string | null) => void;
  /** the "last browsed location" this editor shares with a file picker (secrets.ts lastPath): the folder of the
   *  scenario open here is remembered under it, and the editor opens on the scenario there */
  memory?: string;
  /** the folder is on the user's own disk (the exploit mode): where a file is shows its full path there */
  onDisk?: boolean;
}) {
  const [ov, setOv] = useState<Overview | null>(null);
  const [ovError, setOvError] = useState<string | null>(null);
  const reload = useCallback(() => adapter.overview().then((o) => { setOv(o); setOvError(null); }).catch((e) => setOvError(e.message)), [adapter]);
  useEffect(() => { reload(); }, [reload]);
  useEffect(() => {          // a pull or a revert of the workspace (WorkspaceGit)
    window.addEventListener(WORKSPACE_FILES_CHANGED, reload);
    return () => window.removeEventListener(WORKSPACE_FILES_CHANGED, reload);
  }, [reload]);

  const scenarios = useMemo(() => (ov?.scenarios || []).filter((s) => !scope || s.path === scope || s.path.startsWith(scope.replace(/\/?$/, "/"))), [ov, scope]);
  const scenario = scenarioOf(ov, file);
  useEffect(() => {
    if (scenario && file) rememberLast(adapter.label, scenario.path, file);
    if (scenario && memory && ov) rememberPath(memory, `${ov.root.replace(/[\\/]$/, "")}/${scenario.path}`);
  }, [adapter.label, scenario?.path, file]);    // eslint-disable-line react-hooks/exhaustive-deps

  // ── the quick search of the left panel: file names and contents ───
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Map<string, SearchMatch> | null>(null);
  const [searching, setSearching] = useState(false);
  // the exploit_runner configurations of the folder (under the scope, when there is one)
  const runners = useMemo(() => (ov?.runner_configs || []).filter((r) => !scope || r.path.startsWith(scope.replace(/\/?$/, "/"))), [ov, scope]);
  const isRunner = (p: string | null): p is string => !!p && runners.some((r) => r.path === p);
  const searchPaths = useMemo(() => [...scenarios.flatMap((s) => cardFiles(s, (ov?.utests || []).filter((u) => s.utests.includes(u.path)))),
    ...runners.map((r) => r.path)], [scenarios, runners, ov]);
  useEffect(() => {
    const q = query.trim();
    if (!q) { setHits(null); setSearching(false); return; }
    let current = true;
    setSearching(true);
    const t = window.setTimeout(() => {
      adapter.search(q, searchPaths)
        .then((r) => current && setHits(new Map(r.matches.map((m) => [m.path, m]))))
        .catch((e) => { if (current) { setHits(new Map()); notify(e.message, "error"); } })
        .finally(() => current && setSearching(false));
    }, 250);
    return () => { current = false; window.clearTimeout(t); };
  }, [adapter, query, searchPaths]);
  // a scenario file, or a file a scenario file includes (Jinja): entries of the scenario either way
  const isScenarioDoc = (p: string | null): p is string => !!p && (isScenarioFile(p) || !!scenario?.included?.includes(p));
  // a file to start with: in the scenario of the last browsed location (shared with the Run page's picker), the file
  // last opened in it; else the first scenario file
  useEffect(() => {
    if (!ov || file || !scenarios[0]?.files[0]) return;
    const root = ov.root.replace(/\\/g, "/").replace(/\/$/, "");
    const last = memory ? lastPath(memory)?.replace(/\\/g, "/").replace(/\/$/, "") : null;
    const rel = last && last.startsWith(`${root}/`) ? last.slice(root.length + 1) : null;
    const there = rel ? scenarios.find((s) => rel === s.path || rel.startsWith(`${s.path}/`)) || scenarios.find((s) => s.path.startsWith(`${rel}/`)) : null;
    const s = there || scenarios[0];
    const remembered = lastFiles(adapter.label)[s.path];
    const ov_utests = ov.utests.filter((u) => s.utests.includes(u.path));
    onFile(remembered && cardFiles(s, ov_utests).includes(remembered) ? remembered : s.files[0]);
  }, [ov, file, scenarios, onFile]);   // eslint-disable-line react-hooks/exhaustive-deps

  // ── the open file ─────────────────────────────────────────────────
  const [doc, setDoc] = useState<FileDoc | null>(null);
  const [text, setText] = useState("");
  const [state, setState] = useState<SaveState>("saved");
  const [external, setExternal] = useState<{ current: FileDoc | null } | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [reveal, setReveal] = useState<{ line: number } | null>(null);
  const [cursor, setCursor] = useState(1);
  const [view, setView] = useState<"data" | "text">("data");
  const textRef = useRef(text);
  textRef.current = text;
  const runnerPaths = useRef(new Set<string>());
  runnerPaths.current = new Set(runners.map((r) => r.path));
  // an exploit_runner configuration: its form, or its YAML
  const [runnerView, setRunnerView] = useState<"form" | "yaml">("form");
  const docRef = useRef(doc);
  docRef.current = doc;

  useEffect(() => {
    setDoc(null);
    setExternal(null);
    setLoadError(null);
    setState("saved");
    setCursor(1);
    if (!file) return;
    let current = true;
    adapter.read(file).then((d) => { if (current) { setDoc(d); setText(d.content); } }).catch((e) => current && setLoadError(e.message));
    return () => { current = false; };
  }, [adapter, file]);

  const save = useCallback(async (force = false) => {
    const d = docRef.current;
    if (!d) return;
    const content = textRef.current;
    setState("saving");
    try {
      const written = await adapter.write(d.path, content, force ? null : d.version);
      if (docRef.current?.path !== d.path) return;
      setDoc({ ...written, content });
      setExternal(null);
      setState(textRef.current === content ? "saved" : "pending");
      if (isUtestsFile(d.path) || force || runnerPaths.current.has(d.path)) reload();
    } catch (e: any) {
      if (e instanceof ApiError && e.status === 409) {
        setState("conflict");
        setExternal({ current: e.body?.current || null });
      } else {
        setState("error");
        notify(`${d.path}: ${e.message}`, "error");
      }
    }
  }, [adapter, reload]);

  // saved 1 s after the last change
  useEffect(() => {
    if (!doc || text === doc.content || state === "conflict") return;
    setState("pending");
    const t = window.setTimeout(() => save(), 1000);
    return () => window.clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);

  // changed elsewhere (another browser, a git pull, an editor)?
  useEffect(() => {
    if (!doc) return;
    const t = window.setInterval(async () => {
      if (state !== "saved" || external) return;
      try {
        const v = await adapter.version(doc.path);
        if (v !== docRef.current?.version) setExternal({ current: v === null ? null : await adapter.read(doc.path) });
      } catch { /* the server is away for a moment */ }
    }, 3000);
    return () => window.clearInterval(t);
  }, [adapter, doc, state, external]);

  const loadTheirs = () => {
    if (!external?.current) return;
    setDoc(external.current);
    setText(external.current.content);
    setExternal(null);
    setState("saved");
  };

  // ── what the scenario can use ─────────────────────────────────────
  const [desc, setDesc] = useState<Description | null>(null);
  const [descError, setDescError] = useState<string | null>(null);
  const [params, setParams] = useState<string[]>([]);
  const [keys, setKeys] = useState<{ label: string; detail?: string; doc?: string }[]>([]);
  const [keysInfo, setKeysInfo] = useState<{ origin: string; error: string | null; count: number } | null>(null);
  const scenarioPath = scenario?.path || null;
  const critlibStamp = scenario?.critlibs.join(",");
  const shownScenario = useRef(scenarioPath);
  shownScenario.current = scenarioPath;
  const refreshDescribe = useCallback(() => {
    setDescError(null);
    adapter.describe(scenarioPath).then((d) => shownScenario.current === scenarioPath && setDesc(d))
      .catch((e) => shownScenario.current === scenarioPath && setDescError(e.message));
  }, [adapter, scenarioPath]);
  useEffect(() => {
    refreshDescribe();
    setParams([]);
    setKeys([]);
    setKeysInfo(null);
    if (!scenarioPath) return;
    let current = true;
    adapter.params(scenarioPath).then((p) => current && setParams(p.params)).catch(() => {});
    adapter.keys(scenarioPath).then((k) => {
      if (!current) return;
      setKeys(k.keys.map((x) => ({ label: x.key, detail: x.value, doc: tr("from {0}", x.origin) })));
      setKeysInfo({ origin: k.origin, error: k.error, count: k.keys.length });
    }).catch(() => {});
    return () => { current = false; };
  }, [adapter, scenarioPath, critlibStamp, refreshDescribe]);

  // the scenario's files as written now, for its checks and their lines
  const [texts, setTexts] = useState<Record<string, string>>({});
  useEffect(() => {
    setTexts({});
    if (!scenario) return;
    let current = true;      // the answers for a scenario no longer shown are dropped
    Promise.all([...scenario.files, ...(scenario.included || [])].map((f) => adapter.read(f).then((d) => [f, d.content] as const).catch(() => [f, ""] as const)))
      .then((pairs) => current && setTexts(Object.fromEntries(pairs)));
    return () => { current = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [adapter, scenarioPath, scenario?.files.join(","), scenario?.included?.join(",")]);
  const allTexts = useMemo(() => (isScenarioDoc(file) && doc ? { ...texts, [file]: text } : texts), [texts, file, doc, text, scenario]);
  const allEntries = useMemo(() => Object.entries(allTexts).sort(([a], [b]) => a.localeCompare(b))
    .flatMap(([f, t]) => entries(t).map((e) => ({ ...e, file: f }))), [allTexts]);
  // the entries as they run, from the server's rendering (keys, includes, loops), else as written here
  const [runEntries, setRunEntries] = useState<RunEntry[]>([]);
  useEffect(() => setRunEntries([]), [scenarioPath]);
  const locate = useCallback((check: string) => {
    const r = runEntries.find((x) => x.name === check && x.line);
    if (r) return { file: r.file, line: r.line! };
    const e = allEntries.find((x) => x.name === check);
    return e ? { file: e.file, line: e.line } : null;
  }, [allEntries, runEntries]);
  const scenarioChecks = useMemo(() => (runEntries.length ? runEntries : allEntries).filter((e) => e.type)
    .map((e) => ({ name: e.name, asserts: desc?.criteria[e.type!]?.asserts ?? true })), [allEntries, runEntries, desc]);

  // ── problems ──────────────────────────────────────────────────────
  const [problems, setProblems] = useState<Problem[]>([]);
  const [notes, setNotes] = useState<string[]>([]);
  const [linting, setLinting] = useState(false);
  useEffect(() => {
    if (!scenario) { setProblems([]); return; }
    const target = isScenarioDoc(file) ? file : scenario.files[0];
    if (!target) return;
    let current = true;
    const t = window.setTimeout(() => {
      setLinting(true);
      adapter.lint(target, isScenarioDoc(file) && doc ? text : undefined)
        .then((r) => { if (current) { setProblems(r.problems); setNotes(r.notes); setRunEntries(r.entries || []); } })
        .catch((e) => { if (current) { setProblems([{ file: target, line: null, severity: "error", message: e.message }]); setNotes([]); } })
        .finally(() => setLinting(false));
    }, 700);
    return () => { current = false; window.clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [adapter, scenarioPath, file, text, desc, scenario?.included?.join(",")]);
  // the problems of an exploit_runner configuration open, as it is edited
  const [runnerLint, setRunnerLint] = useState<RunnerLint | null>(null);
  const runnerOpen = isRunner(file) && !!doc;
  useEffect(() => setRunnerLint(null), [file]);
  useEffect(() => {
    if (!runnerOpen || !file) return;
    let current = true;
    const t = window.setTimeout(() => {
      adapter.runnerLint(file, text).then((r) => current && setRunnerLint(r))
        .catch((e) => current && setRunnerLint({ problems: [{ file, line: null, severity: "error", message: e.message }], sessions: [] }));
    }, 600);
    return () => { current = false; window.clearTimeout(t); };
  }, [adapter, runnerOpen, file, text]);
  const runnerSchemaShown = useMemo(() => runnerSchema(), []);
  const shownProblems = runnerOpen ? runnerLint?.problems || [] : problems;
  const markers: Marker[] = useMemo(() => shownProblems.filter((p) => p.file === file).map((p) => ({ line: p.line || 1, message: p.message, severity: p.severity })), [shownProblems, file]);

  // ── editor context: completion of expressions and parameter names ──
  const uri = file ? `file:///criteria/${encodeURIComponent(adapter.label)}/${file}` : "";
  // the requirements a check can list (reqs), when the host has them: read once
  const [reqs, setReqs] = useState<RequirementsList | null>(null);
  const wantReqs = !!adapter.requirements && isScenarioDoc(file);
  useEffect(() => {
    if (!wantReqs || reqs || !file) return;
    adapter.requirements!(file).then(setReqs).catch((e) => setReqs({ sources_file: null, items: [], errors: [e.message] }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wantReqs, adapter]);
  useEffect(() => {
    if (!uri || !isScenarioDoc(file)) return;
    setCriteriaContext(uri, { describe: desc, params, reqs: reqs?.items });
    return () => setCriteriaContext(uri, null);
  }, [uri, file, desc, params, reqs]);
  const schema = isScenarioDoc(file) ? desc?.scenario_schema ?? null : file && isUtestsFile(file) ? UTESTS_SCHEMA : isRunner(file) ? runnerSchemaShown : null;

  const open = useCallback((path: string, line?: number) => {
    if (path !== file) onFile(path);
    if (line) window.setTimeout(() => setReveal({ line }), path !== file ? 400 : 0);
  }, [file, onFile]);

  // ── adding ────────────────────────────────────────────────────────
  const fileEntries = useMemo(() => (isScenarioDoc(file) ? entries(text) : []), [file, text, scenario]);
  const addCheck = (type: string, crit: CriterionInfo) => {
    if (!isScenarioDoc(file)) return;
    const name = freeEntryName(allEntries, templateEntryName(crit.template, type));
    const block = templateNamed(crit.template, type, name);
    const current = entryAt(fileEntries, cursor);
    const lines = text.replace(/\s+$/, "").split("\n");
    const at = current ? Math.min(current.end, lines.length) : lines.length;
    // after the entry under the cursor (and its trailing blank lines), else at the end
    let insertAt = at;
    while (insertAt > 0 && !lines[insertAt - 1].trim()) insertAt--;
    const next = [...lines.slice(0, insertAt), "", ...block.replace(/\n$/, "").split("\n"), ...(insertAt < lines.length ? [""] : []), ...lines.slice(insertAt)];
    setText(next.join("\n").replace(/^\n+/, "") + "\n");
    window.setTimeout(() => setReveal({ line: insertAt + 2 }), 50);
  };
  const [creating, setCreating] = useState<null | { title: string; path: string; content: string; help: string; relative?: boolean }>(null);
  const create = async (path: string, content: string) => {
    const done = await attempt(() => adapter.write(path, content, null, true), tr("{0} created", path));
    if (done) {
      setCreating(null);
      await reload();
      onFile(path);
    }
  };

  const utestsOf = (s: ScenarioInfo) => (ov?.utests || []).filter((u) => s.utests.includes(u.path));
  // a card picked: the file last opened in it, else its first scenario file
  const pickCard = (s: ScenarioInfo) => {
    const last = lastFiles(adapter.label)[s.path];
    const target = last && cardFiles(s, utestsOf(s)).includes(last) ? last : s.files[0];
    if (target) open(target);
  };
  const dicts = useMemo(() => (ov?.dictionaries || []).filter((d) => !scope || d.path.startsWith(scope.replace(/\/?$/, "/"))), [ov, scope]);
  const tree = useMemo(() => folderTree(scenarios, runners, dicts), [scenarios, runners, dicts]);
  const isDict = (p: string) => (ov?.dictionaries || []).some((d) => d.path === p);
  const [folded, setFolded] = useState<Set<string>>(new Set());
  const toggleFolder = (path: string) => setFolded((f) => { const n = new Set(f); if (n.has(path)) n.delete(path); else n.add(path); return n; });
  const [newFolder, setNewFolder] = useState<string | null>(null);
  // the left panel twice as wide, to explore a big tree (remembered in this browser)
  const [wideTree, setWideTree] = useState(() => { try { return localStorage.getItem(WIDE_KEY) === "1"; } catch { return false; } });
  const toggleWide = () => setWideTree((w) => { try { localStorage.setItem(WIDE_KEY, w ? "0" : "1"); } catch { /* not remembered */ } return !w; });     // the folder the new one goes in
  const matchesCard = (s: ScenarioInfo) => !hits || s.name.toLowerCase().includes(query.trim().toLowerCase())
    || cardFiles(s, utestsOf(s)).some((f) => hits.has(f));
  const q = query.trim().toLowerCase();
  const matchesFile = (path: string) => !hits || base(path).toLowerCase().includes(q) || hits.has(path);
  const hasCards = (n: FolderNode): boolean => n.scenarios.some(matchesCard) || n.runners.some((r) => matchesFile(r.path))
    || n.dicts.some((d) => matchesFile(d.path)) || n.folders.some(hasCards);
  // what the + of a folder (or New… for the root) creates in it
  const newIn = (dir: string) => {
    const at = (name: string) => (dir ? `${dir}/${name}` : name);
    const label = base(dir) || "scenario";
    return [
      { label: tr("Subfolder of test runs…"), title: tr("A new folder of test runs, with its first test suite file"), onClick: () => setNewFolder(dir) },
      { label: tr("Testcase…"), title: tr("A test suite file in this folder: the folder becomes a test run (its test suites run in the order of their names)"),
        onClick: () => setCreating({ title: tr("New testcase"), path: at(`${label}.mexploit.yml`), help: tr("A test suite file: the test suites of a folder run in the order of their names."),
          content: `# Checks of the ${label} scenario (mexploit).\n` }) },
      { label: tr("exploit_runner configuration…"), title: tr("A new exploit_runner configuration, with a first session"),
        onClick: () => { const path = newRunnerPath(dir, runners); setCreating({ title: tr("New exploit_runner configuration"), path, content: runnerSkeleton(scenarios, path),
          help: tr("A YAML file of sessions, each one a test run on its data: run by exploit_runner, or picked on the Run page. Named *.runner.yml, it stays a configuration even with no session."), relative: true }); } },
      { label: tr("Dictionary…"), title: tr("A YAML file of keys rendering the test runs ({{ my.key }})"),
        onClick: () => setCreating({ title: tr("New dictionary"), path: newDictPath(dir, dicts), content: DICT_SKELETON,
          help: onDisk ? tr("Keys rendering the test runs ({{ my.key }}): name it in a test definition, a unit tests file or an exploit_runner configuration (dictionaries).")
            : tr("Keys rendering the test runs ({{ my.key }}): listed here once a test definition, a unit tests file or an exploit_runner configuration names it (dictionaries).") }) },
    ];
  };
  const renderFolder = (n: FolderNode, depth: number): ReactNode => {
    const configs = n.runners.filter((r) => matchesFile(r.path)).map((r) => (
      <RunnerCard key={r.path} r={r} current={file} open={open} hits={hits}
        problems={runnerOpen && file === r.path ? runnerLint?.problems || [] : []} />
    ));
    const cards = n.scenarios.filter(matchesCard).map((s) => (
      <ScenarioTree key={s.path} s={s} utests={utestsOf(s)} current={file} problems={s.path === scenarioPath ? problems : []} open={open}
        hits={hits && !s.name.toLowerCase().includes(q) ? hits : null} onPick={() => pickCard(s)}
        onNewFile={() => setCreating({ title: tr("New testcase"), path: `${s.path}/${s.name}_more.mexploit.yml`, help: tr("A test suite file: the test suites of a folder run in the order of their names."),
          content: `# More checks of the ${s.name} scenario (mexploit).\n` })}
        onNewUtests={() => {
          const dir = /(^|\/)criteria\/[^/]+$/.test(s.path) ? s.path.replace(/(^|\/)criteria\/([^/]+)$/, "$1criteria_utests/$2") : `${dirOf(s.path) ? dirOf(s.path) + "/" : ""}criteria_utests/${s.name}`;
          const path = `${dir}/utests.yml`;
          setCreating({ title: tr("Unit tests of the test run"), path, help: tr("Next to criteria/, in criteria_utests/: never copied into a datapack."), content: utestsSkeleton(s, path) });
        }}
        onNewData={(dataDir) => setCreating({ title: tr("New data file of the case"), path: `${dataDir.replace(/\/$/, "")}/data.csv`, help: tr("A table made by hand: a header line, then a value per column, separated by ; (a first column of times)."),
          content: "Time;value\n0;0\n1;0\n" })} />
    ));
    const dictCards = n.dicts.filter((d) => matchesFile(d.path)).map((d) => <DictCard key={d.path} d={d} current={file} open={open} hits={hits} />);
    const folders = n.folders.filter(hasCards).map((f) => renderFolder(f, depth + 1));
    // in a folder: its files first (configurations, dictionaries), then its scenarios, then its subfolders
    if (!n.path) return <>{configs}{dictCards}{cards}{folders}</>;
    const isFolded = folded.has(n.path) && !hits;
    return (
      <div key={n.path} className="crit-folder">
        <div className="crit-folder-title" onClick={() => toggleFolder(n.path)} title={n.path}>
          <span className="crit-fold">{isFolded ? "▸" : "▾"}</span>
          <FolderIcon />
          <span className="crit-folder-name">{n.label}</span>
          <span className="crit-folder-add" onClick={(e) => e.stopPropagation()}>
            <MenuButton label="+" caret={false} className="mini" title={tr("Create in {0}: a subfolder, a testcase, an exploit_runner configuration or a dictionary", n.path)} items={newIn(n.path)} />
          </span>
        </div>
        {!isFolded && <div className="crit-folder-body">{configs}{dictCards}{cards}{folders}</div>}
      </div>
    );
  };
  const [utestsPick, setUtestsPick] = useState<string | null>(null);
  const scenarioUtests = scenario ? utestsOf(scenario) : [];
  const shownUtests: UtestsInfo | null = scenarioUtests.find((u) => u.path === utestsPick) || (file && scenarioUtests.find((u) => u.path === file)) || scenarioUtests[0] || null;
  const [utestsOpen, setUtestsOpen] = useState(true);

  const entry = isScenarioDoc(file) ? entryAt(fileEntries, cursor) : null;
  const tableView = !!file && isTable(file) && view === "data";

  return (
    <div className="crit-editor">
      {bar?.(ov)}
      <div className={classes("crit-main", wideTree && "wide-tree")}>
        <aside className="file-tree crit-tree">
          {ovError && <div className="error-box">{ovError}</div>}
          {ov && (
            <div className="crit-tree-tools">
              <input type="search" className="crit-search" value={query} onChange={(e) => setQuery(e.target.value)}
                     placeholder={tr("Quick search")} title={tr("Quick search: the files whose name or text holds it (case ignored)")} />
              {searching && <Spinner />}
              <button className={classes("mini crit-widen", wideTree && "selected")} onClick={toggleWide} aria-pressed={wideTree}
                title={wideTree ? tr("Back to the usual width of this panel") : tr("Twice as wide: easier to explore (remembered in this browser)")}>{wideTree ? "⇤" : "⇥"}</button>
              <span {...needs("editor")}>
                <MenuButton label={tr("New")} className="mini" title={tr("Create at the root: a subfolder, a testcase, an exploit_runner configuration or a dictionary (the + of a folder creates in it)")}
                  items={newIn(tree.folders.length === 1 && !holdsItems(tree) ? tree.folders[0].path : "")} />
              </span>
            </div>
          )}
          {!ov && !ovError && <Spinner text={tr("Reading the folder…")} />}
          {ov && !scenarios.length && !runners.length && !dicts.length && <p className="muted crit-empty">{trx("No test run here: a test run is a folder of {0} files (usually {1} in a test definition).", <code>*.mexploit.yml</code>, <code>criteria/&lt;name&gt;/</code>)}</p>}
          {ov && (!!scenarios.length || !!runners.length || !!dicts.length) && renderFolder(tree, -1)}
          {hits && !hasCards(tree) && <p className="muted small crit-empty">{tr("Nothing matches “{0}”.", query.trim())}</p>}
        </aside>

        <section className="crit-center">
          {file ? (
            <div className={classes("doc-head", isRunner(file) ? "kind-runner" : isDict(file) ? "kind-dictionary" : isScenarioDoc(file) || isUtestsFile(file) ? "kind-criteria" : "kind-other")}>
              <span className="kind-chip">{isRunner(file) ? "exploit_runner" : isDict(file) ? tr("dictionary") : isScenarioFile(file) ? tr("Test suite") : isScenarioDoc(file) ? tr("Included") : isUtestsFile(file) ? tr("Unit tests") : isTable(file) ? tr("Data") : /\.py$/.test(file) ? tr("Library of criteria") : tr("File")}</span>
              <span className="doc-path" title={file}>{dirOf(file) && <span className="doc-dir">{dirOf(file)}/</span>}<span className="doc-base">{base(file)}</span></span>
              {isTable(file) && <div className="segmented">
                <button className={view === "data" ? "selected" : ""} onClick={() => setView("data")}>{tr("Table and plot")}</button>
                <button className={view === "text" ? "selected" : ""} onClick={() => setView("text")}>{tr("Text")}</button>
              </div>}
              {isRunner(file) && <div className="segmented">
                <button className={runnerView === "form" ? "selected" : ""} onClick={() => setRunnerView("form")}>{tr("Form")}</button>
                <button className={runnerView === "yaml" ? "selected" : ""} onClick={() => setRunnerView("yaml")}>YAML</button>
              </div>}
              <span className={classes("save-state", state)}>{doc ? SAVE_LABEL[state] : ""}</span>
              {linting && <Spinner />}
            </div>
          ) : null}
          {loadError && <div className="error-box">{loadError}</div>}
          {external && (
            <div className="banner warn">
              <span>{trx("{0} since you opened it.{1} Which version do you keep?", external.current ? tr("This file was changed elsewhere") : tr("This file was deleted elsewhere"), state === "conflict" ? tr(" Your last changes are not saved.") : "")}</span>
              {external.current && <button className="small" onClick={loadTheirs}>{tr("Load that version")}</button>}
              <button className="small" onClick={() => save(true)}>{external.current ? tr("Overwrite it with mine") : tr("Save mine again")}</button>
            </div>
          )}
          <div className="crit-doc">
            {doc && file && (tableView ? <DataView text={text} /> : isRunner(file) && runnerView === "form" ? (
              <RunnerConfigForm path={file} text={text} onText={setText} ov={ov} lint={runnerLint} open={open} root={onDisk ? ov?.root : undefined} onYaml={() => setRunnerView("yaml")} />
            ) : (
              <CodeEditor uri={uri} value={text} onChange={setText} schema={schema} keys={keys} markers={markers}
                onSave={() => save()} reveal={reveal} onCursor={setCursor} sections={isScenarioDoc(file)} />
            ))}
            {!doc && file && !loadError && <Spinner text={tr("Loading…")} />}
          </div>
          {scenario && (
            <div className={classes("crit-utests", !utestsOpen && "folded")}>
              <button className="fold" onClick={() => setUtestsOpen(!utestsOpen)} title={utestsOpen ? tr("Fold") : tr("Unfold")}>{utestsOpen ? "▾" : "▸"}</button>
              {scenarioUtests.length > 1 && (
                <select value={shownUtests?.path || ""} onChange={(e) => setUtestsPick(e.target.value)}>
                  {scenarioUtests.map((u) => <option key={u.path} value={u.path}>{u.path}</option>)}
                </select>
              )}
              {utestsOpen && (shownUtests ? (
                <UnitTests adapter={adapter} utests={shownUtests} onOpen={open} locate={locate} scenarioChecks={scenarioChecks} onRan={reload} />
              ) : (
                <div className="utests"><div className="utests-bar"><strong>{tr("Unit tests")}</strong>
                  <span className="muted small">{tr("None for this test run yet: small data cases, each with the status expected of each check.")}</span></div></div>
              ))}
            </div>
          )}
        </section>

        <aside className="session-side crit-side">
          {runnerOpen ? (
            <div className="help-panel">
              <h4>{tr("exploit_runner configuration")}</h4>
              <p className="muted">{trx("Its sessions run one after the other, each one a test run (or each test run of a folder) on its data. The form offers the test runs of the workspace and the settings not written yet; the YAML view completes them too. Run it with {0}, or pick it on the Run page.", <code>exploit_runner {base(file!)}</code>)}</p>
            </div>
          ) : <>
            <EntryHelp entry={entry} desc={desc} open={open} />
            <Palette desc={desc} error={descError} canAdd={isScenarioDoc(file) && !!doc} onAdd={addCheck} onRefresh={refreshDescribe} />
          </>}
          <h4>{trx("Problems {0}", runnerOpen ? <span className="muted small">{trx("of {0}", base(file!))}</span> : scenario && <span className="muted small">{trx("of {0}", scenario.name)}</span>)}</h4>
          {notes.map((n, i) => <div key={i} className="banner info small">{n}</div>)}
          {runnerOpen ? <RunnerProblems lint={runnerLint} open={(line) => { setRunnerView("yaml"); open(file!, line); }} /> : scenario ? (problems.length ? (
            <div className="problems">
              {problems.map((p, i) => (
                <div key={i} className={classes("problem", p.severity)} onClick={() => open(p.file, p.line || undefined)}>
                  <span className="where">{base(p.file)}{p.line ? `:${p.line}` : ""}{p.entry ? ` · ${p.entry}${p.field ? "." + p.field : ""}` : ""}</span>{p.message}
                </div>
              ))}
            </div>
          ) : <div className="problems ok">{tr("No problem found.")}</div>) : <p className="muted small">{tr("Open a test suite file.")}</p>}
          {keysInfo && (
            <details className="crit-keys">
              <summary>{tr("Keys (")}{keysInfo.count}) <span className="muted small">{keysInfo.origin}</span></summary>
              {keysInfo.error && <div className="error-box">{keysInfo.error}</div>}
              <table className="kv small"><tbody>{keys.slice(0, 200).map((k) => <tr key={k.label}><td><code>{k.label}</code></td><td>{k.detail}</td></tr>)}</tbody></table>
              <p className="muted small">{trx("Type {0} in a file to insert one.", <code>{"{{"}</code>)}</p>
            </details>
          )}
        </aside>
      </div>
      {creating && <CreateDialog {...creating} root={onDisk ? ov?.root : undefined} onClose={() => setCreating(null)} onCreate={create} />}
      {newFolder !== null && <NewFolderDialog parent={newFolder} onClose={() => setNewFolder(null)}
        onCreate={(path, content) => { setNewFolder(null); create(path, content); }} />}
    </div>
  );
}

function utestsSkeleton(s: ScenarioInfo, path: string): string {
  const scenario = relPath(path, s.path);
  const dicts = s.dictionaries.map((d) => relPath(path, d));
  return `# Unit tests of the ${s.name} criteria (mxp utest): small data cases, each with what every check must
# give on it. A check not listed under 'expect' must succeed.
scenario: ${scenario}
${dicts.length ? `dictionaries: [${dicts.join(", ")}]` : "# dictionaries: [../../scenario.yml]     # keys rendering the scenario"}

cases:
  nominal:
    description: Every check passes.
    data: nominal/
`;
}

function ScenarioTree({ s, utests, current, problems, open, hits, onPick, onNewFile, onNewUtests, onNewData }: {
  s: ScenarioInfo; utests: UtestsInfo[]; current: string | null; problems: Problem[]; open: (p: string, line?: number) => void;
  /** the quick search's matches: only the card's files that match are listed, with their lines */
  hits: Map<string, SearchMatch> | null;
  onPick: () => void; onNewFile: () => void; onNewUtests: () => void; onNewData: (dir: string) => void;
}) {
  const count = (f: string) => {
    const mine = problems.filter((p) => p.file === f);
    const e = mine.filter((p) => p.severity === "error").length;
    return e ? <span className="count bad">{e}</span> : mine.length ? <span className="count warn">{mine.length}</span> : null;
  };
  const row = (path: string, label: string, extra?: ReactNode, depth = 0) => (
    <div key={path} className={classes("tree-row", current === path && "selected")} style={{ paddingLeft: 8 + depth * 12 }} onClick={(e) => { e.stopPropagation(); open(path); }} title={path}>
      <span className="tree-name">{label}</span>{extra}
    </div>
  );
  const last = utests.find((u) => u.last)?.last;
  const inside = (f: string) => (f.startsWith(`${s.path}/`) ? f.slice(s.path.length + 1) : f);
  const mine = current !== null && cardFiles(s, utests).includes(current);
  const errorCount = problems.filter((p) => p.severity === "error").length;
  // on hover: where it is, its files, what checks it, its unit tests
  const tip = [s.path, tr("click: open the file you opened last in it"),
    ...s.files.map((f) => `• ${base(f)}`), ...s.critlibs.map((f) => `• ${base(f)} (${tr("library")})`),
    s.used_by?.length ? tr("checked by: {0}", s.used_by.map((u) => `${u.testdef} (${u.id})`).join(", ")) : "",
    ...utests.map((u) => tr("unit tests: {0}, {1} case(s)", base(u.path), (u.cases || []).length))].filter(Boolean).join("\n");
  // a click anywhere on the card picks it, except on its file rows and buttons (they do their own), or to end a text selection
  const pickOnCard = (e: MouseEvent) => {
    if ((e.target as HTMLElement).closest("button, a, input, select, textarea")) return;
    if (window.getSelection()?.toString()) return;
    onPick();
  };
  return (
    <div className={classes("crit-card crit-kind-scenario", mine && "has-current")} title={tip} onClick={pickOnCard}>
      <div className="crit-card-title">
        <span className="crit-card-kind">{tr("test run")}</span>
        <span className="crit-card-name">{s.name}</span>
        {errorCount > 0 && <span className="count bad">{errorCount}</span>}
        {last && <span className={classes("badge", last.ok && last.fully_covered ? "ok" : last.ok ? "warn" : "bad")}
          title={tr("{0}/{1} case(s) as expected; {2}", last.cases_ok, last.cases, last.fully_covered ? "every check covered" : "some checks not covered")}>
          {last.ok ? (last.fully_covered ? "covered" : tr("partly covered")) : "failing"}</span>}
        {s.used_by && (s.used_by.length
          ? <span className="badge info" title={tr("Checked by: {0}", s.used_by.map((u) => tr("{0}, {1}, step {2}", u.testdef, u.subpipeline ? `sub-pipeline ${u.subpipeline}` : `phase ${u.phase}`, u.id)).join("; "))}>
            {trx("used by {0} step{1}", s.used_by.length, s.used_by.length > 1 ? "s" : "")}</span>
          : s.testdef && <span className="badge" title={tr("No exploit step of {0} (nor of another test definition here) names it: no datapack holds it", s.testdef)}>{tr("unused")}</span>)}
      </div>
      <div className="crit-card-sub muted small">{[tr("{0} testcase(s)", s.files.length), s.testdef && tr("test {0}", s.testdef.split("/").slice(-2, -1)[0] || s.testdef),
        utests.length > 0 && tr("unit tests")].filter(Boolean).join(" · ")}</div>
      {hits ? (
        // the quick search: the files of the card that match, each with the lines that hold the text
        cardFiles(s, utests).filter((f) => hits.has(f)).map((f) => (
          <div key={f}>
            {row(f, inside(f), <>{count(f)}{hits.get(f)!.count > 0 && <span className="count">{hits.get(f)!.count}</span>}</>)}
            {hits.get(f)!.lines.map((l) => (
              <div key={l.line} className="tree-row crit-hit" onClick={(e) => { e.stopPropagation(); open(f, l.line); }} title={l.text}>
                <span className="crit-hit-line">{l.line}</span><span className="crit-hit-text">{l.text.trim()}</span>
              </div>
            ))}
          </div>
        ))
      ) : mine && (
        // expanded when one of its files is open
        <div className="crit-card-more">
          {s.files.map((f) => row(f, base(f), count(f)))}
          {s.critlibs.map((f) => row(f, base(f), <span className="badge">{tr("library")}</span>))}
          {(s.included || []).map((f) => row(f, inside(f),
            <>{count(f)}<span className="badge" title={tr("Included by a test suite file ({% include %}): its entries run where it is included")}>{tr("included")}</span></>))}
          {utests.map((u) => (
            <div key={u.path}>
              {row(u.path, tr("unit tests · {0}", base(u.path)), u.error ? <span className="count bad">!</span> : null)}
              {(u.cases || []).map((c) => (
                <div key={c.name}>
                  <div className="tree-row case-row" style={{ paddingLeft: 20 }} title={c.description}>
                    <span className="tree-name muted">{c.name}</span>
                    {c.data_elsewhere && <span className="muted small" title={c.data.join(", ")}>{tr("data outside")}</span>}
                    {c.data[0] && c.data_files.length === 0 && !c.data_elsewhere && <button className="mini" onClick={(e) => { e.stopPropagation(); onNewData(c.data[0]); }}>{tr("add data")}</button>}
                  </div>
                  {c.data_files.slice(0, 8).map((f) => row(f, base(f), null, 2))}
                </div>
              ))}
            </div>
          ))}
          <div className="crit-card-actions">
            <button className="mini" onClick={onNewFile} title={tr("A new test suite file in this test run's folder")} {...needs("editor")}>{tr("add testcase")}</button>
            {!utests.length && <button className="mini" onClick={onNewUtests} title={tr("The unit tests of this test run: small data cases, each with the status expected of each check")} {...needs("editor")}>{tr("add unit test")}</button>}
          </div>
        </div>
      )}
    </div>
  );
}

function EntryHelp({ entry, desc, open }: { entry: Entry | null; desc: Description | null; open: (p: string) => void }) {
  if (!entry) {
    return (
      <div className="help-panel">
        <h4>{tr("Criteria")}</h4>
        <div className="muted">
          <p>{tr("Put the cursor in an entry to see its criterion and fields.")}</p>
          <p>{tr("In a value, Ctrl+Space completes:")}</p>
          <ul>
            <li>{tr("helpers and computed parameters, in expressions;")}</li>
            <li>{tr("parameters of the data, in parameter names;")}</li>
            <li>{trx("the keys, after {0};", <code>{"{{"}</code>)}</li>
            <li>{trx("requirements of the repository, in a check's {0} (by id, title or path).", <code>reqs</code>)}</li>
          </ul>
        </div>
      </div>
    );
  }
  const crit = entry.type ? desc?.criteria[entry.type] : undefined;
  if (!crit) {
    return <div className="help-panel"><h4>{entry.name}</h4><p className="muted">{entry.type ? tr("Unknown criterion “{0}”.", entry.type) : tr("Give it a type: the criterion it runs.")}</p></div>;
  }
  const fields = fieldsOf(crit);
  return (
    <div className="help-panel crit-help">
      <h4>{entry.name} <span className="muted">· {entry.type}</span></h4>
      <div className="crit-badges">
        <span className="badge" title={tr("Where the criterion comes from")}>{crit.source}</span>
        {crit.source_file && <button className="link small" onClick={() => open(crit.source_file!)}>{crit.source_file.split("/").pop()}</button>}
        <span className={classes("badge", crit.asserts ? "info" : "")}>{crit.asserts ? tr("can fail") : crit.defines_cp ? tr("computes cp.") + entry.name : tr("computes or plots")}</span>
        {!crit.declared && <span className="badge warn" title={tr("Its fields are read from its docstring: not checked")}>{tr("fields not declared")}</span>}
      </div>
      <Markdown text={crit.doc} />
      {fields.length > 0 && (
        <table className="crit-fields">
          <tbody>
            {fields.map((f) => (
              <tr key={f.name}>
                <td><code>{f.name}</code>{f.required && <span className="req" title="required">*</span>}</td>
                <td>
                  <span className="muted small">{f.type}{f.kind ? ` · ${f.kind.replace("_", " ")}` : ""}</span>
                  {f.help && <div className="small">{f.help}</div>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function Palette({ desc, error, canAdd, onAdd, onRefresh }: {
  desc: Description | null; error: string | null; canAdd: boolean; onAdd: (type: string, crit: CriterionInfo) => void; onRefresh: () => void;
}) {
  const [filter, setFilter] = useState("");
  const groups = useMemo(() => {
    const g: Record<string, [string, CriterionInfo][]> = {};
    for (const [name, c] of Object.entries(desc?.criteria || {})) {
      if (filter && !name.includes(filter.toLowerCase()) && !c.doc.toLowerCase().includes(filter.toLowerCase())) continue;
      (g[c.source] ||= []).push([name, c]);
    }
    return Object.entries(g).sort(([a], [b]) => (a === "builtin" ? -1 : b === "builtin" ? 1 : a.localeCompare(b)));
  }, [desc, filter]);
  return (
    <div className="crit-palette">
      <h4>{tr("Add a check")}{" "}<button className="link small" onClick={onRefresh} title={tr("Read the criteria again (a library of criteria changed)")}>↻</button></h4>
      {error && <div className="error-box">{error}</div>}
      <input type="search" placeholder={tr("Filter the criteria")} value={filter} onChange={(e) => setFilter(e.target.value)} />
      {!canAdd && <p className="muted small">{tr("Open a test suite file to add a check to it.")}</p>}
      {groups.map(([source, list]) => (
        <div key={source} className="crit-pal-group">
          <div className="crit-pal-title">{source === "builtin" ? "testsuit" : source}</div>
          {list.map(([name, c]) => (
            <button key={name} className="crit-pal-item" disabled={!canAdd} onClick={() => onAdd(name, c)} title={c.doc}>
              <code>{name}</code><span className="muted small">{c.doc.split("\n")[0].slice(0, 90)}</span>
            </button>
          ))}
        </div>
      ))}
    </div>
  );
}

function CreateDialog({ title, path, content, help, relative, root, onClose, onCreate }: {
  title: string; path: string; content: string; help: string; onClose: () => void; onCreate: (path: string, content: string) => void;
  /** its paths are relative to its folder (an exploit_runner configuration) */
  relative?: boolean;
  /** the folder of the workspace on the disk (the exploit mode) */
  root?: string;
}) {
  const [value, setValue] = useState(path);
  const clean = value.trim().replace(/^\/+/, "");
  return (
    <Dialog title={title} onClose={onClose} footer={<>
      <button onClick={onClose}>{tr("Cancel")}</button>
      <button className="primary" disabled={!value.trim()} onClick={() => onCreate(value.trim(), content)}>{tr("Create")}</button>
    </>}>
      <label className="field-label">{root ? tr("File, relative to the root of the workspace") : tr("File, relative to the root of the repository")}</label>
      <input className="wide" value={value} onChange={(e) => setValue(e.target.value)} autoFocus />
      <p className="muted small">{help}</p>
      {clean && <FileLocation path={clean} root={root} relative={relative} />}
    </Dialog>
  );
}

/** A new folder of scenarios: a folder holds a scenario once it has a scenario file, so its first one is created
 *  with it (the folder appears in the left panel then). */
function NewFolderDialog({ parent, onClose, onCreate }: { parent: string; onClose: () => void; onCreate: (path: string, content: string) => void }) {
  const [folder, setFolder] = useState(parent ? `${parent.replace(/\/$/, "")}/` : "");
  const clean = folder.trim().replace(/^\/+|\/+$/g, "");
  const name = clean.split("/").pop() || "";
  const valid = !!name && !/(^|\/)\.\.?(\/|$)/.test(clean) && !/[\\:*?"<>|]/.test(clean);
  const file = valid ? `${clean}/${name}.mexploit.yml` : "";
  return (
    <Dialog title={tr("New folder")} onClose={onClose} footer={<>
      <button onClick={onClose}>{tr("Cancel")}</button>
      <button className="primary" disabled={!valid} onClick={() => onCreate(file, `# Checks of the ${name} scenario (mexploit).\n`)}>{tr("Create")}</button>
    </>}>
      <label className="field-label">{tr("Folder")}</label>
      <input className="wide mono" value={folder} onChange={(e) => setFolder(e.target.value)} autoFocus placeholder="criteria/my_scenario" />
      <p className="muted small">{file ? trx("Created with its first test suite file, {0}: a folder shows here once it holds one.", <code>{file}</code>) : tr("The path of the folder, in the workspace: its last part names the scenario.")}</p>
    </Dialog>
  );
}

/** A new exploit_runner configuration in a folder: a name not taken there. */
function newRunnerPath(dir: string, runners: RunnerConfigInfo[]): string {
  const taken = new Set(runners.map((r) => r.path));
  for (let n = 1; ; n++) {
    const path = `${dir ? dir + "/" : ""}exploit${n > 1 ? `_${n}` : ""}.runner.yml`;
    if (!taken.has(path)) return path;
  }
}

/** A new dictionary in a folder: a name not taken there. */
function newDictPath(dir: string, dicts: DictionaryInfo[]): string {
  const taken = new Set(dicts.map((d) => d.path));
  for (let n = 1; ; n++) {
    const path = `${dir ? dir + "/" : ""}keys${n > 1 ? `_${n}` : ""}.yml`;
    if (!taken.has(path)) return path;
  }
}

const DICT_SKELETON = `# Dictionary: keys rendering the scenarios, written {{ limits.max }} in them. Named in the dictionaries of a
# test definition, a unit tests file or an exploit_runner configuration (each one over the ones before it).
limits:
  max: 10
`;

function runnerSkeleton(scenarios: ScenarioInfo[], path: string): string {
  const first = scenarios[0];
  const session = first ? first.name.replace(/[^A-Za-z0-9_-]+/g, "_") : "session_01";
  const dicts = first?.dictionaries.map((d) => relTo(path, d)) || [];
  return `# exploit_runner configuration: each top-level mapping other than the settings is a session, running a
# scenario (or each scenario of a folder) on its data. Run it with: exploit_runner ${path.split("/").pop()}
name: ${first ? `${first.name} campaign` : "My campaign"}
${dicts.length ? `dictionaries: [${dicts.join(", ")}]` : "# dictionaries: [values.yml]      # keys rendering the scenarios"}
# defaultDataPath: data               # optional: the data of every session without its own (replaced by the data given when running it)

${session}:
  testruns_path: ${first ? relTo(path, first.path) : "criteria/my_scenario"}
`;
}

function FolderIcon() {
  return (
    <svg className="crit-folder-icon" width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M1.5 3.5a1 1 0 0 1 1-1h3.6l1.5 1.6h5.9a1 1 0 0 1 1 1v7.4a1 1 0 0 1-1 1h-11a1 1 0 0 1-1-1z" fill="currentColor" opacity="0.85" />
    </svg>
  );
}

/** The matches of the quick search in a file of a card, with their lines. */
function HitLines({ path, hits, open }: { path: string; hits: Map<string, SearchMatch> | null; open: (p: string, line?: number) => void }) {
  return <>{hits?.get(path)?.lines.map((l) => (
    <div key={l.line} className="tree-row crit-hit" onClick={(e) => { e.stopPropagation(); open(path, l.line); }} title={l.text}>
      <span className="crit-hit-line">{l.line}</span><span className="crit-hit-text">{l.text.trim()}</span>
    </div>
  ))}</>;
}

/** An exploit_runner configuration in its folder: two lines (its file and name), its sessions when it is open; one
 *  that does not read as one stays, with its error, to be fixed. */
function RunnerCard({ r, current, open, hits, problems }: {
  r: RunnerConfigInfo; current: string | null; open: (p: string, line?: number) => void;
  hits: Map<string, SearchMatch> | null; problems: Problem[];
}) {
  const mine = current === r.path;
  const errors = problems.filter((p) => p.severity === "error").length;
  const tip = [r.path, r.name || "", r.error ? `⚠ ${r.error}` : "",
    ...r.sessions.map((s) => `• ${s}: ${r.scenarios?.[s] ?? "?"}`), ...(r.dictionaries?.length ? [tr("dictionaries: {0}", r.dictionaries.join(", "))] : [])]
    .filter(Boolean).join("\n");
  return (
    <div className={classes("crit-card crit-kind-runner", mine && "has-current")} title={tip} onClick={() => open(r.path)}>
      <div className="crit-card-title">
        <span className="crit-card-kind" title={tr("exploit_runner configuration")}>{tr("runner")}</span>
        <span className="crit-card-name">{base(r.path)}</span>
        {r.error ? <span className="count bad" title={r.error}>!</span>
          : mine && problems.length > 0 && <span className={classes("count", errors ? "bad" : "warn")}>{errors || problems.length}</span>}
        {!r.error && <span className="badge">{tr("{0} session(s)", r.sessions.length)}</span>}
      </div>
      <div className="crit-card-sub muted small">{r.error ? <span className="error-text">{r.error}</span> : r.name || "\u00a0"}</div>
      {mine && !hits && r.sessions.length > 0 && (
        <div className="crit-card-more">
          {r.sessions.map((s) => <div key={s} className="tree-row"><span className="tree-name"><code>{s}</code> <span className="muted small">{r.scenarios?.[s]}</span></span></div>)}
        </div>
      )}
      <HitLines path={r.path} hits={hits} open={open} />
    </div>
  );
}

/** A dictionary in its folder: two lines (its file, who names it), its keys when it is open. */
function DictCard({ d, current, open, hits }: { d: DictionaryInfo; current: string | null; open: (p: string, line?: number) => void; hits: Map<string, SearchMatch> | null }) {
  const mine = current === d.path;
  const tip = [d.path, d.used_by.length ? tr("named by: {0}", d.used_by.join(", ")) : tr("named by nothing yet"),
    d.keys.length ? tr("keys: {0}", d.keys.join(", ")) : ""].filter(Boolean).join("\n");
  return (
    <div className={classes("crit-card crit-kind-dict", mine && "has-current")} title={tip} onClick={() => open(d.path)}>
      <div className="crit-card-title">
        <span className="crit-card-kind">{tr("dictionary")}</span>
        <span className="crit-card-name">{base(d.path)}</span>
        {!d.used_by.length && <span className="badge" title={tr("No test definition, unit tests file nor exploit_runner configuration names it")}>{tr("unused")}</span>}
      </div>
      <div className="crit-card-sub muted small">{d.used_by.length ? tr("named by {0}", d.used_by.map(base).join(", ")) : tr("named by nothing yet")}</div>
      {mine && !hits && d.keys.length > 0 && <div className="crit-card-more muted small">{tr("keys: {0}", d.keys.join(", "))}</div>}
      <HitLines path={d.path} hits={hits} open={open} />
    </div>
  );
}

function RunnerProblems({ lint, open }: { lint: RunnerLint | null; open: (line: number) => void }) {
  if (!lint) return <Spinner />;
  if (!lint.problems.length) return <div className="problems ok">{tr("No problem found.")}</div>;
  return (
    <div className="problems">
      {lint.problems.map((p, i) => (
        <div key={i} className={classes("problem", p.severity)} onClick={() => p.line && open(p.line)}>
          <span className="where">{p.line ? `:${p.line}` : ""}{p.entry ? ` · ${p.entry}${p.field ? "." + p.field : ""}` : p.field ? ` · ${p.field}` : ""}</span>{p.message}
        </div>
      ))}
    </div>
  );
}
