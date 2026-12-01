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

// The tokens and passwords typed by hand in the forms of a database (Database…, Delete DB data, Grafana, the output of
// Extract), kept for a while in the memory of this page only (never in the browser's storage), so that opening the
// form again does not mean typing them again. How long: ui.remember_secrets of testsuit.toml (/app/info), default 10 min.
let ttl = 10 * 60_000;
const memory = new Map<string, { value: string; until: number }>();

export function setSecretMemory(seconds: number | undefined) {
  if (seconds === undefined) return;
  ttl = seconds * 1000;
  if (!ttl) memory.clear();
}

const keyOf = (scope: string, field: string) => `${scope}\u0000${field}`;

export function rememberSecret(scope: string, field: string, value: string) {
  if (!ttl) return;
  if (value) memory.set(keyOf(scope, field), { value, until: Date.now() + ttl });
  else memory.delete(keyOf(scope, field));
}

export function recalledSecret(scope: string, field: string): string | undefined {
  const k = keyOf(scope, field), m = memory.get(k);
  if (!m) return undefined;
  if (m.until < Date.now()) { memory.delete(k); return undefined; }
  return m.value;
}

// What the user chose last for a datasource (its database, its table), to be the default once listed. Not secret: kept
// in the browser's storage, apart from the page.
export function lastChosen(source: string, what: string): string | undefined {
  try { return localStorage.getItem(`testsuit.last.${source}.${what}`) || undefined; } catch { return undefined; }
}

export function choose(source: string, what: string, value: string) {
  try { if (value) localStorage.setItem(`testsuit.last.${source}.${what}`, value); } catch { /* storage not available */ }
}

// The left panel of Extract and Inspect: open or folded away, as the user left it.
export function sidePanelOpen(): boolean {
  try { return localStorage.getItem("testsuit.extract.side") !== "closed"; } catch { return true; }
}

export function rememberSidePanel(open: boolean) {
  try { localStorage.setItem("testsuit.extract.side", open ? "open" : "closed"); } catch { /* storage not available */ }
}

// The folder each tool browsed last (its file picker opens there), by tool.
export function lastPath(tool: string): string | null {
  try { return localStorage.getItem(`testsuit.lastpath.${tool}`); } catch { return null; }
}

export function rememberPath(tool: string, path: string) {
  try { localStorage.setItem(`testsuit.lastpath.${tool}`, path); } catch { /* storage not available */ }
}
