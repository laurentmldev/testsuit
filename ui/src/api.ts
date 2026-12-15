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

// Client of the server of the testsuit app (README, "The testsuit app"). The UI is served under /ui, so the
// server is one level up; in development, Vite proxies /api to a running testsuit. Behind the one server:
//   app/...  the app itself (its modes, title, logo, settings, stop)
//   seq/...  the sequencer mode: the tsqd REST API (sequencer README, section 13), passed through
//   x/...    the exploit mode: the criteria editor, exploit_runner, Plot and the Tools on a folder
// The pages call the paths of their own API ("runs", "exploit/runs"...): url() puts the prefix of the mode the
// page shown belongs to (setApiScope), since the Exploit, Plot and Tools pages serve both modes.
import { useEffect, useRef, useState } from "react";

export const API = import.meta.env.DEV ? "/api/" : new URL("../", window.location.href).toString();

export type ApiScope = "seq" | "x";
let scope: ApiScope = "seq";
let sequencerOn = true;
// the routes of the exploit mode (testsuit.exploit.editor.standalone): the others are always the sequencer's
const EXPLOIT_ROUTES = new Set(["criteria", "exploit", "plot", "extract", "tools", "mode", "folder", "folders", "plugins", "config", "sources", "workspaces", "git"]);
// those of one of its workspaces: x/w/<id>/criteria..., the workspace this browser works on (setExploitWorkspace)
const WORKSPACE_ROUTES = new Set(["criteria", "exploit", "git"]);
let exploitWorkspace: string | null = null;

/** The workspace of the exploit mode this browser works on (null: the default one of the server). */
export function setExploitWorkspace(id: string | null) {
  exploitWorkspace = id;
}

/** The mode of the page shown: its calls go to that mode's API. */
export function setApiScope(s: ApiScope) {
  scope = s;
}

/** Whether the sequencer mode is on: without it, no event stream is opened. */
export function setSequencerOn(on: boolean) {
  sequencerOn = on;
}

export function url(path: string): string {
  const p = path.replace(/^\//, "");
  if (/^(app|seq|x)\//.test(p)) return API + p;          // a mode named explicitly
  const first = p.split(/[/?]/)[0];
  if (scope !== "x" || !EXPLOIT_ROUTES.has(first)) return API + "seq/" + p;
  return API + "x/" + (exploitWorkspace && WORKSPACE_ROUTES.has(first) ? `w/${encodeURIComponent(exploitWorkspace)}/` : "") + p;
}

export class ApiError extends Error {
  status: number;
  body: any;                                 // the answer, parsed (a 409 of the Editor: the file as it is now)
  constructor(status: number, message: string, body?: any) {
    super(message);
    this.status = status;
    this.body = body;
  }
}

async function parse(response: Response): Promise<any> {
  const text = await response.text();
  let body: any = text;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    /* plain text */
  }
  if (!response.ok) {
    const detail = body && typeof body === "object" ? body.detail : body;
    const message = Array.isArray(detail)
      ? detail.map((d: any) => `${(d.loc || []).join(".")}: ${d.msg}`).join("; ")
      : String(detail || response.statusText);
    throw new ApiError(response.status, message, body);
  }
  return body;
}

export async function get<T = any>(path: string): Promise<T> {
  return parse(await fetch(url(path)));
}

export async function getText(path: string): Promise<{ text: string; size: number | null }> {
  const response = await fetch(url(path));
  if (!response.ok) await parse(response);
  const size = response.headers.get("X-Log-Size");
  return { text: await response.text(), size: size ? Number(size) : null };
}

export async function send<T = any>(method: string, path: string, body?: unknown): Promise<T> {
  const init: RequestInit = { method };
  if (body instanceof FormData) init.body = body;
  else if (body !== undefined) {
    init.body = JSON.stringify(body);
    init.headers = { "content-type": "application/json" };
  }
  return parse(await fetch(url(path), init));
}

export const post = <T = any>(path: string, body?: unknown) => send<T>("POST", path, body ?? {});
export const put = <T = any>(path: string, body?: unknown) => send<T>("PUT", path, body);
export const del = <T = any>(path: string) => send<T>("DELETE", path);

// ── live data ──────────────────────────────────────────────────────────

export type EventHandler = (kind: string, data: any) => void;

const listeners = new Set<EventHandler>();
let source: EventSource | null = null;
export const connection = { connected: false, listeners: new Set<(c: boolean) => void>() };

function ensureSource() {
  if (source || !sequencerOn) return;
  source = new EventSource(url("events"));
  const kinds = ["run", "phase", "step", "component", "probe", "lab", "release", "resource", "selftest", "state_mismatch", "manual_output", "manual_operation", "campaign", "pause", "intervention"];
  for (const kind of kinds) {
    source.addEventListener(kind, (e) => {
      let data: any = null;
      try {
        data = JSON.parse((e as MessageEvent).data);
      } catch {
        return;
      }
      listeners.forEach((l) => l(kind, data));
    });
  }
  source.onopen = () => {
    connection.connected = true;
    connection.listeners.forEach((l) => l(true));
  };
  source.onerror = () => {
    connection.connected = false;
    connection.listeners.forEach((l) => l(false));
  };
}

/** Calls handler on each server event (one shared EventSource for the whole page). */
export function useEvents(handler: EventHandler) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => {
    ensureSource();
    const l: EventHandler = (k, d) => ref.current(k, d);
    listeners.add(l);
    return () => {
      listeners.delete(l);
    };
  }, []);
}

