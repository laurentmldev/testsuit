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

// The testsuit plugins of the server (GET /plugins, testsuit.plugins.plugins_report()): the ones found, their
// version, whether they loaded, and what each one registered. In the Configuration tab of the testsuit app, one section:
// those of its own process (the exploit mode's, app/plugins) and, when tsqd runs, those of tsqd (seq/plugins), merged
// (a status per server when they differ).
import { useResource } from "./api";
import { tr, trx } from "./i18n";

export interface PluginInfo {
  name: string; source: string; target: string; package: string | null; version: string | null;
  status: "loaded" | "failed" | "not loaded"; error?: string; includes: Record<string, string[]>;
}

const STATUS_BADGE: Record<string, string> = { loaded: "ok", failed: "bad", "not loaded": "idle" };

/** A plugin, by name, as the servers see it: where it comes from (an entry point, TESTSUIT_PLUGINS, or both), and by
 * server, what that server has of it. */
interface MergedPlugin { info: PluginInfo; from: [string, string][]; by: Record<string, PluginInfo | undefined> }

const RANK: Record<string, number> = { loaded: 2, failed: 1, "not loaded": 0 };

/** The entries of one plugin a server found more than once (say an entry point, and TESTSUIT_PLUGINS naming it too,
 * the second one then registering nothing): one, with the best status, the first error and everything registered. */
function combine(a: PluginInfo, b: PluginInfo): PluginInfo {
  const includes: Record<string, string[]> = { ...(a.includes || {}) };
  for (const [k, v] of Object.entries(b.includes || {})) includes[k] = [...new Set([...(includes[k] || []), ...v])];
  return { ...(RANK[b.status] > RANK[a.status] ? b : a), error: a.error || b.error, includes, version: a.version || b.version };
}

function merge(lists: [string, PluginInfo[]][]): MergedPlugin[] {
  const rows = new Map<string, MergedPlugin>();
  for (const [server, list] of lists) for (const p of list) {
    const row = rows.get(p.name) || { info: p, from: [], by: {} };
    row.by[server] = row.by[server] ? combine(row.by[server]!, p) : p;
    if (!row.from.some(([s, t]) => s === p.source && t === p.target)) row.from.push([p.source, p.target]);
    if (!row.info.version && p.version) row.info = { ...row.info, version: p.version };
    if (!row.info.package && p.package) row.info = { ...row.info, package: p.package };
    rows.set(p.name, row);
  }
  return [...rows.values()];
}

/** The plugins of the testsuit app, and those of tsqd too when `seq` (tsqd running): one table. */
export function PluginsSection({ seq }: { seq: boolean }) {
  const app = useResource<PluginInfo[]>("app/plugins");
  const tsqd = useResource<PluginInfo[]>(seq ? "seq/plugins" : null);
  const servers: [string, typeof app][] = seq ? [["testsuit", app], ["tsqd", tsqd]] : [["testsuit", app]];
  const loaded = servers.filter(([, r]) => r.data) as [string, { data: PluginInfo[] }][];
  const rows = merge(loaded.map(([n, r]) => [n, r.data]));
  const names = loaded.map(([n]) => n);
  return (
    <section className="config-section">
      <div className="page-head"><h3>{tr("Plugins")}</h3>
        <span className="muted">{seq ? trx("the testsuit plugins testsuit and tsqd found (entry points of the group {0}, and the {1} environment variable), and what each one adds", <code>testsuit.plugins</code>, <code>TESTSUIT_PLUGINS</code>)
          : trx("the testsuit plugins {0} found (entry points of the group {1}, and the {2} environment variable), and what each one adds", "testsuit", <code>testsuit.plugins</code>, <code>TESTSUIT_PLUGINS</code>)}</span></div>
      {servers.map(([n, r]) => r.error && <div key={n} className="error-box">{seq ? `${n}: ${r.error}` : r.error}</div>)}
      {loaded.length > 0 && !rows.length && <p className="muted">{tr("No plugin: only the built-in formats, criteria, importers… of testsuit.")}</p>}
      {rows.length > 0 && (
        <table className="grid compact plugins-table">
          <thead><tr><th>{tr("Plugin")}</th><th>{tr("Version")}</th><th>{tr("Status")}</th><th>{tr("From")}</th><th>{tr("Includes")}</th></tr></thead>
          <tbody>
            {rows.map(({ info: p, from, by }) => {
              const seen = names.map((n) => by[n]);
              // the same for every server: shown once; otherwise by server
              const same = seen.every((q) => q && q.status === seen[0]!.status && (q.error || "") === (seen[0]!.error || "")
                && JSON.stringify(q.includes || {}) === JSON.stringify(seen[0]!.includes || {}));
              return (
                <tr key={p.name}>
                  <td><strong>{p.name}</strong>
                    {p.package && p.package !== p.name && <div className="muted small">{p.package}</div>}</td>
                  <td className="mono" title={p.version ? (p.package ? tr("The version of the package {0}", p.package) : tr("The __version__ of its module")) : tr("Neither installed as a package nor giving a __version__ in its module")}>
                    {p.version || <span className="muted">{tr("unknown")}</span>}</td>
                  <td>{same ? <StatusBadge p={seen[0]!} />
                    : names.map((n) => <div key={n} className="small"><span className="muted">{n}</span>{" "}
                      {by[n] ? <StatusBadge p={by[n]!} /> : <span className="badge idle">{tr("not found")}</span>}</div>)}</td>
                  <td className="small">{from.map(([source, target]) => <div key={`${source}:${target}`}><div>{source}</div><code className="muted">{target}</code></div>)}</td>
                  <td>{same ? <Includes p={seen[0]!} />
                    : names.filter((n) => by[n]).map((n) => <div key={n}><div className="muted small">{n}</div><Includes p={by[n]!} /></div>)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </section>
  );
}

function StatusBadge({ p }: { p: PluginInfo }) {
  return <span className={`badge ${STATUS_BADGE[p.status] || ""}`}>{p.status}</span>;
}

function Includes({ p }: { p: PluginInfo }) {
  const kinds = Object.entries(p.includes || {});
  return (
    <>
      {p.error && <div className="plugin-error mono small">{p.error}</div>}
      {p.status === "loaded" && !kinds.length && <span className="muted small">{tr("nothing registered while it loaded")}</span>}
      {p.status === "not loaded" && <span className="muted small">{tr("found, not loaded by this server (installed or declared since it started?)")}</span>}
      {kinds.map(([kind, names]) => (
        <div key={kind} className="plugin-kind">
          <span className="muted small">{kind} ({names.length})</span>
          <span className="plugin-names">{names.map((n) => <code key={n}>{n}</code>)}</span>
        </div>
      ))}
    </>
  );
}
