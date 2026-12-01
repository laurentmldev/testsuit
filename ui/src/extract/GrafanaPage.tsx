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

// The Grafana datasource tool of the Tools tab (#/tools/grafana; routes /tools/grafana,
// testsuit.exploit.editor.grafanatool), and GrafanaFields, its form, also in Extract ("Create a Grafana datasource"):
// a datasource of a database of a destination of testsuit.toml, in an organization of [grafana], named
// "<project> - <title>" with an optional " - <YYYY_MM_DD>". The projects and titles already there are offered (read
// from the names of the organization's datasources); a new project is confirmed. One datasource per database: one
// reading it already is shown, with its link, instead of creating another one. With the destination's own credential
// (no read-only one declared), the admins see a warning.
import { useEffect, useMemo, useState } from "react";
import { needs } from "../auth";
import { get, post } from "../api";
import { DbLog, useDbLog } from "./DbLog";
import { choose, lastChosen } from "../secrets";
import { DeclaredFields, type Declared } from "./ExtractPage";
import { tr, trx } from "../i18n";

export interface GrafanaDest extends Declared { grafana: { ok: boolean; fallback: boolean; why: string } }
export interface GrafanaInfo {
  available: boolean; orgs: { key: string; label: string }[]; destinations: GrafanaDest[]; admin: boolean; warning: string; error: string | null;
}
interface Projects { projects: { name: string; titles: { name: string; dates: string[]; undated: boolean }[] }[]; others: number }
export interface GrafanaChoice { org: string; project: string; title: string; dated: boolean; date: string; newProject: boolean }
export interface GrafanaResult { state: "created" | "exists" | "pending" | "failed" | "skipped"; name: string; uid?: string; url?: string; org: string; fallback?: boolean; warning?: string; error?: string }
/** The database a datasource would read: a destination, the values of its blank fields, the database. */
export interface GrafanaTarget { destination: string; db: Record<string, string>; database: string }

const NOT_CONNECTION = ["database", "table", "timestampColumn"];
const today = () => new Date().toISOString().slice(0, 10).replace(/-/g, "_");
export const newChoice = (info: GrafanaInfo | null): GrafanaChoice => ({ org: info?.orgs[0]?.key || "", project: "", title: "", dated: false, date: today(), newProject: false });
/** The info of the tool, or null when it is not offered (no [grafana], turned off, a guest). */
export async function grafanaInfo(): Promise<GrafanaInfo | null> {
  try { const i = await get<GrafanaInfo>("tools/grafana"); return i.available ? i : null; } catch { return null; }
}
/** The body of a choice, as the routes take it. */
export const choiceBody = (c: GrafanaChoice) => ({ org: c.org, project: c.project.trim(), title: c.title.trim(), date: c.dated ? c.date : "", newProject: c.newProject });
export const datasourceName = (c: GrafanaChoice) => [c.project.trim(), c.title.trim(), ...(c.dated && c.date ? [c.date] : [])].join(" - ");

/** The organization, project, title and date of a datasource, with what the organization holds already, and the
 * datasource reading the target there already (lookup). ready: whether the choice can be created. */
