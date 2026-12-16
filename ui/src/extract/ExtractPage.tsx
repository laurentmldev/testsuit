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

// The Extract and Inspect tools of the Tools tab, in the exploit mode (#/tools/extract, #/tools/inspect) and in the
// sequencer (#/exploit/tools/...): pick data files, folders or databases, tick the parameters to keep (quick search,
// "select all" on what the search shows), add derived parameters (an expression on them), then
// - Extract: write them to an HDF5 or CSV file, or into a database (the Data2Db implementations of data2db), within a
//   time range on the source times, through a chain of steps (offsets, scale, downsampling, filters), renamed (the names
//   as written shown on the parameters picked);
// - Inspect: their statistics (rows, first and last time, sample rate, gaps, min, max, mean, std), copied as CSV;
// with a progress bar and Stop (routes /extract, testsuit.exploit.editor.extract). The data are listed by the Plot
// routes (/plot/sources).
import { needs } from "../auth";
import { cloneElement, useEffect, useMemo, useRef, useState, type ReactElement, type ReactNode } from "react";
import { get, post, url } from "../api";
import { PathList, PathPicker, type Info, type Root } from "../exploit/ExploitPage";
import { Dialog } from "../fields";
import { classes, notify, Spinner } from "../util";
import { choiceBody, grafanaInfo, GrafanaFields, GrafanaOutcome, newChoice, type GrafanaChoice, type GrafanaInfo, type GrafanaResult } from "./GrafanaPage";
import { DbLog, useDbLog } from "./DbLog";
import { choose, lastChosen, recalledSecret, rememberSecret, rememberSidePanel, sidePanelOpen } from "../secrets";
import { DerivedEditor, RenamePreview, StepsCheck, StepsEditor, type Derived, type Step, type StepSpec } from "./Modifiers";
import { tr, trx } from "../i18n";

interface Sources { sources: { label: string; path: string }[]; fields: string[]; total: number; truncated: boolean; warnings?: string[] }
interface Stat { field: string; column: string; dtype: string; rows: number; missing: number; first: number | null; last: number | null; period: number | null; rate: number | null; gaps: number; largestGap: number | null; min: number | null; max: number | null; mean: number | null; std: number | null }
interface JobItem { field: string; state: "reading" | "writing" | "done" | "skipped" | "failed" | "stopped"; rows: number | null; read: number | null; write: number | null }
export interface Job {
  id: string; state: "running" | "done" | "failed" | "stopped"; phase: string; done: number; total: number; format?: string; output: string;
  size: number | null; skipped?: string[]; error: string | null; stats?: Stat[]; statsFrom?: number;
  // seconds it has run, and in its current phase; the progress within the current step (0 to 1) when its loader or
  // writer reports one; the share of the time span written while merging a CSV file; Stop asked
  elapsed?: number; phaseElapsed?: number; step?: number | null; merged?: number; stopping?: boolean;
  // the parameters that failed alone (their loader, a step that does not fit them): the others went on
  errors?: { field: string; error: string }[];
  // each parameter (the last ones): its state, rows, and how long it took to read and to write (seconds)
  items?: JobItem[]; itemsShown?: number;
  // waiting its turn (the jobs ahead of it: [tools] max_jobs at once), or for memory to load the next parameter
  queued?: number | null; waiting?: string | null;
  // a database output with Create a Grafana datasource: what came of it (pending until the data is written)
  grafana?: GrafanaResult;
}
/** A file output of the extraction (route /extract/outputs); the databases are the destinations declared. */
interface OutFormat { type: string; label: string; kind: "file" }
/** A source or destination declared in testsuit.toml (testsuit.datasources): fixed fields, and blank ones to fill. */
interface DeclField { key: string; label: string; hint?: string; default?: string; secret?: boolean; list?: "databases" | "tables"; regex?: boolean; fixed: boolean; value?: string }
export interface Declared { name: string; label: string; type: string; typeLabel: string; kind: string | null; fields: DeclField[]; needs: string[]; error: string | null }
/** The values of the blank fields of a declared entry, their defaults to start with. */
const blanksOf = (d: Declared | undefined): Record<string, string> =>
  Object.fromEntries((d?.fields || []).filter((f) => !f.fixed).map((f) => [f.key, f.default ?? ""]));
/** The rules of the table field of a database source (same as the tsdata help): a regex, how it is matched. */
const tableRules = (type: string) => type === "influxdbV3"
  ? tr("Table: a regular expression, case-sensitive and matched from the start of the table name (add $ to match its end). Empty: all the tables. With several tables, the parameters are named table.column.")
  : tr("Table: a regular expression that the whole table name must match (.* for any part). Empty: all the tables. With several tables, the parameters are named table.column.");
const CONFIG_HINT = tr("Declare it in testsuit.toml: [sources.<name>] (or [destinations.<name>]) with its type and the fields to fix; blank fields are filled here.");

/** The fields of a declared source or destination: those testsuit.toml fixes, read-only (a secret only as set),
 * then those it leaves blank, to fill (* when needed). `extra` adds to a field (the List button of a source). */
export function DeclaredFields({ entry, values, onChange, disabled, extra, lists = "extract" }: {
  entry: Declared; values: Record<string, string>; onChange: (k: string, v: string) => void; disabled?: boolean;
  extra?: (f: DeclField, input: ReactElement) => ReactElement; lists?: string;     // the prefix of the ids of their datalists
}) {
  // a token or password typed by hand a moment ago comes back (ui.remember_secrets of testsuit.toml)
  useEffect(() => {
    for (const f of entry.fields) {
      if (!f.secret || f.fixed || (values[f.key] ?? "") !== "") continue;
      const v = recalledSecret(entry.name, f.key);
      if (v) onChange(f.key, v);
    }
  }, [entry.name]);
  return (
    <div className="extract-grid">
      {entry.fields.map((f) => {
        const input = f.fixed
          ? <input className="mono" style={{ flex: 1 }} disabled value={f.secret ? "" : f.value ?? ""} title={tr("set in testsuit.toml")}
              placeholder={f.secret ? tr("•••••• set in testsuit.toml") : ""} />
          : <input className="mono" style={{ flex: 1 }} type={f.secret ? "password" : "text"} list={f.list ? `${lists}-${f.list}` : undefined}
              value={values[f.key] ?? ""} disabled={disabled} autoComplete="off" placeholder={f.hint || ""}
              onChange={(e) => { if (f.secret) rememberSecret(entry.name, f.key, e.target.value); onChange(f.key, e.target.value); }} />;
        return (
          <label key={f.key} className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }}>
            <span>{f.label}{entry.needs.includes(f.key) ? " *" : ""}{f.fixed && <span className="muted">{" "}{tr("· fixed")}</span>}</span>
            {extra && !f.fixed ? extra(f, input) : input}
          </label>);
      })}
    </div>
  );
}
interface Modifier { key: string; label: string; hint?: string; options?: string[]; default?: string }
const SUFFIX: Record<string, string> = { hdf5: ".h5", csv: ".csv" };
const withSuffix = (path: string, fmt: string) => (SUFFIX[fmt] ? path.replace(/\.(h5|hdf5|csv)$/i, "") + SUFFIX[fmt] : path);

