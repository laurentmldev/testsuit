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

// Issues pinned to lab components (sequencer SPEC section 11.3, README section 13.1): the open issues of a component
// in its details, pinning an issue of a workspace's issue sources to one or several components, and unpinning it.
import { useEffect, useState } from "react";
import { get, post, useResource } from "../api";
import { needs } from "../auth";
import { Dialog, Field, Tags, Text } from "../fields";
import { attempt, classes, Spinner, time } from "../util";
import { tr, trx } from "../i18n";
import { IssueChip, IssueIcon, remember, who } from "./Issues";

const WORKSPACE = "tsq.pin.workspace";            // the workspace last pinned from, proposed again
const lastWorkspace = () => { try { return localStorage.getItem(WORKSPACE) || ""; } catch { return ""; } };

/** The number of open issues pinned to a component (as last seen), beside its name; nothing when none. */
export function PinnedCount({ count }: { count?: number }) {
  if (!count) return null;
  return (
    <span className="chip pinned-count" title={tr("{0} open issue(s) pinned to this component: its details list them", count)}>
      <IssueIcon size={12} state="open" />{count}
    </span>
  );
}

/** The open issues pinned to a component, with Pin an issue… and, for each, unpin. */
export function ComponentIssues({ comp, comps, labelOf, onComponent }: {
  comp: any; comps: any[]; labelOf: (id: string) => string; onComponent: (id: string) => void;
}) {
  const res = useResource<any[]>(`components/${encodeURIComponent(comp.id)}/issues`, ["issue"]);
  const [pinning, setPinning] = useState(false);
  const [unpin, setUnpin] = useState<any>(null);
  const [refreshing, setRefreshing] = useState(false);
  const issues = res.data || [];
  const refresh = async () => {
    setRefreshing(true);
    const r = await attempt(() => get<any[]>(`components/${encodeURIComponent(comp.id)}/issues?refresh=true`));
    setRefreshing(false);
    if (r) res.setData(r);
  };
  return (
    <>
      <h4 className="with-actions">{tr("Issues")}
        <span className="spacer" />
        {issues.length > 0 && <button className="small" disabled={refreshing} onClick={refresh} title={tr("Read their states again from their tools (else as last seen)")}>{refreshing ? tr("Reading…") : tr("Refresh")}</button>}
        <button className="small" onClick={() => setPinning(true)} {...needs("editor", tr("Pin an issue of a workspace's issue sources (issues.yml) to this component, and others: it shows here while it is open, and in the reports of the runs that use them"))}>{trx("{0} Pin an issue…", <IssueIcon />)}</button>
      </h4>
      {res.error && <div className="error-box">{res.error}</div>}
      {!res.data && !res.error ? <Spinner /> : issues.length === 0 ? <p className="muted">{tr("No open issue is pinned to it.")}</p> : (
        <table className="grid compact pinned-issues">
          <tbody>
            {issues.map((i) => {
              const others = (i.components || []).filter((c: string) => c !== comp.id);
              return (
                <tr key={i.pin}>
                  <td><IssueChip issue={i} /></td>
                  <td>{i.title}{i.note && <div className="muted small">“{i.note}”</div>}
                    {others.length > 0 && <div className="muted small">{trx("also pinned to {0}", others.map((c: string, n: number) => <span key={c}>{n > 0 && ", "}<button type="button" className="link" onClick={() => onComponent(c)}>{labelOf(c)}</button></span>))}</div>}</td>
                  <td className="muted small" title={time(i.pinned?.at)}>{trx("pinned {0}{1}", i.pinned?.by ? tr("by {0} ", i.pinned.by) : "", time(i.pinned?.at))}
                    <div>{trx("workspace {0}", <code>{i.workspace}</code>)}</div></td>
                  <td><button className="small" onClick={() => setUnpin(i)} {...needs("editor", tr("Unpin it from this component (with the reason why); the issue stays in its tool"))}>{tr("Unpin…")}</button></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {pinning && <PinIssueDialog comp={comp} comps={comps} onClose={() => setPinning(false)} onDone={() => { setPinning(false); res.refresh(); }} />}
      {unpin && <UnpinDialog pin={unpin} comp={comp} onClose={() => setUnpin(null)} onDone={() => { setUnpin(null); res.refresh(); }} />}
    </>
  );
}

/** Pin an issue (searched among the open ones of a workspace's sources, or its reference or URL) to components. */
function PinIssueDialog({ comp, comps, onClose, onDone }: { comp: any; comps: any[]; onClose: () => void; onDone: () => void }) {
  const spaces = useResource<any[]>("issues/workspaces");
  const usable = (spaces.data || []).filter((w) => w.sources?.length);
  const [workspace, setWorkspace] = useState("");
  const [searchIn, setSearchIn] = useState("");
  const [q, setQ] = useState("");
  const [found, setFound] = useState<any[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [ref, setRef] = useState("");
  const [note, setNote] = useState("");
  const [targets, setTargets] = useState<string[]>([comp.id]);
  const [by, setBy] = useState(who());
  const [busy, setBusy] = useState(false);
  useEffect(() => {                          // the workspace pinned from last time, else the first with sources
    if (workspace || !spaces.data) return;
    const last = lastWorkspace();
    setWorkspace(usable.some((w) => w.id === last) ? last : usable[0]?.id || "");
  }, [spaces.data]);
  const current = usable.find((w) => w.id === workspace);
  const search = async () => {
    if (!workspace) return;
    setSearching(true);
    setFound(null);
    const qs = new URLSearchParams({ workspace, q });
    if (searchIn) qs.set("source", searchIn);
    const r = await attempt(() => get<any[]>(`issues/search?${qs}`));
    setSearching(false);
    setFound(r || []);
  };
  useEffect(() => { setFound(null); setSearchIn(""); if (workspace) search(); }, [workspace]);
  const pin = async () => {
    setBusy(true);
    remember(by.trim());
    try { localStorage.setItem(WORKSPACE, workspace); } catch { /* proposed again anyway */ }
    const done = await attempt(() => post("issues/pins", { workspace, issue: ref.trim(), components: targets, note, by: by.trim() }), tr("Issue pinned"));
    setBusy(false);
    if (done) onDone();
  };
  const ok = workspace && ref.trim() && targets.length > 0 && by.trim() && !busy;
  return (
    <Dialog wide title={tr("Pin an issue to {0}", comp.label || comp.id)} onClose={onClose}
      footer={<><button onClick={onClose}>{tr("Cancel")}</button><button className="primary" disabled={!ok} onClick={pin}>{tr("Pin")}</button></>}>
      <p className="muted small">{tr("The issue stays in its tool. While it is open, it shows in the details of the components it is pinned to and on their card; the reports of the runs that use them list it.")}</p>
      {spaces.error && <div className="error-box">{spaces.error}</div>}
      {!spaces.data && !spaces.error && <Spinner />}
      {spaces.data && !usable.length && (
        <div className="warn small">{tr("No workspace has issue sources: add an issues.yml to a tests repository (Datapacks, Issues subtab) to pin its issues.")}
          {(spaces.data || []).filter((w) => w.error).map((w) => <div key={w.id}>{w.id}: {w.error}</div>)}</div>
      )}
      {usable.length > 0 && (<>
        <Field label={tr("Workspace")} help={tr("The tests repository whose issue sources (issues.yml) the issue comes from: the sequencer reads its state there.")}>
          <select value={workspace} onChange={(e) => setWorkspace(e.target.value)}>
            {usable.map((w) => <option key={w.id} value={w.id}>{w.id}{w.label && w.label !== w.id ? ` (${w.label})` : ""}{w.personal ? ` · ${tr("personal")}` : ""}</option>)}
          </select>
        </Field>
        <Field label={tr("Issue")} help={tr("A reference (bench#42, #42, BENCH-12) or the URL of the issue; or search below and pick one.")}>
          <Text value={ref} onChange={setRef} placeholder={tr("bench#42, or its URL")} invalid={!ref.trim()} />
        </Field>
        <div className="issue-search">
          <select value={searchIn} onChange={(e) => setSearchIn(e.target.value)} title={tr("Where to search")}>
            <option value="">{tr("every source")}</option>
            {(current?.sources || []).map((c: any) => <option key={c.name} value={c.name}>{c.label || c.name}</option>)}
          </select>
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={tr("Search the open issues: words of their title or text…")}
            onKeyDown={(e) => e.key === "Enter" && search()} />
          <button className="small" disabled={searching} onClick={search}>{tr("Search")}</button>
        </div>
        {searching && <Spinner />}
        {found && (found.length === 0 ? <p className="muted small">{tr("No issue found.")}</p> : (
          <div className="pin-results">
            <table className="grid compact">
              <tbody>{found.map((i) => (
                <tr key={i.key} className={classes(ref === i.key && "selected")} onClick={() => setRef(i.key)} style={{ cursor: "pointer" }}>
                  <td><IssueChip issue={i} /></td><td>{i.title}</td><td className="muted small">{time(i.updated)}</td>
                </tr>))}</tbody>
            </table>
          </div>
        ))}
        <Field label={tr("Components")} help={tr("The components the issue is about: one or several.")}>
          <Tags value={targets} onChange={setTargets} kind="component" placeholder={tr("+ component")}
            choices={comps.map((c) => ({ value: c.id, description: [c.label !== c.id ? c.label : "", c.role, c.serial].filter(Boolean).join(" · ") }))} />
        </Field>
        <Field label={tr("Note")} help={tr("Optional: how the issue shows on these components.")}><Text value={note} onChange={setNote} placeholder="optional" /></Field>
        <Field label={tr("Who")} help={tr("Your name, kept with the pin (an authenticating reverse proxy's user wins over it).")}><Text value={by} onChange={setBy} invalid={!by.trim()} /></Field>
      </>)}
    </Dialog>
  );
}

function UnpinDialog({ pin, comp, onClose, onDone }: { pin: any; comp: any; onClose: () => void; onDone: () => void }) {
  const [by, setBy] = useState(who());
  const [reason, setReason] = useState("");
  const [all, setAll] = useState(false);
  const several = (pin.components || []).length > 1;
  const ok = by.trim() && reason.trim();
  return (
    <Dialog title={tr("Unpin {0}", pin.key)} onClose={onClose}
      footer={<><button onClick={onClose}>{tr("Cancel")}</button><button className="primary" disabled={!ok} onClick={async () => {
        remember(by.trim());
        if (await attempt(() => post(`issues/pins/${pin.pin}/unpin`, { component: all ? null : comp.id, by: by.trim(), reason }), tr("Issue unpinned"))) onDone();
      }}>{tr("Unpin")}</button></>}>
      <p className="muted small">{tr("The issue stays in its tool; the pin is kept in the history, for the reports of the runs made meanwhile.")}</p>
      {several && <label className="small"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} />{" "}{tr("from every component it is pinned to ({0}), not only this one", (pin.components || []).join(", "))}</label>}
      <Field label={tr("Who")}><Text value={by} onChange={setBy} invalid={!by.trim()} /></Field>
      <Field label={tr("Why")}><Text value={reason} onChange={setReason} multiline invalid={!reason.trim()} placeholder={tr("fixed, not this component…")} /></Field>
    </Dialog>
  );
}