export function GrafanaFields({ info, value, onChange, target, disabled, onReady }: {
  info: GrafanaInfo; value: GrafanaChoice; onChange: (c: GrafanaChoice) => void; target: GrafanaTarget | null; disabled?: boolean;
  onReady?: (ready: boolean, existing: boolean) => void;
}) {
  const [projects, setProjects] = useState<Projects | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [existing, setExisting] = useState<{ name: string; url: string } | null>(null);
  const set = (patch: Partial<GrafanaChoice>) => onChange({ ...value, ...patch });
  useEffect(() => {
    setProjects(null); setError(null);
    if (value.org) post<Projects>("tools/grafana/projects", { org: value.org }).then(setProjects).catch((e) => setError(e.message));
  }, [value.org]);
  const key = target && value.org && target.database ? JSON.stringify([value.org, target]) : "";
  useEffect(() => {
    setExisting(null);
    if (!key) return;
    const timer = setTimeout(() => post<{ existing: { name: string; url: string } | null }>("tools/grafana/lookup", { org: value.org, ...target })
      .then((r) => setExisting(r.existing)).catch(() => undefined), 400);
    return () => clearTimeout(timer);
  }, [key]);
  const project = projects?.projects.find((p) => p.name === value.project.trim());
  const isNew = !!projects && !!value.project.trim() && !project;
  const title = project?.titles.find((t) => t.name === value.title.trim());
  useEffect(() => { if (!isNew && value.newProject) set({ newProject: false }); }, [isNew]);
  // complete, its new project confirmed (or a datasource there already: nothing is created)
  const ready = !!existing || (choiceReady(value) && (!isNew || value.newProject));
  useEffect(() => { onReady?.(ready, !!existing); }, [ready, !!existing]);
  const fallback = info.destinations.find((d) => d.name === target?.destination)?.grafana.fallback;
  return (
    <div className="grafana-fields">
      <div className="extract-grid">
        <label className="small field-col">{tr("Organization")}
          <select value={value.org} disabled={disabled} onChange={(e) => set({ org: e.target.value })}>
            {info.orgs.map((o) => <option key={o.key} value={o.key}>{o.label}</option>)}
          </select></label>
        {!existing && <>
        <label className="small field-col">{tr("Project")}
          <input className="mono" list="grafana-projects" value={value.project} disabled={disabled} placeholder={projects?.projects.length ? tr("pick or type a new one") : tr("a new project")}
            onChange={(e) => set({ project: e.target.value })} /></label>
        <label className="small field-col">{tr("Title")}
          <input className="mono" list="grafana-titles" value={value.title} disabled={disabled} placeholder={project?.titles.length ? tr("pick or type a new one") : ""}
            onChange={(e) => set({ title: e.target.value })} /></label>
        <label className="small field-col" title={tr("optional: when the database is of one day or one run")}>
          <span><input type="checkbox" checked={value.dated} disabled={disabled} onChange={(e) => set({ dated: e.target.checked })} />{" "}{tr("Date")}</span>
          <input className="mono" value={value.date} disabled={disabled || !value.dated} placeholder="YYYY_MM_DD" list="grafana-dates"
            onChange={(e) => set({ date: e.target.value })} /></label>
        </>}
      </div>
      <datalist id="grafana-projects">{projects?.projects.map((p) => <option key={p.name} value={p.name} />)}</datalist>
      <datalist id="grafana-titles">{project?.titles.map((t) => <option key={t.name} value={t.name} />)}</datalist>
      <datalist id="grafana-dates">{title?.dates.map((d) => <option key={d} value={d} />)}</datalist>
      {isNew && !existing && <label className="small banner warn"><input type="checkbox" checked={value.newProject} disabled={disabled} onChange={(e) => set({ newProject: e.target.checked })} />
        {" "}{trx("Create the new project {0} in this organization{1}", <strong>{value.project.trim()}</strong>, projects?.projects.length ? tr(" (it has {0}: check it is not one of them under another spelling)", projects.projects.length) : "")}</label>}
      {!existing && value.project.trim() && value.title.trim() && <p className="small muted">{trx("Named {0}", <code>{datasourceName(value)}</code>)}</p>}
      {existing && <div className="banner ok small">{trx("This database has a datasource in this organization already: {0}. Use it: none is created.", <a href={existing.url} target="_blank" rel="noreferrer">{existing.name}</a>)}</div>}
      {fallback && info.admin && <div className="banner warn small">{info.warning.replace("{name}", target!.destination)}</div>}
      {error && <div className="banner error small">{error}</div>}
    </div>
  );
}

/** Whether a choice is complete (a new project confirmed). */
export const choiceReady = (c: GrafanaChoice) => !!(c.org && c.project.trim() && c.title.trim() && (!c.dated || /^\d{4}_\d{2}_\d{2}$/.test(c.date.trim())));