const MAX_LISTED = 500;
const paramOf = (f: string) => (f.includes("::") ? f.slice(f.indexOf("::") + 2) : f);
const count = (n: number) => n.toLocaleString("en-US");
const bytes = (n: number) => (n < 1024 ? `${n} B` : n < 1 << 20 ? tr("{0} KB", (n / 1024).toFixed(1)) : n < 1 << 30 ? tr("{0} MB", (n / (1 << 20)).toFixed(1)) : tr("{0} GB", (n / (1 << 30)).toFixed(2)));

function matcher(filter: string): (field: string) => boolean {
  const f = filter.trim();
  if (!f) return () => true;
  try { const r = new RegExp(f, "i"); return (x) => r.test(x); } catch { /* words */ }
  const low = f.toLowerCase();
  return (x) => x.toLowerCase().includes(low);
}

const RANGE_KEYS = ["dateUnit", "minDate", "maxDate"];

/** What the inputs added with Database… are called in the list: "<datasource> - <database> - <tables>", not the path of
 *  the temporary file that holds their connection. */
export const dbLabels = new Map<string, string>();
/** What each database input was made of (its datasource and the fields typed, but not the secrets): to change it. */
/** Whether to offer Database… (Extract and Plot): only when testsuit.toml declares a database source
 *  ([sources.<name>]), or when they cannot be read (its dialog then says why). */
export function useDbSources(): boolean {
  const [on, setOn] = useState(false);
  useEffect(() => {
    get<{ sources: Declared[]; error: string | null }>("extract/sources")
      .then((r) => setOn(r.sources.length > 0 || !!r.error)).catch(() => setOn(false));
  }, []);
  return on;
}

export const dbEntries = new Map<string, { source: string; values: Record<string, string> }>();
// the pieces of the name of a path (built apart: a regular expression right in the page trips the bundler's analysis)
const PATH_SEP = new RegExp("[\\\\/]");
const END_SEPS = new RegExp("[\\\\/]+$");
const FILE_EXT = new RegExp("\\.[^.]*$");
const PATH_EXT = new RegExp("\\.[^./\\\\]*$");
const safeName = (text: string) => text.split(new RegExp("[^A-Za-z0-9_.-]+")).filter(Boolean).join("_");

/** What Inspect hands to Extract (its Extract button): the inputs, the parameters ticked, the derived ones and
 * the range, taken by the next Extract page opened. */
interface Handoff { sources: string[]; ticked: string[]; derived: Derived[]; mods: Record<string, string> }
let handoff: Handoff | null = null;

/** extractAt (Inspect): where the Extract tool is, when it is on: its Extract these… button opens it with the same
 * selection. */
