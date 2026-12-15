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

import { ConfigWatch } from "./ConfigWatch";
import { StrictMode, useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import "@xyflow/react/dist/style.css";
import "./styles.css";
import { get, post, setApiScope, setExploitWorkspace, setSequencerOn, url, useConnected, useResource } from "./api";
import type { AppInfo } from "./appinfo";
import { attempt, classes, notify, Toasts, useRoute } from "./util";
import { NavIcon } from "./navicons";
import { setSecretMemory } from "./secrets";
import { KindLegend } from "./kinds";
import { setAppName, useTabTitle } from "./title";
import { Splash } from "./splash";
import { HomePage } from "./home";
import { ACTIVE, QueuePage } from "./pages/Queue";
import { RunsPage } from "./pages/Runs";
import { RunPage } from "./pages/Run";
import { CampaignRunPage } from "./pages/Campaigns";
import { LabPage } from "./pages/Lab";
import { ConfigPage } from "./pages/Config";
import { EditorHome } from "./editor/EditorHome";
import { DatapacksPage } from "./pages/Datapacks";
import { ExploitPage } from "./exploit/ExploitPage";
import { TOOL_HINTS, ToolsPage, ToolsSubtabs, type LeadTab } from "./extract/ToolsPage";
import { PlotPage } from "./plot/PlotPage";
import { SessionPage } from "./editor/Session";
import { LabPushDialog } from "./editor/Publish";
import { ExploitCriteriaPage, ExploitWorkspaceBar, SessionCriteriaPage } from "./criteria/CriteriaPage";
import { AppStopped, currentWorkspace, FolderButton, FolderPickerPage, type ExploitMode } from "./criteria/FolderPicker";
import { ExportsBadge } from "./pages/Review";
import { needs, NoRole, SessionEnded, setAuth, UserMenu } from "./auth";
import { LanguageMenu } from "./langs";
import { tr, trx } from "./i18n";

/** Whether a component's state is not the one it should be: broken, offline or in error, or another state than the
 *  one its inventory expects (as the sequencer's state_mismatch: unknown is not a mismatch, configured is fine for
 *  idle). A component in maintenance is left out: someone is on it. */
function unexpectedState(c: any): boolean {
  if (c.maintenance) return false;
  if (["broken", "offline", "error"].includes(c.state)) return true;
  return !!c.expected && ![c.expected, "unknown"].includes(c.state) && !(c.expected === "idle" && c.state === "configured");
}

/** The small warning tag on the Infra tab's icon: some component is in an unexpected state. */
function InfraAlert() {
  const comps = useResource<any[]>("components", ["component", "probe", "lab"]);
  const off = (comps.data || []).filter(unexpectedState);
  if (!off.length) return null;
  return <span className="nav-alert" role="img" aria-label={tr("{0} component(s) in an unexpected state", off.length)}
    title={tr("In an unexpected state: {0}", off.map((c) => `${c.label || c.id} (${c.state}${c.expected && c.expected !== c.state ? `, expected ${c.expected}` : ""})`).join(", "))}>!</span>;
}

function LabBanner({ editor }: { editor: boolean }) {
  const lab = useResource<any>("lab", ["lab"]);
  const [pushing, setPushing] = useState(false);
  const d = lab.data;
  if (!d) return null;
  const reload = async () => {
    const revision = d.published?.tag || d.published?.commit;
    const done = await attempt(() => post("lab/reload", { pull: true, revision }), tr("lab reloaded on {0}", revision?.slice(0, 12)));
    if (done) lab.refresh();
  };
  // local changes come first: once they are committed the folder is on a new commit anyway, so "not on a tag" is
  // only shown for a clean folder
  const warnings: string[] = d.warnings || [];
  const dirty = warnings.some((w) => w.endsWith("has local changes"));
  const shown = dirty ? warnings.filter((w) => !w.endsWith("is not on a tag")) : warnings;
  return (
    <>
      {d.published?.newer && (
        <div className="banner info">
          {trx("A newer lab configuration was pushed from the Editor: {0} by {1}, “{2}”. The lab in use is {3}.", <strong>{d.published.tag || d.published.commit.slice(0, 10)}</strong>, d.published.author, d.published.message, <code>{d.git?.tag || d.git?.commit?.slice(0, 10) || "not in git"}</code>)}
          <button className="primary small" onClick={reload} {...needs("admin")}>{tr("Reload the lab on it")}</button>
          <span className="muted">{" "}{tr("Running datapacks keep their components; the new lab applies to the next activations.")}</span>
        </div>
      )}
      {shown.map((w: string) => (
        <div className="banner warn" key={w}>
          {w}
          {/* a lab that does not load: tsqd runs on what it could read, and no run is activated until a reload works */}
          {w.startsWith("the lab cannot be used") &&
            <button className="small" onClick={async () => { await attempt(() => post("lab/reload", {}), tr("lab reloaded")); lab.refresh(); }}
                    {...needs("admin", tr("Read the lab again, once its files are fixed (the Lab tab's Editor, or the lab folder)"))}>{tr("Reload the lab")}</button>}
          {/* local changes of the lab folder: committed and pushed in the user's name, with their own credentials */}
          {/* a lab on a tag (detached HEAD) too: its changes are pushed to the upstream default branch */}
          {w.endsWith("has local changes") && d.git?.commit && !editor &&
            <span className="muted">{" "}{trx("To commit and push them from here, turn the Editor on ({0}).", <code>server.editor: true</code>)}</span>}
          {editor && w.endsWith("has local changes") && d.git?.commit &&
            <button className="small" onClick={() => setPushing(true)} {...needs("admin", tr("Review the changes of the lab folder, then commit and push them in your name, with your own git credentials (used for this push only, never stored)"))}>{tr("Commit and push…")}</button>}
        </div>
      ))}
      {pushing && <LabPushDialog onClose={() => { setPushing(false); lab.refresh(); }} />}
    </>
  );
}

// The subtabs of the Runs tab: what is queued and running now, and the history of every run.
const RUNS_SUBTABS: [string, string, string][] = [
  ["queue", tr("Queue"), tr("Runs waiting and running now: post a datapack, change priorities, cancel or kill")],
  ["runs", tr("All runs"), tr("Every run, past and present, filtered by state")],
];

function RunsSubtabs({ page }: { page: string }) {
  return (
    <div className="page subtabs-row"><div className="tabs subtabs">
      {RUNS_SUBTABS.map(([key, label, title]) => (
        <a key={key} href={`#/${key}`} title={title} className={classes(page === key && "selected")}>{label}</a>
      ))}
    </div></div>
  );
}

// The subtabs of the Exploit tab: check the criteria (run exploit_runner), plot the data of the runs by hand, and the
// tools on them (extract, inspect, delete database data).
const EXPLOIT_SUBTABS: [string, string, string][] = [
  ["exploit", tr("Criteria"), tr("Check criteria: run exploit_runner on scenarios and the data of runs, open its reports")],
  ["exploit/plot", tr("Plot"), tr("Plot the parameters of the data of runs (or of the workspaces) by hand")],
  ["exploit/tools", tr("Tools"), tr("Extract, inspect the data of runs (or of the workspaces), delete data of databases")],
];

// The subtabs of the Criteria tab of the exploit mode: run the scenarios (#/exploit, opened first), edit them (#/criteria).
const CRITERIA_SUBTABS: [string, string, string][] = [
  ["exploit", tr("Run"), tr("Run exploit_runner on scenarios and data, open its reports")],
  ["criteria", tr("Edit"), tr("Edit the scenarios of the folder (completion and checks) and their unit tests")],
];

function CriteriaSubtabs({ page, mode, onFolder }: { page: string; mode: ExploitMode | null; onFolder: () => void }) {
  return (
    <div className="page subtabs-row criteria-subtabs"><div className="tabs subtabs">
      {CRITERIA_SUBTABS.map(([key, label, title]) => (
        <a key={key} href={`#/${key}`} title={title} className={classes(page === key && "selected")}>{label}</a>
      ))}
      {/* the same workspace for Run and Edit */}
      {mode && currentWorkspace(mode) && <ExploitWorkspaceBar mode={mode} onFolder={onFolder} />}
    </div></div>
  );
}

function ExploitSubtabs({ sub }: { sub: string }) {
  return (
    <div className="page subtabs-row"><div className="tabs subtabs">
      {EXPLOIT_SUBTABS.map(([key, label, title]) => (
        <a key={key} href={`#/${key}`} title={title} className={classes((sub ? `exploit/${sub}` : "exploit") === key && "selected")}>{label}</a>
      ))}
    </div></div>
  );
}

// The Runs tab itself (#/, the home page, or #/runs-home with a Home page, ui.home): opens the Queue subtab while some run waits or runs, and the
// All runs subtab when the queue is empty. #/queue and #/runs still open their subtab whatever the queue.
function RunsHome() {
  const pending = useResource<any[]>("runs?limit=1&state=" + ["queued", "waiting_resources", ...ACTIVE].join(","));
  useEffect(() => {
    if (pending.data) window.location.replace(pending.data.length ? "#/queue" : "#/runs");
    else if (pending.error) window.location.replace("#/queue");
  }, [pending.data, pending.error]);
  return null;
}

// The tabs of the exploit mode alone, on its folder; each tool turned on follows as a top-level tab of its own
// (#/tools/<tool>: no Tools tab)
const EXPLOIT_TABS = [
  ["criteria", tr("Criteria"), tr("Edit the scenarios of the folder and their unit tests, run exploit_runner on scenarios and data"), "criteria"],
  ["plot", tr("Plot"), tr("Plot the parameters of data files by hand")],
];
// the icon of a tool's tab: its name, but the Grafana datasource's
const toolIcon = (name: string) => (name === "grafana" ? "gauge" : name);

// With both modes on, the exploit mode's Criteria (#/exploit) and Plot (#/plot) are the first subtabs of its Tools tab
const TOOLS_LEAD: LeadTab[] = [
  ["exploit", tr("Criteria"), tr("Run exploit_runner on scenarios and data, open its reports")],
  ["plot", tr("Plot"), tr("Plot the parameters of data files by hand")],
];

/** app/info, again every few seconds while the sequencer's tsqd is not running (it may be starting). */
function useAppInfo(initial: AppInfo): [AppInfo, () => void] {
  const [info, setInfo] = useState(initial);
  const refresh = () => { get<AppInfo>("app/info").then(setInfo).catch(() => {}); };
  const seqState = info.sequencer?.state;
  useEffect(() => {
    if (!info.available.includes("sequencer")) return;
    const t = window.setInterval(refresh, seqState === "running" ? 30000 : 3000);
    return () => window.clearInterval(t);
  }, [seqState]);
  return [info, refresh];
}

function SequencerBanner({ info }: { info: AppInfo }) {
  const s = info.sequencer;
  if (!s || s.state === "running") return null;
  const starting = s.state === "starting" || s.state === "restarting";
  return (
    <div className={classes("banner", starting ? "info" : "warn")}>
      {starting ? <>{trx("The sequencer is starting (tsqd{0}): its tabs fill in once it answers.", s.detail ? `, ${s.detail}` : "")}</>
        : <>{trx("The sequencer (tsqd at {0}) is {1}{2}.", <code>{s.url}</code>, <strong>{s.state}</strong>, s.detail ? `: ${s.detail}` : "")}</>}
      {" "}{starting || !s.log ? <a href="#/config">{tr("Configuration")}</a> : <a href="#/config?log=tsqd">{tr("tsqd log")}</a>}
    </div>
  );
}

function App({ initial }: { initial: AppInfo }) {
  const [info, refreshInfo] = useAppInfo(initial);
  const route = useRoute();
  const seqOn = info.available.includes("sequencer");
  const xOn = info.available.includes("exploit");
  const page = route.parts[0] || "";
  // the pages of the exploit mode, on its folder; #/exploit/plot and #/exploit/tools stay the sequencer's
  // (the data of its runs: the Files tab of a run opens them). With the sequencer on, the criteria are edited
  // on the Datapacks tab (#/criteria/<session>): the exploit mode has no Criteria tab then
  const xCriteria = xOn && !seqOn;
  // with both modes on, Criteria and Plot are subtabs of the Tools tab
  const xTools = xOn && seqOn;
  const xPage = xOn && ((((page === "criteria" && xCriteria) || page === "exploit") && !route.parts[1]) || page === "plot" || page === "tools");
  // the tools turned on, as the exploit mode serves them (x/tools: Grafana datasource only with [grafana]); app/info's first
  const [xTools0, setXTools0] = useState(info.tools || []);
  useEffect(() => { if (xCriteria) get<{ tools: { name: string; label: string }[] }>("x/tools").then((r) => setXTools0(r.tools)).catch(() => {}); }, [xCriteria]);
  setApiScope(xPage ? "x" : "seq");
  const connected = useConnected();
  const [stopped, setStopped] = useState(false);
  const [picking, setPicking] = useState(false);
  const [editor, setEditor] = useState(false);
  const [xMode, setXMode] = useState<ExploitMode | null>(null);
  const seqUp = seqOn && info.sequencer?.state === "running";
  useEffect(() => {
    if (seqUp) get("seq/edit").then(() => setEditor(true)).catch(() => setEditor(false));
  }, [seqUp]);
  useEffect(() => {
    if (xOn) get<ExploitMode>("x/mode").then((m) => { setExploitWorkspace(currentWorkspace(m)?.id ?? null); setXMode(m); }).catch(() => setXMode(null));
  }, [xOn]);
  const title = info.title;
  const logo = info.logo ? (/^https?:/.test(info.logo) ? info.logo : url(info.logo)) : null;
  // the Home page (ui.home of testsuit.toml) at #/ (and #/home); without it nor the sequencer, #/ is the criteria editor
  const homeOn = !!info.home;
  const isHome = homeOn && (page === "" || page === "home");
  useEffect(() => { if (page === "" && !seqOn && !homeOn) window.location.replace("#/exploit"); }, [page, seqOn, homeOn]);
  // the Extract tab of before is a tool of the Tools tab
  useEffect(() => {
    if (page === "extract") window.location.replace("#/tools/extract");
    else if (page === "exploit" && route.parts[1] === "extract") window.location.replace("#/exploit/tools/extract");
  }, [page, route.parts[1]]);
  // with both modes on, #/criteria alone (no editing session) opens the exploit mode's Exploit tab
  useEffect(() => { if (page === "criteria" && !route.parts[1] && xOn && seqOn) window.location.replace("#/exploit"); }, [page, route.parts[1], xOn, seqOn]);
  // an editor session and the criteria editor name their own browser tab and fill the window
  const editing = (page === "edit" && !!route.parts[1]) || (page === "criteria" && (!!route.parts[1] || xPage));
  const plotting = page === "plot" || page === "tools" || (page === "exploit" && (route.parts[1] === "plot" || route.parts[1] === "tools"));
  useEffect(() => { setAppName(title); }, [title]);
  useEffect(() => { setSecretMemory(info.remember_secrets); }, [info.remember_secrets]);
  // the icon of the browser tab (icon of testsuit.toml, else testsuit's own)
  useEffect(() => {
    if (!info.icon) return;
    const link = document.querySelector<HTMLLinkElement>("link[rel~='icon']") ?? document.head.appendChild(Object.assign(document.createElement("link"), { rel: "icon" }));
    link.removeAttribute("type");
    link.href = /^https?:/.test(info.icon) ? info.icon : url(info.icon);
  }, [info.icon]);
  const seqNav: string[][] = seqOn ? [
    ["runs", tr("Runs"), tr("Runs waiting, running and done")], ...(editor ? [["datapacks", tr("Datapacks"), tr("Test definitions, campaigns, requirements and issues: edit, generate, run")]] : []),
    ["lab", tr("Infra"), tr("The lab: its components, their state, the resources")],
    // the sequencer's Exploit tab (on the data of its runs) when the exploit mode is off; with it on, its tabs serve
    ...(editor && !xOn ? [["exploit", tr("Exploit"), tr("Check criteria, plot the data of the runs, and the tools on them")]] : []),
  ] : [];
  // the exploit mode alone: a Criteria tab (its Run and Edit subtabs, #/exploit opened first, #/criteria), Plot, then each tool as a
  // top-level tab (#/tools/<tool>); with the sequencer on, every page of the exploit mode is a subtab of one Tools tab:
  // Criteria (exploit_runner, #/exploit: the criteria are edited on the Datapacks tab), Plot, then the tools
  const xNav = xTools ? [["tools", tr("Tools"), tr("Check criteria (exploit_runner), plot the parameters of data files by hand, extract and inspect them, delete data of databases")]]
    : xCriteria ? [...EXPLOIT_TABS, ...xTools0.map((t) => [`tools/${t.name}`, tr(t.label), TOOL_HINTS[t.name] ?? "", toolIcon(t.name)])] : [];
  const criteriaSub = xCriteria && (page === "criteria" || page === "exploit") && !route.parts[1];
  const nav = [...seqNav, ...xNav, ["config", tr("Configuration"), tr("What this testsuit app runs: its modes, their settings, the plugins")]];
  // the Runs tab groups the queue and the list of all runs as its subtabs
  const tabOf = (key: string) => (key === "queue" || key === "" || key === "campaigns" || key === "runs-home" ? "runs"
    : xTools && (key === "exploit" || key === "plot") ? "tools"
    : xCriteria && key === "tools" ? `tools/${route.parts[1] || xTools0[0]?.name || ""}`
    : xOn && key === "exploit" && route.parts[1] ? route.parts[1] : xCriteria && key === "exploit" ? "criteria" : key);
  const tabLabel = page === "edit" ? tr("Editor")
    : xTools && xPage && (page === "exploit" || page === "plot") ? TOOLS_LEAD.find(([key]) => key === page)![1]
    : nav.find(([key]) => key === tabOf(page))?.[1] ?? tr("Runs");
  useTabTitle(editing ? undefined : isHome ? tr("Home") : tabLabel);
  if (stopped) return <div className="app"><main><AppStopped /></main></div>;
  if (isHome) return <><HomePage home={info.home!} ctx={{ routes: new Set([...nav.map(([key]) => key.split("/")[0]), ...(homeOn ? ["runs-home"] : []), ...(xOn ? ["exploit", "plot", "tools"] : [])]) }} versions={{ testsuit: info.testsuit, app: info.app_version ?? null }} /><Toasts /></>;
  let content;
  const needsFolder = xPage && (page === "criteria" || page === "exploit") && xMode && !currentWorkspace(xMode);
  // the workspace of this browser first (x/mode): the pages of the exploit mode call its API
  if (xPage && (page === "criteria" || page === "exploit") && !xMode) content = null;
  else if (needsFolder) content = <FolderPickerPage mode={xMode!} />;
  else if (xPage && page === "criteria") content = xMode ? <ExploitCriteriaPage mode={xMode} onFolder={() => setPicking(true)} withBar={!criteriaSub} /> : null;
  else if (xPage && page === "exploit") content = <ExploitPage />;
  else if (xPage && page === "plot") content = <PlotPage />;
  else if (xPage && page === "tools") content = <ToolsPage base="tools" tool={route.parts[1] || ""} lead={xTools ? TOOLS_LEAD : undefined} row={xTools} />;
  else if (page === "config") content = <ConfigPage info={info} editor={editor} refresh={refreshInfo} onStopped={() => setStopped(true)} />;
  else if (!seqOn) content = null;
  else if (!seqUp) content = <div className="page"><p className="muted">{tr("Waiting for the sequencer…")}</p></div>;
  else if (page === "runs" && route.parts[1]) content = <RunPage id={route.parts[1]} tab={route.query.get("tab") || "pipeline"} editor={editor}
    file={route.query.get("file")} line={Number(route.query.get("line")) || null} />;
  else if (page === "runs") content = <RunsPage />;
  else if (page === "campaigns" && route.parts[1]) content = <CampaignRunPage id={route.parts[1]} />;
  else if (page === "lab") content = <LabPage editor={editor} />;
  else if (page === "datapacks") content = <DatapacksPage route={route} />;
  else if (plotting) content = route.parts[1] === "tools" ? <ToolsPage base="exploit/tools" tool={route.parts[2] || ""} /> : <PlotPage />;
  else if (page === "exploit") content = <ExploitPage />;
  else if (page === "edit" && route.parts[1]) content = <SessionPage id={route.parts[1]} route={route} />;
  else if (page === "criteria" && route.parts[1]) content = <SessionCriteriaPage sid={route.parts[1]} route={route} />;
  else if (page === "edit") content = <EditorHome />;
  else if (page === "queue") content = <QueuePage />;
  else content = <RunsHome />;
  return (
    <div className={classes("app", (editing || plotting) && !needsFolder && "full")}>
      <header className="topbar">
        <a className="brand" href="#/" title={homeOn ? tr("{0}: Home", info.title) : info.title}>
          {logo && <img src={logo} alt="" />}
          {title}
        </a>
        <nav>
          {nav.map(([key, label, hint, icon], i) => (
            <a key={key} href={key === "runs" ? (homeOn ? "#/runs-home" : "#/") : key === "criteria" ? "#/exploit" : `#/${key}`} title={hint}
               className={classes(tabOf(page) === key && "active", seqNav.length > 0 && xNav.length > 0 && (i === seqNav.length || i === seqNav.length + xNav.length) && "group-start")}>
              <span className="nav-icon-wrap"><NavIcon name={icon || key} />{key === "lab" && seqUp && <InfraAlert />}</span>{label}</a>
          ))}
        </nav>
        <div className="topbar-right">
          {xOn && xMode && <FolderButton mode={xMode} open={picking} setOpen={setPicking} />}
          {seqOn && <ExportsBadge />}
          {seqOn && <KindLegend />}
          <a href="https://github.com/laurentmldev/testsuit" target="_blank" rel="noreferrer"
             title={tr("testsuit is free software under the GNU AGPL, version 3 or later: get its source code (its version is in the Configuration tab)")}>{tr("source")}</a>
          {seqOn && <span className={classes("dot", connected && seqUp ? "on" : "off")}
            title={!seqUp ? tr("the sequencer is {0}", info.sequencer?.state) : connected ? tr("live updates on") : tr("no live updates (reconnecting)")} />}
          <LanguageMenu />
          <UserMenu />
        </div>
      </header>
      <SessionEnded />
      {seqOn && <SequencerBanner info={info} />}
      <ConfigWatch every={info.watch_config} />
      {seqUp && <LabBanner editor={editor} />}
      <main className={classes(plotting && "plot-host")}>
        {seqUp && (page === "queue" || (page === "runs" && !route.parts[1])) && <RunsSubtabs page={page} />}
        {seqUp && !xOn && page === "exploit" && <ExploitSubtabs sub={route.parts[1] || ""} />}
        {criteriaSub && !needsFolder && <CriteriaSubtabs page={page} mode={xMode} onFolder={() => setPicking(true)} />}
        {xTools && xPage && (page === "exploit" || page === "plot") && <ToolsSubtabs base="tools" lead={TOOLS_LEAD} page={page} />}
        {content}
      </main>
      <Toasts />
    </div>
  );
}

// The color theme of testsuit.toml (ui.theme), on the root element (styles.css). The one of the last visit is put
// back at once, before app/info answers, so that the page does not flash in another color.
const THEME_STORE = "testsuit.theme";
function setTheme(theme: string | undefined) {
  const t = theme && theme !== "blue" ? theme : null;
  if (t) document.documentElement.dataset.palette = t;
  else delete document.documentElement.dataset.palette;
  try { if (t) localStorage.setItem(THEME_STORE, t); else localStorage.removeItem(THEME_STORE); } catch { /* not kept */ }
}
try { const t = localStorage.getItem(THEME_STORE); if (t) document.documentElement.dataset.palette = t; } catch { /* no storage */ }

// The app's modes come first (app/info): the tabs, and the APIs the pages call, follow them.
function Root() {
  const [info, setInfo] = useState<AppInfo | null | undefined>(undefined);
  const [error, setError] = useState("");
  useEffect(() => {
    get<AppInfo>("app/info")
      .then((i) => { setTheme(i.theme); setSequencerOn(i.available.includes("sequencer")); setAuth(i.auth); setInfo(i); })
      .catch((e) => { setError(String(e.message || e)); setInfo(null); });
  }, []);
  if (info === undefined) return null;
  if (info === null) return <div className="app"><main><div className="page"><h2>{tr("testsuit does not answer")}</h2><p className="muted">{error}</p></div></main></div>;
  if (info.auth?.enabled && info.auth.user && !info.auth.user.role) return <div className="app"><main><NoRole info={info.auth} /></main></div>;
  if (!info.available.length) return <div className="app"><main><div className="page"><h2>{info.title}</h2>
    <p className="muted">{trx("The modes of this testsuit app ({0}) can be used only from the machine it runs on.", info.modes.join(", "))}</p></div></main></div>;
  return <><Splash info={info} /><App initial={info} /></>;
}

window.addEventListener("unhandledrejection", (e) => notify(String(e.reason?.message || e.reason), "error"));

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);
