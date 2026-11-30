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

// The Configuration tab of the testsuit app: the app itself (testsuit.toml), then a section per mode on: the
// exploit mode's folder, the sequencer's tsqd (its state, its log) and its own configuration (the [sequencer] settings of testsuit.toml, the
// settings in use with where each value comes from, as tsq config prints them); the plugins of each process.
import { can, needs } from "../auth";
import { useState } from "react";
import { get, post, useResource } from "../api";
import { NavIcon } from "../navicons";
import { PluginsSection } from "../plugins";
import { StopApp } from "../criteria/FolderPicker";
import { ago, notify } from "../util";
import type { AppInfo } from "../appinfo";
import { tr, trx } from "../i18n";

const STATE_BADGE: Record<string, string> = { running: "ok", starting: "run", restarting: "run", failed: "bad", unreachable: "bad", stopped: "idle" };

function Rows({ rows }: { rows: [string, React.ReactNode][] }) {
  return (
    <table className="grid compact config-rows">
      <tbody>
        {rows.map(([label, value]) => (
          <tr key={label}><td className="muted">{label}</td><td className="mono">{value ?? ""}</td></tr>
        ))}
      </tbody>
    </table>
  );
}

function SettingsTable({ path, hide = [] }: { path: string; hide?: string[] }) {
  const config = useResource<any[]>(path);
  return (
    <>
      {config.error && <div className="error-box">{config.error}</div>}
      <table className="grid compact">
        <thead><tr><th>{tr("Setting")}</th><th>{tr("Value")}</th><th>{tr("From")}</th></tr></thead>
        <tbody>
          {(config.data || []).filter((c) => !hide.some((h) => c.key.startsWith(`${h}.`))).map((c) => (
            <tr key={c.key}><td><code>{c.key}</code></td><td className="mono">{typeof c.value === "object" && c.value !== null ? JSON.stringify(c.value) : String(c.value)}</td><td className="muted">{c.source}</td></tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

/** The versions in one place (out of the top bar): the app's own ($TESTSUIT_APP_VERSION), testsuit's, the tsqd's and
 *  the lab configuration's of the sequencer mode, Python's. The plugins' are in their tables below. */
function VersionsSection({ info, about }: { info: AppInfo; about: Record<string, string | null> | undefined }) {
  const seqUp = info.available.includes("sequencer") && info.sequencer?.state === "running";
  const health = useResource<any>(seqUp ? "seq/health" : null, ["lab"]);
  const lab = health.data?.lab;
  const env = about?.app_version_env || "TESTSUIT_APP_VERSION";
  const rows: [string, React.ReactNode][] = [
    [info.title !== "testsuit" ? info.title : "app", about?.app_version || info.app_version
      ? <strong>{about?.app_version || info.app_version}</strong>
      : <span className="muted">{trx("not set (the {0} environment variable of testsuit)", <code>{env}</code>)}</span>],
    ["testsuit", about?.testsuit || info.testsuit],
  ];
  if (seqUp && health.data?.testsuit && health.data.testsuit !== (about?.testsuit || info.testsuit)) {
    rows.push([tr("testsuit of tsqd"), health.data.testsuit]);
  }
  if (lab) {
    rows.push([tr("lab configuration"), <span title={lab.commit ? tr("commit {0}", lab.commit) : undefined}>
      {lab.tag || lab.commit?.slice(0, 10) || tr("not in git")}{lab.branch ? <span className="muted">{" "}{trx("on {0}", lab.branch)}</span> : null}
      {lab.clean === false ? <span className="muted">{" "}{tr("(local changes)")}</span> : null}</span>]);
  }
  rows.push([tr("Python"), about?.python]);
  return (
    <section className="config-section versions-section">
      <div className="page-head"><h3>{trx("{0} Versions", <NavIcon name="config" />)}</h3>
        <span className="muted">{tr("of what this page runs on (the plugins' are in their tables)")}</span>
        <span className="spacer" />
        <a href="https://github.com/laurentmldev/testsuit" target="_blank" rel="noreferrer"
           title={tr("testsuit is free software under the GNU AGPL, version 3 or later")}>{tr("source code of testsuit")}</a>
      </div>
      <Rows rows={rows} />
    </section>
  );
}

function SequencerSection({ info, editor, refresh }: { info: AppInfo; editor: boolean; refresh: () => void }) {
  const s = info.sequencer;
  const [log, setLog] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const showLog = () => get<{ text: string }>("app/sequencer/log").then((l) => setLog(l.text || "(empty)")).catch((e) => notify(String(e.message || e), "error"));
  const restart = async () => {
    setBusy(true);
    try {
      await post("app/sequencer/restart");
      notify(tr("tsqd restarted"));
    } catch (e: any) {
      notify(String(e.message || e), "error");
    }
    setBusy(false);
    refresh();
  };
  const running = s?.state === "running";
  return (
    <section className="config-section">
      <div className="page-head"><h3>{trx("{0} Sequencer mode", <NavIcon name="runs" />)}</h3>
        <span className="muted">{s?.managed ? tr("tsqd, started and watched by testsuit (restarted if it ends)") : tr("a tsqd testsuit does not start (sequencer.url, or one already running on its port)")}</span>
        <span className="spacer" />
        {editor && <a href="#/edit" title={tr("Every editing session, and the repositories they can open")}>{tr("Editing sessions")}</a>}
        {s?.log && <button className="small" {...needs("admin")} onClick={log === null ? showLog : () => setLog(null)}>{log === null ? tr("tsqd log") : tr("Hide the log")}</button>}
        {s?.managed && <button className="small" disabled={busy || !can("admin")} onClick={restart} {...needs("admin", tr("Stop tsqd and start it again (its active runs are killed, their results packed)"))}>{tr("Restart tsqd")}</button>}
      </div>
      {s && <Rows rows={[
        ["state", <><span className={`badge ${STATE_BADGE[s.state] || ""}`}>{s.state}</span>{s.detail && <span className="muted"> {s.detail}</span>}</>],
        ["tsqd", s.url],
        ...(s.managed ? [["started", s.started_at ? `${ago(new Date(s.started_at * 1000).toISOString())}${s.restarts ? `, ${s.restarts} restart(s)` : ""}${s.last_exit !== null ? `, last exit code ${s.last_exit}` : ""}` : ""]] as [string, string][] : []),
        ...(s.config ? [[tr("its configuration"), s.config]] as [string, string][] : []),
        ...(s.log ? [[tr("its log"), s.log]] as [string, string][] : []),
      ]} />}
      {log !== null && <pre className="config-log">{log}</pre>}
      {running && <>
        <h4>{trx("tsqd settings {0}", <span className="muted small">{tr("its configuration file, environment variables and defaults, as tsqd uses them")}</span>)}</h4>
        <SettingsTable path="seq/config" />
        <PluginsSection server="tsqd" path="seq/plugins" />
      </>}
    </section>
  );
}

function ExploitSection({ seq }: { seq: boolean }) {
  const config = useResource<Record<string, any>>("x/config");
  const d = config.data;
  return (
    <section className="config-section">
      <div className="page-head"><h3>{trx("{0} Exploit mode", <NavIcon name="criteria" />)}</h3>
        <span className="muted">{seq ? tr("exploit_runner, Plot and the Tools, on workspaces (folders) of this machine (criteria are edited on the Datapacks tab)")
          : tr("the criteria editor, exploit_runner, Plot and the Tools, on workspaces (folders) of this machine")}</span></div>
      {config.error && <div className="error-box">{config.error}</div>}
      {d && <Rows rows={[
        ["workspaces", (d.workspaces || []).length ? <ul className="plain-list">{(d.workspaces || []).map((w: any) => (
          <li key={w.id}><strong>{w.id}</strong> {w.folder}
            {w.personal && <span className="muted">{" "}{trx("(personal, {0})", w.owner)}</span>}
            {w.config && <span className="muted">{" "}{tr("(testsuit.toml)")}</span>}
            {w.default && <span className="muted">{" "}{tr("(default)")}</span>}</li>))}</ul> : tr("none yet")],
        [tr("exploit_runner runs kept in"), <>{d.results} <span className="muted">{tr("(personal workspaces: in their own folder)")}</span></>],
        ...((d.data || []).length ? [[tr("data offered too"), (d.data || []).join(", ")]] as [string, string][] : []),
        ...(d.remembered ? [[tr("workspaces added, remembered in"), d.remembered]] as [string, string][] : []),
        [tr("folders opened, remembered in"), d.recent],
      ]} />}
    </section>
  );
}

export function ConfigPage({ info, editor, refresh, onStopped }: {
  info: AppInfo; editor: boolean; refresh: () => void; onStopped: () => void;
}) {
  const about = useResource<Record<string, string | null>>("app/about");
  const on = (m: string) => info.available.includes(m);
  return (
    <div className="page">
      <div className="page-head"><h2>{tr("Configuration")}</h2><span className="muted">{tr("what this testsuit app runs")}</span>
        <span className="spacer" />
        {info.stoppable && <StopApp onStopped={onStopped} />}
      </div>
      <VersionsSection info={info} about={about.data ?? undefined} />
      <section className="config-section">
        <div className="page-head"><h3>{trx("{0} testsuit", <NavIcon name="config" />)}</h3>
          <span className="muted">{trx("the app: one web UI, the modes of {0} behind it", <code>testsuit.toml</code>)}</span></div>
        <Rows rows={[
          [tr("modes on"), info.modes.join(", ") + (info.modes.length !== info.available.length ? tr(" (here: {0}; the exploit mode only from the machine testsuit runs on)", info.available.join(", ") || "none") : "")],
          ["address", `${info.url}/ui/`],
          [tr("configuration file"), info.config || tr("none: the defaults (the exploit mode alone)")],
          [tr("launch log"), about.data?.log],
        ]} />
        <h4>{tr("testsuit.toml settings")}</h4>
        {/* the sections of the modes off are left out */}
        <SettingsTable path="app/config" hide={["exploit", "sequencer"].filter((m) => !info.modes.includes(m))} />
        <PluginsSection server="testsuit" path="app/plugins" />
      </section>
      {on("exploit") && <ExploitSection seq={on("sequencer")} />}
      {on("sequencer") && <SequencerSection info={info} editor={editor} refresh={refresh} />}
    </div>
  );
}