export function ExtractPage({ mode = "extract", extractAt }: { mode?: "extract" | "inspect"; extractAt?: string }) {
  const inspecting = mode === "inspect";
  // the selection Inspect handed over (its Extract button), taken once
  const [given] = useState<Handoff | null>(() => { const h = inspecting ? null : handoff; if (!inspecting) handoff = null; return h; });
  const pending = useRef<string[] | null>(given?.ticked || null);
  const [info, setInfo] = useState<Info | null>(null);
  const [sources, setSources] = useState<string[]>(given?.sources || []);
  const [found, setFound] = useState<Sources | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);
  const openLog = useDbLog("extract");            // what the server does while it opens the inputs (a database may take a while)
  const [details, setDetails] = useState(false);
  // the left panel (input, parameters) can be folded away, to give the page its width (a laptop); remembered
  const [sideOpen, setSideOpen] = useState(sidePanelOpen);
  const toggleSide = () => setSideOpen((o) => { rememberSidePanel(!o); return !o; });
  const [picker, setPicker] = useState(false);
  const [filter, setFilter] = useState("");
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [output, setOutput] = useState("");
  const [overwrite, setOverwrite] = useState(false);
  const [append, setAppend] = useState(false);       // HDF5: add to the file if it exists (only later data)
  const [job, setJob] = useState<Job | null>(null);
  const statsRead = useRef(0);
  const [database, setDatabase] = useState(false);
  const [editing, setEditing] = useState<string | null>(null);     // the database input being changed (its temporary file)
  const [folder, setFolder] = useState<string | null>(null);      // set: the server decides where files are written (tsqd)
  const [infoRead, setInfoRead] = useState(false);
  const [local, setLocal] = useState(false);             // this page runs on the machine of the server: a folder can be opened
  const [downloads, setDownloads] = useState<string | null>(null);   // local files: the Downloads folder, where the output goes by default
  const [outputs, setOutputs] = useState<{ formats: OutFormat[]; destinations: Declared[]; modifiers: Modifier[]; steps: StepSpec[]; error?: string | null }>({ formats: [], destinations: [], modifiers: [], steps: [] });
  const [steps, setSteps] = useState<Step[]>([]);
  const [derived, setDerived] = useState<Derived[]>(given?.derived || []);
  const [format, setFormat] = useState("hdf5");
  const [db, setDb] = useState<Record<string, string>>({});
  const [mods, setMods] = useState<Record<string, string>>(given?.mods || {});
  const roots: Root[] = info?.roots || [];
  // Create a Grafana datasource (a database output, with [grafana]): on by default
  const [grafana, setGrafana] = useState<GrafanaInfo | null>(null);
  const [withGrafana, setWithGrafana] = useState(true);
  const [choice, setChoice] = useState<GrafanaChoice>(newChoice(null));
  const [choiceOk, setChoiceOk] = useState(false);
  const [choiceFound, setChoiceFound] = useState(false);   // a datasource reads the database already: nothing to create
  useEffect(() => { if (!inspecting) grafanaInfo().then((i) => { setGrafana(i); setChoice(newChoice(i)); }); }, []);

  useEffect(() => { get<Info>("exploit").then(setInfo).catch(() => setInfo(null)); }, []);
  useEffect(() => { get<{ folder: string | null; downloads?: string | null; local?: boolean }>("extract/info").then((i) => { setFolder(i.folder); setDownloads(i.downloads || null); setLocal(!!i.local); }).catch(() => undefined).finally(() => setInfoRead(true)); }, []);
  useEffect(() => { get<typeof outputs>("extract/outputs").then(setOutputs).catch(() => undefined); }, []);
  const dbSources = useDbSources();
  // format: "hdf5", "csv", or "db:<name>" (a destination declared)
  const dest = format.startsWith("db:") ? outputs.destinations.find((d) => d.name === format.slice(3)) : undefined;
  const isFile = !format.startsWith("db:");
  const pickFormat = (type: string) => {
    setFormat(type);
    if (!type.startsWith("db:")) setOutput((o) => withSuffix(o, type));
    else setDb(blanksOf(outputs.destinations.find((d) => d.name === type.slice(3))));
  };
  const dbReady = isFile || (!!dest && !dest.error && dest.needs.every((k) => (db[k] || "").trim()));
  const grafanaDest = !isFile && grafana?.orgs.length ? grafana.destinations.find((d) => d.name === dest?.name) : undefined;
  const grafanaOn = !!grafanaDest?.grafana.ok && withGrafana;
  const grafanaReady = !grafanaOn || choiceOk;
  const dbDatabase = dest?.fields.find((f) => f.key === "database" && f.fixed)?.value || db.database || "";
  const shownMods = outputs.modifiers.filter((m) => !inspecting || RANGE_KEYS.includes(m.key));
  const modsGiven = shownMods.filter((m) => (mods[m.key] || "").trim()).length;
  const named = derived.filter((d) => d.name.trim() || d.expression.trim());
  const picked = ticked.size + named.length;
  useEffect(() => {
    setFound(null); setError(null); setTicked(new Set());
    if (!sources.length) return;
    setOpening(true);
    openLog.track((trace) => post<Sources>("plot/sources", { paths: sources, trace })).then((f) => {
      setFound(f);
      if (pending.current) {     // the parameters ticked in Inspect, those still there
        const known = new Set(f.fields);
        setTicked(new Set(pending.current.filter((x) => known.has(x))));
        pending.current = null;
      }
    }).catch((e) => setError(e.message)).finally(() => setOpening(false));
  }, [sources]);
  // the default output: named after the first input, in the Downloads folder (local files) once the server said where
  useEffect(() => {
    if (!infoRead || !sources.length || output) return;
    const label = dbLabels.get(sources[0]);        // a database: named after it, not after its temporary file
    const base = label ? safeName(label) : sources[0].split(PATH_SEP).filter(Boolean).pop()!.replace(FILE_EXT, "");
    const name = base + "_params" + (SUFFIX[format] || ".h5");
    // the server decides where (tsqd): the name only. Local files: in the Downloads folder when there is one
    const sep = downloads && downloads.includes(String.fromCharCode(92)) ? String.fromCharCode(92) : "/";
    setOutput(folder ? name : downloads ? downloads.replace(END_SEPS, "") + sep + name
      : sources[0].replace(END_SEPS, "").replace(PATH_EXT, "") + "_params" + (SUFFIX[format] || ".h5"));
  }, [sources, infoRead]);

  const match = useMemo(() => matcher(filter), [filter]);
  const matching = useMemo(() => (found?.fields || []).filter(match), [found, match]);
  const toggle = (f: string) => setTicked((t) => { const n = new Set(t); if (n.has(f)) n.delete(f); else n.add(f); return n; });
  const tickAll = (on: boolean) => setTicked((t) => { const n = new Set(t); matching.forEach((f) => (on ? n.add(f) : n.delete(f))); return n; });
  const allTicked = matching.length > 0 && matching.every((f) => ticked.has(f));

  const running = job?.state === "running";
  // the body of an extraction: what Extract starts, and what Save JSON writes as a job file
  const extractBody = () => ({ paths: sources, fields: [...ticked], derived: named, format: isFile ? format : "database", destination: dest?.name, output, overwrite, append: format === "hdf5" && append, db, modifiers: mods, steps });
  const [saved, setSaved] = useState<{ name: string; warnings: string[] } | null>(null);
  const saveJson = async () => {
    try {
      const databases = Object.fromEntries(sources.filter((p) => dbEntries.has(p)).map((p) => [p, dbEntries.get(p)!]));
      const r = await post<{ name: string; text: string; warnings: string[] }>("extract/jobfile", { ...extractBody(), databases, ...(grafanaOn && !choiceFound ? { grafana: choiceBody(choice) } : {}) });
      downloadText(r.name, r.text, "application/json");
      setSaved({ name: r.name, warnings: r.warnings });
    }
    catch (e: any) { notify(e.message, "error"); }
  };
  const start = async () => {
    try {
      statsRead.current = 0;
      setJob(inspecting
        ? await post<Job>("extract/inspect", { paths: sources, fields: [...ticked], derived: named, modifiers: Object.fromEntries(RANGE_KEYS.map((k) => [k, mods[k] || ""])) })
        : await post<Job>("extract/start", { ...extractBody(), ...(grafanaOn && !choiceFound ? { grafana: choiceBody(choice) } : {}) }));
    }
    catch (e: any) { notify(e.message, "error"); }
  };
  useEffect(() => {
    if (!running || !job) return;
    // Inspect: only the rows of stats not read yet (a job of thousands of parameters)
    const timer = setInterval(() => get<Job>(`extract/${job.id}?stats_from=${statsRead.current}`).then((j) => setJob((prev) => {
      if (!j.stats) return j;
      const stats = [...(prev?.id === j.id ? (prev.stats || []).slice(0, j.statsFrom || 0) : []), ...j.stats];
      statsRead.current = stats.length;
      return { ...j, stats };
    })).catch(() => undefined), 700);
    return () => clearInterval(timer);
  }, [running, job?.id]);
  const stop = () => job && post<Job>(`extract/${job.id}/stop`, {}).then(setJob).catch((e) => notify(e.message, "error"));
  const downloadable = job?.state === "done" && (job.format || "hdf5") in SUFFIX;

  return (
    <div className={classes("plot-page", "extract-page", !sideOpen && "side-collapsed")}>
      <aside className="plot-side">
        <section className="card plot-section">
          <div className="card-head"><span className="input-title"><strong>{tr("1. Input")}</strong><span className="muted small">{tr("files or folders, any format")}</span></span>
            <span className="input-buttons"><button className="small" disabled={running} onClick={() => setPicker(true)}>{tr("File…")}</button>
            {dbSources && <button className="small" disabled={running} onClick={() => setDatabase(true)} title={tr("Read a database: its connection is written to a temporary file the data loaders read")} {...needs("editor")}>{tr("Database…")}</button>}</span></div>
          <PathList paths={sources} roots={roots} labels={dbLabels} onEdit={(p) => setEditing(p)} onRemove={(p) => setSources((s) => s.filter((x) => x !== p))}
            empty={tr("Pick recordings: TDMS, MDF, CSV, HDF5, DXD… or a folder of them.")} />
          {(opening || (error && openLog.lines.length > 0)) && <p className="small" style={{ display: "flex", alignItems: "center", gap: 8 }}>
            {opening && <Spinner text={tr("Opening…")} />}<span style={{ flex: 1 }} />
            <button className="small" onClick={() => setDetails(true)} title={tr("The calls made to open the inputs")}>{tr("See details")}</button></p>}
          {error && <div className="banner error">{error}</div>}
          {found?.warnings?.map((w) => <div key={w} className="banner warn small">{w}</div>)}
        </section>
        <section className="card plot-section plot-fields">
          <div className="card-head"><strong>{tr("2. Parameters")}</strong>
            <span className="muted small">{found ? tr("{0} picked of {1}", count(ticked.size), count(found.total)) : tr("of the input")}</span></div>
          <input className="mono" value={filter} onChange={(e) => setFilter(e.target.value)} disabled={!found}
            placeholder={tr("search: words or regex")}
            title={tr("Words found anywhere in the name (case ignored), or a regular expression searched in it. With several inputs, input::parameter matches the input and the parameter apart.")} />
          <div className="plot-field-list">
            {!found && <p className="muted small">{tr("Pick the input first.")}</p>}
            {found && !matching.length && <p className="muted small">{tr("No parameter matches.")}</p>}
            {matching.slice(0, MAX_LISTED).map((f) => (
              <label key={f} className={classes("plot-field", ticked.has(f) && "selected")} title={f}>
                <input type="checkbox" checked={ticked.has(f)} disabled={running} onChange={() => toggle(f)} />
                <span className="mono cut-start"><bdi>{found!.sources.length > 1 ? f : paramOf(f)}</bdi></span>
              </label>
            ))}
            {matching.length > MAX_LISTED && <p className="muted small">{trx("{0} more: refine the search.", count(matching.length - MAX_LISTED))}</p>}
          </div>
          <div className="plot-field-actions">
            <button className="small" disabled={!matching.length || running} onClick={() => tickAll(!allTicked)}
              title={tr("Tick (or untick) every parameter the search shows, the ones listed and beyond")}>{allTicked ? tr("Untick") : tr("Select all")} {count(matching.length)}</button>
            {ticked.size > 0 && <button className="small" disabled={running} onClick={() => setTicked(new Set())}>{tr("Clear")}</button>}
          </div>
        </section>
        <section className="card plot-section">
          <div className="card-head"><strong>{tr("Derived parameters")}</strong><span className="muted small">{tr("computed from those of the input")}</span></div>
          <DerivedEditor derived={derived} onChange={setDerived} disabled={running || !found} />
        </section>
      </aside>
      <div className="side-rail"><button className="icon" aria-pressed={sideOpen} onClick={toggleSide}
        title={sideOpen ? tr("Hide the input and parameters panel") : tr("Show the input and parameters panel")}>{sideOpen ? "◂" : "▸"}</button></div>
      {inspecting ? <section className="plot-main">
        <div className="card plot-section">
          <div className="card-head"><strong>{tr("3. Inspect")}</strong><span className="muted small">{tr("rows, times, sample rate, gaps and values of each parameter")}</span></div>
          <div className="extract-grid">
            {shownMods.map((m) => (
              <label key={m.key} className="small field-col" title={m.hint}>{m.label}
                {m.options ? <select value={mods[m.key] || ""} disabled={running} onChange={(e) => setMods((x) => ({ ...x, [m.key]: e.target.value }))}>
                  <option value="">{m.default ? tr("{0} (default)", m.default) : "none"}</option>
                  {m.options.filter((o) => o !== m.default).map((o) => <option key={o} value={o}>{o}</option>)}</select>
                  : <input className="mono" value={mods[m.key] || ""} disabled={running} placeholder={m.hint || ""}
                    onChange={(e) => setMods((x) => ({ ...x, [m.key]: e.target.value }))} />}
              </label>))}
          </div>
          <div className="plot-field-actions">
            <button className="primary" disabled={running || !picked} onClick={start}>{trx("Inspect {0} parameter{1}", picked || "", picked === 1 ? "" : "s")}</button>
            {extractAt && <button disabled={!picked} title={tr("Open the Extract tool with these inputs, parameters, derived parameters and dates")} onClick={() => {
              handoff = { sources, ticked: [...ticked], derived, mods: Object.fromEntries(RANGE_KEYS.map((k) => [k, mods[k] || ""]).filter(([, v]) => v)) };
              window.location.hash = extractAt;
            }} {...needs("editor")}>{tr("Extract these…")}</button>}
            {running && <button onClick={stop} disabled={job?.stopping}>{job?.stopping ? tr("Stopping…") : tr("Stop")}</button>}
            {!!job?.stats?.length && <button onClick={() => copyStats(job.stats!)} title={tr("Copy the table as CSV")}>{tr("Copy as CSV")}</button>}
          </div>
          {job && <JobProgress job={job} verb="inspected" dated={modsGiven > 0} />}
        </div>
        {!!job?.stats?.length && <div className="card plot-section inspect-table-wrap"><StatsTable stats={job.stats} /></div>}
      </section> :       <section className="plot-main">
        <div className="card plot-section">
          <div className="card-head"><strong>{tr("3. Output")}</strong>
            <span className="muted small">{isFile ? tr("a new file") : tr("written into the database (created when missing)")}</span></div>
          <label className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }}>{tr("Format")}
            <select value={format} disabled={running} onChange={(e) => pickFormat(e.target.value)}>
              <optgroup label={tr("File")}>{outputs.formats.filter((f) => f.kind === "file").map((f) => <option key={f.type} value={f.type}>{f.label}</option>)}</optgroup>
              <optgroup label={outputs.destinations.length ? tr("Database (testsuit.toml)") : tr("Database: none declared in testsuit.toml")}>
                {outputs.destinations.map((d) => <option key={d.name} value={`db:${d.name}`} disabled={!!d.error}>{d.label} ({d.typeLabel})</option>)}</optgroup>
            </select></label>
          {isFile ? <>
            <label className="small muted">{folder ? tr("Output file name (kept on the server in {0}; download it once done)", folder) : tr("Output file")}</label>
            <input className="mono" value={output} onChange={(e) => setOutput(e.target.value)} disabled={running} placeholder={`/path/to/params${SUFFIX[format] || ""}`} />
            <label className="small" title={tr("The file there is renamed .old while the new one is written, deleted once it is done, and put back if the extraction fails or is stopped")}><input type="checkbox" checked={overwrite} disabled={running} onChange={(e) => { setOverwrite(e.target.checked); if (e.target.checked) setAppend(false); }} />{" "}{tr("Overwrite if it exists")}</label>
            {format === "hdf5" && <label className="small" title={tr("Each parameter already in the file gets only data after its own: one whose times overlap it, or come before, is refused and the file is left as it was (the writing goes to a copy, which replaces the file once the extraction ends)")}>
              <input type="checkbox" checked={append} disabled={running} onChange={(e) => { setAppend(e.target.checked); if (e.target.checked) setOverwrite(false); }} />{" "}{tr("Add to it if it exists (later data only)")}</label>}
            {format === "csv" && <p className="muted small">{tr("One file: a Timestamps column (seconds since 1970), then a column per parameter, merged in time.")}</p>}
            {format === "hdf5" && <p className="muted small">{tr("A group per source, a dataset per parameter; the dates, steps, renaming and derived expressions applied are written as attributes (ExtractSteps, ExtractSource…).")}</p>}
          </> : dest && <>
            {dest.error ? <div className="banner error">{dest.error}</div>
              : <DestinationFields dest={dest} values={db} disabled={running} onChange={(k, v) => setDb((d) => ({ ...d, [k]: v }))} />}
            {folder && <p className="muted small">{tr("A token or password typed here is given as it is, kept in memory for this extraction only.")}</p>}
            {grafanaDest && <div className="extract-grafana">
              <label className="small" title={grafanaDest.grafana.why}><input type="checkbox" checked={grafanaOn} disabled={running || !grafanaDest.grafana.ok}
                onChange={(e) => setWithGrafana(e.target.checked)} /> <strong>{tr("Create a Grafana datasource")}</strong> <span className="muted">{trx("of the database, once written{0}", grafanaDest.grafana.ok ? "" : `: ${grafanaDest.grafana.why}`)}</span></label>
              {grafanaOn && <GrafanaFields info={grafana!} value={choice} onChange={setChoice} disabled={running} onReady={(r, e) => { setChoiceOk(r); setChoiceFound(e); }}
                target={{ destination: dest!.name, db: Object.fromEntries(Object.entries(db).filter(([k]) => k !== "table")), database: dbDatabase }} />}
            </div>}
          </>}
          {!outputs.destinations.length && <p className="muted small">{CONFIG_HINT}</p>}
          <details className="extract-modifiers" open={modsGiven > 0 || undefined}>
            <summary className="small"><strong>{tr("Range and names")}</strong> <span className="muted">{modsGiven ? tr("{0} set", modsGiven) : tr("min/max date on the source times, renaming")}</span></summary>
            <div className="extract-grid">
              {shownMods.map((m) => (
                <label key={m.key} className="small field-col" title={m.hint}>{m.label}
                  {m.options ? <select value={mods[m.key] || ""} disabled={running} onChange={(e) => setMods((x) => ({ ...x, [m.key]: e.target.value }))}>
                    <option value="">{m.default ? tr("{0} (default)", m.default) : "none"}</option>
                    {m.options.filter((o) => o !== m.default).map((o) => <option key={o} value={o}>{o}</option>)}</select>
                    : <input className="mono" value={mods[m.key] || ""} disabled={running} placeholder={m.hint || ""}
                      onChange={(e) => setMods((x) => ({ ...x, [m.key]: e.target.value }))} />}
                </label>))}
            </div>
            <p className="muted small">{tr("Min and max date apply to the times as read, before the steps, to the microsecond: they go into the query of a database input (InfluxDB, ClickHouse).")}</p>
            <RenamePreview fields={[...ticked]} derived={named} modifiers={mods} format={isFile ? format : "database"} />
          </details>
          <details className="extract-modifiers" open={steps.length > 0 || undefined}>
            <summary className="small"><strong>{tr("Steps")}</strong> <span className="muted">{steps.length ? tr("{0} in the chain, applied in order", steps.length) : tr("offsets, scale, downsampling, low-pass and high-pass filters")}</span></summary>
            <StepsEditor specs={outputs.steps} steps={steps} onChange={setSteps} disabled={running} fields={found?.fields || []} />
            <StepsCheck steps={steps} modifiers={mods} />
          </details>
          <div className="plot-field-actions">
            <button className="primary" disabled={running || !picked || (isFile && !output.trim()) || !dbReady || !grafanaReady} onClick={start} {...needs("editor")}>{trx("Extract {0} parameter{1}", picked || "", picked === 1 ? "" : "s")}</button>
            {running && <button onClick={stop} disabled={job?.stopping} title={tr("Stops after the parameter being written (a database: after its current chunk)")}>{job?.stopping ? tr("Stopping…") : tr("Stop")}</button>}
            <span style={{ flex: 1 }} />
            <button disabled={!picked || (isFile && !output.trim()) || !dbReady} onClick={saveJson}
              title={tr("Save this extraction as a JSON job file: run it from a console with tsdata extract -c <file>, or with others in From file")}>{tr("Save JSON")}</button>
          </div>
          {saved && <div className="banner info small extract-saved">
            <span>{trx("Saved {0}. Run it from a console with {1}, or with other job files in From file.", <code>{saved.name}</code>, <code>tsdata extract -c {saved.name}</code>)}</span>
            {saved.warnings.map((w) => <div key={w} className="warn-text">{w}</div>)}
            <button className="icon small" onClick={() => setSaved(null)} title={tr("Close")}>×</button>
          </div>}
          {job && <JobProgress job={job} verb="written to" dated={modsGiven > 0}>
            {(job.state === "done" || job.state === "stopped") && <> <code>{job.output}</code>{job.size != null && <> ({bytes(job.size)})</>}</>}
            {downloadable && (local && !folder
              ? <> · <a href="#" onClick={(e) => { e.preventDefault(); post(`extract/${job.id}/reveal`, {}).catch((err) => notify(err.message, "error")); }}
                  title={tr("Show the file in its folder")}>{tr("See in folder")}</a></>
              : <> · <a href={url(`extract/${job.id}/download`)} download>{tr("Download")}</a></>)}</JobProgress>}
          {job?.grafana && <GrafanaOutcome result={job.grafana} />}
        </div>
      </section>}
      {(database || editing) && <DatabaseDialog edit={editing} onClose={() => { setDatabase(false); setEditing(null); }}
        onAdd={(p, label, was) => {
          dbLabels.set(p, label);
          // a changed connection takes the place of the one it replaces
          setSources((s) => (s.includes(p) ? s : was && s.includes(was) ? s.map((x) => (x === was ? p : x)) : [...s, p]));
          if (was && was !== p) { dbLabels.delete(was); dbEntries.delete(was); }
        }} />}
      {details && <Dialog title={tr("Opening the inputs")} onClose={() => setDetails(false)}>
        <DbLog lines={openLog.lines} busy={opening} status={openLog.status} big title={tr("Reading the inputs")} />
      </Dialog>}
      {picker && <PathPicker remote="extract" memory="extract" title={tr("Pick the input (files or folders)")} pick="any" roots={roots}
        start={roots.find((r) => r.kind === "data")?.path || null}
        onPick={(p) => setSources((s) => [...s, ...p.filter((x) => !s.includes(x))])} onClose={() => setPicker(false)} />}
    </div>
  );
}

