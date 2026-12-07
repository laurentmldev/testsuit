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

// Operator controls of a running run (sequencer SPEC section 9.7): step-by-step mode and breakpoints, the steps
// paused after they ran (Next, Run again, Accept and go on), the same actions on any step of the running phase, and
// the list of what operators did.
import { useState } from "react";
import { post } from "../api";
import { Dialog } from "../fields";
import { ago, attempt, Badge, classes, time } from "../util";
import { tr, trx } from "../i18n";

const AUTHOR = "tsq.author";
function operatorName(): string {
  try { return JSON.parse(localStorage.getItem(AUTHOR) || "{}").name || ""; } catch { return ""; }
}

export const ACTION_LABELS: Record<string, string> = {
  next: tr("Next after"), run_again: tr("Run again"), continue: tr("Accepted and went on past"), redo_from: tr("Redone from an earlier step"),
  bypass: tr("Manual check bypassed, run non-conform:"),
};

async function stepAction(runId: string, step: string, action: string, reason = "") {
  return attempt(() => post(`runs/${runId}/steps/${encodeURIComponent(step)}/${action}`, { reason, by: operatorName() }),
    action === "next" ? tr("{0}: goes on", step) : action === "run_again" ? tr("{0}: runs again", step) : tr("{0}: accepted, the run goes on", step));
}

/** The step mode of a run: as set by an operator, else 'breakpoints' when its pipeline writes breakpoints (always,
 *  on_error), else 'off'. */
export function stepMode(run: any, pipeline?: any): string {
  return run.control?.mode || (writesBreakpoints(pipeline) ? "breakpoints" : "off");
}

function writesBreakpoints(pipeline?: any): boolean {
  return (pipeline?.phases || []).some((ph: any) => ph.steps.some((s: any) => s.part !== "finally" && (s.breakpoint === "always" || s.breakpoint === "on_error")));
}

/** Step-by-step mode of a run not ended: off, after each step, or at breakpoints. */
export function StepModeControl({ run, pipeline, onChanged }: { run: any; pipeline?: any; onChanged: () => void }) {
  const mode = stepMode(run, pipeline);
  const set = (m: string) => attempt(() => post(`runs/${run.id}/control`, { mode: m }), m === "off" ? tr("step mode off") : tr("pauses {0}", m === "each" ? "after each step" : "at breakpoints")).then(onChanged);
  const count = (run.control?.breakpoints?.length || 0) + (pipeline?.phases || []).reduce((n: number, ph: any) => n + ph.steps.filter((s: any) => s.part !== "finally"
    && (s.breakpoint === "always" || s.breakpoint === "on_error") && !(run.control?.cleared || []).includes(`${ph.id}:${s.id}`)).length, 0);
  return (
    <label className="small step-mode" title={tr("Pause the run after each step, or after the steps marked as breakpoints (by an operator, or in the pipeline), for the operator's Next")}>
      {tr("Step mode")}{" "}
      <select value={mode} onChange={(e) => set(e.target.value)}>
        <option value="off">{tr("off")}</option>
        <option value="each">{tr("pause after each step")}</option>
        <option value="breakpoints">{tr("pause at breakpoints")}{count ? ` (${count})` : ""}</option>
      </select>
    </label>
  );
}

/** A step's breakpoint in a run not ended, started or not: ticked, the run pauses after it (step mode breakpoints).
 *  A breakpoint its pipeline writes (always, on_error) is ticked at first, unticking it clears it for this run. */
export function BreakpointBox({ run, pipeline, phase, stepId, onChanged }: { run: any; pipeline?: any; phase: string; stepId: string; onChanged: () => void }) {
  const step = `${phase}:${stepId}`;
  const written: string | undefined = pipeline?.phases?.find((ph: any) => ph.id === phase)?.steps.find((s: any) => s.id === stepId)?.breakpoint;
  const writes = written === "always" || written === "on_error";
  const breakpoints: string[] = run.control?.breakpoints || [];
  const cleared: string[] = run.control?.cleared || [];
  const marked = breakpoints.includes(step) || breakpoints.includes(stepId);
  const on = stepMode(run, pipeline) !== "off" && (marked || (writes && !cleared.includes(step)));
  const toggle = () => attempt(() => post(`runs/${run.id}/control`, on
    ? { mode: stepMode(run, pipeline) === "each" ? "each" : "breakpoints", breakpoints: breakpoints.filter((b) => b !== step && b !== stepId), cleared: writes ? [...new Set([...cleared, step])] : cleared }
    : { mode: stepMode(run, pipeline) === "each" ? "each" : "breakpoints", breakpoints: writes || marked ? breakpoints : [...breakpoints, step], cleared: cleared.filter((b) => b !== step) }),
  on ? tr("{0}: no breakpoint", step) : tr("{0}: breakpoint", step)).then(onChanged);
  return (
    <label className="small breakpoint-box" title={tr("Pause the run after this step, for the operator's Next (step mode: breakpoints)")}>
      <input type="checkbox" checked={on} onChange={toggle} /> {tr("Breakpoint")}
      {writes && <span className="muted">{" "}{written === "always" ? tr("(always, from the pipeline)") : tr("(on error, from the pipeline)")}</span>}
    </label>
  );
}

