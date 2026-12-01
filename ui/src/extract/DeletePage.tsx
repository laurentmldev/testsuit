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

// The Delete DB data tool of the Tools tab (routes /tools/delete, testsuit.exploit.editor.dbdelete): a destination of
// testsuit.toml that declares roles_delete, its database and table picked from the lists of the server, then what to
// delete: parameters (editor; within an optional time range, to the microsecond), the whole table or the whole
// database (admin, its name typed again). What each type of database can delete is shown, the rest greyed out.
import { useEffect, useMemo, useState } from "react";
import { needs } from "../auth";
import { get, post } from "../api";
import { Dialog } from "../fields";
import { classes, notify } from "../util";
import { DeclaredFields } from "./ExtractPage";
import { DbLog, useDbLog } from "./DbLog";
import { choose, lastChosen } from "../secrets";
import { tr, trx } from "../i18n";

interface Caps { database: boolean; table: boolean; params: boolean; paramsRange: boolean; range: boolean }
interface Dest {
  name: string; label: string; type: string; typeLabel: string; kind: string | null; needs: string[]; error: string | null;
  fields: { key: string; label: string; hint?: string; default?: string; secret?: boolean; fixed: boolean; value?: string }[];
  caps: Caps; note: string;
}
type Scope = "params" | "table" | "database";