/** Downloads a text made in the page as a file. */
export function downloadText(name: string, text: string, type = "text/plain") {
  const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  document.body.appendChild(link); link.click(); link.remove();
  window.setTimeout(() => URL.revokeObjectURL(link.href), 10_000);
}

/** A duration for people: 45 s, 3 min 20 s, 1 h 05 min. */
export function duration(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return `${s} s`;
  if (s < 3600) return tr("{0} min{1}", Math.floor(s / 60), s % 60 ? ` ${String(s % 60).padStart(2, "0")} s` : "");
  return tr("{0} h {1} min", Math.floor(s / 3600), String(Math.floor((s % 3600) / 60)).padStart(2, "0"));
}

const MAX_SKIPPED_SHOWN = 30;

/** The progress of an Extract or Inspect job: the parameters done (the share of the time span written while a CSV
 * file is merged), the time it has run and an estimate of what is left once a few parameters are done, the current
 * phase with how long it has lasted, and under it the progress of that step when its loader reports one, else a
 * moving bar once it lasts (a large file being parsed: nothing to measure, but it is not stuck). */
export function JobProgress({ job, verb, dated, children }: { job: Job; verb: string; dated: boolean; children?: ReactNode }) {
  const running = job.state === "running";
  const merging = running && job.merged != null;
  // the parameters done, and the share done of the one being read or written when its loader or writer tells
  const ratio = merging ? job.merged! : Math.min(1, (job.done + (running && job.step != null ? job.step : 0)) / Math.max(1, job.total));
  const elapsed = job.elapsed || 0;
  // what is left, from the pace so far: once 2 parameters are done and 5 s have passed (not while merging)
  const left = running && !merging && job.done >= 2 && elapsed > 5 && job.done < job.total ? (elapsed / job.done) * (job.total - job.done) : null;
  const long = (job.phaseElapsed || 0) >= 3;
  const skipped = job.skipped || [];
  return (
    <div style={{ marginTop: 10 }}>
      <progress value={Math.round(100 * ratio)} max={100} style={{ width: "100%" }} />
      {running && (job.step != null && !job.waiting ? <progress className="step-progress" value={Math.round(100 * job.step)} max={100} />
        : long || job.waiting || job.queued != null ? <progress className="step-progress" /> : null)}
      <div className="small muted">
        {running ? <>
          {job.queued != null ? tr("Queued") : merging ? tr("merging in time: {0}% of the time span", Math.round(100 * ratio)) : <><strong>{Math.floor(100 * ratio)} %</strong>{" · "}{tr("{0} of {1} parameters", count(job.done), count(job.total))}</>}
          {` · ${duration(elapsed)}`}{left != null && tr(" · about {0} left", duration(left))}
          {job.stopping ? tr(" · stopping after the current step…") : job.waiting ? <> · <strong>{job.waiting}</strong></>
            : <> · {job.phase}{long && job.queued == null && ` (${duration(job.phaseElapsed!)})`}</>}
        </> : job.state === "failed" ? tr("Failed") : <>{job.state === "stopped" ? tr("Stopped: ") : tr("Done: ")}{count(job.done)}{" "}{tr("parameter")}{job.done === 1 ? "" : "s"} {verb}</>}
        {children}{!running && elapsed > 0 && tr(" · in {0}", duration(elapsed))}</div>
      {!!skipped.length && <div className="small muted">{trx("No data{0}, left out ({1}): {2}", dated ? tr(" within the dates") : "", count(skipped.length), <span className="mono">
        {skipped.slice(0, MAX_SKIPPED_SHOWN).join(", ")}{skipped.length > MAX_SKIPPED_SHOWN && tr(", and {0} more", count(skipped.length - MAX_SKIPPED_SHOWN))}</span>)}</div>}
      {!!job.errors?.length && <details className="small job-errors">
        <summary className="banner warn small">{count(job.errors.length)}{" "}{tr("parameter")}{job.errors.length === 1 ? "" : "s"}{" "}{tr("failed")}{job.state === "failed" ? "" : tr(", the others went on")}{running || job.state === "failed" ? "" : ` (${job.errors[0].error})`}</summary>
        <ul className="mono">{job.errors.slice(0, 200).map((e) => <li key={e.field}>{e.error}</li>)}</ul>
        {job.errors.length > 200 && <p className="muted">{trx("and {0} more", count(job.errors.length - 200))}</p>}
      </details>}
      {!!job.items?.length && <JobItems job={job} />}
      {job.error && <div className="banner error">{job.error}</div>}
    </div>
  );
}

