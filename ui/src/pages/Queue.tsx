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

// Queue and running datapacks (sequencer README, section 13.1): post a datapack, change priorities,
// see what each queued run waits for, cancel or kill.
import { can, needs } from "../auth";
import { useState } from "react";
import { post, send, useResource } from "../api";
import { Dialog, Field } from "../fields";
import { ago, attempt, Badge, classes, Elapsed, navigate } from "../util";
import { tr, trx } from "../i18n";
import { ManualFlag } from "./Manual";
import { PausedFlag } from "./Operator";

export const ACTIVE = ["reserved", "selftest", "running", "cleaning"];

/** What a run's state badge says: "waiting for lab resources" in place of its state while the run (or its next
 *  phase, the run then still "running" with no step running) waits for what it needs in the lab. */
export const WAITING_RESOURCES = "waiting for lab resources";
export function runState(run: any): string {
  if (!run) return "";
  if (run.state === "waiting_resources" || (ACTIVE.includes(run.state) && (run.wait || run.waiting_for))) return WAITING_RESOURCES;
  return run.state;
}

/** A run's state badge: the reasons it waits as its tooltip. */
export function RunStateBadge({ run }: { run: any }) {
  const state = runState(run);
  const why = run?.wait?.reasons?.length ? run.wait.reasons.join("\n") : run?.waiting_for || "";
  return <Badge value={state} title={state === WAITING_RESOURCES ? tr("{0} waits for:\n{1}", run.state === "waiting_resources" ? "The run" : `Phase ${run.wait?.phase || run.phase || ""}`.trim(), why) : undefined} />;
}

/** A run waits for a person: paused at a breakpoint (step mode), or a manual operation to do. Its card in the
 *  Queue and its row in All runs then blink, until the operator acts on its Run page. */
export function awaitsUser(run: any): boolean {
  return !!(run?.paused?.length || run?.awaiting_manual?.length);
}

export function PriorityInput({ run, onDone }: { run: any; onDone?: () => void }) {
  const [value, setValue] = useState<string>(String(run.priority));
  const save = async () => {
    const n = Number(value);
    if (n === run.priority || Number.isNaN(n)) return;
    await attempt(() => send("PATCH", `runs/${run.id}`, { priority: n }), tr("priority of {0}: {1}", run.id, n));
    onDone?.();
  };
  return (
    <input className="priority" type="number" min={0} max={100} value={value} title={tr("0 to 100: higher runs first. Enter to apply.")}
      onChange={(e) => setValue(e.target.value)} onBlur={save} onKeyDown={(e) => e.key === "Enter" && save()} />
  );
}

export async function abort(run: any, mode: "cancel" | "kill") {
  const text = mode === "cancel"
    ? tr("Cancel run {0}? Running steps are stopped (stop command), then the finally steps run and the outputs are collected.", run.id)
    : tr("Kill run {0}? Every process it started is killed at once (kill command); the finally steps still run.", run.id);
  if (!window.confirm(text)) return;
  await attempt(() => post(`runs/${run.id}/${mode}`), tr("{0} requested for {1}", mode, run.id));
}

export async function repost(run: any) {
  if (!window.confirm(tr("Post run {0} again? Its outputs (run folder, results zip) are removed and the datapack goes back to the queue.", run.id))) return;
  await attempt(() => post(`runs/${run.id}/repost`), tr("run {0} back in the queue", run.id));
}

