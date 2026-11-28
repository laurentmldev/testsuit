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

// The Extract page of the exploit mode (#/extract) and of the sequencer (#/exploit/extract): pick data files, folders or
// databases, tick the parameters to keep (quick search, "select all" on what the search shows), and write them to an
// HDF5 or CSV file, or into a database (the Data2Db implementations of data2db), with the modifiers of data2db (date
// unit and offset, min/max date, vertical offset, timezone, renaming) (routes /extract, testsuit.exploit.editor.extract),
// with a progress bar and Stop. The data are listed by the Plot routes (/plot/sources).
import { useEffect, useMemo, useState } from "react";
import { get, post, url } from "../api";
import { PathList, PathPicker, type Info, type Root } from "../exploit/ExploitPage";
import { Dialog } from "../fields";
import { classes, notify } from "../util";

interface Sources { sources: { label: string; path: string }[]; fields: string[]; total: number; truncated: boolean }
interface Job { id: string; state: "running" | "done" | "failed" | "stopped"; phase: string; done: number; total: number; format?: string; output: string; size: number | null; skipped?: string[]; error: string | null }
/** An output of the extraction (route /extract/outputs): a file format, or a database of data2db with its fields. */
interface OutField { key: string; label: string; hint?: string; default?: string; secret?: boolean; pattern?: string }
interface OutFormat { type: string; label: string; kind: "file" | "database"; fields?: OutField[]; needs?: string[] }
interface Modifier { key: string; label: string; hint?: string; options?: string[]; default?: string }
const SUFFIX: Record<string, string> = { hdf5: ".h5", csv: ".csv" };
const withSuffix = (path: string, fmt: string) => (SUFFIX[fmt] ? path.replace(/\.(h5|hdf5|csv)$/i, "") + SUFFIX[fmt] : path);

const MAX_LISTED = 500;
const paramOf = (f: string) => (f.includes("::") ? f.slice(f.indexOf("::") + 2) : f);
const count = (n: number) => n.toLocaleString("en-US");
const bytes = (n: number) => (n < 1024 ? `${n} B` : n < 1 << 20 ? `${(n / 1024).toFixed(1)} KB` : n < 1 << 30 ? `${(n / (1 << 20)).toFixed(1)} MB` : `${(n / (1 << 30)).toFixed(2)} GB`);

function matcher(filter: string): (field: string) => boolean {
  const f = filter.trim();
  if (!f) return () => true;
  try { const r = new RegExp(f, "i"); return (x) => r.test(x); } catch { /* words */ }
  const low = f.toLowerCase();
  return (x) => x.toLowerCase().includes(low);
}