/** Fetches path, again on refresh(), and when one of the given event kinds arrives (debounced). */
export function useResource<T = any>(path: string | null, events: string[] = [], filter?: (data: any) => boolean) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const timer = useRef<number | null>(null);
  const seq = useRef(0);

  const load = () => {
    if (!path) return;
    const n = ++seq.current;
    setLoading(true);
    get<T>(path)
      .then((d) => {
        if (n === seq.current) {
          setData(d);
          setError(null);
        }
      })
      .catch((e) => n === seq.current && setError(String(e.message || e)))
      .finally(() => n === seq.current && setLoading(false));
  };

  useEffect(() => {
    setData(null);
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path]);

  useEvents((kind, payload) => {
    if (!events.includes(kind) || (filter && !filter(payload))) return;
    if (timer.current) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(load, 300);
  });

  return { data, error, loading, refresh: load, setData };
}

export function useConnected(): boolean {
  const [connected, setConnected] = useState(connection.connected);
  useEffect(() => {
    ensureSource();
    connection.listeners.add(setConnected);
    return () => {
      connection.listeners.delete(setConnected);
    };
  }, []);
  return connected;
}

// ── labels of the lab components (tsq_label): what the UI shows for a component, its id when it has none ──
let labels: Record<string, string> = {};
let labelsLoaded: Promise<void> | null = null;
const labelListeners = new Set<() => void>();

function loadLabels(): Promise<void> {
  labelsLoaded = get<any>("lab")
    .then((lab) => {
      labels = Object.fromEntries(Object.entries<any>(lab?.components || {}).map(([id, c]) => [id, c?.label || id]));
      labelListeners.forEach((l) => l());
    })
    .catch(() => {});
  return labelsLoaded;
}

/** labelOf(id): the label of a lab component (tsq_label), else its id; follows lab reloads. */
export function useLabels(): (id?: string | null) => string {
  const [, setTick] = useState(0);
  useEffect(() => {
    const l = () => setTick((t) => t + 1);
    labelListeners.add(l);
    if (!labelsLoaded) loadLabels();
    return () => {
      labelListeners.delete(l);
    };
  }, []);
  useEvents((kind) => {
    if (kind === "lab") loadLabels();
  });
  return (id) => (id ? labels[id] || id : "");
}
