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

// Reviews of run results (sequencer SPEC section 11.1): accepting or rejecting a check, a step or a run's verdict
// after the run, with who and why, comments, sign-off; and exported reports (section 11.2), with their progress.
import { useEffect, useRef, useState } from "react";
import { get, post, url, useEvents, useResource } from "../api";
import { Dialog, Field, Text } from "../fields";
import { attempt, Badge, classes, time } from "../util";
import { i18nTexts, tr, trx } from "../i18n";

const REVIEWER = "tsq.reviewer";

function reviewer(): string {
  try { return localStorage.getItem(REVIEWER) || ""; } catch { return ""; }
}

function rememberReviewer(name: string) {
  try { localStorage.setItem(REVIEWER, name); } catch { /* private window: asked again next time */ }
}

export type ReviewAction = "accepted" | "rejected" | "comment" | "revoke" | "sign_off" | "reopen";

const TITLES: Record<ReviewAction, string> = {
  accepted: tr("Accept"), rejected: tr("Reject"), comment: tr("Comment on"), revoke: tr("Revoke review entry"), sign_off: tr("Sign off the review"),
  reopen: tr("Reopen the review"),
};

/** Who, why, a comment and a reference for one review entry, then posted. path: runs/<id>/review or
 *  campaigns/<id>/review. */
export function ReviewDialog({ path, action, target, label, entry, onClose, onDone }: {
  path: string; action: ReviewAction; target?: any; label?: string; entry?: number; onClose: () => void; onDone: () => void;
}) {
  const [by, setBy] = useState(reviewer());
  const [reason, setReason] = useState("");
  const [comment, setComment] = useState("");
  const [ref, setRef] = useState("");
  const [busy, setBusy] = useState(false);
  const needsReason = ["accepted", "rejected", "revoke", "reopen"].includes(action);
  const canComment = !["revoke", "reopen"].includes(action);
  const ok = by.trim() && (!needsReason || reason.trim()) && (action !== "comment" || comment.trim());
  const submit = async () => {
    setBusy(true);
    rememberReviewer(by.trim());
    const body: any = { by: by.trim() };
    if (action === "accepted" || action === "rejected") Object.assign(body, { action: "review", target, status: action, reason, comment, ref });
    else if (action === "comment") Object.assign(body, { action: "review", target, comment, ref });
    else if (action === "revoke") Object.assign(body, { action: "revoke", entry, reason });
    else if (action === "sign_off") Object.assign(body, { action: "sign_off", comment });
    else Object.assign(body, { action: "reopen", reason });
    const done = await attempt(() => post(path, body), action === "sign_off" ? tr("Review signed off") : tr("Review recorded"));
    setBusy(false);
    if (done) onDone();
  };
  const explain: Record<ReviewAction, string> = {
    accepted: tr("The result counts as met from now on, in the verdict, the campaign, the reports and the requirements coverage. The run's own results stay as they ran, shown beside."),
    rejected: tr("The result counts as not met from now on, in the verdict, the campaign, the reports and the requirements coverage. The run's own results stay as they ran, shown beside."),
    comment: tr("A note on this result, shown in the reports. It changes no status."),
    revoke: tr("The entry no longer counts; it stays in the review's history."),
    sign_off: tr("The review is closed and its reports become final (no DRAFT mark). Nothing can be reviewed until it is reopened."),
    reopen: tr("The review opens again: results can be accepted, rejected or commented on, and its reports are drafts again."),
  };
  return (
    <Dialog title={`${TITLES[action]}${label ? ` ${label}` : ""}`} onClose={onClose}
      footer={<><button onClick={onClose}>{tr("Cancel")}</button><button className="primary" disabled={!ok || busy} onClick={submit}>{TITLES[action].split(" ")[0]}</button></>}>
      <p className="muted small">{explain[action]}</p>
      <Field label={tr("Who")} help={tr("Your name, kept with the entry (an authenticating reverse proxy's user wins over it).")}>
        <Text value={by} onChange={setBy} placeholder={tr("your name")} invalid={!by.trim()} />
      </Field>
      {needsReason && <Field label={tr("Why")} help={tr("Mandatory: why this result is judged so (it is shown in every report).")}>
        <Text value={reason} onChange={setReason} multiline placeholder={tr("the reason")} invalid={!reason.trim()} />
      </Field>}
      {canComment && <Field label={tr("Comment")} help={tr("Free text, shown in the reports.")}>
        <Text value={comment} onChange={setComment} multiline placeholder={action === "comment" ? tr("the comment") : "optional"} invalid={action === "comment" && !comment.trim()} />
      </Field>}
      {(action === "accepted" || action === "rejected" || action === "comment") && (
        <Field label={tr("Reference")} help={tr("Optional: a ticket, a deviation report, a waiver number...")}>
          <Text value={ref} onChange={setRef} placeholder="optional" />
        </Field>
      )}
    </Dialog>
  );
}

