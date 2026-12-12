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

// Components and stages (sequencer README, section 13.1): a diagram of the lab (stage areas, components and their
// links, live states and runs), and a table; monitored state, lock state and holder, self-test results; hold,
// release, maintenance, resume and self-test.
import { needs } from "../auth";
import { useEffect, useState } from "react";
import { get, post, useEvents, useLabels, useResource } from "../api";
import { ShellCode } from "../shell";
import { Dialog } from "../fields";
import { handKeys, KeysByHand, rememberedKeys, rememberKeys, type HandKey } from "../keysbyhand";
import { barToggle, Address, ago, attempt, Badge, classes, CommentsNote, ConsoleText, LiveConsole, MenuButton, openInNewTab, setQuery, time, useRoute, ViaRoute, ViaTag } from "../util";
import { ComponentDialog, LabGraph, LinksDialog, offNote, Rendered, StageDialog, type LabLink, type LabView } from "./LabGraph";
import { PinnedCount } from "./ComponentIssues";
import { NavIcon } from "../navicons";
import { editLabCommand } from "./Run";
import { Named } from "../kinds";
import { tr, trx } from "../i18n";

const ACTION_HELP: Record<string, string> = {
  hold: tr("Keep it out of new runs (a run holding it goes on). Resume to give it back."),
  maintenance: tr("Out of scheduling for maintenance, whatever its probed state, until resumed."),
  resume: tr("Back in scheduling (clears hold and maintenance)."),
  release: tr("Free its locks now, held by a run that is gone (after a crash). A live run keeps running."),
  selftest: tr("Run the platform self-test now: reachability, remote root, disk, clock and the type's own checks."),
  commands: tr("Run one of its commands by hand (start, stop, a check…): only in maintenance, while no run holds it."),
};

function Actions({ kind, item, onDone, onSelftest, onCommands }: { kind: "stages" | "components"; item: any; onDone: () => void; onSelftest: (name: string) => void; onCommands?: () => void }) {
  const act = async (action: string) => {
    let note = "";
    if (action === "hold" || action === "maintenance") {
      const answer = window.prompt(tr("Note for {0} of {1} (optional, shown to others):", action, item.id), item.note || "");
      if (answer === null) return;
      note = answer;
    }
    if (action === "release" && !window.confirm(tr("Release the locks on {0}? Only for locks left by a run that is gone.", item.id))) return;
    await attempt(() => post(`${kind}/${item.id}/${action}`, { note }), `${item.id}: ${action}`);
    onDone();
  };
  const off = item.hold || item.maintenance;
  return (
    <div className="row-actions">
      {!item.hold && <button className="small" title={ACTION_HELP.hold} onClick={() => act("hold")} {...needs("editor")}>{tr("Hold")}</button>}
      {!item.maintenance && <button className="small" title={ACTION_HELP.maintenance} onClick={() => act("maintenance")} {...needs("editor")}>{tr("Maintenance")}</button>}
      {off && <button className="small primary" title={ACTION_HELP.resume} onClick={() => act("resume")} {...needs("editor")}>{tr("Resume")}</button>}
      {item.holders?.length > 0 && <button className="small" title={ACTION_HELP.release} onClick={() => act("release")} {...needs("editor")}>{tr("Release")}</button>}
      <button className="small" title={ACTION_HELP.selftest} onClick={() => onSelftest(item.id)} {...needs("editor")}>{tr("Self-test")}</button>
      {onCommands && <button className="small" title={ACTION_HELP.commands} onClick={onCommands}>{tr("Commands…")}</button>}
    </div>
  );
}

const COMMANDS_SLOW = 4000;          // ms: past this, "Reading its commands…" says it still waits
const COMMANDS_GIVE_UP = 30000;      // ms: past this, it gives up, with a Retry button

/** The commands of a component in maintenance, each run by hand, with what it did (README section 7.6). */
const HAND_KEYS = "tsq.manualKeys";

