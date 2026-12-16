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

// The folders of the workspace as a tree, to pick the testruns_path of the sessions of an exploit_runner
// configuration (RunnerConfigForm): every folder can be opened, but only what exploit_runner can run is picked, a
// test run (a folder of *.mexploit.yml test suites), a folder holding test runs (each one run, in parallel) and,
// when shown, a single test suite file (its folder run with this file alone). The paths picked are relative to the
// folder of the configuration.
import { useMemo, useState } from "react";
import { classes } from "../util";
import type { Overview, ScenarioInfo } from "./adapter";
import { tr } from "../i18n";

/** a/b/../c as a/c */
export function normalize(p: string): string {
  const out: string[] = [];
  for (const part of p.split("/")) {
    if (part === "..") out.pop();
    else if (part && part !== ".") out.push(part);
  }
  return out.join("/");
}

/** The path from the folder of the file `from` to `to` (a file or a folder), both relative to the same root. */
export function relTo(from: string, to: string): string {
  const a = from.split("/").slice(0, -1);
  const b = to.split("/").filter((p) => p && p !== ".");
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  return [...Array(a.length - i).fill(".."), ...b.slice(i)].join("/") || ".";
}

const parentOf = (p: string) => p.split("/").slice(0, -1).join("/");

/** A folder of the workspace (path relative to its root, "" for the root). */
export interface FolderNode {
  path: string;
  name: string;
  folders: FolderNode[];
  /** the test run this folder is */
  scenario?: ScenarioInfo;
  /** the test runs right in it */
  runs: number;
}

/** The folders of the workspace, from what the editor knows of it: the folders of its test runs, configurations,
 *  dictionaries and unit tests, and every folder above them. */
export function folderTree(ov: Overview | null): FolderNode {
  const nodes = new Map<string, FolderNode>();
  const node = (path: string): FolderNode => {
    let n = nodes.get(path);
    if (!n) {
      n = { path, name: path.split("/").pop() || "", folders: [], runs: 0 };
      nodes.set(path, n);
      if (path) node(parentOf(path)).folders.push(n);
    }
    return n;
  };
  node("");
  for (const s of ov?.scenarios || []) {
    const n = node(normalize(s.path));
    n.scenario = s;
    if (n.path) node(parentOf(n.path)).runs++;
  }
  const files = [...(ov?.runner_configs || []), ...(ov?.dictionaries || []), ...(ov?.utests || [])].map((f) => f.path);
  for (const f of files) node(parentOf(normalize(f)));
  for (const n of nodes.values()) n.folders.sort((a, b) => a.name.localeCompare(b.name));
  return nodes.get("")!;
}

/** The glyph of each kind of row: a folder that cannot be picked, a session folder (holding test runs), a test run, a
 *  test suite file. */
const ICONS = { folder: "📁", session: "🗂️", testrun: "📂", file: "📄" };

/** What a row of the tree is: a folder (pickable or not) or a test suite file. */
interface Row { key: string; depth: number; name: string; value: string | null; kind: "folder" | "session" | "testrun" | "file"; description: string; node?: FolderNode; open: boolean; parent: boolean }

/** The rows shown: the folders open (all of them, when filtered, with what matches and the folders above it). */
function rows(tree: FolderNode, from: string, filesToo: boolean, open: Set<string>, filter: string): Row[] {
  const f = filter.trim().toLowerCase();
  const out: Row[] = [];
  const matches = (n: FolderNode): boolean => relTo(from, n.path).toLowerCase().includes(f)
    || (filesToo && !!n.scenario?.files.some((x) => relTo(from, x).toLowerCase().includes(f))) || n.folders.some(matches);
  const walk = (n: FolderNode, depth: number) => {
    if (f && !matches(n)) return;
    const files = filesToo && n.scenario ? n.scenario.files : [];
    const isOpen = !!f || open.has(n.path);
    const value = n.scenario || n.runs ? relTo(from, n.path) : null;
    out.push({
      key: n.path, depth, node: n, open: isOpen, parent: !!(n.folders.length || files.length), value,
      name: n.path ? n.name : tr("workspace"),
      kind: n.scenario ? "testrun" : n.runs ? "session" : "folder",
      description: n.scenario ? tr("{0} file(s){1}", n.scenario.files.length, n.scenario.testdef ? tr(" · test {0}", n.scenario.testdef) : "")
        : n.runs ? tr("{0} test run(s)", n.runs) : "",
    });
    if (!isOpen) return;
    for (const x of files) {
      if (f && !relTo(from, x).toLowerCase().includes(f) && !relTo(from, n.path).toLowerCase().includes(f)) continue;
      out.push({ key: x, depth: depth + 1, name: x.split("/").pop() || x, value: relTo(from, x), kind: "file",
        description: tr("its folder run with this file alone"), open: false, parent: false });
    }
    for (const c of n.folders) walk(c, depth + 1);
  };
  walk(tree, 0);
  return out;
}