const ITEM_STATE: Record<JobItem["state"], () => string> = {
  reading: () => tr("reading…"), writing: () => tr("writing…"), done: () => tr("done"), skipped: () => tr("no data"),
  failed: () => tr("failed"), stopped: () => tr("stopped"),
};

/** Each parameter of a job (the last ones when there are many): its state, its rows, the time to read and to write. */
function JobItems({ job }: { job: Job }) {
  const items = job.items || [];
  const shown = job.itemsShown || items.length;
  const secs = (s: number | null) => (s == null ? "" : s < 10 ? `${s.toFixed(1)} s` : duration(s));
  return (
    <details className="small job-items" open={job.state === "running" && items.length <= 20}>
      <summary className="muted">{tr("Read and write of each parameter")}{shown > items.length && tr(" (the last {0} of {1})", count(items.length), count(shown))}</summary>
      <table className="job-items-table">
        <thead><tr><th>{tr("Parameter")}</th><th>{tr("State")}</th><th>{tr("Rows")}</th><th>{tr("Read")}</th><th>{tr("Write")}</th></tr></thead>
        <tbody>{items.slice().reverse().map((x) => (
          <tr key={x.field} className={classes(`item-${x.state}`)}>
            <td className="mono">{x.field}</td>
            <td>{ITEM_STATE[x.state]?.() ?? x.state}{(x.state === "reading" || x.state === "writing") && (job.step != null
              ? <> <progress className="item-progress" value={Math.round(100 * job.step)} max={100} /> {Math.round(100 * job.step)} %</>
              : <> <progress className="item-progress" /></>)}</td>
            <td>{x.rows == null ? "" : count(x.rows)}</td><td>{secs(x.read)}</td><td>{secs(x.write)}</td>
          </tr>))}
        </tbody>
      </table>
    </details>
  );
}