function CommandsDialog({ id, onClose, editor }: { id: string; onClose: () => void; editor?: boolean }) {
  const labelOf = useLabels();
  // the commands unfolded to show their contents: folded at first, so that every command is in sight (long bodies
  // would push the next ones out of the dialog)
  const [unfolded, setUnfolded] = useState<Set<string>>(new Set());
  const toggle = (name: string) => setUnfolded((all) => {
    const next = new Set(all);
    if (!next.delete(name)) next.add(name);
    return next;
  });
  const [info, setInfo] = useState<any>(null);
  const [running, setRunning] = useState<string | null>(null);
  const [results, setResults] = useState<any[]>([]);
  // the output of each command run from here as it comes (by its token): line by line, while it runs, and
  // after for a detached one
  const [streams, setStreams] = useState<Record<string, string>>({});
  const [current, setCurrent] = useState<string | null>(null);      // the token of the command running
  useEvents((kind, data) => {
    if (kind === "manual_output" && data.component === id && data.token)
      setStreams((all) => (data.token in all ? { ...all, [data.token]: all[data.token] + data.text } : all));
  });
  // keys set by hand for the commands run from this dialog: the commands are shown as they will run with them
  // remembered in this browser for each component: the dialog opens with the keys last set for it
  const [rows, setRowsState] = useState<HandKey[]>(() => rememberedKeys(HAND_KEYS, id));
  const setRows = (next: HandKey[]) => {
    setRowsState(next);
    rememberKeys(HAND_KEYS, id, next);
  };
  const [keysError, setKeysError] = useState<string | null>(null);
  const [reload, setReload] = useState(0);                  // Retry: read them again
  const [slow, setSlow] = useState(false);                  // still no answer after a few seconds
  const keys = handKeys(rows);
  const keysText = JSON.stringify(keys || {});
  useEffect(() => {
    let current = true;
    let giveUp: ReturnType<typeof setTimeout> | undefined;
    // the sequencer answers within a few seconds, even for a component that does not answer: past
    // COMMANDS_GIVE_UP, the dialog says so (with Retry) instead of reading forever
    const read = () => Promise.race([
      keys ? post(`components/${id}/commands`, { keys }) : get(`components/${id}/commands`),
      new Promise((_, reject) => { giveUp = setTimeout(() => reject(new Error(tr("the sequencer did not answer within {0} s", COMMANDS_GIVE_UP / 1000))), COMMANDS_GIVE_UP); }),
    ])
      .then((r) => { if (current) { setInfo(r); setKeysError(null); } })
      .catch((e) => { if (current) setKeysError(e.message); })
      .finally(() => { clearTimeout(giveUp); if (current) setSlow(false); });
    setSlow(false);
    const slowTimer = setTimeout(() => { if (current) setSlow(true); }, COMMANDS_SLOW);
    const timer = setTimeout(read, keys ? 300 : 0);          // while typing: once it pauses
    return () => { current = false; clearTimeout(timer); clearTimeout(slowTimer); clearTimeout(giveUp); };
  }, [id, keysText, reload]);
  const retry = () => { setKeysError(null); setReload((n) => n + 1); };
  const run = async (name: string) => {
    const token = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
    setRunning(name);
    setCurrent(token);
    setStreams((all) => ({ ...all, [token]: "" }));
    const r = await attempt(() => post(`components/${id}/commands/${name}`, { ...(keys ? { keys } : {}), token }), `${id}: ${name}`);
    setRunning(null);
    setCurrent(null);
    if (r) setResults((all) => [{ ...r, token }, ...all]);
  };
  // what a result printed: as streamed (it may go on, detached), or as answered when that is longer
  const outputOf = (r: any) => {
    const streamed = r.token ? streams[r.token] || "" : "";
    return streamed.length >= (r.output || "").length ? streamed : r.output;
  };
  const statusOf = (key: string) => {
    const known = (info?.keys || []).find((k: any) => k.key === key);
    return known ? { overrides: known.overrides, was: known.was } : undefined;
  };
  // proposed for a new row: the keys the commands read, the undefined ones first
  const read: string[] = info ? [...new Set<string>(info.commands.flatMap((c: any) => (c.segments || []).map((seg: any) => seg.key).filter((k: any) => k && /^[A-Za-z_]\w*(\.\w+)*$/.test(k))))] : [];
  const blocked = info && (!info.maintenance ? tr("not in maintenance") : info.held_by?.length ? tr("held by {0}", info.held_by.join(", ")) : null);
  return (
    <Dialog title={tr("Commands of {0}", labelOf(id))} onClose={onClose} wide>
      <p className="muted small">{tr("In maintenance, its commands run by hand with the keys of the lab (no datapack: no params), and with the keys set by hand below (remembered in this browser for this component). A detached command keeps running; its signal commands, or kill, stop what was started by hand.")}</p>
      {!info ? (keysError
        ? <div className="error-box">{trx("Cannot read its commands: {0}.", keysError)}{" "}<button className="small" onClick={retry}>{tr("Retry")}</button></div>
        : <p className="muted">{trx("Reading its commands…{0}", slow && <>{" "}{tr("still waiting for the sequencer (is it busy, or restarting?)")}</>)}</p>) : (
        <>
          {blocked && <div className="error-box">{trx("Cannot run its commands: {0}.", blocked)}</div>}
          {info.root_note && <div className="warn-text small">{info.root_note}.</div>}
          <details className="kbh-box" open={rows.length > 0 || info.missing?.length > 0}>
            <summary>{trx("Keys set by hand{0}{1}", rows.length > 0 && <> ({rows.length})</>, info.missing?.length > 0 && <span className="warn-text">{" "}{trx("· {0} undefined key{1} read by its commands", info.missing.length, info.missing.length > 1 ? "s" : "")}</span>)}</summary>
            <KeysByHand rows={rows} onChange={setRows} status={statusOf} missing={info.missing}
              known={[...(info.missing || []), ...read.filter((k) => !(info.missing || []).includes(k))].map((k) => ({ value: k }))}
              setNote={tr("set for the commands run from here.")} overrideNote={tr("the lab's value is replaced for the commands run from here (recorded with each run).")} />
            {keysError && <div className="error-box">{keysError}</div>}
          </details>
          <div className="manual-commands">
            {/* by name, in alphabetical order: a command is found at once however the inventory lists them */}
            {[...info.commands].sort((a: any, b: any) => a.name.localeCompare(b.name, undefined, { sensitivity: "base", numeric: true })).map((c: any) => { const code = c.segments || c.spec.run != null || c.spec.signal || c.spec.http;
              const hasBody = code || c.params?.length > 0 || !!c.spec.comments; const open = hasBody && unfolded.has(c.name); return (
              <section key={c.name} className={classes("manual-command", c.spec.via && "via-row", running === c.name && "running", !c.manual && "needs-run", !open && "folded")}>
                <header className={classes(hasBody && "bar-toggle")} onClick={hasBody ? barToggle(() => toggle(c.name)) : undefined}>
                  {hasBody ? <button type="button" className="fold" onClick={() => toggle(c.name)} aria-expanded={open}
                    title={open ? tr("Hide what it runs") : tr("Show what it runs")}>{open ? "▾" : "▸"}</button> : <span className="fold-none" />}
                  <code className="manual-command-name">{c.name}</code>
                  <span className="manual-command-kind">{c.kind}{c.spec.detach && tr(" · detached")}</span>
                  {c.spec.via && (c.via
                    ? <ViaTag via={c.via.id} label={labelOf(c.via.id)} host={c.via.host_alias || c.via.host}
                      title={tr("{0} runs on {1} ({2}), which reaches {3}: not on {4} itself", c.name, c.via.id, c.via.host, id, id)} />
                    : <span className="via-tag" title={c.via_error || ""}>{tr("↪ via")}{" "}<strong>{c.spec.via}</strong> <span className="bad-text">{tr("(not found)")}</span></span>)}
                  <span className="spacer" />
                  {c.manual
                    ? <button className="small primary" disabled={!!blocked || !!running} onClick={() => run(c.name)} {...needs("editor")}>{running === c.name ? tr("Running…") : tr("Run now")}</button>
                    : <span className="muted small" title={tr("deploy, collect, wait_for and python commands need a datapack")}>{tr("needs a run")}</span>}
                  {editor && <button className="edit-testdef small icon-only" onClick={() => editLabCommand({ name: c.name, component: id, source: c.source || "" })}
                    aria-label={tr("Edit")}
                    title={tr("Open the lab config in the Editor (in place), in a new browser tab, on the command '{0}' {1}", c.name, c.source ? `of ${c.source}` : `(to implement it on ${id})`)}>
                    <NavIcon name="edit" size={14} /></button>}
                </header>
                {open && <div className="manual-command-body">
                  {code && <div className="manual-command-code mono small">{c.segments ? <Rendered shell={c.kind === "run"} segments={c.segments} /> : c.spec.run != null ? <ShellCode text={String(c.spec.run)} /> : (c.spec.signal ? tr("signal {0}", c.spec.signal) : typeof c.spec.http === "string" ? tr("GET {0}", c.spec.http) : `${String(c.spec.http.method || "GET").toUpperCase()} ${c.spec.http.url}`)}</div>}
                  {c.params?.length > 0 && <div className="muted small" title={tr("Its parameters: their defaults are used; set params.<name> by hand for another value")}>{trx("params: {0}", c.params.map((p: any) => <code key={p.name} title={p.description || ""}>{p.name}{p.default !== undefined && p.default !== null ? `=${typeof p.default === "string" ? p.default : JSON.stringify(p.default)}` : " (no default)"} </code>))}</div>}
                  <CommentsNote text={c.spec.comments} compact />
                </div>}
              </section>
            ); })}
          </div>
          {running && current && (
            <div className="manual-result">
              <div><span className="pulse run" /> <code>{running}</code>{" "}{tr("running…")}</div>
              <LiveConsole text={streams[current] || ""} empty={<span className="muted">{tr("no output yet")}</span>} />
            </div>
          )}
          {results.map((r, i) => (
            <div key={i} className="manual-result">
              <div><Badge value={r.ok ? "OK" : "FAILED"} /> <code>{r.command}</code> {r.via
                ? <ViaTag via={r.via} label={labelOf(r.via)} host={r.on} title={tr("{0} ran on {1} ({2}), for {3}", r.command, r.via, r.on, id)}>{tr("ran on")}</ViaTag>
                : <>{trx("on {0}", r.on || labelOf(id))}</>}{r.via && <span className="muted">{" "}{trx("for {0}", labelOf(id))}</span>}, {time(r.at)}, {r.duration} s{r.exit !== undefined && r.exit !== null && <>{trx(", exit status {0}", <code>{r.exit}</code>)}</>}</div>
              {r.warning && <div className="small warn-text">{r.warning}</div>}
              {r.keys?.length > 0 && <div className="small muted">{trx("keys set by hand: {0}", r.keys.map((k: any, j: number) => <span key={k.key}>{j > 0 && ", "}<code>{k.key}={typeof k.value === "string" ? k.value : JSON.stringify(k.value)}</code>{k.overrides && <span className="warn-text">{" "}{trx("(overrides {0})", <code>{typeof k.was === "string" ? k.was : JSON.stringify(k.was)}</code>)}</span>}</span>))}</div>}
              {r.kind !== "run" && r.run && <pre className="small">$ {r.run}</pre>}
              {(outputOf(r) || r.error || r.detail) && (
                <pre className="small console">
                  {outputOf(r) && <ConsoleText text={outputOf(r)} />}
                  {[r.error && tr("error: {0}", r.error), r.detail].filter(Boolean).map((x) => <div key={x} className="console-note">{x}</div>)}
                </pre>
              )}
            </div>
          ))}
        </>
      )}
    </Dialog>
  );
}

