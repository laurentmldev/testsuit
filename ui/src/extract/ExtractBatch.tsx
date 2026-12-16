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

// The Extract tool with its two subtabs: Manually (the form, ExtractPage) and From file: several job files (what Save
// JSON writes, what tsdata extract -c FILE runs) extracted at once, those reading or writing the same database one
// after the other, the others side by side ([tools] max_jobs at once). An overall bar (each file counts the same),
// then a bar per file (its parameters, and the one being read), folded open to the progress of its extraction
// (routes /extract/batch, testsuit.exploit.editor.extract_batch).
import { useEffect, useRef, useState } from "react";
import { needs } from "../auth";
import { get, post } from "../api";
import { PathPicker, type Info } from "../exploit/ExploitPage";
import { classes, notify } from "../util";
import { duration, ExtractPage, JobProgress, type Job } from "./ExtractPage";
import { tr, trx } from "../i18n";

const TAB_STORE = "testsuit.extract.tab";

/** The Extract tool: its Manually and From file subtabs (the one picked last is remembered in this browser). Both
 * stay mounted: the form keeps what was typed while the other tab is open. */
export function ExtractTool() {
  const [tab, setTab] = useState<"manual" | "file">(() => { try { return localStorage.getItem(TAB_STORE) === "file" ? "file" : "manual"; } catch { return "manual"; } });
  const pick = (t: "manual" | "file") => { setTab(t); try { localStorage.setItem(TAB_STORE, t); } catch { /* no storage */ } };
  return (
    <div className="extract-tool">
      <div className="tabs extract-tabs">
        <button className={classes(tab === "manual" && "selected")} onClick={() => pick("manual")} title={tr("Pick the inputs and parameters, and the output, in the form")}>{tr("Manually")}</button>
        <button className={classes(tab === "file" && "selected")} onClick={() => pick("file")} title={tr("Run job files saved with Save JSON, several at once")}>{tr("From file")}</button>
      </div>
      <div className={classes("extract-tab", tab !== "manual" && "hidden")}><ExtractPage key="extract" mode="extract" /></div>
      <div className={classes("extract-tab", tab !== "file" && "hidden")}><ExtractFromFile /></div>
    </div>
  );
}

/** A job file picked: a file of the machine of the server ({path}) or one sent by this browser ({name, text}). */
interface Picked { key: string; name: string; path?: string; text?: string }
/** What a job file holds (route /extract/batch/read). */
interface Summary { name: string; path: string; inputs: string[]; params: number; patterns?: number; derived: number; steps: number; output: string; databases: string[]; error: string | null; sameAs?: string | null; note?: string | null; existsAsked?: boolean }
interface BatchFile { name: string; path: string; group: number; state: "waiting" | "opening" | "running" | "done" | "failed" | "stopped"; output: string; error: string | null; note?: string | null; job: (Job & { errorCount?: number; skippedCount?: number }) | null }
interface Batch { id: string; state: "running" | "done" | "stopped"; total: number; done: number; failed: number; elapsed: number; stopping?: boolean; files: BatchFile[] }

const ENDED = new Set(["done", "failed", "stopped"]);

/** How far a file is, 0 to 1: its parameters done and the share of the one being read (the merge of a CSV file at
 * the end); a file that ended counts whole. */
function fileRatio(f: BatchFile): number {
  if (ENDED.has(f.state)) return 1;
  const j = f.job;
  if (!j || f.state !== "running") return 0;
  if (j.merged != null) return 0.9 + 0.1 * j.merged;
  return Math.min(1, (j.done + (j.step ?? 0)) / Math.max(1, j.total)) * (j.format === "csv" ? 0.9 : 1);
}

const STATE_LABEL: Record<BatchFile["state"], () => string> = {
  waiting: () => tr("waiting"), opening: () => tr("opening its inputs…"), running: () => tr("running"),
  done: () => tr("done"), failed: () => tr("failed"), stopped: () => tr("stopped"),
};