/** A verdict as reviewed, the raw one beside when the review changed it. */
export function ReviewedVerdict({ verdict, raw }: { verdict?: string | null; raw?: string | null }) {
  if (!raw || raw === verdict) return <Badge value={verdict} />;
  return <span className="reviewed-verdict" title={tr("As reviewed; the run gave {0}", raw)}><Badge value={verdict} /> <span className="reviewed-mark">✎</span> <span className="muted small">{tr("raw")}</span> <Badge value={raw} /></span>;
}

/** The review notes of a target: status or comment, who, when, why. */
export function ReviewNotes({ notes }: { notes?: any[] }) {
  if (!notes?.length) return null;
  return (
    <div className="review-notes">
      {notes.map((n, i) => (
        <div key={i} className={classes("review-note", n.status || "comment")} title={time(n.at)}>
          <b>{n.status || "comment"}</b> {n.by}{n.reason ? `: ${n.reason}` : ""}{n.comment && <span className="muted"> {n.comment}</span>}{n.ref && <span className="muted"> [{n.ref}]</span>}
        </div>
      ))}
    </div>
  );
}

/** Accept, reject or comment on a target of an ended run whose review is not signed off. raw: its result as the run
 *  gave it (a check's status, a step's state, the verdict). */
export function ReviewButtons({ runId, target, label, raw, current, review, onDone }: {
  runId: string; target: any; label: string; raw?: string | null; current?: string | null; review?: any; onDone: () => void;
}) {
  const [action, setAction] = useState<ReviewAction | null>(null);
  if (review?.state === "signed_off") return null;
  const r = String(raw || "").toLowerCase();
  const c = String(current || raw || "").toLowerCase();
  const notMet = ["failed", "rejected"].includes(c);
  const met = ["success", "succeeded", "accepted"].includes(c);
  const canAccept = notMet && ["failed", "rejected"].includes(r);
  const canReject = (met || c === "error") && r !== "skipped";
  return (
    <span className="review-buttons">
      {canAccept && <button className="small" title={tr("Count this result as met, with the reason why")} onClick={() => setAction("accepted")}>{tr("Accept…")}</button>}
      {canReject && <button className="small" title={tr("Count this result as not met, with the reason why")} onClick={() => setAction("rejected")}>{tr("Reject…")}</button>}
      <button className="small" title={tr("A comment on this result, shown in the reports")} onClick={() => setAction("comment")}>{tr("Comment…")}</button>
      {action && <ReviewDialog path={`runs/${runId}/review`} action={action} target={target} label={label}
        onClose={() => setAction(null)} onDone={() => { setAction(null); onDone(); }} />}
    </span>
  );
}

const STATE_TEXT: Record<string, string> = { none: tr("not reviewed"), open: tr("review open"), signed_off: tr("signed off") };

export function ReviewStateBadge({ review }: { review?: any }) {
  const state = review?.state || "none";
  if (state === "none") return null;
  return <span className={classes("badge", state === "signed_off" ? "ok" : "warn")} title={state === "open" ? tr("Its review is open: its reports are drafts") : tr("Its review is signed off: its reports are final")}>{STATE_TEXT[state]}</span>;
}

/** The Review tab of a run: its state, the verdict as reviewed, sign-off, the history of its review (revoke), and the
 *  reviews of its earlier attempt that fit it. */