function Holders({ item }: { item: any }) {
  if (!item.holders?.length) return <span className="muted">{tr("free")}</span>;
  return <>{item.holders.map((h: any) => <a key={h.run} href={`#/runs/${h.run}`} className="holder">{h.run} ({h.mode})</a>)}</>;
}

function SelftestDialog({ target, onClose }: { target: string | null; onClose: () => void }) {
  const labelOf = useLabels();
  const [results, setResults] = useState<any[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    post<any[]>("selftest", target ? { target } : {}).then(setResults).catch((e) => setError(e.message));
  }, [target]);
  return (
    <Dialog title={tr("Self-test of {0}", labelOf(target) || "the whole lab")} onClose={onClose} wide>
      {error && <div className="error-box">{error}</div>}
      {!results && !error && <p className="muted">{tr("Running the checks…")}</p>}
      {results?.map((r) => (
        <div key={r.component} className="selftest">
          <h4 title={r.component}>{labelOf(r.component)} <Badge value={r.ok ? "passed" : "failed"} /> {r.state && <Badge value={r.state} />}
            {r.bypassed?.length > 0 && <span className="badge warn" title={tr("Runs that use it are not conform")}>{trx("{0} bypassed", r.bypassed.length)}</span>}</h4>
          <Checks checks={r.checks || []} comp={r.component} brief
            onChanged={(fresh) => setResults((rs) => rs && rs.map((x) => (x.component === r.component ? { ...fresh, component: r.component } : x)))} />
        </div>
      ))}
    </Dialog>
  );
}