function PostDialog({ onClose }: { onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [baseline, setBaseline] = useState<File | null>(null);
  const [priority, setPriority] = useState("");
  const [result, setResult] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    if (!file) return;
    const form = new FormData();
    form.append("datapack", file);
    if (priority) form.append("priority", priority);
    if (baseline) form.append("baseline", baseline);
    setBusy(true);
    setError(null);
    try {
      setResult(await send("POST", "runs", form));
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog title={tr("Post a datapack")} onClose={onClose} footer={
      result ? <button className="primary" onClick={() => navigate(`runs/${result.id}`)}>{tr("Follow the run")}</button>
        : <button className="primary" disabled={!file || busy || !can("editor")} onClick={submit} {...needs("editor")}>{busy ? tr("Checking…") : tr("Post to the queue")}</button>
    }>
      {!result && (
        <>
          <Field label={tr("Datapack")} help={tr("The zip made by the datapack tool (`datapack <testdef.yml>`), or by **Generate** in the Editor. It is verified (bag checksums), unpacked and checked against the lab before it is queued.")}>
            <input type="file" accept=".zip" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          </Field>
          <Field label={tr("Priority")} help={tr("0 to 100, default from the configuration (`queue.default_priority`). Higher runs first; equal priorities run in submission order. It can be changed while the run waits.")}>
            <input type="number" min={0} max={100} value={priority} placeholder="default" onChange={(e) => setPriority(e.target.value)} />
          </Field>
          <Field label={tr("Expected baseline")} help={tr("Optional: the campaign's expected baseline (YAML). The datapack is checked against it: a mismatch does not refuse the run, it makes it non-conform.")}>
            <input type="file" accept=".yml,.yaml" onChange={(e) => setBaseline(e.target.files?.[0] || null)} />
          </Field>
          {error && <pre className="error-box">{error}</pre>}
        </>
      )}
      {result && (
        <div className="post-result">
          <p>
            {trx("Queued as {0} with priority {1}. {2}", <strong>{result.id}</strong>, result.priority, <Badge value={result.conform ? "conform" : "non-conform"} />)}
          </p>
          {(result.nonconform || []).length > 0 && (
            <ul className="warn-list">{result.nonconform.map((n: string) => <li key={n}>{n}</li>)}</ul>
          )}
          <p className="muted">{result.name}</p>
        </div>
      )}
    </Dialog>
  );
}

export function QueuePage() {
  const runs = useResource<any[]>("runs?limit=200&state=" + ["queued", "waiting_resources", ...ACTIVE].join(","), ["run", "phase", "release", "manual_operation", "pause"]);
  const [posting, setPosting] = useState(false);
  const all = runs.data || [];
  const active = all.filter((r) => ACTIVE.includes(r.state));
  const queued = all.filter((r) => !ACTIVE.includes(r.state)).sort((a, b) => b.priority - a.priority || a.submitted_at.localeCompare(b.submitted_at));
  return (
    <div className="page">
      <div className="page-head">
        <button className="primary" onClick={() => setPosting(true)} {...needs("editor")}>{tr("Post a datapack")}</button>
      </div>
      {runs.error && <div className="error-box">{runs.error}</div>}
      <h3>{trx("Running ({0})", active.length)}</h3>
      {active.length === 0 && <p className="muted">{tr("Nothing is running.")}</p>}
      <div className="cards">
        {active.map((r) => <ActiveCard key={r.id} run={r} />)}
      </div>
      <h3>{trx("Waiting ({0})", queued.length)}</h3>
      {queued.length === 0 ? <p className="muted">{tr("The queue is empty. Post a datapack, or generate one from the Editor.")}</p> : (
        <table className="grid">
          <thead>
            <tr><th>#</th><th>{tr("Run")}</th><th>{tr("Test")}</th><th title={tr("0 to 100, higher first")}>{tr("Priority")}</th><th>{tr("Waiting")}</th><th>{tr("Waits for")}</th><th>{tr("Conform")}</th><th /></tr>
          </thead>
          <tbody>
            {queued.map((r, i) => (
              <tr key={r.id}>
                <td>{i + 1}</td>
                <td><a href={`#/runs/${r.id}`}>{r.id}</a></td>
                <td title={r.name}>{r.testdef}</td>
                <td><PriorityInput run={r} onDone={runs.refresh} /></td>
                <td>{ago(r.submitted_at)}</td>
                <td className="waits">{r.waiting_for || (r.state === "queued" ? tr("its turn") : "")}</td>
                <td><Badge value={r.conform ? "conform" : "non-conform"} title={(r.nonconform || []).join("\n")} /></td>
                <td><button className="small" onClick={() => abort(r, "cancel").then(runs.refresh)} {...needs("editor")}>{tr("Cancel")}</button></td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {posting && <PostDialog onClose={() => {
        setPosting(false);
        runs.refresh();
      }} />}
    </div>
  );
}

function ActiveCard({ run }: { run: any }) {
  const detail = useResource<any>(`runs/${run.id}`, ["step", "phase", "run", "manual_operation", "pause"], (d) => d.run === run.id);
  const shown = detail.data || run;
  const waits = awaitsUser(shown);
  const steps: any[] = detail.data?.steps || [];
  const done = steps.filter((s) => ["succeeded", "failed", "error", "skipped"].includes(s.state)).length;
  const runningSteps = steps.filter((s) => s.state === "running");
  return (
    <div className={classes("card run-card", waits && "awaits-user")}>
      <div className="card-head">
        <a href={`#/runs/${run.id}`}><strong>{run.testdef}</strong></a>
        <RunStateBadge run={shown} /> <ManualFlag run={shown} /> <PausedFlag run={shown} />
      </div>
      {/* paused at a breakpoint or a manual operation to do: the card blinks until the operator acts on the Run page */}
      {waits && <a className="awaits-user-note small" href={`#/runs/${run.id}`}
        title={tr("Paused at a breakpoint, or a manual operation to do: act on its Run page")}>{tr("Waits for you: open the run")}</a>}
      <div className="muted small">{run.id}{" "}{tr("· priority")}{" "}{run.priority}{" "}{tr("· started")}{" "}{ago(run.activated_at)} · <Elapsed from={run.activated_at} /></div>
      {run.binding && <div className="small">{trx("on {0} {1} slots", Object.values(run.binding.stage_slots || run.binding.realms || run.binding.stages || {}).join(", "), Object.values(run.binding.slots || run.binding.components || {}).length)}</div>}
      {steps.length > 0 && (
        <div className="progress" title={tr("{0} of {1} steps ended", done, steps.length)}>
          <div style={{ width: `${(100 * done) / steps.length}%` }} />
        </div>
      )}
      {runningSteps.length > 0 && <div className="small">{trx("now: {0}", runningSteps.map((s) => `${s.phase}:${s.id}${(s.slot ?? s.component) ? `[${s.slot ?? s.component}]` : ""}`).join(", "))}</div>}
      <div className="card-actions">
        <button className="small" onClick={() => abort(run, "cancel")} {...needs("editor")}>{tr("Cancel")}</button>
        <button className="small danger" onClick={() => abort(run, "kill")} {...needs("editor")}>{tr("Kill")}</button>
      </div>
    </div>
  );
}

