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
// paused after they ran (Next, Run again, Continue anyway), the same actions on any step of the running phase, and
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
  next: tr("Next after"), run_again: tr("Run again"), continue: tr("Continued anyway"), redo_from: tr("Redone from an earlier step"),
  bypass: tr("Manual check bypassed, run non-conform:"),
};

async function stepAction(runId: string, step: string, action: string, reason = "") {
  return attempt(() => post(`runs/${runId}/steps/${encodeURIComponent(step)}/${action}`, { reason, by: operatorName() }),
    action === "next" ? tr("{0}: goes on", step) : action === "run_again" ? tr("{0}: runs again", step) : tr("{0}: continued anyway", step));
}

/** Step-by-step mode of a run not ended: off, after each step, or at breakpoints. */
export function StepModeControl({ run, onChanged }: { run: any; onChanged: () => void }) {
  const mode = run.control?.mode || "off";
  const set = (m: string) => attempt(() => post(`runs/${run.id}/control`, { mode: m }), m === "off" ? tr("step mode off") : tr("pauses {0}", m === "each" ? "after each step" : "at breakpoints")).then(onChanged);
  return (
    <label className="small step-mode" title={tr("Pause the run after each step, or after the steps marked as breakpoints, for the operator's Next")}>
      {tr("Step mode")}{" "}
      <select value={mode} onChange={(e) => set(e.target.value)}>
        <option value="off">{tr("off")}</option>
        <option value="each">{tr("pause after each step")}</option>
        <option value="breakpoints">{tr("pause at breakpoints")}{run.control?.breakpoints?.length ? ` (${run.control.breakpoints.length})` : ""}</option>
      </select>
    </label>
  );
}

/** Asks the reason of a Continue anyway, then sends it. */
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
    <Dialog title={tr("Continue anyway past {0}", step)} onClose={onClose} footer={
      <>
        <button onClick={onClose}>{tr("Cancel")}</button>
        <button className="danger" disabled={busy || !reason.trim()} onClick={send}>{tr("Continue anyway")}</button>
      </>
    }>
      <p className="small">{trx("The step ends {0} now (if it runs, it is stopped; if it failed, the steps it held back run). The run is then {1}, and its results say who continued and why.", <strong>{tr("succeeded")}</strong>, <strong>{tr("not conform")}</strong>)}</p>
      <label className="manual-global"><span className="small">{tr("Why the run can go on (required)")}</span>
        <textarea rows={2} autoFocus value={reason} onChange={(e) => setReason(e.target.value)} placeholder={tr("e.g. LED checked by hand: the probe cannot see it on this bench")} /></label>
    </Dialog>
  );
}

/** The steps paused after they ran (step-by-step mode): a banner each with Next, Run again and Continue anyway. */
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
          {p.verdict !== "succeeded" && <button className="small danger" onClick={() => setContinuing(p.step)} title={tr("Count it as succeeded and go on")}>{tr("Continue anyway…")}</button>}
          <button className="small primary" onClick={() => stepAction(run.id, p.step, "next").then(onChanged)} title={tr("Go on to the steps that need it")}>{tr("Next")}</button>
        </div>
      ))}
      {continuing && <ContinueDialog runId={run.id} step={continuing} onClose={() => setContinuing(null)} onDone={onChanged} />}
    </>
  );
}

/** The operator actions on the selected step, when it belongs to the phase running now. */
export function StepActions({ run, record, part, onChanged }: { run: any; record: any; part?: string; onChanged: () => void }) {
  const [continuing, setContinuing] = useState(false);
  if (!record || !run.running_phase || record.phase !== run.running_phase || part === "finally") return null;
  const step = `${record.phase}:${record.id}`;
  const ended = ["succeeded", "failed", "error", "skipped"].includes(record.state);
  const breakpoints: string[] = run.control?.breakpoints || [];
  const isBreak = breakpoints.includes(step) || breakpoints.includes(record.id);
  const toggleBreak = () => attempt(() => post(`runs/${run.id}/control`, {
    mode: "breakpoints", breakpoints: isBreak ? breakpoints.filter((b) => b !== step && b !== record.id) : [...breakpoints, step],
  })).then(onChanged);
  return (
    <div className="step-actions">
      {ended && record.state !== "skipped" && <button className="small" onClick={() => stepAction(run.id, step, "run_again").then(onChanged)} title={tr("Run this step again, and every step that needs it (their earlier runs are kept)")}>{tr("Run again")}</button>}
      {(record.state === "running" || record.state === "failed" || record.state === "error") &&
        <button className="small danger" onClick={() => setContinuing(true)} title={tr("Count it as succeeded and go on (the run is then not conform)")}>{tr("Continue anyway…")}</button>}
      <button className={classes("small", isBreak && "selected")} onClick={toggleBreak} title={tr("Pause the run after this step (step mode: breakpoints)")}>{isBreak ? tr("● Breakpoint") : tr("○ Breakpoint")}</button>
      {record.passes > 1 && <span className="muted small">{trx("pass {0}", record.passes)}</span>}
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