export function GrafanaPage() {
  const [info, setInfo] = useState<GrafanaInfo | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [database, setDatabase] = useState("");
  const [databases, setDatabases] = useState<string[]>([]);
  const [choice, setChoice] = useState<GrafanaChoice>(newChoice(null));
  const [busy, setBusy] = useState<string | null>(null);
  const [result, setResult] = useState<GrafanaResult | null>(null);
  const [complete, setComplete] = useState(false);
  const [found, setFound] = useState(false);
  useEffect(() => {
    get<GrafanaInfo>("tools/grafana").then((i) => {
      setInfo(i); setChoice(newChoice(i));
      const first = i.destinations.find((d) => d.grafana.ok && !d.error); if (first) pick(first);
    }).catch((e) => setError(e.message));
  }, []);
  const dest = info?.destinations.find((d) => d.name === name);
  const fixedDb = dest?.fields.find((f) => f.key === "database" && f.fixed)?.value;
  // the fields that reach the database (not where nor how an extraction writes)
  const connection = useMemo(() => dest ? { ...dest, fields: dest.fields.filter((f) => !NOT_CONNECTION.includes(f.key)), needs: dest.needs.filter((k) => !NOT_CONNECTION.includes(k)) } : undefined, [dest]);
  function pick(d: GrafanaDest) {
    setName(d.name); setDatabases([]); setResult(null);
    setValues(Object.fromEntries(d.fields.filter((f) => !f.fixed && f.key !== "database" && f.key !== "table").map((f) => [f.key, f.default ?? ""])));
    setDatabase(d.fields.find((f) => f.key === "database" && f.fixed)?.value || "");
  }
  const target: GrafanaTarget | null = dest ? { destination: name, db: values, database } : null;
  const dbLog = useDbLog("tools");
  const list = async () => {
    setBusy("list"); setError(null);
    try {
      const items = (await dbLog.track((trace) => post<{ items: string[] }>("tools/grafana/databases", { destination: name, db: values, trace }))).items;
      setDatabases(items);
      // one element: it is the one; several: the one chosen last for this destination, unless one is picked already
      if (!fixedDb && !items.includes(database)) {
        const last = lastChosen(name, "databases");
        const pickIt = items.length === 1 ? items[0] : last && items.includes(last) ? last : null;
        if (pickIt !== null) { setDatabase(pickIt); setResult(null); }
      }
    }
    catch (e: any) { setError(e.message); } finally { setBusy(null); }
  };
  const create = async () => {
    setBusy("create"); setError(null); setResult(null);
    try { setResult(await post<GrafanaResult>("tools/grafana", { ...target, ...choiceBody(choice) })); }
    catch (e: any) { setError(e.message); } finally { setBusy(null); }
  };
  if (error && !info) return <div className="page"><div className="banner error">{error}</div></div>;
  if (!info) return null;
  if (!info.available) return <div className="page"><h2>{tr("Grafana datasource")}</h2><p className="muted">{trx("No Grafana: add a {0} section to testsuit.toml.", <code>[grafana]</code>)}</p></div>;
  if (!info.orgs.length) return <div className="page"><h2>{tr("Grafana datasource")}</h2><p className="muted">{trx("No organization of {0} is open to you (their roles).", <code>[grafana.orgs]</code>)}</p></div>;
  const ready = !!dest && dest.grafana.ok && !!database.trim() && complete && !busy;
  return (
    <div className="plot-page">
      <aside className="plot-side">
        <section className="card plot-section">
          <div className="card-head"><strong>{tr("1. Database")}</strong><span className="muted small">{tr("of a destination of testsuit.toml")}</span></div>
          <select value={name} onChange={(e) => { const d = info.destinations.find((x) => x.name === e.target.value); if (d) pick(d); }}>
            {info.destinations.map((d) => <option key={d.name} value={d.name} disabled={!!d.error || !d.grafana.ok} title={d.grafana.why}>{d.label} ({d.typeLabel}){d.grafana.ok ? "" : tr(": not possible")}</option>)}
          </select>
          {!info.destinations.length && <p className="muted small">{tr("No database destination of testsuit.toml is open to you.")}</p>}
          {dest?.error && <div className="banner error">{dest.error}</div>}
          {dest && !dest.grafana.ok && <div className="banner warn small">{dest.grafana.why}</div>}
          {connection && !dest?.error && <DeclaredFields entry={connection} values={values} onChange={(k, v) => setValues((x) => ({ ...x, [k]: v }))} />}
          <label className="small field-col">{tr("Database")}{fixedDb && <span className="muted">{" "}{tr("· fixed")}</span>}
            <span style={{ display: "flex", gap: 6 }}>
              <input className="mono" style={{ flex: 1 }} list="grafana-databases" value={database} disabled={!!fixedDb} onChange={(e) => { setDatabase(e.target.value); setResult(null); if (databases.includes(e.target.value)) choose(name, "databases", e.target.value); }} />
              {!fixedDb && <button className="small" disabled={!!busy || !dest} onClick={list}>{busy === "list" ? <span className="spinner" aria-hidden="true" /> : tr("List ({0})", databases.length || "?")}</button>}
            </span></label>
          <DbLog lines={dbLog.lines} busy={busy === "list"} status={dbLog.status} />
          <datalist id="grafana-databases">{databases.map((n) => <option key={n} value={n} />)}</datalist>
          <p className="muted small">{tr("One datasource per database: its tables are picked in each panel's query.")}</p>
        </section>
      </aside>
      <section className="plot-main">
        <div className="card plot-section">
          <div className="card-head"><strong>{tr("2. Datasource")}</strong><span className="muted small">{tr("in Grafana")}</span></div>
          <GrafanaFields info={info} value={choice} onChange={setChoice} target={target} disabled={busy === "create"} onReady={(r, e) => { setComplete(r); setFound(e); }} />
          {!found && <div className="plot-field-actions">
            <button className="primary" disabled={!ready} onClick={create} {...needs("editor")}>{busy === "create" ? tr("Creating…") : tr("Create the datasource")}</button>
          </div>}
          {result && <GrafanaOutcome result={result} />}
          {error && <div className="banner error">{error}</div>}
        </div>
      </section>
    </div>
  );
}

/** What came of a datasource: created, found there already, failed. */
export function GrafanaOutcome({ result }: { result: GrafanaResult }) {
  const link = result.url ? <a href={result.url} target="_blank" rel="noreferrer">{result.name}</a> : <code>{result.name}</code>;
  return (<>
    {result.state === "created" && <div className="banner ok small">{trx("Grafana datasource {0} created.", link)}</div>}
    {result.state === "exists" && <div className="banner ok small">{trx("This database has a datasource there already: {0}. None was created.", link)}</div>}
    {result.state === "pending" && <div className="small muted">{trx("Grafana datasource {0}: once the data is written.", <code>{result.name}</code>)}</div>}
    {result.state === "failed" && <div className="banner warn small">{trx("The data is written, but the Grafana datasource {0} failed: {1}", <code>{result.name}</code>, result.error)}</div>}
    {result.state === "skipped" && <div className="small muted">{trx("No Grafana datasource: {0}", result.error)}</div>}
    {result.warning && <div className="banner warn small">{result.warning}</div>}
  </>);
}