export function RunReviewTab({ run, onChanged }: { run: any; onChanged: () => void }) {
  const view = useResource<any>(`runs/${run.id}/review`, ["review", "run"], (d) => !d.run || d.run === run.id);
  const [action, setAction] = useState<{ action: ReviewAction; entry?: number; target?: any; label?: string } | null>(null);
  const v = view.data;
  if (!v) return <p className="muted">{view.error || tr("Reading the review…")}</p>;
  const ended = ["done", "cancelled"].includes(run.state);
  const signed = v.state === "signed_off";
  const gone = new Set((v.journal || []).filter((e: any) => e.action === "revoke").map((e: any) => e.revokes));
  const done = () => { setAction(null); view.refresh(); onChanged(); };
  const reapply = () => attempt(() => post(`runs/${run.id}/review`, { action: "reapply", by: reviewer() || "unknown" }), tr("Reviews reapplied")).then((r) => r && done());
  return (
    <div className="review-tab">
      {!ended && <div className="banner info">{tr("The results of a run can be reviewed once it ended.")}</div>}
      <div className="review-head">
        <span>{trx("Verdict {0}", <ReviewedVerdict verdict={v.verdict} raw={v.raw_verdict} />)}</span>
        <span><ReviewStateBadge review={v} />{v.state === "none" && <span className="muted">{tr("nobody reviewed it")}</span>}</span>
        {v.accepted + v.rejected > 0 && <span className="muted small">{trx("{0} accepted, {1} rejected", v.accepted, v.rejected)}</span>}
        <span className="spacer" />
        {ended && !signed && <>
          <button onClick={() => setAction({ action: "comment", target: { kind: "run" }, label: tr("the run") })}>{tr("Comment…")}</button>
          {["failed"].includes(v.raw_verdict) && !(v.verdict === "succeeded" && v.raw_verdict === "failed") && <button title={tr("Accept the run's failure: its verdict counts as succeeded")} onClick={() => setAction({ action: "accepted", target: { kind: "run" }, label: tr("the run's verdict") })}>{tr("Accept the verdict…")}</button>}
          {["succeeded", "error"].includes(v.raw_verdict) && <button title={tr("Reject the run's verdict: it counts as failed")} onClick={() => setAction({ action: "rejected", target: { kind: "run" }, label: tr("the run's verdict") })}>{tr("Reject the verdict…")}</button>}
          <button className="primary" title={tr("Close the review: its reports become final")} onClick={() => setAction({ action: "sign_off" })}>{tr("Sign off…")}</button>
        </>}
        {signed && <button onClick={() => setAction({ action: "reopen" })}>{tr("Reopen…")}</button>}
      </div>
      {(v.warnings || []).map((w: string) => <div key={w} className="banner warn">{w}</div>)}
      <p className="muted small">{tr("Accept or reject a check on the Pipeline tab (pick its exploit step), a step there or on the Steps tab. The run's own results never change: the review is kept beside them, and every report, the campaign and the requirements coverage count the results as reviewed.")}</p>
      {(v.reapplicable || []).length > 0 && !signed && (
        <div className="banner info list">
          <div>{trx("{0} review(s) of the earlier attempt {1} fit this run (same result):", <strong>{v.reapplicable.length}</strong>, <a href={`#/runs/${v.reapplicable[0].run}`}>{v.reapplicable[0].run}</a>)}{" "}<button className="small" onClick={reapply}>{tr("Reapply them")}</button></div>
          <ul className="problems">{v.reapplicable.map((e: any) => <li key={e.id}><b>{e.status || "comment"}</b> {e.label} <span className="muted">({e.by}: {e.reason || e.comment})</span></li>)}</ul>
        </div>
      )}
      {(v.journal || []).length === 0 ? <p className="muted">{tr("No review entry yet.")}</p> : (
        <table className="grid compact review-journal">
          <thead><tr><th>#</th><th>{tr("When")}</th><th>{tr("Who")}</th><th>{tr("What")}</th><th>{tr("On")}</th><th>{tr("Why")}</th><th></th></tr></thead>
          <tbody>
            {v.journal.map((e: any) => (
              <tr key={e.id} className={classes(gone.has(e.id) && "revoked")}>
                <td>{e.id}</td><td title={e.at}>{time(e.at)}</td><td>{e.by}</td>
                <td><b className={classes("review-what", e.status || e.action)}>{e.action === "review" ? (e.status || "comment") : e.action.replace("_", " ")}</b>{gone.has(e.id) && <span className="muted">{" "}{tr("(revoked)")}</span>}</td>
                <td>{e.target ? <code>{targetText(e.target)}</code> : e.revokes ? tr("entry {0}", e.revokes) : ""}{e.was && e.status && <div className="muted small">{trx("was {0}", String(e.was).toLowerCase())}</div>}</td>
                <td>{e.reason}{e.comment && <div className="muted">{e.comment}</div>}{e.ref && <div className="muted">{e.ref}</div>}{e.reapplied_from && <div className="muted small">{trx("reapplied from run {0}", e.reapplied_from.run)}</div>}</td>
                <td>{e.action === "review" && !gone.has(e.id) && !signed && <button className="small" onClick={() => setAction({ action: "revoke", entry: e.id, label: String(e.id) })}>{tr("Revoke…")}</button>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {action && <ReviewDialog path={`runs/${run.id}/review`} action={action.action} target={action.target} entry={action.entry}
        label={action.label} onClose={() => setAction(null)} onDone={done} />}
    </div>
  );
}

export function targetText(t: any): string {
  if (t.kind === "check") {
    const folder = t.scenario && !String(t.criteria).endsWith(t.scenario) ? `${t.criteria}/${t.scenario}` : t.criteria;
    return `${t.step}: ${folder}${t.check ? `::${t.check}` : ""}`;
  }
  if (t.kind === "step") return t.step;
  return t.kind;
}

/** The review of a campaign run: its state, comments, sign-off (with its runs' open reviews) and reopening. */
export function CampaignReview({ view, onChanged }: { view: any; onChanged: () => void }) {
  const [action, setAction] = useState<ReviewAction | null>(null);
  const own = view.review || { state: "none" };
  const counts = view.reviews || {};
  const signed = own.state === "signed_off";
  return (
    <div className="campaign-review">
      <div className="review-head">
        <span>{trx("Verdict {0}", <ReviewedVerdict verdict={view.verdict} raw={view.raw_verdict} />)}</span>
        <ReviewStateBadge review={own} />
        <span className="muted small">{trx("{0} result(s) accepted, {1} rejected · {2} run review(s) open, {3} signed off", counts.accepted || 0, counts.rejected || 0, counts.open || 0, counts.signed_off || 0)}</span>
        <span className="spacer" />
        {view.state === "done" && !signed && <>
          <button onClick={() => setAction("comment")}>{tr("Comment…")}</button>
          <button className="primary" title={tr("Close the review of the campaign run, and of each of its runs whose review is open: the reports become final")} onClick={() => setAction("sign_off")}>{tr("Sign off…")}</button>
        </>}
        {signed && <button onClick={() => setAction("reopen")}>{tr("Reopen…")}</button>}
      </div>
      {signed && own.signed_off && <div className="banner ok">{trx("Signed off by {0} on {1}{2}", own.signed_off.by, time(own.signed_off.at), own.signed_off.comment ? `: ${own.signed_off.comment}` : "")}</div>}
      {(own.entries || []).length > 0 && <ReviewNotes notes={own.entries} />}
      {view.state !== "done" && <p className="muted small">{tr("The campaign run can be signed off once its runs ended. Review each run's results on its page (Review tab).")}</p>}
      {action && <ReviewDialog path={`campaigns/${view.id}/review`} action={action} target={{ kind: "campaign" }} label={action === "comment" ? tr("the campaign run") : undefined}
        onClose={() => setAction(null)} onDone={() => { setAction(null); onChanged(); }} />}
    </div>
  );
}

/** Export a report (synthetic: one HTML page linking to the sequencer; complete: every page down to the logs,
 *  exploit reports and input previews, in one HTML file, or a zip when too large), with its progress. The report of
 *  a run is made of the sections picked instead (SectionPicker), opened in a page of its own or exported. */
export function ExportButton({ kind, id }: { kind: "campaign" | "run"; id: string }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      {kind === "run"
        ? <button onClick={() => setOpen(true)} title={tr("The report of this run as reviewed: pick its sections, then open it or export it as a sealed file")}>{tr("Report…")}</button>
        : <button onClick={() => setOpen(true)} title={tr("Download the report as reviewed: the synthetic page, or the complete report (every page down to the logs, exploit reports and previews of the input files), navigable offline")}>{tr("Export…")}</button>}
      {open && <ExportDialog kind={kind} id={id} onClose={() => setOpen(false)} />}
    </>
  );
}

export type SectionDef = { id: string; title: string; help: string; default: boolean; collapsed: boolean; options: { id: string; help: string; default: boolean }[] };
export type SectionPick = { include: boolean; collapsed: boolean; options: string[] };
const SECTIONS_KEY = "tsq.reportSections";
// the sections' texts, as the sequencer gives them (GET reports/sections), for the translators
i18nTexts(["Review synthesis", "the verdict as reviewed, the state of the review and its comments, the non-conformities and the operators' interventions", "every entry of the review journal", "Test description", "the description of the test definition (empty when it has none)", "remote contents written in the report (self-sufficient), not fetched when it opens", "Configuration", "the stages and components the run used, with their role and serial number: a diagram and a table", "Issues", "the issues of the run's failures and those pinned to its components", "Criteria", "the checks of the exploit steps, as reviewed", "the exploit steps' logs and exploit reports", "Pipeline steps", "every step: state, duration, exit status, review", "the logs: the run's own and each step's, in figures with their error and warning lines (and in full in an export)", "Baseline", "testsuit and plugin versions, lab and datapack workspace versions, the test definition's baseline, local changes and their differences", "Input and output files", "every input and output file with its size and checksum, and whether the inputs were left unchanged", "a preview of each file (exports)", "Requirements", "the requirements cover matrix and its inverse"]);

/** The sections picked: remembered in the browser (under key), else the defaults the sequencer gives. */
export function initialPicks(defs: SectionDef[], key: string = SECTIONS_KEY): Record<string, SectionPick> {
  let saved: Record<string, SectionPick> = {};
  try { saved = JSON.parse(localStorage.getItem(key) || "{}") || {}; } catch { /* none */ }
  const out: Record<string, SectionPick> = {};
  for (const d of defs) {
    const s = saved[d.id];
    out[d.id] = s ? { include: !!s.include, collapsed: !!s.collapsed, options: (s.options || []).filter((o) => d.options.some((x) => x.id === o)) }
      : { include: d.default, collapsed: d.collapsed, options: d.options.filter((o) => o.default).map((o) => o.id) };
  }
  return out;
}

/** The sections as the API takes them: id[.option][.collapsed], comma-separated, in the report's order. */
export function sectionsText(defs: SectionDef[], picks: Record<string, SectionPick>): string {
  return defs.filter((d) => picks[d.id]?.include).map((d) => [d.id, ...picks[d.id].options, ...(picks[d.id].collapsed ? ["collapsed"] : [])].join(".")).join(",");
}

/** Which sections the report holds, in its order, whether each is folded when it opens, and their options. */
export function SectionPicker({ defs, picks, onChange }: { defs: SectionDef[]; picks: Record<string, SectionPick>; onChange: (p: Record<string, SectionPick>) => void }) {
  const set = (id: string, change: Partial<SectionPick>) => onChange({ ...picks, [id]: { ...picks[id], ...change } });
  return (
    <table className="grid compact report-sections">
      <thead><tr><th>{tr("Section")}</th><th title={tr("Folded when the report opens (a click unfolds it)")}>{tr("Collapsed")}</th><th>{tr("Options")}</th></tr></thead>
      <tbody>
        {defs.map((d) => {
          const p = picks[d.id];
          return (
            <tr key={d.id} className={classes(!p.include && "muted")}>
              <td><label className="check" title={d.help}><input type="checkbox" checked={p.include} onChange={(e) => set(d.id, { include: e.target.checked })} />{" "}{tr(d.title)}</label>
                <div className="muted small">{tr(d.help)}</div></td>
              <td><input type="checkbox" disabled={!p.include} checked={p.collapsed} onChange={(e) => set(d.id, { collapsed: e.target.checked })} aria-label={tr("Collapsed")} /></td>
              <td>{d.options.map((o) => (
                <label key={o.id} className="check small" title={tr(o.help)} style={{ display: "block" }}>
                  <input type="checkbox" disabled={!p.include} checked={p.options.includes(o.id)}
                    onChange={(e) => set(d.id, { options: e.target.checked ? [...p.options, o.id] : p.options.filter((x) => x !== o.id) })} />{" "}{tr(o.help)}
                </label>))}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function ExportDialog({ kind, id, onClose }: { kind: "campaign" | "run"; id: string; onClose: () => void }) {
  const [mode, setMode] = useState<"synthetic" | "complete">("complete");
  const [results, setResults] = useState(false);
  const [job, setJob] = useState<any>(null);
  const [defs, setDefs] = useState<SectionDef[] | null>(null);
  const [picks, setPicks] = useState<Record<string, SectionPick>>({});
  const downloaded = useRef<string | null>(null);
  const path = kind === "campaign" ? `campaigns/${id}/export` : `runs/${id}/export`;
  useEffect(() => {
    if (kind !== "run") return;
    get<SectionDef[]>("reports/sections").then((d) => { setDefs(d); setPicks(initialPicks(d)); }).catch(() => setDefs([]));
  }, [kind]);
  const choose = (p: Record<string, SectionPick>) => {
    setPicks(p);
    try { localStorage.setItem(SECTIONS_KEY, JSON.stringify(p)); } catch { /* private window */ }
  };
  const sections = defs ? sectionsText(defs, picks) : "";
  useEvents((k, d) => {
    if (!job || d.export !== job.id) return;
    if (k === "export_progress") setJob((j: any) => ({ ...j, stage: d.stage, done: d.done, total: d.total }));
    if (k === "export") get(`exports/${job.id}`).then(setJob).catch(() => null);
  });
  // a fallback while the event stream is away: the job read now and then
  useEffect(() => {
    if (!job || job.state !== "running") return;
    const t = window.setInterval(() => get(`exports/${job.id}`).then((j) => setJob((cur: any) => cur && (j.state !== "running" || (j.done || 0) >= (cur.done || 0)) ? j : cur)).catch(() => null), 2000);
    return () => window.clearInterval(t);
  }, [job?.id, job?.state]);
  useEffect(() => {
    if (job?.state === "done" && downloaded.current !== job.id) {
      downloaded.current = job.id;
      window.location.href = url(`exports/${job.id}/download`);
    }
  }, [job?.state]);
  const start = async () => {
    const j = await attempt(() => post(path, kind === "run" ? { sections, include_results: results } : { mode, include_results: results }));
    if (j) setJob(j);
  };
  const cancel = () => job && attempt(() => post(`exports/${job.id}/cancel`)).then(() => get(`exports/${job.id}`).then(setJob));
  const pct = job?.total ? Math.round((100 * (job.done || 0)) / job.total) : 0;
  const choosing = !job || ["failed", "cancelled"].includes(job.state);
  const page = url(`runs/${id}/report?sections=${encodeURIComponent(sections)}`);
  return (
    <Dialog title={kind === "campaign" ? tr("Export the campaign run's report") : tr("The run's report")} onClose={onClose} wide={kind === "run"}
      footer={choosing
        ? <><button onClick={onClose}>{tr("Close")}</button>
          {kind === "run" && <a className={classes("button", !sections && "disabled")} href={sections ? page : undefined} target="_blank" rel="noreferrer" title={tr("The report as a page of its own, its links to this sequencer")}>{tr("Open")}</a>}
          <button className="primary" onClick={start} disabled={kind === "run" && !sections}>{tr("Export")}</button></>
        : job.state === "running" ? <button onClick={cancel}>{tr("Cancel the export")}</button>
          : <><a className="button" href={url(`exports/${job.id}/download`)}>{tr("Download again")}</a><button className="primary" onClick={onClose}>{tr("Close")}</button></>}>
      {choosing ? (
        <div className="export-options">
          {kind === "run" ? (defs ? <>
            <SectionPicker defs={defs} picks={picks} onChange={choose} />
            <p className="muted small">{tr("Export: one sealed HTML file that opens as it is, with a page for each log, exploit report or file preview the options ask for; a zip when it would be too large. Open: the report alone, in a new tab.")}</p>
          </> : <p className="muted">{tr("Reading the sections…")}</p>) : <>
            <label className="radio"><input type="radio" checked={mode === "synthetic"} onChange={() => setMode("synthetic")} /> {trx("{0}: the report alone, one HTML page, its links to this sequencer. Small enough to email.", <b>{tr("Synthetic")}</b>)}</label>
            <label className="radio"><input type="radio" checked={mode === "complete"} onChange={() => setMode("complete")} /> {trx("{0}: every page{1}: the run reports, the steps' logs (a long log cut, its errors and warnings kept), the exploit reports and a preview of each input file, navigable offline. One HTML file that opens as it is; a zip when it would be too large.", <b>{tr("Complete")}</b>, tr(" from the campaign run down to each run"))}</label>
          </>}
          {(kind === "run" || mode === "complete") && <label className="check"><input type="checkbox" checked={results} onChange={(e) => setResults(e.target.checked)} />{" "}{tr("with the results zips (always a zip, then)")}</label>}
          <p className="muted small">{tr("The report is as reviewed: while a review is open, it is marked DRAFT.")}</p>
          {kind === "run" && <VerifyReport />}
          {job?.state === "failed" && <div className="banner error">{trx("The export failed: {0}", job.error)}</div>}
          {job?.state === "cancelled" && <div className="banner warn">{tr("The export was cancelled.")}</div>}
        </div>
      ) : (
        <div className="export-progress">
          {job.state === "running" ? <>
            <div>{job.stage || "starting"}{job.total ? tr(" · {0} of {1}", job.done, job.total) : ""}</div>
            <div className="progress"><div style={{ width: `${pct}%` }} /></div>
            <p className="muted small">{tr("The export goes on if you close this; its file is kept until the results or their reviews change.")}</p>
          </> : <div className="banner ok">{tr("Ready:")}{" "}<code>{job.name}</code> ({Math.round((job.size || 0) / 1000)}{" "}{tr("kB)")}{String(job.name).endsWith(".zip") && <>{" "}{trx("· open {0} once extracted, or {1}", <code>index.html</code>, <code>{trx("tsq view {0}", job.name)}</code>)}</>}</div>}
        </div>
      )}
    </Dialog>
  );
}

/** Check a report file someone sent: intact since it was sealed, signed by this sequencer, issued by it. */
export function VerifyReport() {
  const [result, setResult] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const check = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    try {
      const response = await fetch(url("reports/verify"), { method: "POST", body: file, headers: { "content-type": "application/octet-stream" } });
      const body = await response.json();
      setResult(response.ok ? { ...body, name: file.name } : { error: body?.detail || response.statusText, name: file.name });
    } catch (e: any) {
      setResult({ error: String(e?.message || e), name: file.name });
    } finally {
      setBusy(false);
    }
  };
  const ok = result && !result.error && result.intact && result.ours !== false && result.issued;
  return (
    <details className="verify-report">
      <summary>{tr("Verify a report…")}</summary>
      <p className="muted small">{tr("Pick a report file (.html or exported .zip) to check that it was not changed since this sequencer issued it.")}</p>
      <input type="file" accept=".html,.htm,.zip" disabled={busy} onChange={(e) => check(e.target.files?.[0])} />
      <p className="muted small">{trx("Without any server: {0}, one page that checks a report in the browser, offline, this sequencer's key fingerprint filled in. Send it with your reports.", <a href={url("reports/verifier")} download="verify.html">{tr("the standalone verifier (verify.html)")}</a>)}</p>
      {result && (result.error ? <div className="banner error">{result.error}</div> : (
        <div className={classes("banner", ok ? "ok" : "error")}>
          <div><b>{ok ? tr("Intact: issued by this sequencer") : result.intact ? tr("Intact, but not issued by this sequencer") : tr("Not intact")}</b>{" "}<code>{result.name}</code></div>
          {result.seal && <div className="small">{result.seal.plan ? trx("test plan {0}, sealed {1}", <code>{result.seal.plan}</code>, time(result.seal.at)) : trx("run {0}, sealed {1}", <code>{result.seal.run}</code>, time(result.seal.at))}{result.signed ? <> · {trx("signed by {0}", <code>{result.seal.fp}</code>)}</> : <> · {tr("not signed")}</>}</div>}
          {(result.problems || []).map((p: string) => <div key={p} className="small">{p}</div>)}
        </div>))}
    </details>
  );
}

/** The exports running now, a small badge in the header (they go on when their dialog is closed). */
export function ExportsBadge() {
  const [running, setRunning] = useState<Record<string, any>>({});
  useEvents((k, d) => {
    if (k === "export_progress") setRunning((r) => ({ ...r, [d.export]: d }));
    if (k === "export" && d.state !== "running") setRunning((r) => { const { [d.export]: _gone, ...rest } = r; return rest; });
    if (k === "export" && d.state === "running") setRunning((r) => ({ ...r, [d.export]: { ...d, done: 0, total: 0 } }));
  });
  const jobs = Object.values(running);
  if (!jobs.length) return null;
  const title = jobs.map((j: any) => `${j.of} ${j.target}: ${j.stage || "starting"} ${j.done || 0}/${j.total || "?"}`).join("\n");
  return <span className="badge run exports-badge" title={title}>{trx("exporting {0}", jobs.length > 1 ? tr("{0} reports", jobs.length) : `${(jobs[0] as any).done || 0}/${(jobs[0] as any).total || "?"}`)}</span>;
}