/** Every path that can be picked, among those matching the filter (all of them, without a filter). */
export function pickableShown(tree: FolderNode, from: string, filesToo: boolean, filter: string): string[] {
  const all = new Set<string>();
  const walk = (n: FolderNode) => { all.add(n.path); n.folders.forEach(walk); };
  walk(tree);
  return rows(tree, from, filesToo, all, filter).flatMap((r) => (r.value ? [r.value] : []));
}

/** The tree: a click on a folder that cannot be picked opens or closes it; a click on a pickable row picks it (or,
 *  when several are picked at once, picks or unpicks it), the whole row highlighted; its arrow opens it. */
export function PathTree({ tree, from, filesToo, value, multi, filter = "", onChange }: {
  tree: FolderNode;
  /** the configuration: the paths picked are relative to its folder */
  from: string;
  filesToo: boolean;
  /** the paths picked, relative to the folder of the configuration */
  value: string[];
  multi?: boolean;
  filter?: string;
  onChange: (value: string[]) => void;
}) {
  const dir = parentOf(from);
  const inWorkspace = (v: string) => normalize(dir ? `${dir}/${v}` : v);
  const picked = useMemo(() => new Set(value.map(inWorkspace)), [value, dir]);   // eslint-disable-line react-hooks/exhaustive-deps
  // open at first: the root, its first folders, and the folders above what is picked
  const [open, setOpen] = useState<Set<string>>(() => {
    const s = new Set<string>([""]);
    for (const n of tree.folders) if (n.folders.length && tree.folders.length <= 3) s.add(n.path);
    for (const p of picked) for (let q = parentOf(p); q; q = parentOf(q)) s.add(q);
    return s;
  });
  const toggle = (path: string) => setOpen((s) => {
    const next = new Set(s);
    if (next.has(path)) next.delete(path); else next.add(path);
    return next;
  });
  const pick = (v: string) => {
    const has = picked.has(inWorkspace(v));
    if (!multi) return onChange([v]);
    onChange(has ? value.filter((x) => inWorkspace(x) !== inWorkspace(v)) : [...value, v]);
  };
  const shown = rows(tree, from, filesToo, open, filter);
  return (
    <div className="path-tree" role="tree">
      {shown.map((r) => {
        const isPicked = !!r.value && picked.has(inWorkspace(r.value));
        return (
          <div key={r.key} role="treeitem" aria-expanded={r.parent ? r.open : undefined} aria-selected={isPicked}
            className={classes("path-tree-row", `kind-${r.kind}`, isPicked && "picked", r.value ? "pickable" : "inert")}
            style={{ paddingLeft: 6 + r.depth * 16 }} title={r.value || tr("Open it: only a test run or a folder holding test runs can be picked")}
            onClick={() => (r.value ? pick(r.value) : r.node && toggle(r.node.path))}>
            <button type="button" className="path-tree-caret" tabIndex={-1} disabled={!r.parent || !r.node}
              onClick={(e) => { e.stopPropagation(); if (r.node) toggle(r.node.path); }}>{r.parent ? (r.open ? "▾" : "▸") : ""}</button>
            <span className="path-tree-icon" aria-hidden>{ICONS[r.kind]}</span>
            {r.kind === "testrun" && <span className="crit-card-kind">{tr("test run")}</span>}
            <span className="path-tree-name mono">{r.name}</span>
            {r.description && <span className="muted small">{r.description}</span>}
          </div>
        );
      })}
      {!shown.length && <div className="muted small">{tr("No folder matches.")}</div>}
    </div>
  );
}