/** Asks the reason of an Accept and go on (the API's and tsq's continue), then sends it. */
function ContinueDialog({ runId, step, onClose, onDone }: { runId: string; step: string; onClose: () => void; onDone: () => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const send = async () => {
    setBusy(true);
    const ok = await stepAction(runId, step, "continue", reason.trim());
    setBusy(false);
    if (ok) { onDone(); onClose(); }
  };
  return (
    <Dialog title={tr("Accept {0} and go on", step)} onClose={onClose} footer={
      <>
        <button onClick={onClose}>{tr("Cancel")}</button>
        <button className="danger" disabled={busy || !reason.trim()} onClick={send}>{tr("Accept and go on")}</button>
      </>
    }>
      <p className="small">{trx("The step ends {0} now (if it runs, it is stopped; if it failed, the steps it held back run). The run is then {1}, and its results say who continued and why.", <strong>{tr("succeeded")}</strong>, <strong>{tr("not conform")}</strong>)}</p>
      <label className="manual-global"><span className="small">{tr("Why the run can go on (required)")}</span>
        <textarea rows={2} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} placeholder={tr("e.g. LED checked by hand: the probe cannot see it on this bench")} /></label>
    </Dialog>
  );
}

/** The steps paused after they ran (step-by-step mode): a banner each with Next, Run again and, for a step that did
 *  not succeed, Accept and go on (counted as succeeded, the run non-conform) beside Next (its failure kept). */
export function PauseBanners({ run, onChanged }: { run: any; onChanged: () => void }) {
  const [continuing, setContinuing] = useState<string | null>(null);
  const paused: any[] = run.paused || [];
  if (!paused.length) return null;
  return (
    <>
      {paused.map((p) => (
        <div key={p.step} className="banner pause-banner">
          <span aria-hidden="true">⏸</span>
          <span>{tr("Paused after")}{" "}<code>{p.step}</code> <Badge value={p.verdict} /> <span className="muted">{trx("since {0}", ago(p.since))}</span></span>
          <span className="spacer" />
          <button className="small" onClick={() => stepAction(run.id, p.step, "run_again").then(onChanged)} title={tr("Run this step again, and the steps that need it")}>{tr("Run again")}</button>
          {p.verdict !== "succeeded" && <button className="small danger" onClick={() => setContinuing(p.step)} title={tr("Count it as succeeded and go on: the steps that need it run, the run is then not conform")}>{tr("Accept and go on…")}</button>}
          <button className="small primary" onClick={() => stepAction(run.id, p.step, "next").then(onChanged)}
            title={p.verdict === "succeeded" ? tr("Go on to the steps that need it") : tr("Go on with its failure kept: the steps that need it are skipped")}>{tr("Next")}</button>
        </div>
      ))}
      {continuing && <ContinueDialog runId={run.id} step={continuing} onClose={() => setContinuing(null)} onDone={onChanged} />}
    </>
  );
}

/** The operator actions on the selected step: its breakpoint in a run not ended (started or not), and Run again and
 *  Accept and go on when it belongs to the phase running now. */
export function StepActions({ run, pipeline, phase, stepId, record, part, onChanged }: {
  run: any; pipeline?: any; phase: string; stepId: string; record?: any; part?: string; onChanged: () => void;
}) {
  const [continuing, setContinuing] = useState(false);
  const live = !["done", "cancelled"].includes(run.state);
  if (!live || part === "finally") return null;
  const step = `${phase}:${stepId}`;
  const inRunning = !!record && !!run.running_phase && record.phase === run.running_phase;
  const ended = record && ["succeeded", "failed", "error", "skipped"].includes(record.state);
  return (
    <div className="step-actions">
      {inRunning && ended && record.state !== "skipped" && <button className="small" onClick={() => stepAction(run.id, step, "run_again").then(onChanged)} title={tr("Run this step again, and every step that needs it (their earlier runs are kept)")}>{tr("Run again")}</button>}
      {inRunning && (record.state === "running" || record.state === "failed" || record.state === "error") &&
        <button className="small danger" onClick={() => setContinuing(true)} title={tr("Count it as succeeded and go on (the run is then not conform)")}>{tr("Accept and go on…")}</button>}
      <BreakpointBox run={run} pipeline={pipeline} phase={phase} stepId={stepId} onChanged={onChanged} />
      {record?.passes > 1 && <span className="muted small">{trx("pass {0}", record.passes)}</span>}
      {continuing && <ContinueDialog runId={run.id} step={step} onClose={() => setContinuing(false)} onDone={onChanged} />}
    </div>
  );
}

/** What operators did on the run's steps. */
export function Interventions({ items }: { items?: any[] }) {
  if (!items?.length) return null;
  return (
    <details className="small interventions" open={items.some((i) => i.action === "continue" || i.action === "bypass")}>
      <summary>{trx("Operator actions ({0})", items.length)}</summary>
      <ul>
        {items.map((i, n) => (
          <li key={n} className={classes((i.action === "continue" || i.action === "bypass") && "warn-text")}>
            <span title={time(i.at)}>{ago(i.at)}</span> · {ACTION_LABELS[i.action] || i.action} {i.action === "bypass" && <>{trx("\"{0}\" of", i.check)}{" "}</>}<code>{i.action === "redo_from" ? i.target : i.step}</code>
            {i.action === "redo_from" && <>{" "}{trx("for {0}", <code>{i.step}</code>)}</>}
            {i.by && <>{" "}{trx("by {0}", <strong>{i.by}</strong>)}</>}{i.reason && <>: {i.reason}</>}
            {i.steps?.length > 1 && <span className="muted">{" "}{trx("(ran again: {0})", i.steps.join(", "))}</span>}
          </li>
        ))}
      </ul>
    </details>
  );
}

/** In a list of runs: the run is paused after a step. */
export function PausedFlag({ run }: { run: any }) {
  const paused: any[] = run.paused || [];
  if (!paused.length) return null;
  return <a className="badge pause-flag" href={`#/runs/${run.id || run.run}`} onClick={(e) => e.stopPropagation()}
    title={tr("Paused after ") + paused.map((p) => p.step).join(", ")}>{tr("⏸ paused")}</a>;
}