const when = (sec: number | null) => (sec == null ? "" : Math.abs(sec) > 1e8 ? new Date(sec * 1000).toISOString().replace("T", " ").replace("Z", "") : `${sec.toFixed(3)} s`);
const num = (x: number | null, digits = 6) => (x == null ? "" : Number.isInteger(x) ? String(x) : x.toPrecision(digits));
const span = (s: number | null) => (s == null ? "" : s < 1e-3 ? `${(s * 1e6).toPrecision(3)} µs` : s < 1 ? tr("{0} ms", (s * 1e3).toPrecision(3)) : s < 120 ? `${s.toPrecision(3)} s` : s < 7200 ? tr("{0} min", (s / 60).toPrecision(3)) : `${(s / 3600).toPrecision(3)} h`);
const STAT_COLUMNS: [keyof Stat, string, (s: Stat) => string][] = [
  ["rows", tr("Rows"), (s) => count(s.rows)], ["missing", tr("Missing"), (s) => (s.missing ? count(s.missing) : "")],
  ["first", tr("First (UTC)"), (s) => when(s.first)], ["last", tr("Last (UTC)"), (s) => when(s.last)],
  ["rate", tr("Rate"), (s) => (s.rate == null ? "" : tr("{0} Hz", num(s.rate, 4)))], ["gaps", tr("Gaps"), (s) => (s.gaps ? count(s.gaps) : "")],
  ["largestGap", tr("Largest gap"), (s) => span(s.largestGap)], ["min", tr("Min"), (s) => num(s.min)], ["max", tr("Max"), (s) => num(s.max)],
  ["mean", tr("Mean"), (s) => num(s.mean)], ["std", tr("Std"), (s) => num(s.std)],
];