function ExtractFromFile() {
  const [info, setInfo] = useState<Info | null>(null);
  const [files, setFiles] = useState<Picked[]>([]);
  const [read, setRead] = useState<Record<string, Summary>>({});
  // the job files writing the same file: added to it one after the other, or renamed (none: refused)
  const [sameFile, setSameFile] = useState<"" | "append" | "rename">("");
  // the outputs there already (their job file saying neither overwrite nor append): replaced or added to (none: refused)
  const [existing, setExisting] = useState<"" | "replace" | "append">("");
  const [picker, setPicker] = useState(false);
  const [batch, setBatch] = useState<Batch | null>(null);
  const [open, setOpen] = useState<Set<number>>(new Set());
  const upload = useRef<HTMLInputElement>(null);
  useEffect(() => { get<Info>("exploit").then(setInfo).catch(() => setInfo(null)); }, []);
  const roots = info?.roots || [];
  const running = batch?.state === "running";

  // what each file holds, read again when the files or the choice for a shared output change (a file that cannot run
  // says why before starting, those writing the same file what becomes of them)
  useEffect(() => {
    if (!files.length) { setRead({}); return; }
    let live = true;
    post<{ files: Summary[] }>("extract/batch/read", { files: files.map(body), sameFile: sameFile || undefined, existing: existing || undefined })
      .then((r) => live && setRead(Object.fromEntries(files.map((f, i) => [f.key, r.files[i]]))))
      .catch((e) => notify(e.message, "error"));
    return () => { live = false; };
  }, [files, sameFile, existing]);
  const shared = files.some((f) => read[f.key]?.sameAs);
  const there = files.some((f) => read[f.key]?.existsAsked);
  const add = (more: Picked[]) => setFiles((fs) => [...fs, ...more.filter((m) => !fs.some((f) => f.key === m.key))]);
  const onUpload = async (list: FileList | null) => {
    const picked = await Promise.all([...(list || [])].map(async (f) => ({ key: `upload:${f.name}:${f.size}:${f.lastModified}`, name: f.name, text: await f.text() })));
    add(picked);
    if (upload.current) upload.current.value = "";
  };
  const ready = files.filter((f) => read[f.key] && !read[f.key].error);

  const start = async () => {
    try { setOpen(new Set()); setBatch(await post<Batch>("extract/batch", { files: files.map(body), sameFile: sameFile || undefined, existing: existing || undefined })); }
    catch (e: any) { notify(e.message, "error"); }
  };
  useEffect(() => {
    if (!running || !batch) return;
    const timer = setInterval(() => get<Batch>(`extract/batch/${batch.id}`).then(setBatch).catch(() => undefined), 700);
    return () => clearInterval(timer);
  }, [running, batch?.id]);
  const stop = () => batch && post<Batch>(`extract/batch/${batch.id}/stop`, {}).then(setBatch).catch((e) => notify(e.message, "error"));

  return (
    <div className="page extract-batch">
      <section className="card plot-section">
        <div className="card-head"><span className="input-title"><strong>{tr("1. Job files")}</strong>
          <span className="muted small">{trx("written by Save JSON (Manually), or by hand: what {0} runs", <code>tsdata extract -c</code>)}</span></span>
          <span className="input-buttons">
            <button className="small" disabled={running} onClick={() => setPicker(true)} title={tr("Pick job files on the machine of the server")}>{tr("Open…")}</button>
            <button className="small" disabled={running} onClick={() => upload.current?.click()} title={tr("Send job files from this computer (their paths should be absolute, as Save JSON writes them)")}>{tr("Upload…")}</button>
            <input ref={upload} type="file" multiple accept=".json,.yml,.yaml,.toml" hidden onChange={(e) => onUpload(e.target.files)} /></span></div>
        {!files.length ? <p className="muted small">{tr("Pick one or several job files. Those reading or writing the same database run one after the other, the others side by side.")}</p>
          : <table className="extract-batch-files small">
            <thead><tr><th>{tr("File")}</th><th>{tr("Inputs")}</th><th>{tr("Parameters")}</th><th>{tr("Output")}</th><th /></tr></thead>
            <tbody>{files.map((f) => { const s = read[f.key]; return (
              <tr key={f.key} className={classes(s?.error && "bad")}>
                <td className="mono" title={f.path || f.name}>{f.name}</td>
                {!s ? <td colSpan={3} className="muted">{tr("reading…")}</td> : s.error ? <td colSpan={3} className="bad-text">{s.error}</td> : <>
                  <td className="mono cut-start" title={s.inputs.join("\n")}><bdi>{s.inputs.join(", ")}</bdi></td>
                  <td>{[s.params ? tr("{0} named", s.params) : "", s.patterns ? (s.patterns === 1 ? tr("1 pattern") : tr("{0} patterns", s.patterns)) : "", s.derived ? tr("{0} derived", s.derived) : "", !s.params && !s.patterns && !s.derived ? tr("all") : ""].filter(Boolean).join(", ")}{s.steps ? (s.steps === 1 ? tr(" · 1 step") : tr(" · {0} steps", s.steps)) : ""}</td>
                  <td className="mono cut-start" title={s.output}><bdi>{s.output}</bdi>{s.note && <span className="muted extract-batch-note" title={s.note}>{s.note}</span>}</td></>}
                <td><button className="icon small" disabled={running} title={tr("Remove")} onClick={() => setFiles((fs) => fs.filter((x) => x.key !== f.key))}>×</button></td>
              </tr>); })}</tbody>
          </table>}
        {(shared || sameFile) && <div className="extract-same-file small">
          <strong>{tr("Job files writing the same file:")}</strong>
          <label><input type="radio" name="same-file" checked={sameFile === "append"} disabled={running} onChange={() => setSameFile("append")} />{" "}
            {tr("add to it, one after the other")}<span className="muted">{tr(" (HDF5; a parameter's times must come after those already in the file, else it is refused and the file left as it was)")}</span></label>
          <label><input type="radio" name="same-file" checked={sameFile === "rename"} disabled={running} onChange={() => setSameFile("rename")} />{" "}
            {tr("rename the outputs to unique names")}<span className="muted">{tr(" (name_2.h5, name_3.h5…)")}</span></label>
          {!sameFile && <span className="bad-text">{tr("Pick one, or give each job file its own output.")}</span>}
        </div>}
        {(there || existing) && <div className="extract-same-file small">
          <strong>{tr("Output files that exist already:")}</strong>
          <label><input type="radio" name="existing" checked={existing === "replace"} disabled={running} onChange={() => setExisting("replace")} />{" "}
            {tr("replace them")}<span className="muted">{tr(" (each is renamed .old while the new one is written, deleted once it is done, put back if the extraction fails or is stopped)")}</span></label>
          <label><input type="radio" name="existing" checked={existing === "append"} disabled={running} onChange={() => setExisting("append")} />{" "}
            {tr("add to them")}<span className="muted">{tr(" (HDF5; only data after what each parameter holds, the file left as it was otherwise)")}</span></label>
          {!existing && <span className="bad-text">{tr("Pick one, or give those job files other outputs.")}</span>}
        </div>}
        <div className="plot-field-actions">
          <button className="primary" disabled={running || !ready.length || ready.length !== files.length} onClick={start} {...needs("editor")}>
            {trx("Extract from {0} file{1}", files.length || "", files.length === 1 ? "" : "s")}</button>
          {running && <button onClick={stop} disabled={batch?.stopping} title={tr("The files not started do not run; those running stop after their current parameter")}>{batch?.stopping ? tr("Stopping…") : tr("Stop")}</button>}
          {!running && files.length > 0 && <button onClick={() => { setFiles([]); setBatch(null); }}>{tr("Clear")}</button>}
          {ready.length !== files.length && files.every((f) => read[f.key]) && <span className="small bad-text">{tr("Remove the files that cannot run first.")}</span>}
        </div>
      </section>
      {batch && <BatchProgress batch={batch} open={open} toggle={(i) => setOpen((o) => { const n = new Set(o); if (n.has(i)) n.delete(i); else n.add(i); return n; })} />}
      {picker && <PathPicker memory="extract-jobs" title={tr("Pick job files (.json)")} pick="file" roots={roots}
        accept={(e) => e.dir || /\.(json|ya?ml|toml)$/i.test(e.name)}
        onPick={(ps) => add(ps.map((p) => ({ key: `path:${p}`, name: p.split(/[\\/]/).pop() || p, path: p })))} onClose={() => setPicker(false)} />}
    </div>
  );
}