export function ExtractPage() {
  const [info, setInfo] = useState<Info | null>(null);
  const [sources, setSources] = useState<string[]>([]);
  const [found, setFound] = useState<Sources | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [opening, setOpening] = useState(false);
  const [picker, setPicker] = useState(false);
  const [filter, setFilter] = useState("");
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [output, setOutput] = useState("");
  const [overwrite, setOverwrite] = useState(false);
  const [job, setJob] = useState<Job | null>(null);
  const [database, setDatabase] = useState(false);
  const [folder, setFolder] = useState<string | null>(null);      // set: the server decides where files are written (tsqd)
  const [outputs, setOutputs] = useState<{ formats: OutFormat[]; modifiers: Modifier[] }>({ formats: [], modifiers: [] });
  const [format, setFormat] = useState("hdf5");
  const [db, setDb] = useState<Record<string, string>>({});
  const [mods, setMods] = useState<Record<string, string>>({});
  const roots: Root[] = info?.roots || [];

  useEffect(() => { get<Info>("exploit").then(setInfo).catch(() => setInfo(null)); }, []);
  useEffect(() => { get<{ folder: string | null }>("extract/info").then((i) => setFolder(i.folder)).catch(() => undefined); }, []);
  useEffect(() => { get<{ formats: OutFormat[]; modifiers: Modifier[] }>("extract/outputs").then(setOutputs).catch(() => undefined); }, []);
  const out = outputs.formats.find((f) => f.type === format);
  const isFile = !out || out.kind === "file";
  const pickFormat = (type: string) => {
    const f = outputs.formats.find((x) => x.type === type);
    setFormat(type);
    if (f?.kind === "file") setOutput((o) => withSuffix(o, type));
    else setDb(Object.fromEntries((f?.fields || []).map((x) => [x.key, x.default ?? ""])));
  };
  const dbReady = !out || out.kind === "file" || (out.needs || []).every((k) => (db[k] || "").trim());
  const modsGiven = Object.values(mods).filter((v) => v.trim()).length;
  useEffect(() => {
    setFound(null); setError(null); setTicked(new Set());
    if (!sources.length) return;
    setOpening(true);
    post<Sources>("plot/sources", { paths: sources }).then(setFound).catch((e) => setError(e.message)).finally(() => setOpening(false));
    if (!output) setOutput(folder ? sources[0].split(/[\\/]/).filter(Boolean).pop()!.replace(/\.[^.]*$/, "") + "_params" + (SUFFIX[format] || ".h5") : sources[0].replace(/[\\/]+$/, "").replace(/\.[^./\\]*$/, "") + "_params" + (SUFFIX[format] || ".h5"));
  }, [sources]);

  const match = useMemo(() => matcher(filter), [filter]);
  const matching = useMemo(() => (found?.fields || []).filter(match), [found, match]);
  const toggle = (f: string) => setTicked((t) => { const n = new Set(t); if (n.has(f)) n.delete(f); else n.add(f); return n; });
  const tickAll = (on: boolean) => setTicked((t) => { const n = new Set(t); matching.forEach((f) => (on ? n.add(f) : n.delete(f))); return n; });
  const allTicked = matching.length > 0 && matching.every((f) => ticked.has(f));

  const running = job?.state === "running";
  const start = async () => {
    try { setJob(await post<Job>("extract/start", { paths: sources, fields: [...ticked], format, output, overwrite, db, modifiers: mods })); }
    catch (e: any) { notify(e.message, "error"); }
  };
  useEffect(() => {
    if (!running || !job) return;
    const timer = setInterval(() => get<Job>(`extract/${job.id}`).then(setJob).catch(() => undefined), 500);
    return () => clearInterval(timer);
  }, [running, job?.id]);
  const percent = job ? Math.round((100 * job.done) / Math.max(1, job.total)) : 0;
  const stop = () => job && post<Job>(`extract/${job.id}/stop`, {}).then(setJob).catch((e) => notify(e.message, "error"));
  const downloadable = job?.state === "done" && (job.format || "hdf5") in SUFFIX;

  return (
    <div className="plot-page">
      <aside className="plot-side">
        <section className="card plot-section">
          <div className="card-head"><strong>1. Input</strong><span className="muted small">files or folders, any format</span>
            <span style={{ flex: 1 }} /><button className="small" disabled={running} onClick={() => setPicker(true)}>File…</button>
            <button className="small" disabled={running} onClick={() => setDatabase(true)} title="Read a database: its connection is written to a temporary file the data loaders read">Database…</button></div>
          <PathList paths={sources} roots={roots} onRemove={(p) => setSources((s) => s.filter((x) => x !== p))}
            empty="Pick recordings: TDMS, MDF, CSV, HDF5, DXD… or a folder of them." />
          {opening && <p className="muted small">Opening…</p>}
          {error && <div className="banner error">{error}</div>}
        </section>
        <section className="card plot-section plot-fields">
          <div className="card-head"><strong>2. Parameters</strong>
            <span className="muted small">{found ? `${count(ticked.size)} picked of ${count(found.total)}` : "of the input"}</span></div>
          <input className="mono" value={filter} onChange={(e) => setFilter(e.target.value)} disabled={!found}
            placeholder="search: words or regex" />
          <div className="plot-field-list">
            {!found && <p className="muted small">Pick the input first.</p>}
            {found && !matching.length && <p className="muted small">No parameter matches.</p>}
            {matching.slice(0, MAX_LISTED).map((f) => (
              <label key={f} className={classes("plot-field", ticked.has(f) && "selected")} title={f}>
                <input type="checkbox" checked={ticked.has(f)} disabled={running} onChange={() => toggle(f)} />
                <span className="mono cut-start"><bdi>{found!.sources.length > 1 ? f : paramOf(f)}</bdi></span>
              </label>
            ))}
            {matching.length > MAX_LISTED && <p className="muted small">{count(matching.length - MAX_LISTED)} more: refine the search.</p>}
          </div>
          <div className="plot-field-actions">
            <button className="small" disabled={!matching.length || running} onClick={() => tickAll(!allTicked)}
              title="Tick (or untick) every parameter the search shows, the ones listed and beyond">{allTicked ? "Untick" : "Select all"} {count(matching.length)}</button>
            {ticked.size > 0 && <button className="small" disabled={running} onClick={() => setTicked(new Set())}>Clear</button>}
          </div>
        </section>
      </aside>
      <section className="plot-main">
        <div className="card plot-section">
          <div className="card-head"><strong>3. Output</strong>
            <span className="muted small">{isFile ? "a new file" : "written into the database (created when missing)"}</span></div>
          <label className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }}>Format
            <select value={format} disabled={running} onChange={(e) => pickFormat(e.target.value)}>
              <optgroup label="File">{outputs.formats.filter((f) => f.kind === "file").map((f) => <option key={f.type} value={f.type}>{f.label}</option>)}</optgroup>
              <optgroup label="Database">{outputs.formats.filter((f) => f.kind === "database").map((f) => <option key={f.type} value={f.type}>{f.label}</option>)}</optgroup>
            </select></label>
          {isFile ? <>
            <label className="small muted">{folder ? `Output file name (kept on the server in ${folder}; download it once done)` : "Output file"}</label>
            <input className="mono" value={output} onChange={(e) => setOutput(e.target.value)} disabled={running} placeholder={`/path/to/params${SUFFIX[format] || ""}`} />
            <label className="small"><input type="checkbox" checked={overwrite} disabled={running} onChange={(e) => setOverwrite(e.target.checked)} /> Overwrite if it exists</label>
            {format === "csv" && <p className="muted small">One file: a Timestamps column (seconds since 1970), then a column per parameter, merged in time.</p>}
          </> : <div className="extract-grid">
            {(out?.fields || []).map((f) => (
              <label key={f.key} className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }}>
                <span>{f.label}{out?.needs?.includes(f.key) ? " *" : ""}</span>
                <input className="mono" type={f.secret ? "password" : "text"} value={db[f.key] ?? ""} disabled={running} autoComplete="off"
                  placeholder={f.hint || ""} onChange={(e) => setDb((d) => ({ ...d, [f.key]: e.target.value }))} />
              </label>))}
            {folder && <p className="muted small" style={{ gridColumn: "1 / -1" }}>The token or password is given as it is, kept in memory for this extraction only.</p>}
          </div>}
          <details className="extract-modifiers" open={modsGiven > 0 || undefined}>
            <summary className="small"><strong>Modifiers</strong> <span className="muted">{modsGiven ? `${modsGiven} set` : "dates, offsets, renaming (data2db)"}</span></summary>
            <div className="extract-grid">
              {outputs.modifiers.map((m) => (
                <label key={m.key} className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }} title={m.hint}>{m.label}
                  {m.options ? <select value={mods[m.key] || ""} disabled={running} onChange={(e) => setMods((x) => ({ ...x, [m.key]: e.target.value }))}>
                    <option value="">{m.default ? `${m.default} (default)` : "none"}</option>
                    {m.options.filter((o) => o !== m.default).map((o) => <option key={o} value={o}>{o}</option>)}</select>
                    : <input className="mono" value={mods[m.key] || ""} disabled={running} placeholder={m.hint || ""}
                      onChange={(e) => setMods((x) => ({ ...x, [m.key]: e.target.value }))} />}
                </label>))}
            </div>
            <p className="muted small">Min and max date go into the query of a database input (InfluxDB, ClickHouse); <code>autoz</code> zeroes each parameter on the mean of its first seconds within them.</p>
          </details>
          <div className="plot-field-actions">
            <button className="primary" disabled={running || !ticked.size || (isFile && !output.trim()) || !dbReady} onClick={start}>Extract {ticked.size || ""} parameter{ticked.size === 1 ? "" : "s"}</button>
            {running && <button onClick={stop} title="Stops after the parameter being written (a database: after its current chunk)">Stop</button>}
          </div>
          {job && (
            <div style={{ marginTop: 10 }}>
              <progress value={percent} max={100} style={{ width: "100%" }} />
              <div className="small muted">{job.state === "running" ? `${percent}% · ${job.phase}` : job.state === "done" ? `Done: ${count(job.done)} parameters written to` : job.state === "stopped" ? `Stopped: ${count(job.done)} parameters written to` : "Failed"}
                {(job.state === "done" || job.state === "stopped") && <> <code>{job.output}</code>{job.size != null && <> ({bytes(job.size)})</>}</>}
                {downloadable && <> · <a href={url(`extract/${job.id}/download`)} download>Download</a></>}</div>
              {!!job.skipped?.length && <div className="small muted">No data{modsGiven ? " within the dates" : ""}, left out: <span className="mono">{job.skipped.join(", ")}</span></div>}
              {job.error && <div className="banner error">{job.error}</div>}
            </div>
          )}
        </div>
      </section>
      {database && <DatabaseDialog onClose={() => setDatabase(false)}
        onAdd={(p) => setSources((s) => (s.includes(p) ? s : [...s, p]))} />}
      {picker && <PathPicker title="Pick the input (files or folders)" pick="any" roots={roots}
        start={roots.find((r) => r.kind === "data")?.path || null}
        onPick={(p) => setSources((s) => [...s, ...p.filter((x) => !s.includes(x))])} onClose={() => setPicker(false)} />}
    </div>
  );
}