const STATE_HELP: Record<string, string> = {
  idle: tr("it answers and runs nothing the sequencer started"),
  configured: tr("deployed, and nothing runs yet"),
  running: tr("something the sequencer started runs on it"),
  offline: tr("the sequencer cannot reach it, or its probe says so"),
  broken: tr("it answers, but its probe or its last self-test says it cannot be used"),
  unknown: tr("its probe gives no state (no probe, or no rule matches its answer)"),
};

/** The states a probe gives when it failed: its "Why" is shown as a warning. */
const PROBE_FAILED = new Set(["offline", "broken", "unknown"]);

/** One action of a probe: what was run, and what the component answered. */
function ProbeStep({ step, index, running }: { step: any; index: number; running?: boolean }) {
  const answer = [step.output, step.error].filter((x) => x && String(x).trim()).join("\n");
  return (
    <div className={classes("probe-step", running && "running")}>
      <div><span className="muted">{index + 1}.</span> {step.action}{step.ok !== undefined && <> <Badge value={step.ok ? "OK" : "FAILED"} /></>}
        {running && <span className="probe-running">{trx("{0} running…", <span className="pulse run" />)}</span>}</div>
      {step.command && <pre className="probe-command">{step.command}</pre>}
      {!running && (answer || step.exit !== undefined) && (
        <div className="probe-answer">
          {step.exit !== undefined && step.exit !== null && <span className="muted small">{trx("exit status {0}", <code>{step.exit}</code>)}</span>}
          {answer ? <pre className={step.error ? "bad-text" : ""}>{answer}</pre> : <span className="muted small">{" "}{tr("no output")}</span>}
        </div>
      )}
    </div>
  );
}

const NOT_BYPASSABLE = ["login", "status"];        // the sequencer refuses them (README section 7.6)

/** The bypass of a self-test check: who, until when and why, with End bypass. */
function BypassNote({ comp, check, onChanged }: { comp: string; check: any; onChanged: (result: any) => void }) {
  const b = check.bypassed;
  const end = async () => {
    if (!window.confirm(check.ok ? tr("End the bypass of {0}? It passes now, but the component turns broken the next time it fails.", check.id)
      : tr("End the bypass of {0}? The component is broken again while this check fails.", check.id))) return;
    const result = await attempt(() => post(`components/${comp}/bypass`, { check: check.id, hours: 0 }), tr("{0}: bypass of {1} ended", comp, check.id));
    if (result) onChanged(result);
  };
  return (
    <div className="bypass-note">
      <span className="badge warn" title={check.ok ? tr("It passes now: runs stay conform while it passes") : tr("It fails: runs that use the component are not conform")}>{tr("bypassed")}</span>
      {check.ok && <span className="muted">{" "}{tr("(passes now)")}</span>}{" "}{tr("until")}{" "}{time(b.until)}{b.by ? <>{" "}{trx("by {0}", <strong>{b.by}</strong>)}</> : null}: {b.reason}
      {" "}<button className="small" onClick={end} {...needs("editor")}>{tr("End bypass")}</button>
    </div>
  );
}

function BypassForm({ comp, check, onClose, onChanged }: { comp: string; check: any; onClose: () => void; onChanged: (result: any) => void }) {
  const [hours, setHours] = useState(4);
  const [reason, setReason] = useState("");
  const [by, setBy] = useState(() => {
    try { return JSON.parse(localStorage.getItem("tsq.author") || "{}").name || ""; } catch { return ""; }
  });
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true);
    const result = await attempt(() => post(`components/${comp}/bypass`, { check: check.id, hours, reason: reason.trim(), by: by.trim() }),
      tr("{0}: {1} bypassed for {2} h", comp, check.id, hours));
    setBusy(false);
    if (result) { onChanged(result); onClose(); }
  };
  return (
    <div className="bypass-form">
      <p className="small">
        {check.ok
          ? <>{trx("Bypass the check {0} of {1}, which passes now: if it fails once in a while in the meantime, the component stays usable. A run whose self-test sees it fail is {2}, and its results say why; a run that sees it pass stays conform.", <code>{check.id}</code>, <code>{comp}</code>, <strong>{tr("not conform")}</strong>)}</>
          : <>{trx("Bypass the failed check {0} of {1}: the component stays usable while it fails. Every run that uses it in the meantime is {2}, and its results say why.", <code>{check.id}</code>, <code>{comp}</code>, <strong>{tr("not conform")}</strong>)}</>}
      </p>
      <div className="bypass-fields">
        <label>{tr("For")}{" "}<input type="number" min={1} max={72} step={1} value={hours} onChange={(e) => setHours(Number(e.target.value))} />{" "}{tr("hours")}</label>
        <label>{tr("By")}{" "}<input value={by} onChange={(e) => setBy(e.target.value)} placeholder={tr("your name")} /></label>
        <label className="grow">{tr("Reason")}{" "}<input value={reason} autoFocus onChange={(e) => setReason(e.target.value)} placeholder={tr("why it can be ignored, e.g. clock offset of the simulator host")} /></label>
      </div>
      <div className="row-actions">
        <button className="small primary" disabled={busy || !reason.trim() || !(hours > 0 && hours <= 72)} onClick={submit} {...needs("editor")}>{busy ? tr("Bypassing…") : tr("Bypass")}</button>
        <button className="small" onClick={onClose}>{tr("Cancel")}</button>
        <span className="muted small">{tr("At most 72 hours. It ends by itself, or with End bypass.")}</span>
      </div>
    </div>
  );
}

/** The checks of a self-test; with `comp`, a check (failed, or passing but failing once in a while) can be bypassed
 *  for a while, and its bypass ended. */