const body = (f: Picked) => (f.text != null ? { name: f.name, text: f.text } : { path: f.path });

/** The progress of a batch: overall (each file counts the same), then one row per file, folded open to the
 * progress of its extraction (its parameters, the errors). */
function BatchProgress({ batch, open, toggle }: { batch: Batch; open: Set<number>; toggle: (i: number) => void }) {
  const running = batch.state === "running";
  const ratio = batch.files.reduce((a, f) => a + fileRatio(f), 0) / Math.max(1, batch.files.length);
  const left = running && ratio > 0.05 && batch.elapsed > 5 ? (batch.elapsed * (1 - ratio)) / ratio : null;
  const groups = new Map<number, number>();
  batch.files.forEach((f) => groups.set(f.group, (groups.get(f.group) || 0) + 1));
  const ok = batch.files.filter((f) => f.state === "done").length;
  return (
    <section className="card plot-section extract-batch-progress">
      <div className="card-head"><strong>{tr("2. Progress")}</strong>
        <span className="muted small">{running ? tr("{0} of {1} files ended", batch.done, batch.total) : batch.state === "stopped" ? tr("Stopped") : tr("Done")}</span></div>
      <progress value={Math.round(100 * ratio)} max={100} style={{ width: "100%" }} />
      <div className="small muted"><strong>{Math.floor(100 * ratio)} %</strong>{" · "}{tr("{0} done", ok)}
        {batch.failed > 0 && <span className="bad-text">{" · "}{tr("{0} with errors", batch.failed)}</span>}
        {` · ${duration(batch.elapsed)}`}{left != null && tr(" · about {0} left", duration(left))}
        {batch.stopping && tr(" · stopping after the current parameters…")}</div>
      <div className="extract-batch-rows">
        {batch.files.map((f, i) => {
          const j = f.job;
          const r = fileRatio(f);
          const shared = (groups.get(f.group) || 0) > 1;
          const bad = f.state === "failed" || !!j?.errorCount;
          return (
            <div key={i} className={classes("extract-batch-file", f.state === "running" && "current", ENDED.has(f.state) && "ended", f.state === "waiting" && "pending")}>
              <div className="extract-batch-row">
                <button className="link extract-batch-fold" onClick={() => toggle(i)} aria-expanded={open.has(i)} title={tr("The progress of its extraction")}>{open.has(i) ? "▾" : "▸"}</button>
                <span className="mono extract-batch-name" title={f.path}>{f.name}</span>
                <div className="extract-batch-bars">
                  <div className="progress" title={`${Math.floor(100 * r)} %`}><div className={classes(bad && "bad")} style={{ width: `${100 * r}%` }} /></div>
                  {f.state === "running" && j?.step != null && <div className="progress extract-batch-step" title={tr("The parameter being read: {0} %", Math.round(100 * j.step))}><div style={{ width: `${100 * j.step}%` }} /></div>}
                </div>
                <span className="small muted extract-batch-count">{j ? tr("{0}/{1} params", j.done, j.total) : ""}</span>
                <span className="small muted extract-batch-doing" title={f.error || j?.phase || ""}>
                  {f.state === "running" && j ? (j.waiting || j.phase) : f.state === "waiting" && f.note ? f.note : f.state === "waiting" && shared ? tr("waiting: a file before it uses the same database or file") : f.error || (ENDED.has(f.state) ? f.output : STATE_LABEL[f.state]())}</span>
                <span className={classes("badge", f.state === "done" && !bad && "ok", bad && "bad")}>{j?.errorCount && f.state === "done" ? tr("{0} errors", j.errorCount) : STATE_LABEL[f.state]()}</span>
              </div>
              {open.has(i) && <div className="extract-batch-detail">
                {j ? <JobProgress job={j} verb="written to" dated={false}>{ENDED.has(f.state) && <> <code>{f.output}</code></>}</JobProgress>
                  : f.error ? <div className="banner error small">{f.error}</div> : <p className="muted small">{STATE_LABEL[f.state]()}</p>}
              </div>}
            </div>);
        })}
      </div>
    </section>
  );
}
