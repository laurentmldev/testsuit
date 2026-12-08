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

// jq expressions on the JSON files of the file viewer (src/files.tsx), run in the browser by a Web Worker
// (src/jqworker.ts), and the expressions used on each file name, kept in the browser (localStorage).

/** How long an expression may run before it is stopped (its worker terminated). */
const TIMEOUT_MS = 10_000;
/** How many expressions are kept per file name. */
const HISTORY_MAX = 20;
const STORE = "testsuit.jq.";

export interface JqResult { output: string; error: string | null }

let worker: Worker | null = null;
let next = 0;
let running: { id: number; done: (r: JqResult) => void; timer: number } | null = null;

function spawn(): Worker {
  const w = new Worker(new URL("./jqworker.ts", import.meta.url), { type: "module" });
  w.onmessage = (e: MessageEvent<{ id: number } & JqResult>) => {
    if (!running || e.data.id !== running.id) return;
    const { done, timer } = running;
    running = null;
    clearTimeout(timer);
    done({ output: e.data.output, error: e.data.error });
  };
  w.onerror = (e) => {
    e.preventDefault();
    stop(e.message || "the jq worker failed");
  };
  return w;
}

/** Ends the expression running, if any, with error: its worker is terminated (a new one for the next). */
function stop(error: string) {
  worker?.terminate();
  worker = null;
  if (!running) return;
  const { done, timer } = running;
  running = null;
  clearTimeout(timer);
  done({ output: "", error });
}

/** Runs a jq expression on a JSON text (jq's own output: one value per result, indented); one at a time: a new
 *  one stops the one running. */
export function runJq(text: string, expression: string): Promise<JqResult> {
  if (running) stop("replaced by another expression");
  worker ||= spawn();
  const id = ++next;
  return new Promise((done) => {
    const timer = window.setTimeout(() => stop(`stopped after ${TIMEOUT_MS / 1000} s`), TIMEOUT_MS);
    running = { id, done, timer };
    worker!.postMessage({ id, text, expression });
  });
}

/** The expressions used on files of that name (its last path part), the latest first. */
export function jqHistory(name: string): string[] {
  try {
    const list = JSON.parse(localStorage.getItem(STORE + name) || "[]");
    return Array.isArray(list) ? list.filter((x) => typeof x === "string") : [];
  } catch {
    return [];
  }
}

/** Keeps an expression used on files of that name first in its history; returns the history. */
export function rememberJq(name: string, expression: string): string[] {
  const list = [expression, ...jqHistory(name).filter((x) => x !== expression)].slice(0, HISTORY_MAX);
  try { localStorage.setItem(STORE + name, JSON.stringify(list)); } catch { /* storage not available: this page only */ }
  return list;
}

/** Removes an expression from the history of files of that name; returns the history. */
export function forgetJq(name: string, expression: string): string[] {
  const list = jqHistory(name).filter((x) => x !== expression);
  try {
    if (list.length) localStorage.setItem(STORE + name, JSON.stringify(list));
    else localStorage.removeItem(STORE + name);
  } catch { /* storage not available */ }
  return list;
}