const MAX_STATS_SHOWN = 2000;

function StatsTable({ stats }: { stats: Stat[] }) {
  // the source of each, when several: the field is "<source>::<name>" then
  const several = new Set(stats.map((s) => (s.field.includes("::") ? s.field.slice(0, s.field.indexOf("::")) : ""))).size > 1;
  return (
    <>
    <table className="inspect-table small">
      <thead><tr><th>{tr("Parameter")}</th>{STAT_COLUMNS.map(([k, label]) => <th key={k}>{label}</th>)}</tr></thead>
      <tbody>{stats.slice(0, MAX_STATS_SHOWN).map((s) => (
        <tr key={s.field + s.column} className={classes(s.gaps > 0 && "has-gaps")}>
          <td className="mono cut-start" title={`${s.field} (${s.dtype})`}><bdi>{several && s.field.includes("::") ? `${s.field.slice(0, s.field.indexOf("::"))}::${s.column}` : s.column}</bdi></td>
          {STAT_COLUMNS.map(([k, , f]) => <td key={k} className="mono">{f(s)}</td>)}</tr>))}
      </tbody>
    </table>
    {stats.length > MAX_STATS_SHOWN && <p className="muted small">{trx("The first {0} rows of {1}: Copy as CSV has them all.", count(MAX_STATS_SHOWN), count(stats.length))}</p>}
    </>
  );
}