/** A type of database of the Database dialog (route /extract/database/types): its fields and those each action needs. */
interface DbField { key: string; label: string; hint?: string; default?: string; secret?: boolean; list?: "databases" | "tables"; regex?: boolean }
interface DbType { type: string; label: string; fields: DbField[]; add: string[]; databases: string[]; tables: string[] }

const formOf = (t: DbType): Record<string, string> =>
  Object.fromEntries([["type", t.type], ...t.fields.map((f) => [f.key, f.default ?? ""])]);

/** The access to a database, written to a temporary file its data loader reads (route /extract/database). */
function DatabaseDialog({ onAdd, onClose }: { onAdd: (path: string) => void; onClose: () => void }) {
  const [types, setTypes] = useState<DbType[]>([]);
  const [form, setForm] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // lists of the server (databases, tables) behind a field: type to search (the browser filters the list)
  const [lists, setLists] = useState<{ databases: string[]; tables: string[] }>({ databases: [], tables: [] });
  const [listing, setListing] = useState<string | null>(null);
  useEffect(() => {
    get<{ types: DbType[] }>("extract/database/types")
      .then((r) => { setTypes(r.types); if (r.types.length) setForm(formOf(r.types[0])); })
      .catch((e) => setError(e.message));
  }, []);
  const spec = types.find((t) => t.type === form.type);
  const set = (k: string, v: string) => setForm((f) => ({ ...f, [k]: v }));
  const pickType = (type: string) => {
    const t = types.find((x) => x.type === type);
    if (t) { setForm(formOf(t)); setLists({ databases: [], tables: [] }); setError(null); }
  };
  const ready = (needs: string[] | undefined) => !!spec && (needs || []).every((k) => (form[k] || "").trim());
  const add = async () => {
    setBusy(true); setError(null);
    try { onAdd((await post<{ path: string }>("extract/database", form)).path); onClose(); }
    catch (e: any) { setError(e.message); }
    finally { setBusy(false); }
  };
  const load = async (what: "databases" | "tables") => {
    setListing(what); setError(null);
    try { const r = await post<{ items: string[] }>("extract/database/list", { ...form, what }); setLists((l) => ({ ...l, [what]: r.items })); }
    catch (e: any) { setError(e.message); }
    finally { setListing(null); }
  };
  const field = (f: DbField) => {
    const input = <input className="mono" style={{ flex: 1 }} type={f.secret ? "password" : "text"} list={f.list ? `extract-${f.list}` : undefined}
      value={form[f.key] ?? ""} placeholder={f.hint || ""} autoComplete="off" onChange={(e) => set(f.key, e.target.value)} />;
    const what = f.list;
    return (
      <label key={f.key} className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }}>{f.label}
        {what ? <>
          <span style={{ display: "flex", gap: 6 }}>{input}
            <button type="button" className="small" disabled={listing !== null || !ready(spec?.[what])} onClick={() => load(what)}
              title={`List the ${f.label.toLowerCase()}s of the server, then type to search (needs: ${(spec?.[what] || []).map((k) => spec?.fields.find((x) => x.key === k)?.label || k).join(", ")})`}>
              {listing === what ? "…" : `List (${lists[what].length || "?"})`}</button>
          </span>
          <datalist id={`extract-${what}`}>{lists[what].map((n) => <option key={n} value={n} />)}</datalist>
        </> : input}
      </label>
    );
  };
  return (
    <Dialog title="Database" onClose={onClose} footer={<>
      <span style={{ flex: 1 }} />
      <button className="primary" disabled={busy || !ready(spec?.add)} onClick={add}>Add</button>
    </>}>
      <label className="small" style={{ display: "flex", flexDirection: "column", gap: 2 }}>Type
        <select value={form.type || ""} onChange={(e) => pickType(e.target.value)}>
          {types.map((t) => <option key={t.type} value={t.type}>{t.label}</option>)}</select></label>
      {spec?.fields.map(field)}
      <p className="muted small">Written to a temporary file (readable by you only) that the data loader reads, removed when the server stops.</p>
      {error && <div className="banner error">{error}</div>}
    </Dialog>
  );
}