export function DeletePage() {
  const [listing, setListing] = useState<{ destinations: Dest[]; others: number; admin: boolean; error: string | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [values, setValues] = useState<Record<string, string>>({});
  const [database, setDatabase] = useState("");
  const [table, setTable] = useState("");
  const [lists, setLists] = useState<{ databases: string[]; tables: string[]; params: string[] }>({ databases: [], tables: [], params: [] });
  const [busy, setBusy] = useState<string | null>(null);
  const [filter, setFilter] = useState("");
  const [ticked, setTicked] = useState<Set<string>>(new Set());
  const [scope, setScope] = useState<Scope>("params");
  const [minDate, setMinDate] = useState("");
  const [maxDate, setMaxDate] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [last, setLast] = useState<string | null>(null);

  useEffect(() => {
    get<NonNullable<typeof listing>>("tools/delete/destinations").then((l) => {
      setListing(l); if (l.destinations[0]) pick(l.destinations[0]);
    }).catch((e) => setError(e.message));
  }, []);
  const dest = listing?.destinations.find((d) => d.name === name);
  const fixedDb = dest?.fields.find((f) => f.key === "database" && f.fixed)?.value;
  const fixedTable = dest?.fields.find((f) => f.key === "table" && f.fixed)?.value;
  const connection = useMemo(() => dest ? { ...dest, fields: dest.fields.filter((f) => f.key !== "database" && f.key !== "table"), needs: dest.needs.filter((k) => k !== "database" && k !== "table") } : undefined, [dest]);
  function pick(d: Dest) {
    setName(d.name); setLists({ databases: [], tables: [], params: [] }); setTicked(new Set()); setLast(null);
    setValues(Object.fromEntries(d.fields.filter((f) => !f.fixed && f.key !== "database" && f.key !== "table").map((f) => [f.key, f.default ?? ""])));
    setDatabase(d.fields.find((f) => f.key === "database" && f.fixed)?.value || "");
    setTable(d.fields.find((f) => f.key === "table" && f.fixed)?.value || "");
  }
  const body = { destination: name, db: values, database, table };
  const dbLog = useDbLog("tools");
  const load = async (what: "databases" | "tables" | "params") => {
    setBusy(what); setError(null);
    try {
      const r = await dbLog.track((trace) => post<{ items: string[] }>("tools/delete/list", { ...body, what, trace }));
      setLists((l) => ({ ...l, [what]: r.items }));
      if (what === "params") setTicked(new Set());
      // one element: it is the one; several: the one chosen last for this destination, unless one is picked already
      const current = what === "databases" ? database : what === "tables" ? table : "";
      if (what !== "params" && !(what === "databases" ? fixedDb : fixedTable) && !r.items.includes(current)) {
        const last = lastChosen(name, what);
        const pickIt = r.items.length === 1 ? r.items[0] : last && r.items.includes(last) ? last : null;
        if (pickIt !== null) { if (what === "databases") { setDatabase(pickIt); setTable(fixedTable || ""); setLists((l) => ({ ...l, tables: [], params: [] })); } else setTable(pickIt); }
      }
    } catch (e: any) { setError(e.message); }
    finally { setBusy(null); }
  };
  useEffect(() => { if (dest && database && table) load("params"); else setLists((l) => ({ ...l, params: [] })); }, [name, database, table]);

  // a valid database: fixed, or named and, once the server listed them, one of them (the tables are those of it)
  const dbValid = !!database && (!!fixedDb || !lists.databases.length || lists.databases.includes(database));
  const ranged = !!(minDate.trim() || maxDate.trim());
  const caps = dest?.caps;
  const admin = !!listing?.admin;
  // what the choice deletes, and why it cannot be done
  const action = scope === "database" ? { ok: !!caps?.database && admin && !ranged, why: !caps?.database ? tr("not possible with this database") : !admin ? tr("needs the admin role") : ranged ? tr("a database is dropped whole: no time range") : "", text: database ? tr("Drop the database '{0}'", database) : tr("Drop the database") }
    : scope === "table" ? (ranged ? { ok: !!caps?.range, why: caps?.range ? "" : tr("not possible with this database"), text: tr("Delete every parameter of '{0}' {1}", table, rangeText(minDate, maxDate)) }
      : { ok: !!caps?.table && admin, why: !caps?.table ? tr("not possible with this database") : !admin ? tr("needs the admin role (or give a time range)") : "", text: table ? tr("Drop the table '{0}'", table) : tr("Drop the table") })
      : { ok: !!(ranged ? caps?.paramsRange : caps?.params) && ticked.size > 0, why: !(ranged ? caps?.paramsRange : caps?.params) ? tr("single parameters{0}: not possible with this database", ranged ? " within a time range" : "") : !ticked.size ? tr("tick the parameters") : "", text: tr("Delete {0} parameter{1} of '{2}' {3}", ticked.size, ticked.size === 1 ? "" : "s", table, rangeText(minDate, maxDate)) };
  const dropping = scope === "database" || (scope === "table" && !ranged);
  const ready = !!dest && !!database && (scope === "database" || !!table) && action.ok;
  const run = async (confirm: string) => {
    setBusy("delete"); setError(null);
    try {
      const r = await post<{ done: string }>("tools/delete", { ...body, scope, params: [...ticked], minDate, maxDate, confirm });
      setLast(r.done); notify(r.done); setConfirming(false);
      if (scope === "database") { setDatabase(fixedDb || ""); setTable(""); load("databases"); }
      else if (scope === "table" && !ranged) { setTable(fixedTable || ""); load("tables"); }
      else load("params");
    } catch (e: any) { setError(e.message); }
    finally { setBusy(null); }
  };

  const match = useMemo(() => { const f = filter.trim().toLowerCase(); return (x: string) => !f || x.toLowerCase().includes(f); }, [filter]);
  const shownParams = lists.params.filter(match);
  if (listing && !listing.destinations.length) return (
    <div className="page"><h2>{tr("Delete DB data")}</h2>
      <p className="muted">{trx("No destination of testsuit.toml lets you delete its data{0}. A destination opens deletion with {1} in its {2} section.", listing.others ? tr(" ({0} without the roles in their roles_delete)", listing.others) : "", <code>roles_delete = ["&lt;OIDC role&gt;"]</code>, <code>[destinations.&lt;name&gt;]</code>)}</p>
      {(listing.error || error) && <div className="banner error">{listing.error || error}</div>}
    </div>);
  return (
    <div className="plot-page">
      <aside className="plot-side">
        <section className="card plot-section">
          <div className="card-head"><strong>{tr("1. Destination")}</strong><span className="muted small">{tr("declared in testsuit.toml, with roles_delete")}</span></div>
          <select value={name} onChange={(e) => { const d = listing?.destinations.find((x) => x.name === e.target.value); if (d) pick(d); }}>
            {listing?.destinations.map((d) => <option key={d.name} value={d.name} disabled={!!d.error}>{d.label} ({d.typeLabel})</option>)}
          </select>
          {dest?.error && <div className="banner error">{dest.error}</div>}
          {connection && !dest?.error && <DeclaredFields entry={connection as any} values={values} onChange={(k, v) => setValues((x) => ({ ...x, [k]: v }))} />}
          {dest && <div className="delete-caps small">{(["params", "paramsRange", "range", "table", "database"] as (keyof Caps)[]).map((k) => (
            <span key={k} className={classes("badge", dest.caps[k] ? "ok" : "")} title={dest.caps[k] ? "possible" : tr("not possible with this database")}>
              {{ params: "parameters", paramsRange: tr("parameters in a range"), range: tr("table in a range"), table: tr("drop table"), database: tr("drop database") }[k]}</span>))}</div>}
          {dest?.note && <p className="muted small">{dest.note}</p>}
        </section>
        <section className="card plot-section">
          <div className="card-head"><strong>{tr("2. Database and table")}</strong></div>
          <label className="small field-col">{tr("Database")}{fixedDb && <span className="muted">{" "}{tr("· fixed")}</span>}
            <span style={{ display: "flex", gap: 6 }}>
              <input className="mono" style={{ flex: 1 }} list="delete-databases" value={database} disabled={!!fixedDb} onChange={(e) => { const v = e.target.value; setDatabase(v); setTable(fixedTable || ""); setLists((l) => ({ ...l, tables: [], params: [] })); dbLog.reset(); if (lists.databases.includes(v)) choose(name, "databases", v); }} />
              {!fixedDb && <button className="small" disabled={!!busy || !dest} onClick={() => load("databases")}>{busy === "databases" ? <span className="spinner" aria-hidden="true" /> : tr("List ({0})", lists.databases.length || "?")}</button>}
            </span></label>
          <label className="small field-col">{tr("Table")}{fixedTable && <span className="muted">{" "}{tr("· fixed")}</span>}
            <span style={{ display: "flex", gap: 6 }}>
              <input className="mono" style={{ flex: 1 }} list="delete-tables" value={table} disabled={!!fixedTable || !dbValid} onChange={(e) => { setTable(e.target.value); if (lists.tables.includes(e.target.value)) choose(name, "tables", e.target.value); }} />
              {!fixedTable && <button className="small" disabled={!!busy || !dbValid} title={dbValid ? undefined : tr("Pick a database first")} onClick={() => load("tables")}>{busy === "tables" ? <span className="spinner" aria-hidden="true" /> : tr("List ({0})", lists.tables.length || "?")}</button>}
            </span></label>
          <DbLog lines={dbLog.lines} busy={busy === "databases" || busy === "tables" || busy === "params"} status={dbLog.status} />
          <datalist id="delete-databases">{lists.databases.map((n) => <option key={n} value={n} />)}</datalist>
          <datalist id="delete-tables">{lists.tables.map((n) => <option key={n} value={n} />)}</datalist>
        </section>
        <section className="card plot-section plot-fields">
          <div className="card-head"><strong>{tr("3. Parameters")}</strong><span className="muted small">{lists.params.length ? tr("{0} picked of {1}", ticked.size, lists.params.length) : table ? (busy === "params" ? "listing…" : tr("none listed")) : tr("of the table")}</span></div>
          <input className="mono" value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="search" disabled={!lists.params.length} />
          <div className="plot-field-list">
            {shownParams.slice(0, 1000).map((p) => (
              <label key={p} className={classes("plot-field", ticked.has(p) && "selected")} title={p}>
                <input type="checkbox" checked={ticked.has(p)} disabled={scope !== "params"} onChange={() => setTicked((t) => { const n = new Set(t); if (n.has(p)) n.delete(p); else n.add(p); return n; })} />
                <span className="mono cut-start"><bdi>{p}</bdi></span>
              </label>))}
          </div>
          {shownParams.length > 0 && scope === "params" && <div className="plot-field-actions">
            <button className="small" onClick={() => setTicked((t) => { const all = shownParams.every((p) => t.has(p)); const n = new Set(t); shownParams.forEach((p) => (all ? n.delete(p) : n.add(p))); return n; })}>
              {shownParams.every((p) => ticked.has(p)) ? tr("Untick") : tr("Select all")} {shownParams.length}</button></div>}
        </section>
      </aside>
      <section className="plot-main">
        <div className="card plot-section">
          <div className="card-head"><strong>{tr("4. Delete")}</strong><span className="muted small">{tr("cannot be undone")}</span></div>
          <div className="delete-scope small">
            <label><input type="radio" checked={scope === "params"} onChange={() => setScope("params")} />{" "}{trx("The parameters ticked {0}", <span className="muted">{tr("(editor)")}</span>)}</label>
            <label><input type="radio" checked={scope === "table"} onChange={() => setScope("table")} />{" "}{trx("The whole table {0}", <span className="muted">{tr("(admin; with a time range: editor)")}</span>)}</label>
            <label><input type="radio" checked={scope === "database"} onChange={() => setScope("database")} />{" "}{trx("The whole database {0}", <span className="muted">{tr("(admin)")}</span>)}</label>
          </div>
          <div className="extract-grid">
            <label className="small field-col" title={tr("included; empty: from the start")}>{tr("Min date (optional)")}
              <input className="mono" value={minDate} disabled={scope === "database"} onChange={(e) => setMinDate(e.target.value)} placeholder={tr("2024-10-12 12:13:00.123456 (UTC) or 1728735180.123456")} /></label>
            <label className="small field-col" title={tr("included; empty: to the end")}>{tr("Max date (optional)")}
              <input className="mono" value={maxDate} disabled={scope === "database"} onChange={(e) => setMaxDate(e.target.value)} placeholder={tr("2024-10-12 12:17:32 or 1728735452")} /></label>
          </div>
          <p className="muted small">{tr("Dates are UTC unless they give their offset (+02:00), or seconds since 1970, to the microsecond (the nanosecond where the database stores it). Both bounds are included.")}</p>
          <div className="plot-field-actions">
            <button className="danger" disabled={!ready || !!busy} title={action.why || action.text} onClick={() => setConfirming(true)} {...needs("editor")}>{action.text}…</button>
            {!action.ok && action.why && <span className="muted small">{action.why}</span>}
          </div>
          {last && <div className="banner ok small">{last}</div>}
          {error && <div className="banner error">{error}</div>}
        </div>
      </section>
      {confirming && <ConfirmDelete text={action.text} what={dropping ? (scope === "database" ? database : table) : null}
        detail={scope === "params" ? [...ticked] : []} busy={busy === "delete"} onConfirm={run} onClose={() => setConfirming(false)} />}
    </div>
  );
}

function rangeText(lo: string, hi: string): string {
  if (!lo.trim() && !hi.trim()) return tr("(all their data)");
  return tr("from {0} to {1}", lo.trim() || "the start", hi.trim() || "the end");
}

/** The last word before deleting: what goes, and (dropping) the name typed again. */
function ConfirmDelete({ text, what, detail, busy, onConfirm, onClose }: {
  text: string; what: string | null; detail: string[]; busy: boolean; onConfirm: (confirm: string) => void; onClose: () => void;
}) {
  const [typed, setTyped] = useState("");
  return (
    <Dialog title={tr("Delete DB data")} onClose={onClose} footer={<>
      <span style={{ flex: 1 }} /><button onClick={onClose}>{tr("Cancel")}</button>
      <button className="primary danger-fill" disabled={busy || (what !== null && typed !== what)} onClick={() => onConfirm(typed)}>{busy ? tr("Deleting…") : "Delete"}</button>
    </>}>
      <p>{trx("{0} This cannot be undone.", <strong>{text}.</strong>)}</p>
      {detail.length > 0 && <p className="small mono" style={{ maxHeight: 160, overflow: "auto" }}>{detail.join(", ")}</p>}
      {what !== null && <label className="small field-col">{trx("Type {0} to confirm", <code>{what}</code>)}
        <input className="mono" autoFocus value={typed} onChange={(e) => setTyped(e.target.value)} /></label>}
    </Dialog>
  );
}