function copyStats(stats: Stat[]) {
  const keys: (keyof Stat)[] = ["field", "column", "dtype", "rows", "missing", "first", "last", "period", "rate", "gaps", "largestGap", "min", "max", "mean", "std"];
  const csv = [keys.join(","), ...stats.map((s) => keys.map((k) => { const v = s[k]; return typeof v === "string" && /[,"]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v ?? ""; }).join(","))].join("\n");
  navigator.clipboard.writeText(csv).then(() => notify(tr("{0} rows copied", stats.length)), () => notify(tr("cannot copy to the clipboard"), "error"));
}

/** The fields of a database destination, with List buttons for its databases and tables (listed by the data loader
 * of the same database: route /extract/database/list, kind destinations), the calls made shown below. */
function DestinationFields({ dest, values, onChange, disabled }: {
  dest: Declared; values: Record<string, string>; onChange: (k: string, v: string) => void; disabled?: boolean;
}) {
  const [lists, setLists] = useState<{ databases: string[]; tables: string[] }>({ databases: [], tables: [] });
  const [listing, setListing] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const dbLog = useDbLog("extract");
  useEffect(() => { setLists({ databases: [], tables: [] }); setError(null); dbLog.reset(); }, [dest.name]);
  const dbField = dest.fields.find((f) => f.list === "databases");
  const database = dbField ? (dbField.fixed ? dbField.value ?? "" : values[dbField.key] ?? "").trim() : "";
  const change = (k: string, v: string) => {
    onChange(k, v);
    if (dbField && k === dbField.key) setLists((l) => ({ ...l, tables: [] }));       // the tables are those of the database
  };
  const load = async (what: "databases" | "tables") => {
    setListing(what); setError(null);
    try {
      const r = await dbLog.track((trace) => post<{ items: string[] }>("extract/database/list", { source: dest.name, kind: "destinations", ...values, what, trace }));
      setLists((l) => ({ ...l, [what]: r.items }));
    }
    catch (e: any) { setError(e.message); }
    finally { setListing(null); }
  };
  const withList = (f: DeclField, input: ReactElement) => {
    const what = f.list;
    if (!what) return input;
    const locked = what === "tables" && !!dbField && !database;
    return <>
      <span style={{ display: "flex", gap: 6 }}>{input}
        <button type="button" className="small" disabled={disabled || listing !== null || locked} onClick={() => load(what)}
          title={locked ? tr("Pick a database first") : tr("List the {0}s of the server, then type to search", f.label.toLowerCase())}>
          {listing === what ? <span className="spinner" aria-hidden="true" /> : tr("List ({0})", lists[what].length || "?")}</button>
      </span>
      <datalist id={`dest-${what}`}>{lists[what].map((n) => <option key={n} value={n} />)}</datalist>
    </>;
  };
  return <>
    <DeclaredFields entry={dest} values={values} disabled={disabled} onChange={change} extra={withList} lists="dest" />
    {(listing !== null || dbLog.lines.length > 0) && <DbLog lines={dbLog.lines} busy={listing !== null} status={dbLog.status} />}
    {error && <div className="banner error">{error}</div>}
    {(lists.databases.length > 0 || lists.tables.length > 0) && <p className="muted small">{tr("A name not listed is created when written.")}</p>}
  </>;
}

/** A database source declared in testsuit.toml (route /extract/sources), its blank fields filled here, written to a
 * temporary file its data loader reads (route /extract/database). */
export function DatabaseDialog({ onAdd, onClose, edit }: { onAdd: (path: string, label: string, was?: string) => void; onClose: () => void; edit?: string | null }) {
  const [sources, setSources] = useState<Declared[] | null>(null);
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // lists of the server (databases, tables) behind a field: type to search (the browser filters the list)
  const [lists, setLists] = useState<{ databases: string[]; tables: string[] }>({ databases: [], tables: [] });
  const [listing, setListing] = useState<string | null>(null);
  useEffect(() => {
    get<{ sources: Declared[]; error: string | null }>("extract/sources")
      .then((r) => {
        setSources(r.sources); setError(r.error);
        const was = edit ? dbEntries.get(edit) : undefined;        // changing an input: its datasource and fields come back
        const first = (was && r.sources.find((x) => x.name === was.source && !x.error)) || r.sources.find((x) => !x.error);
        if (first) { pick(first.name, r.sources); if (was && first.name === was.source) setValues((v) => ({ ...v, ...was.values })); }
      })
      .catch((e) => setError(e.message));
  }, []);
  const spec = sources?.find((t) => t.name === name);
  const pick = (n: string, all = sources || []) => {
    setName(n); setValues(blanksOf(all.find((x) => x.name === n))); setLists({ databases: [], tables: [] }); setError(null); dbLog.reset();
  };
  // the database and the table fields, and what they hold (a value fixed in testsuit.toml, or typed or picked here)
  const dbField = spec?.fields.find((f) => f.list === "databases");
  const tableField = spec?.fields.find((f) => f.list === "tables");
  const valueOf = (f?: DeclField) => (f ? (f.fixed ? f.value ?? "" : values[f.key] ?? "").trim() : "");
  const database = valueOf(dbField), table = valueOf(tableField);
  // a valid database: fixed, or named and, once the server listed them, one of them
  const dbValid = !dbField || (!!database && (dbField.fixed || !lists.databases.length || lists.databases.includes(database)));
  const ready = !!spec && !spec.error && spec.needs.every((k) => (values[k] || "").trim() || spec.fields.find((f) => f.key === k)?.fixed) && dbValid;
  const change = (k: string, v: string) => {
    setValues((x) => ({ ...x, [k]: v, ...(dbField && k === dbField.key && v !== x[k] && tableField && !tableField.fixed ? { [tableField.key]: "" } : {}) }));
    if (dbField && k === dbField.key) { setLists((l) => ({ ...l, tables: [] })); dbLog.reset(); }     // the tables are those of the database
  };
  const add = async () => {
    setBusy(true); setError(null);
    try {
      const r = await post<{ path: string }>("extract/database", { source: name, ...values });
      if (database) choose(name, "databases", database);
      if (table) choose(name, "tables", table);
      const typed = Object.fromEntries(Object.entries(values).filter(([k]) => !spec?.fields.find((f) => f.key === k)?.secret));
      dbEntries.set(r.path, { source: name, values: typed });
      onAdd(r.path, `${spec?.label || name} - ${database || "*"} - ${table || "*"}`, edit || undefined); onClose();
    }
    catch (e: any) { setError(e.message); }
    finally { setBusy(false); }
  };
  const dbLog = useDbLog("extract");
  const load = async (what: "databases" | "tables") => {
    setListing(what); setError(null);
    try {
      const r = await dbLog.track((trace) => post<{ items: string[] }>("extract/database/list", { source: name, ...values, what, trace }));
      setLists((l) => ({ ...l, [what]: r.items }));
      // one element: it is the one; several: the one chosen last for this datasource, unless one is picked already
      const field = what === "databases" ? dbField : tableField;
      if (field && !field.fixed && !r.items.includes((values[field.key] ?? "").trim())) {
        const last = lastChosen(name, what);
        const pickIt = r.items.length === 1 ? r.items[0] : last && r.items.includes(last) ? last : null;
        if (pickIt !== null) change(field.key, pickIt);
      }
    }
    catch (e: any) { setError(e.message); }
    finally { setListing(null); }
  };
  const withList = (f: DeclField, input: ReactElement) => {
    const what = f.list;
    if (!what) return input;
    const locked = what === "tables" && !dbValid;     // the tables are those of a database: pick it first
    return <>
      <span style={{ display: "flex", gap: 6 }}>{locked ? cloneElement(input as ReactElement<any>, { disabled: true }) : input}
        <button type="button" className="small" disabled={listing !== null || locked} onClick={() => load(what)}
          title={locked ? tr("Pick a database first") : tr("List the {0}s of the server, then type to search", f.label.toLowerCase())}>
          {listing === what ? <span className="spinner" aria-hidden="true" /> : tr("List ({0})", lists[what].length || "?")}</button>
      </span>
      <datalist id={`extract-${what}`}>{lists[what].map((n) => <option key={n} value={n} />)}</datalist>
      {f.regex && <span className="muted small">{tableRules(spec?.type || "")}</span>}
    </>;
  };
  return (
    <Dialog title={edit ? tr("Change the database") : tr("Database")} onClose={onClose} footer={<>
      <span style={{ flex: 1 }} />
      <button className="primary" disabled={busy || !ready} onClick={add} {...needs("editor")}>{edit ? tr("Change") : tr("Add")}</button>
    </>}>
      {sources && !sources.length && <p className="muted small">{trx("No database source is declared. {0}", CONFIG_HINT)}</p>}
      {!!sources?.length && <label className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }}>{tr("Source")}
        <select value={name} onChange={(e) => pick(e.target.value)}>
          {sources.map((t) => <option key={t.name} value={t.name} disabled={!!t.error}>{t.label} ({t.typeLabel})</option>)}</select></label>}
      {spec && (spec.error ? <div className="banner error">{spec.error}</div>
        : <DeclaredFields entry={spec} values={values} onChange={change} extra={withList} />)}
      {!!sources?.length && <p className="muted small">{tr("Written to a temporary file (readable by you only) that the data loader reads, removed when the server stops.")}</p>}
      <DbLog lines={dbLog.lines} busy={listing !== null} status={dbLog.status} />
      {error && <div className="banner error">{error}</div>}
    </Dialog>
  );
}