function Checks({ checks, comp, onChanged, brief }: { checks: any[]; comp?: string; onChanged?: (result: any) => void; brief?: boolean }) {
  const [bypassing, setBypassing] = useState<string | null>(null);
  const can = (c: any) => comp && onChanged && !c.skipped && !c.bypassed && !NOT_BYPASSABLE.includes(c.id) && !NOT_BYPASSABLE.includes(c.spec?.builtin);
  const picked = checks.find((c) => c.id === bypassing);
  return (
    <>
      <table className="grid compact">
        {!brief && <thead><tr><th>{tr("Check")}</th><th>{tr("Result")}</th><th>{tr("What it tested")}</th><th>{tr("Answer")}</th></tr></thead>}
        <tbody>
          {checks.map((c) => (
            <tr key={c.id} className={classes(c.bypassed && "bypassed")}>
              <td><code>{c.id}</code></td>
              <td><Badge value={c.skipped ? (c.ok ? "skipped" : "not run") : c.ok ? "OK" : "FAILED"} /></td>
              {!brief && <td className="mono small">{c.command || c.spec?.run || (c.spec?.builtin ? tr("built-in {0}", c.spec.builtin) : c.spec ? JSON.stringify(c.spec) : "")}</td>}
              <td className="reason">
                {!brief && c.exit !== undefined && c.exit !== null && <span className="muted small">{trx("exit status {0}", <code>{c.exit}</code>)}</span>}
                {brief ? c.detail : <pre>{c.detail}</pre>}
                {c.bypassed && comp && onChanged && <BypassNote comp={comp} check={c} onChanged={onChanged} />}
                {can(c) && bypassing !== c.id && (
                  <div><button className="small" title={c.ok
                    ? tr("This check passes now: keep the component usable if it fails once in a while, for some hours (a run that sees it fail is not conform)")
                    : tr("Keep the component usable while this check fails, for some hours (runs are then not conform)")}
                    onClick={() => setBypassing(c.id)}>{tr("Bypass…")}</button></div>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {picked && comp && onChanged && <BypassForm comp={comp} check={picked} onClose={() => setBypassing(null)} onChanged={onChanged} />}
    </>
  );
}

/** Why a component has its state: what its last probe tested, what it answered, the rules of its probe and
 * the one that matched; and its last self-test, when it keeps the component broken. */
function ProbeDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const labelOf = useLabels();
  const [data, setData] = useState<any>(null);
  const [error, setError] = useState<string | null>(null);
  const [probing, setProbing] = useState(false);
  useEffect(() => {
    get(`components/${id}/probe`).then(setData).catch((e) => setError(e.message));
  }, [id]);
  const again = async () => {
    setProbing(true);
    setData((d: any) => d && { ...d, probe: { running: true, steps: [] } });       // the last report is gone at once
    const fresh = await attempt(() => post(`components/${id}/probe`));
    setProbing(false);
    if (fresh) setData(fresh);
    else get(`components/${id}/probe`).then(setData).catch(() => undefined);
  };
  const p = data?.probe;
  const live = probing || !!p?.running;                  // a probe goes on (this one, or the sequencer's own)
  // while a probe runs, its report is read again and again: each step shows as it starts, then its answer
  useEffect(() => {
    if (!live) return;
    const timer = window.setInterval(() => {
      get(`components/${id}/probe`).then((d) => setData((current: any) => (probing && !d.probe?.running ? current : d))).catch(() => undefined);
    }, 300);
    return () => window.clearInterval(timer);
  }, [live, probing, id]);
  const failure = !live && (p?.kept_broken || data?.selftest_failed);
  const selftest = data?.selftest;
  const reread = () => { get(`components/${id}/probe`).then(setData).catch(() => undefined); };
  const bypasses = Object.entries<any>(data?.bypass || {});
  return (
    <Dialog title={tr("State of {0}", labelOf(id))} onClose={onClose} wide
      footer={<button disabled={probing} onClick={again} {...needs("editor")}>{probing ? tr("Probing…") : tr("Probe again")}</button>}>
      {error && <div className="error-box">{error}</div>}
      {!data && !error && <p className="muted">{tr("Reading its last probe…")}</p>}
      {data && (
        <div className="probe-report">
          <p>
            {live ? <><span className="pulse run" /> <strong>{tr("Probing…")}</strong> <span className="muted">{trx("last known state {0}", <Badge value={data.state} />)}</span></>
              : <><Badge value={data.state} /> <span className="muted">{STATE_HELP[data.state] || ""}</span>
                {data.expected && data.expected !== data.state && <> · <span className="warning-text">{trx("expected {0}", data.expected)}</span></>}</>}
          </p>
          {!live && p?.why && <p className={classes("probe-why", PROBE_FAILED.has(data.state) && "failed")}><strong>{tr("Why:")}</strong> {p.why}.</p>}
          {!p && <p className="muted">{trx("Not probed since tsqd started{0}. Probe it again to see what is tested.", data.detail ? <>{trx(": last recorded detail {0}", <code>{data.detail}</code>)}</> : "")}</p>}
          {p && (
            <>
              <h4>{live ? tr("What is being tested") : tr("What was tested")}</h4>
              {p.host && (
                <p className="muted small">
                  {p.kind ? <>{trx("status probe {0}", <code>{p.kind}</code>)}</> : live ? tr("status probe") : tr("no status probe")}
                  {p.chain?.length > 1 && <>{" "}{trx("of the lab component {0}", <code>{p.chain[p.chain.length - 2]}</code>)}</>}
                  {p.via
                    ? <>{" "}{trx("for {0}, run through {1} ({2})", <code>{p.host}</code>, <code>{p.via.id}</code>, p.transport)}</>
                    : <>{" "}{tr("on")}{" "}<code>{p.host}</code> ({p.transport})</>}
                  {!live && <>, {time(p.at)}, {p.duration} s</>}
                </p>
              )}
              <CommentsNote text={p.status?.comments} />
              {p.via && <ViaRoute via={labelOf(p.via.id)} viaHost={p.via.host} target={labelOf(id)} targetHost={p.host} />}
              {(p.steps || []).map((st: any, i: number) => <ProbeStep key={i} step={st} index={i} running={live && i === p.steps.length - 1} />)}
              {live && !(p.steps || []).length && <p className="muted small">{trx("{0} starting…", <span className="pulse run" />)}</p>}
              {!live && p.rules && Object.keys(p.rules).length > 0 && (
                <>
                  <h4>{tr("How its answer gives the state")}</h4>
                  <p className="muted small">{tr("The first rule that matches the answer gives the state; no match gives unknown.")}</p>
                  <table className="grid compact">
                    <thead><tr><th>{tr("State")}</th><th>{tr("Rule")}</th><th /></tr></thead>
                    <tbody>
                      {Object.entries<any>(p.rules).map(([state, rule]) => (
                        <tr key={state} className={p.matched === state ? "matched" : ""}>
                          <td><Badge value={state} /></td>
                          <td className="mono small">{Object.entries(rule).map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join(", ")}</td>
                          <td>{p.matched === state ? <strong>{tr("matched")}</strong> : <span className="muted">{tr("no match")}</span>}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
            </>
          )}
          {failure && (
            <>
              <h4>{trx("Failed self-test ({0})", time(failure.at))}</h4>
              <p className="muted small">{tr("It keeps the component broken whatever its probe says, until a self-test passes (one runs when it turns idle, or with Self-test).")}</p>
              {failure.checks ? <Checks checks={failure.checks} comp={id} onChanged={reread} /> : <pre>{failure.detail}</pre>}
            </>
          )}
          {bypasses.length > 0 && (
            <div className="banner warn">
              {trx("Bypassed self-test check{0}: {1}. Runs that use this component while a bypassed check fails are not conform.", bypasses.length > 1 ? "s" : "", bypasses.map(([check, b], i) => (
                <span key={check}>{i > 0 && "; "}<code>{check}</code>{" "}{tr("until")}{" "}{time(b.until)}{b.by ? tr(" by {0}", b.by) : ""} ({b.reason})</span>
              )))}
            </div>
          )}
          {!live && !failure && selftest && (
            <>
              <h4>{trx("Last self-test ({0}) {1}", time(selftest.at), <Badge value={selftest.ok ? "passed" : "failed"} />)}</h4>
              <Checks checks={selftest.checks || []} comp={id} onChanged={reread} />
            </>
          )}
        </div>
      )}
    </Dialog>
  );
}

type LabChanges = { changed: boolean; added: string[]; removed: string[]; modified: string[]; loaded_at: string };

function changeSummary(c: LabChanges): string {
  const parts = [[c.modified, "modified"], [c.added, "added"], [c.removed, "removed"]] as const;
  return parts.filter(([files]) => files.length).map(([files, what]) => `${files.length} ${what}`).join(", ");
}

function ChangedFiles({ changes }: { changes: LabChanges }) {
  const rows = [...changes.modified.map((f) => [f, "modified"]), ...changes.added.map((f) => [f, "added"]), ...changes.removed.map((f) => [f, "removed"])];
  return (
    <table className="grid"><tbody>
      {rows.map(([file, what]) => <tr key={file}><td><code>{file}</code></td><td className="muted">{what}</td></tr>)}
    </tbody></table>
  );
}

export function LabPage({ editor }: { editor?: boolean }) {
  const route = useRoute();
  const tab = route.query.get("view") === "table" ? "table" : "diagram";
  const focus = route.query.get("focus");
  const labelOf = useLabels();
  const lab = useResource<any>("lab", ["lab"]);
  const view = useResource<LabView>("lab/view", ["lab", "run", "step", "resource", "release"]);
  const [picked, setPicked] = useState<{ kind: "component" | "stage"; id: string } | { kind: "links"; links: LabLink[] } | null>(null);
  const comps = useResource<any[]>("components", ["component", "probe", "probing", "resource", "release", "run", "lab", "selftest", "issue"]);
  const stages = useResource<any[]>("stages", ["resource", "release", "run", "lab"]);
  const [selftest, setSelftest] = useState<string | null | undefined>(undefined);
  const [reloading, setReloading] = useState(false);
  const [probing, setProbing] = useState(false);
  // ?probe=<component>: its probe dialog open at once (a run's Resources tab opens the lab so, in a new tab)
  const [details, setDetails] = useState<string | null>(route.query.get("probe"));
  const [commands, setCommands] = useState<string | null>(null);
  const stageById: Record<string, any> = Object.fromEntries((stages.data || []).map((s) => [s.id, s]));
  // "probed 3s ago" kept true: redrawn every second, the components read again after each probe (events),
  // and every component probed when the page opens
  const [, setTick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  const probeNow = async () => {
    setProbing(true);
    await attempt(() => post("lab/probe"));
    setProbing(false);
  };
  useEffect(() => {
    post("lab/probe").catch(() => undefined);
  }, []);
  const refresh = () => {
    comps.refresh();
    stages.refresh();
    view.refresh();
  };
  useEffect(() => {                          // "Show in the table": scrolled to, and marked a moment
    if (tab !== "table" || !focus || !comps.data) return;
    const row = document.getElementById(`lab-row-${focus}`);
    row?.scrollIntoView({ block: "center", behavior: "smooth" });
    const t = window.setTimeout(() => setQuery("focus", null), 2500);
    return () => window.clearTimeout(t);
  }, [tab, focus, comps.data]);
  const byId: Record<string, any> = Object.fromEntries((comps.data || []).map((c) => [c.id, c]));
  // the files the lab is read from (inventory, roles and components, icons), looked at every 2 s while the page is
  // shown: a change since the lab was read asks once whether to reload (the open dialog follows later changes), then
  // stays as a banner
  const [changes, setChanges] = useState<LabChanges | null>(null);
  const [asked, setAsked] = useState<string | null>(null);      // the changes already asked about (not again)
  const loadedAt = lab.data?.loaded_at;
  useEffect(() => {
    let stop = false;
    const check = () => {
      if (document.visibilityState !== "visible") return;
      get<LabChanges>("lab/changes").then((c) => !stop && setChanges(c)).catch(() => undefined);
    };
    check();
    const t = setInterval(check, 2000);
    document.addEventListener("visibilitychange", check);
    return () => { stop = true; clearInterval(t); document.removeEventListener("visibilitychange", check); };
  }, [loadedAt]);
  const changed = changes?.changed && changes.loaded_at === loadedAt ? changes : null;
  const changedKey = changed ? JSON.stringify([changed.added, changed.removed, changed.modified]) : null;
  const reload = async (pull: boolean) => {
    const revision = pull ? window.prompt(tr("Revision to check out (tag or commit; empty: the latest commit of the branch):"), "") : null;
    if (pull && revision === null) return;
    setReloading(true);
    await attempt(() => post("lab/reload", { pull, revision: revision || null }), tr("lab reloaded"));
    setReloading(false);
    setChanges(null);
    lab.refresh();
    refresh();
  };
  const editLab = (host?: string) => openInNewTab((async () => {
    const s = await attempt(() => post("edit/sessions", { repo: "lab", local: true }));
    if (!s) return null;
    const ctx = host ? await get<any>(`edit/sessions/${s.id}/context`).catch(() => null) : null;
    return { path: `edit/${s.id}`, query: ctx?.inventory ? { file: ctx.inventory, item: `host:${host}` } : {} };
  })());
  const commandsOf = (c: any) => c.maintenance || (c.stages || []).some((st: string) => stageById[st]?.maintenance) ? () => setCommands(c.id) : undefined;
  const git = lab.data?.git;
  const row = (c: any) => (
    <tr key={c.id} id={`lab-row-${c.id}`} className={classes((c.hold || c.maintenance) && "off", focus === c.id && "focused")}>
      <td><strong title={c.id}>{c.label || c.id}</strong> <PinnedCount count={c.issues} /><div className="muted small">{c.label && c.label !== c.id ? c.id : ""}{c.serial && <>{c.label && c.label !== c.id ? " · " : ""}{trx("serial {0}", <code className="serial">{c.serial}</code>)}</>}</div>{c.description && <div className="small description">{c.description}</div>}</td>
      <td>{c.role && <Named kind="role" name={c.role} />}</td>
      <td><code>{c.extends}</code></td>
      <td><Address host={c.host} alias={c.host_alias} /></td>
      <td><button className="link state-button" onClick={() => setDetails(c.id)} title={tr("{0}What was tested, the answer, and why this state", c.detail ? c.detail + "\n\n" : "")}><Badge value={c.state} /></button>{c.expected && c.expected !== c.state && <span className="muted small">{" "}{trx("expected {0}", c.expected)}</span>}
        {Object.keys(c.bypass || {}).length > 0 && <> <span className="badge warn" title={Object.entries<any>(c.bypass).map(([k, b]) => tr("{0} bypassed until {1}{2}: {3}", k, time(b.until), b.by ? ` by ${b.by}` : "", b.reason)).join("\n") + tr("\nRuns that use it are not conform.")}>{tr("bypass")}</span></>}
        <div className="muted small" title={time(c.probed_at)}>{c.probing ? <>{trx("{0} probing…", <span className="pulse run" />)}</> : c.probed_at ? tr("probed {0}", ago(c.probed_at)) : ""}</div></td>
      <td>{c.lock}{c.hold && <Badge value="hold" title={c.note || ""} />}{c.maintenance && <Badge value="maintenance" title={c.note || ""} />}
        {offNote(c) && <div className="lab-note full">{c.note}</div>}</td>
      <td><Holders item={c} /></td>
      <td><Actions kind="components" item={c} onDone={refresh} onSelftest={setSelftest} onCommands={commandsOf(c)} /></td>
    </tr>
  );
  const head = <thead><tr><th>{tr("Component")}</th><th>{tr("Role")}</th><th>{tr("Extends")}</th><th>{tr("Host")}</th><th>{tr("State")}</th><th>{tr("Lock")}</th><th>{tr("Held by")}</th><th /></tr></thead>;
  return (
    <div className="page">
      <div className="page-head">
        <h2>{tr("Infra")}</h2>
        <span className="muted">{git ? <>{tr("commit")}{" "}<code>{git.commit?.slice(0, 10)}</code>{git.tag && <>{" "}{trx("tag {0}", <code>{git.tag}</code>)}</>}{git.branch && <>{" "}{trx("on {0}", git.branch)}</>}{!git.clean && <Badge value="local changes" />}</> : tr("not a git work tree")}</span>
        <span className="muted small">{trx("loaded {0}", ago(lab.data?.loaded_at))}</span>
        <span className="spacer" />
        <MenuButton label={reloading ? tr("Reloading…") : tr("Reload")} disabled={reloading} items={[
          { label: tr("Reload local files"), title: tr("Read the lab folder again as it is (tsq lab reload)"), onClick: () => reload(false) },
          { label: tr("Pull and reload…"), title: tr("Fetch the lab repository and check out a revision first (tsq lab reload --pull)"), onClick: () => reload(true) },
        ]} />
        <button disabled={probing} onClick={probeNow} title={tr("Probe the state of every component now (they are also probed periodically, and when this page opens)")} {...needs("editor")}>{probing ? tr("Probing…") : tr("Probe now")}</button>
        <button onClick={() => setSelftest(null)} {...needs("editor")}>{tr("Self-test the lab")}</button>
        {editor && <button className="edit-testdef" onClick={() => editLab()} title={tr("Open the lab inventory, roles and classes in the Editor (in place), in a new browser tab")}>{trx("{0}Edit", <NavIcon name="edit" size={16} />)}</button>}
      </div>
      {changed && <div className="banner warn">
        <span>{trx("The lab files changed since the lab was loaded ({0}): reload to use them.", changeSummary(changed))}</span>
        <button className="small" disabled={reloading} onClick={() => reload(false)} title={tr("Read the lab folder again as it is (tsq lab reload)")} {...needs("admin")}>{tr("Reload local files")}</button>
      </div>}
      {changed && changedKey !== asked && !reloading && (
        <Dialog title={tr("The lab files changed")} onClose={() => setAsked(changedKey)}
          footer={<>
            <button onClick={() => setAsked(changedKey)}>{tr("Not now")}</button>
            <button className="primary" onClick={() => { setAsked(changedKey); reload(false); }} {...needs("admin")}>{tr("Reload local files")}</button>
          </>}>
          <p>{trx("Files the lab is read from changed since it was loaded {0}. Reload the lab to use them? Until then the sequencer goes on with the lab as it was loaded.", ago(loadedAt))}</p>
          <ChangedFiles changes={changed} />
        </Dialog>
      )}
      {lab.data?.description && <p className="description lab-description">{lab.data.description}</p>}
      <div className="tabs">
        <button className={tab === "diagram" ? "selected" : ""} onClick={() => setQuery("view", null)} title={tr("Stages, components and their links, with what runs on them now")}>{tr("Diagram")}</button>
        <button className={tab === "table" ? "selected" : ""} onClick={() => setQuery("view", "table")} title={tr("Every stage and component, one row each, with its actions")}>{tr("Table")}</button>
      </div>
      {tab === "diagram" && (comps.data && stages.data
        ? <LabGraph comps={comps.data} stages={stages.data} view={view.data}
          onComponent={(id) => setPicked({ kind: "component", id })} onProbe={setDetails} onStage={(id) => setPicked({ kind: "stage", id })}
          onLinks={(links) => setPicked({ kind: "links", links })} />
        : <p className="muted">{tr("Reading the lab…")}</p>)}
      {view.error && tab === "diagram" && <div className="error-box">{view.error}</div>}
      {picked?.kind === "component" && byId[picked.id] && (
        <ComponentDialog comp={byId[picked.id]} comps={comps.data || []} view={view.data} labelOf={labelOf} onClose={() => setPicked(null)} ssh={lab.data?.components?.[picked.id]?.ssh}
          onProbe={() => setDetails(picked.id)} onComponent={(id) => setPicked({ kind: "component", id })}
          onTable={() => { setPicked(null); setQuery("focus", picked.id); setQuery("view", "table"); }}
          onEdit={editor ? () => editLab(picked.id) : undefined}
          actions={<Actions kind="components" item={byId[picked.id]} onDone={refresh} onSelftest={setSelftest} onCommands={commandsOf(byId[picked.id])} />} />
      )}
      {picked?.kind === "stage" && stageById[picked.id] && (
        <StageDialog stage={stageById[picked.id]} view={view.data} labelOf={labelOf} onClose={() => setPicked(null)}
          onComponent={(id) => setPicked({ kind: "component", id })}
          actions={<Actions kind="stages" item={stageById[picked.id]} onDone={refresh} onSelftest={setSelftest} />} />
      )}
      {picked?.kind === "links" && (
        <LinksDialog links={picked.links} labelOf={labelOf} onClose={() => setPicked(null)} onComponent={(id) => setPicked({ kind: "component", id })} />
      )}
      {tab === "table" && (stages.data || []).map((s) => (
        <div key={s.id} className="card stage">
          <div className="card-head">
            <h3>{trx("Stage {0}", s.id)}</h3>
            <span className="muted">{trx("type {0}", <code>{s.type}</code>)}</span>
            {s.hold && <Badge value="hold" title={s.note || ""} />}
            {s.maintenance && <Badge value="maintenance" title={s.note || ""} />}
            {offNote(s) && <span className="lab-note full">{s.note}</span>}
            <span className="small">{trx("held by {0}", <Holders item={s} />)}</span>
            <span className="spacer" />
            <Actions kind="stages" item={s} onDone={refresh} onSelftest={setSelftest} />
          </div>
          {s.description && <p className="description">{s.description}</p>}
          <table className="grid">{head}<tbody>{s.components.map((id: string) => byId[id] && row(byId[id]))}</tbody></table>
        </div>
      ))}
      {tab === "table" && <div className="card">
        <div className="card-head"><h3>{tr("Ad hoc components")}</h3><span className="muted small">{tr("in no stage, bound by role on their own")}</span></div>
        <table className="grid">{head}<tbody>{(comps.data || []).filter((c) => c.adhoc).map(row)}</tbody></table>
      </div>}
      {details && <ProbeDialog id={details} onClose={() => {
        setDetails(null);
        if (route.query.get("probe")) setQuery("probe", null);
        refresh();
      }} />}
      {commands && <CommandsDialog id={commands} editor={editor} onClose={() => setCommands(null)} />}
      {selftest !== undefined && <SelftestDialog target={selftest} onClose={() => {
        setSelftest(undefined);
        refresh();
      }} />}
    </div>
  );
}
